// Private x64 adapter for a single checked MuPDF 1.28.2 stream.
// Python owns the original source lock or delete-on-close stage. A separate cursor lets
// MuPDF seek across the 2 GiB boundary without a memory stream. No handle or
// pointer is supplied by a document or exposed to the GUI or a job description.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mupdf/classes.h>
#include <mupdf/fitz/version.h>
#include <new>
#include <cstdio>

static_assert(sizeof(void*) == 8);
static_assert(FZ_VERSION_MAJOR == 1 && FZ_VERSION_MINOR == 28 && FZ_VERSION_PATCH == 2);
namespace {
struct State {
    HANDLE src;
    LARGE_INTEGER length;
    DWORD failure;
    bool detached;
    bool source;
    DWORD valid;
    unsigned char buffer[65536];
};
#ifdef STAGE_INJECT_FAULTS
thread_local DWORD read_at = 0, seek_at = 0, reads = 0, seeks = 0, trips = 0;
#endif
// The decoder may swallow a transient error and still yield the expected text.
// Preserve the first failure until the verifier explicitly closes its cursor.
void fault(fz_context* ctx, fz_stream* stm, DWORD code) {
    auto *s = static_cast<State*>(stm->state);
    if (!s->failure) s->failure = code ? code : ERROR_READ_FAULT;
    // A source read failure invalidates even a previously successful window.
    // Keep the output verifier's independent retry and final failure checks.
    if (s->source) {
        s->valid = 0;
        stm->rp = stm->wp = s->buffer;
        fz_throw(ctx, FZ_ERROR_SYSTEM, "cannot read or seek the source PDF");
    }
    fz_throw(ctx, FZ_ERROR_SYSTEM, "cannot read or seek the staged PDF");
}
int next_bytes(fz_context* ctx, fz_stream* stm, size_t) {
    auto *s = static_cast<State*>(stm->state);
    if (s->detached) fault(ctx, stm, ERROR_INVALID_HANDLE);
    if (s->source && (s->failure || stm->error)) fault(ctx, stm, ERROR_READ_FAULT);
#ifdef STAGE_INJECT_FAULTS
    if (++reads == read_at) { ++trips; fault(ctx, stm, ERROR_READ_FAULT); }
#endif
    // Bound random-read amplification on reverse or interleaved page order.
    const DWORD capacity = s->source ? 4096U : static_cast<DWORD>(sizeof(s->buffer));
    DWORD n = 0;
    if (!ReadFile(s->src, s->buffer, capacity, &n, nullptr))
        fault(ctx, stm, GetLastError());
    // The held disk file must be immutable while verified. Distinguish an
    // expected final partial buffer or seek beyond EOF from a truncated stage.
    const auto remaining = s->length.QuadPart - stm->pos;
    const auto expected = remaining <= 0 ? 0U :
        remaining >= capacity ? capacity : static_cast<DWORD>(remaining);

    if (n != expected) fault(ctx, stm, ERROR_HANDLE_EOF);
    stm->rp = s->buffer;
    s->valid = n;
    stm->wp = s->buffer + n;
    stm->pos += n;
    return n ? *stm->rp++ : EOF;
}
void seek_bytes(fz_context* ctx, fz_stream* stm, int64_t offset, int origin) {
    auto *s = static_cast<State*>(stm->state);
    if (s->detached) fault(ctx, stm, ERROR_INVALID_HANDLE);
    if (s->source && (s->failure || stm->error)) fault(ctx, stm, ERROR_READ_FAULT);
#ifdef STAGE_INJECT_FAULTS
    if (++seeks == seek_at) { ++trips; fault(ctx, stm, ERROR_SEEK); }
#endif
    // fz_seek normalises SEEK_CUR before calling us. Both the kernel cursor
    // and stm->pos stay at the end of the buffer until the next physical read.
    if (s->source && s->valid && origin == SEEK_SET && offset >= 0 &&
        stm->pos >= offset && stm->pos - offset <= s->valid) {
        stm->wp = s->buffer + s->valid;
        stm->rp = stm->wp - (stm->pos - offset);
        return;
    }
    s->valid = 0;
    LARGE_INTEGER delta{}, pos{};
    delta.QuadPart = offset;
    if (!SetFilePointerEx(s->src, delta, &pos, static_cast<DWORD>(origin)))
        fault(ctx, stm, GetLastError());
    stm->pos = pos.QuadPart;
    stm->rp = stm->wp = s->buffer;
}
void drop(fz_context*, void* memory) {
    auto *s = static_cast<State*>(memory);
    if (!s) return;
    if (s->src && s->src != INVALID_HANDLE_VALUE) CloseHandle(s->src);
    delete s;
}
}

extern "C" __declspec(dllexport) DWORD stream_abi() noexcept {
    return 0x02011C02U; // bridge ABI 2, pinned MuPDF 1.28.2
}
static DWORD open_cursor(mupdf::FzStream* result, HANDLE source, bool reading) noexcept {
    if (!result || result->m_internal || !source || source == INVALID_HANDLE_VALUE)
        return ERROR_INVALID_PARAMETER;
    try {
        mupdf::FzStream stm(nullptr, next_bytes, drop);
        auto *s = new (std::nothrow) State{};
        if (!s) return ERROR_NOT_ENOUGH_MEMORY;
        stm.m_internal->state = s;
        s->source = reading;
        const DWORD share = reading ? FILE_SHARE_READ :
            (FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE);
        s->src = ReOpenFile(source, GENERIC_READ, share, 0);
        if (s->src == INVALID_HANDLE_VALUE) return GetLastError();
        if (!GetFileSizeEx(s->src, &s->length)) return GetLastError();
        if (s->length.QuadPart <= 0) return ERROR_HANDLE_EOF;
        stm.m_internal->seek = seek_bytes;
        stm.m_internal->rp = stm.m_internal->wp = s->buffer;
        *result = stm;
        return 0;
    } catch (...) {
        return ERROR_UNHANDLED_EXCEPTION;
    }
}
extern "C" __declspec(dllexport) DWORD stream_open(mupdf::FzStream* result, HANDLE source) noexcept {
    return open_cursor(result, source, false);
}
extern "C" __declspec(dllexport) DWORD stream_open_source(mupdf::FzStream* result, HANDLE source) noexcept {
    return open_cursor(result, source, true);
}
// MuPDF may translate a decoder error into apparent EOF. Inspect the sticky
// status independently before each result, even after a successful seek.
extern "C" __declspec(dllexport) DWORD stream_status(mupdf::FzStream* stream) noexcept {
    if (!stream || !stream->m_internal || stream->m_internal->next != next_bytes ||
        !stream->m_internal->state) return ERROR_INVALID_PARAMETER;
    fz_stream *stm = stream->m_internal;
    auto *s = static_cast<State*>(stm->state);
    if (!s->source) return ERROR_INVALID_PARAMETER;
    if (s->detached) return ERROR_INVALID_HANDLE;
    if (!s->failure && stm->error) {
        s->failure = ERROR_READ_FAULT;
        s->valid = 0;
        stm->rp = stm->wp = s->buffer;
    }
    return s->failure;
}
// Release the Windows handle even when a Python exception retains a native
// reference. The buffer and State still belong to MuPDF until the final drop.
extern "C" __declspec(dllexport) DWORD stream_finish(mupdf::FzStream* stream) noexcept {
    if (!stream || !stream->m_internal || stream->m_internal->next != next_bytes ||
        !stream->m_internal->state) return ERROR_INVALID_PARAMETER;
    fz_stream *stm = stream->m_internal;
    auto *s = static_cast<State*>(stm->state);
    if (s->detached) return ERROR_INVALID_HANDLE;
    s->detached = true;
    s->valid = 0;
    if (!s->failure && stm->error) s->failure = ERROR_READ_FAULT;
    LARGE_INTEGER length{};
    if (!s->failure) {
        if (!GetFileSizeEx(s->src, &length)) s->failure = GetLastError();
        else if (length.QuadPart != s->length.QuadPart) s->failure = ERROR_HANDLE_EOF;
    }
    stm->rp = stm->wp = s->buffer;
    stm->eof = stm->error = 1;
    if (!CloseHandle(s->src)) {
        const DWORD failure = GetLastError();
        if (!s->failure) s->failure = failure ? failure : ERROR_INVALID_HANDLE;
    }
    s->src = INVALID_HANDLE_VALUE; // never retry close on a stale handle
    return s->failure;
}
#ifdef STAGE_INJECT_FAULTS
extern "C" __declspec(dllexport) DWORD configure(DWORD fail_read, DWORD fail_seek) noexcept {
    reads = seeks = trips = 0;
    read_at = fail_read;
    seek_at = fail_seek;
    return 0;
}
extern "C" __declspec(dllexport) DWORD counter(DWORD kind) noexcept {
    return kind == 0 ? reads : kind == 1 ? seeks : trips;
}
#endif
