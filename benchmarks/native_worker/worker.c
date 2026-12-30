/* SPDX-License-Identifier: AGPL-3.0-only
 * Local synthetic corpus only. The driver starts us in its fresh fixture dir
 * and attaches the process to a Windows job before writing any commands.
 */
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <mupdf/fitz.h>
#include <mupdf/pdf.h>

enum { MAX_TEXT = 16384, MAX_EDGE = 2048, MAX_PIXELS = 2000000, MAX_REQUESTS = 24 };

static const char *fixture(const char *token)
{
    if (!strcmp(token, "colour")) return "colour.pdf";
    if (!strcmp(token, "angles")) return "angles.pdf";
    if (!strcmp(token, "long")) return "long.pdf";
    if (!strcmp(token, "overflow")) return "overflow.pdf";
    if (!strcmp(token, "bad")) return "bad.pdf";
    if (!strcmp(token, "huge")) return "huge.pdf";
    return NULL;
}

static int file_ok(const char *name)
{
    WIN32_FILE_ATTRIBUTE_DATA attr;
    return GetFileAttributesExA(name, GetFileExInfoStandard, &attr)
        && !(attr.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY))
        && !attr.nFileSizeHigh && attr.nFileSizeLow > 0 && attr.nFileSizeLow <= 24u * 1024 * 1024;
}

/* Decimal indices, one per line. Never parse a partial or oversized input. */
static int request(void)
{
    int number = 0, bad = 0, c, i;
    for (i = 0; i < 64; ++i) {
        c = fgetc(stdin);
        if (c == EOF) return i ? -3 : -1;
        if (c == '\n') return bad || !i ? -2 : number;
        if (i >= 6 || c < '0' || c > '9') bad = 1;
        else number = number * 10 + c - '0';
    }
    return -3;
}

static int valid_size(int width, int height)
{
    return width > 0 && width <= MAX_EDGE && height > 0 && height <= MAX_EDGE
        && width * height <= MAX_PIXELS;
}

static int reply(fz_context *ctx, fz_document *doc, int count, int index)
{
    fz_page *page = NULL;
    fz_display_list *list = NULL;
    fz_pixmap *pix = NULL;
    fz_buffer *text = NULL;
    int ok = 0;
    fz_var(page);
    fz_var(list);
    fz_var(pix);
    fz_var(text);
    fz_var(ok);
    fz_try(ctx) {
        fz_matrix matrix = fz_scale(4.0f/3, 4.0f/3);
        page = fz_load_page(ctx, doc, index);
        fz_rect box = fz_transform_rect(fz_bound_page(ctx, page), matrix);
        if (!(fabsf(box.x0) < 4096 && fabsf(box.x1) < 4096
                && fabsf(box.y0) < 4096 && fabsf(box.y1) < 4096))
            fz_throw(ctx, FZ_ERROR_LIMIT, "bounds");
        fz_irect b = fz_round_rect(box);
        if (!valid_size(b.x1-b.x0, b.y1-b.y0))
            fz_throw(ctx, FZ_ERROR_LIMIT, "size");
        list = fz_new_display_list_from_page(ctx, page);
        pix = fz_new_pixmap_from_display_list(ctx, list, matrix, fz_device_rgb(ctx), 0);
        fz_drop_display_list(ctx, list);
        list = NULL;
        int w = fz_pixmap_width(ctx, pix), h = fz_pixmap_height(ctx, pix);
        if (!valid_size(w, h) || w != b.x1-b.x0 || h != b.y1-b.y0
                || fz_pixmap_components(ctx, pix) != 3 || fz_pixmap_stride(ctx, pix) != 3*w
                || fz_pixmap_alpha(ctx, pix))
            fz_throw(ctx, FZ_ERROR_FORMAT, "raster");
        fz_stext_options options = {0};
        options.flags = FZ_STEXT_PRESERVE_LIGATURES | FZ_STEXT_PRESERVE_WHITESPACE
            | FZ_STEXT_CLIP | FZ_STEXT_USE_CID_FOR_UNKNOWN_UNICODE;
        text = fz_new_buffer_from_page(ctx, page, &options);
        unsigned char *bytes = NULL;
        size_t n = fz_buffer_storage(ctx, text, &bytes);
        unsigned char *rgb = fz_pixmap_samples(ctx, pix);
        size_t size = (size_t)3 * w * h;
        if (n > MAX_TEXT || (n && !bytes) || !rgb)
            fz_throw(ctx, FZ_ERROR_LIMIT, "frame");
        /* Commit the header only after all fallible rendering work. */
        ok = printf("P %d %d %d %d %zu\n", count, index, w, h, n) > 0
            && (!n || fwrite(bytes, 1, n, stdout) == n)
            && fwrite(rgb, 1, size, stdout) == size;
    }
    fz_always(ctx) {
        fz_drop_buffer(ctx, text);
        fz_drop_pixmap(ctx, pix);
        fz_drop_display_list(ctx, list);
        fz_drop_page(ctx, page);
    }
    fz_catch(ctx) {
        fz_report_error(ctx);
        ok = fputs("E render\n", stdout) >= 0;
    }
    return ok;
}

static fz_document *open_fixture(fz_context *ctx, const char *name, int *count)
{
    fz_document *doc = NULL;
    if (!file_ok(name)) return NULL;
    fz_var(doc);
    fz_try(ctx) {
        fz_register_document_handlers(ctx);
        doc = fz_open_document(ctx, name);
        pdf_document *pdf = pdf_specifics(ctx, doc);
        if (!pdf || pdf_needs_password(ctx, pdf) || pdf_was_repaired(ctx, pdf))
            fz_throw(ctx, FZ_ERROR_FORMAT, "fixture");
        *count = fz_count_pages(ctx, doc);
        if (*count < 1 || *count > 100000)
            fz_throw(ctx, FZ_ERROR_LIMIT, "count");
    }
    fz_catch(ctx) {
        fz_report_error(ctx);
        fz_drop_document(ctx, doc);
        doc = NULL;
    }
    return doc;
}

int main(int argc, char **argv)
{
    const char *name = argc == 2 ? fixture(argv[1]) : NULL;
    if (!name || _setmode(_fileno(stdin), _O_BINARY) < 0
            || _setmode(_fileno(stdout), _O_BINARY) < 0) return 2;
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    fz_context *ctx = NULL;
    fz_document *doc = NULL;
    int count = 0, code = 0;
    for (int k = 0; k <= MAX_REQUESTS; ++k) {
        int index = request();
        if (index == -1) break;
        if (index == -3 || k == MAX_REQUESTS) {
            code = 2;
            break;
        }
        int ok;
        if (index < 0) ok = fputs("E input\n", stdout) >= 0;
        else {
            if (!ctx) {
                ctx = fz_new_context(NULL, NULL, FZ_STORE_DEFAULT);
                if (!ctx) { code = 3; break; }
                doc = open_fixture(ctx, name, &count);
            }
            if (!doc) ok = fputs("E pdf\n", stdout) >= 0;
            else if (index >= count) ok = fputs("E page\n", stdout) >= 0;
            else ok = reply(ctx, doc, count, index);
        }
        if (!ok || fflush(stdout) != 0) { code = 4; break; }
    }
    if (ctx) {
        fz_drop_document(ctx, doc);
        fz_drop_context(ctx);
    }
    return code;
}
