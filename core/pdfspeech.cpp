// Only an explicit speech_start_speaker call may bind the default audio device.
// Loading, probing and the ordinary speech_start all avoid that path.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <objbase.h>
#include <sapi.h>
#include <sperror.h>
#include <wrl/client.h>
#include <new>
#include <cwchar>

using Microsoft::WRL::ComPtr;
static_assert(sizeof(void*) == 8 && sizeof(wchar_t) == 2);
#define API extern "C" __declspec(dllexport) HRESULT __stdcall
#define TRY(x)                                                                                     \
    do {                                                                                           \
        HRESULT r_ = (x);                                                                          \
        if (FAILED(r_)) return r_;                                                                 \
    } while (false)
#define VOICE_ROOT L"SOFTWARE\\Microsoft\\Speech\\Voices\\Tokens\\"

namespace {
constexpr HRESULT Missing = HRESULT_FROM_WIN32(ERROR_NOT_FOUND);
constexpr HRESULT State = HRESULT_FROM_WIN32(ERROR_INVALID_STATE);
constexpr unsigned MaxCharacters = 256;
constexpr unsigned MaxBytes = 8u << 20;
enum Status : DWORD { Speaking = 1, Paused = 2, Finished = 3, Stopped = 4 };

struct Profile {
    const wchar_t* key;
    const wchar_t* name;
    const wchar_t* clsid;
    const wchar_t* subdir;
    const wchar_t* engine;
    const wchar_t* data;
};
// Measured desktop voices on this test OS. Do not register missing voices or
// enumerate unknown, user-supplied or online COM providers.
constexpr Profile profiles[] = {
    {L"TTS_MS_EN-US_DAVID_11.0", L"Microsoft David Desktop",
     L"{179F3D56-1B0B-42B2-A962-59B7EF59FE1B}", L"Speech_OneCore", L"MSTTSEngine_OneCore.dll",
     L"M1033David"},
    {L"TTS_MS_EN-US_ZIRA_11.0", L"Microsoft Zira Desktop",
     L"{C64501F6-E6E6-451f-A150-25D0839BC510}", L"Speech", L"MSTTSEngine.dll", L"M1033ZIR"},
};

bool equals(HKEY root, const wchar_t* key, const wchar_t* value, const wchar_t* expected) {
    wchar_t data[1024] = {};
    DWORD bytes = sizeof data;
    return RegGetValueW(root, key, value, RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ, nullptr, data,
                        &bytes) == ERROR_SUCCESS &&
           _wcsicmp(data, expected) == 0;
}

bool file(const wchar_t* path) {
    const DWORD attrs = GetFileAttributesW(path);
    return attrs != INVALID_FILE_ATTRIBUTES &&
           !(attrs & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
}

bool available(const Profile& p) {
    wchar_t windows[MAX_PATH], registry[256], data[512], engine[512], cls[128];
    const auto size = GetWindowsDirectoryW(windows, MAX_PATH);
    if (!size || size >= MAX_PATH || windows[1] != L':') return false;
    swprintf_s(registry, VOICE_ROOT L"%s\\Attributes", p.key);
    if (!equals(HKEY_LOCAL_MACHINE, registry, L"Name", p.name) ||
        !equals(HKEY_LOCAL_MACHINE, registry, L"Vendor", L"Microsoft") ||
        !equals(HKEY_LOCAL_MACHINE, registry, L"Language", L"409"))
        return false;
    swprintf_s(registry, VOICE_ROOT L"%s", p.key);
    swprintf_s(data, L"%s\\%s\\Engines\\TTS\\en-US\\MSTTSLocEnUS.dat", windows, p.subdir);
    if (!equals(HKEY_LOCAL_MACHINE, registry, L"CLSID", p.clsid) ||
        !equals(HKEY_LOCAL_MACHINE, registry, L"LangDataPath", data) || !file(data))
        return false;
    swprintf_s(data, L"%s\\%s\\Engines\\TTS\\en-US\\%s", windows, p.subdir, p.data);
    if (!equals(HKEY_LOCAL_MACHINE, registry, L"VoicePath", data)) return false;
    wcscat_s(data, L".APM");
    swprintf_s(cls, L"CLSID\\%s\\InProcServer32", p.clsid);
    swprintf_s(engine, L"%s\\System32\\%s\\Engines\\TTS\\%s", windows, p.subdir, p.engine);
    return file(data) && file(engine) && equals(HKEY_CLASSES_ROOT, cls, nullptr, engine);
}

struct Job {
    ComPtr<IStream> pcm;
    ComPtr<ISpStream> sink;
    ComPtr<ISpVoice> voice;
    DWORD state = 0;
    ULONG number = 0;
    bool playback = false;

    HRESULT check_sink() {
        ComPtr<ISpStreamFormat> out;
        TRY(voice->GetOutputStream(&out));
        if (playback) {
            ComPtr<ISpAudio> audio;
            return out && SUCCEEDED(out.As(&audio)) && audio ? S_OK : SPERR_AUDIO_NOT_FOUND;
        }
        if (!out) return E_UNEXPECTED;
        ComPtr<IUnknown> actual, expected;
        TRY(out.As(&actual));
        TRY(sink.As(&expected));
        if (actual.Get() != expected.Get()) return E_ACCESSDENIED;
        GUID format{};
        WAVEFORMATEX* wave = nullptr;
        TRY(out->GetFormat(&format, &wave));
        const bool matches = IsEqualGUID(format, SPDFID_WaveFormatEx) && wave &&
                             wave->wFormatTag == WAVE_FORMAT_PCM && wave->nChannels == 1 &&
                             wave->nSamplesPerSec == 22050 && wave->wBitsPerSample == 16 &&
                             wave->nBlockAlign == 2 && wave->nAvgBytesPerSec == 44100;
        CoTaskMemFree(wave);
        if (!matches) return E_UNEXPECTED;
        return S_OK;
    }

    // Never use this branch as a fallback. The caller explicitly requested
    // playback, after selecting and verifying the local desktop engine.
    HRESULT enable_playback() {
        HRESULT result = voice->SetOutput(nullptr, TRUE);
        if (result != S_OK) return FAILED(result) ? result : SPERR_AUDIO_NOT_FOUND;
        playback = true;
        return check_sink();
    }

    HRESULT prepare(const Profile& p, LONG rate) {
        wchar_t tokenId[256];
        swprintf_s(tokenId, SPCAT_VOICES L"\\Tokens\\%s", p.key);
        ComPtr<ISpObjectToken> token;
        TRY(CoCreateInstance(CLSID_SpObjectToken, nullptr, CLSCTX_INPROC_SERVER,
                             IID_PPV_ARGS(&token)));
        TRY(token->SetId(nullptr, tokenId, FALSE));
        TRY(CreateStreamOnHGlobal(nullptr, TRUE, &pcm));
        TRY(CoCreateInstance(CLSID_SpStream, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&sink)));
        const WAVEFORMATEX format = {WAVE_FORMAT_PCM, 1, 22050, 44100, 2, 16, 0};
        TRY(sink->SetBaseStream(pcm.Get(), SPDFID_WaveFormatEx, &format));
        TRY(CoCreateInstance(CLSID_SpVoice, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&voice)));
        TRY(voice->SetOutput(sink.Get(), FALSE));
        TRY(check_sink());
        TRY(voice->SetVoice(token.Get()));
        ComPtr<ISpObjectToken> current;
        TRY(voice->GetVoice(&current));
        if (!current) return Missing;
        wchar_t* id = nullptr;
        TRY(current->GetId(&id));
        const bool exact = id && !_wcsicmp(id, tokenId);
        CoTaskMemFree(id);
        if (!exact) return Missing;
        TRY(voice->SetRate(rate));
        return check_sink();
    }

    HRESULT submit(const wchar_t* text, bool paused) {
        if (paused) TRY(voice->Pause());
        TRY(check_sink());
        TRY(voice->Speak(text, SPF_ASYNC | SPF_IS_NOT_XML, &number));
        state = paused ? Paused : Speaking;
        return S_OK;
    }

    HRESULT update() {
        if (state != Speaking && state != Paused) return S_OK;
        HRESULT result = voice->WaitUntilDone(0);
        if (result == S_FALSE) return S_OK;
        TRY(result);
        SPVOICESTATUS info{};
        TRY(voice->GetStatus(&info, nullptr));
        TRY(info.hrLastResult);
        if (info.dwRunningState == SPRS_DONE) {
            if (!playback) TRY(check_sink());
            state = Finished;
        }
        return S_OK;
    }

    HRESULT stop() {
        TRY(update());
        if (state == Stopped || state == Finished) return S_FALSE;
        TRY(voice->Speak(nullptr, SPF_PURGEBEFORESPEAK | SPF_ASYNC, nullptr));
        if (state == Paused) TRY(voice->Resume());
        HRESULT result = voice->WaitUntilDone(1500);
        if (result == S_FALSE) return HRESULT_FROM_WIN32(ERROR_TIMEOUT);
        TRY(result);
        state = Stopped;
        return S_OK;
    }
};

// COM objects, PCM storage and state are only ever touched by one owning thread.
thread_local Job* current = nullptr;
} // namespace

API speech_abi() { return 2; }

API speech_probe(const wchar_t* key) {
    if (!key) return E_INVALIDARG;
    for (const Profile& p : profiles)
        if (!wcscmp(key, p.key)) return available(p) ? S_OK : Missing;
    return Missing;
}

static HRESULT begin_job(const wchar_t* key, const wchar_t* text, UINT units, LONG rate,
                         BOOL paused, bool playback) {
    if (current) return State;
    TRY(speech_probe(key));
    if (!text || !units || units > MaxCharacters || wcsnlen_s(text, units + 1) != units ||
        rate < -3 || rate > 3 || (paused != 0 && paused != 1))
        return E_INVALIDARG;
    for (UINT i = 0; i < units; ++i) {
        unsigned ch = text[i];
        if (ch >= 0xd800 && ch <= 0xdbff) {
            if (++i == units || text[i] < 0xdc00 || text[i] > 0xdfff) return E_INVALIDARG;
        } else if (ch >= 0xdc00 && ch <= 0xdfff)
            return E_INVALIDARG;
    }
    TRY(CoInitializeEx(nullptr, COINIT_MULTITHREADED | COINIT_DISABLE_OLE1DDE));
    Job* job = new (std::nothrow) Job;
    HRESULT result = E_OUTOFMEMORY;
    if (job) {
        for (const Profile& p : profiles)
            if (!wcscmp(key, p.key)) result = job->prepare(p, rate);
        if (SUCCEEDED(result) && playback) result = job->enable_playback();
        if (SUCCEEDED(result)) result = job->submit(text, paused != FALSE);
    }
    if (FAILED(result)) {
        delete job;
        CoUninitialize();
        return result;
    }
    current = job;
    return S_OK;
}

API speech_start(const wchar_t* key, const wchar_t* text, UINT units, LONG rate, BOOL paused) {
    return begin_job(key, text, units, rate, paused, false);
}

API speech_start_speaker(const wchar_t* key, const wchar_t* text, UINT units, LONG rate,
                         BOOL paused) {
    return begin_job(key, text, units, rate, paused, true);
}

API speech_pause() {
    if (!current) return State;
    TRY(current->update());
    if (current->state != Speaking) return S_FALSE;
    TRY(current->voice->Pause());
    current->state = Paused;
    return S_OK;
}

API speech_resume() {
    if (!current) return State;
    TRY(current->update());
    if (current->state != Paused) return S_FALSE;
    TRY(current->voice->Resume());
    current->state = Speaking;
    return S_OK;
}

API speech_status(DWORD* state, DWORD* bytes, DWORD* stream) {
    if (!current) return State;
    if (!state || !bytes || !stream) return E_POINTER;
    TRY(current->update());
    STATSTG stats{};
    if (!current->playback) TRY(current->pcm->Stat(&stats, STATFLAG_NONAME));
    if (stats.cbSize.QuadPart > MaxBytes) return E_OUTOFMEMORY;
    *state = current->state;
    *stream = current->number;
    *bytes = current->state == Stopped ? 0 : stats.cbSize.LowPart;
    return S_OK;
}

API speech_copy(BYTE* dst, UINT size) {
    if (!current || current->playback || current->state != Finished) return State;
    if (!dst || !size || size > MaxBytes || size % 2) return E_INVALIDARG;
    STATSTG stats{};
    TRY(current->pcm->Stat(&stats, STATFLAG_NONAME));
    if (stats.cbSize.QuadPart != size) return E_INVALIDARG;
    LARGE_INTEGER zero{};
    TRY(current->pcm->Seek(zero, STREAM_SEEK_SET, nullptr));
    ULONG copied = 0;
    TRY(current->pcm->Read(dst, size, &copied));
    return copied == size ? S_OK : E_FAIL;
}

API speech_stop() { return current ? current->stop() : State; }

API speech_close() {
    if (!current) return S_FALSE;
    HRESULT result = S_OK;
    if (current->state == Speaking || current->state == Paused) result = current->stop();
    delete current;
    current = nullptr;
    CoUninitialize();
    return result;
}
