#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef AISE_PORTABLE_CORE_ONLY
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#endif

#define AISE_MAGIC 0x45534941U
#define AISE_PROTO_VERSION 1U
#define AISE_WINDOW_SIZE 65536U
#define AISE_MAX_PAYLOAD 4096U
#define AISE_MAX_TYPE_TEXT 4096U
#define AISE_MAX_CLIPBOARD 262144U
#define AISE_MAX_FILE_PULL_BYTES (16U * 1024U * 1024U)
#define AISE_HEADER_SIZE 24U
#define AISE_MAX_PATH_UTF8 768U

#define AISE_MSG_HELLO 0x01
#define AISE_MSG_ACK 0x02
#define AISE_MSG_NACK 0x03
#define AISE_MSG_PING 0x04
#define AISE_MSG_PONG 0x05
#define AISE_MSG_TYPE_TEXT 0x10
#define AISE_MSG_DISPLAY_SET 0x11
#define AISE_MSG_CLIPBOARD_SET 0x12
#define AISE_MSG_CLIPBOARD_EVENT 0x13
#define AISE_MSG_FILE_PULL_REQ 0x16
#define AISE_MSG_FILE_PULL_CHUNK 0x17
#define AISE_MSG_FILE_BEGIN 0x20
#define AISE_MSG_FILE_CHUNK 0x21
#define AISE_MSG_FILE_COMMIT 0x22
#define AISE_MSG_FILE_WATCH_EVENT 0x23
#define AISE_MSG_TIME_SYNC 0x30
#define AISE_MSG_OPEN_DIR 0x31

#define AISE_PULL_FLAG_DATA 0x0001U
#define AISE_PULL_FLAG_EOF 0x0002U

#define AISE_DEFAULT_LAB_ROOT_UTF8 "C:\\CourseWork"

#ifndef KEYEVENTF_UNICODE
#define KEYEVENTF_UNICODE 0x0004
#endif

#ifndef FILE_ATTRIBUTE_REPARSE_POINT
#define FILE_ATTRIBUTE_REPARSE_POINT 0x00000400
#endif

#ifndef FILE_ATTRIBUTE_DEVICE
#define FILE_ATTRIBUTE_DEVICE 0x00000040
#endif

#ifndef INVALID_FILE_ATTRIBUTES
#define INVALID_FILE_ATTRIBUTES ((DWORD)-1)
#endif

#ifndef INVALID_FILE_SIZE
#define INVALID_FILE_SIZE ((DWORD)0xFFFFFFFF)
#endif

typedef struct {
    uint32_t magic;
    uint8_t version;
    uint8_t msg_type;
    uint16_t flags;
    uint32_t seq;
    uint32_t ack;
    uint32_t payload_len;
    uint32_t crc32;
} aise_header_t;

typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t data[64];
    size_t datalen;
} sha256_ctx_t;

static uint32_t g_crc_table[256];

static const uint32_t k_sha256_k[64] = {
    0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U, 0x3956c25bU, 0x59f111f1U, 0x923f82a4U, 0xab1c5ed5U,
    0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U, 0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U,
    0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU, 0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
    0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U, 0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U,
    0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U, 0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U,
    0xa2bfe8a1U, 0xa81a664bU, 0xc24b8b70U, 0xc76c51a3U, 0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
    0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U, 0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
    0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U, 0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U
};

static uint32_t sha256_rotr(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32U - n));
}

static void sha256_transform(sha256_ctx_t *ctx, const uint8_t block[64]) {
    uint32_t w[64];
    uint32_t a, b, c, d, e, f, g, h;
    uint32_t i;

    for (i = 0; i < 16; i++) {
        w[i] = ((uint32_t)block[i * 4] << 24) |
               ((uint32_t)block[i * 4 + 1] << 16) |
               ((uint32_t)block[i * 4 + 2] << 8) |
               ((uint32_t)block[i * 4 + 3]);
    }
    for (i = 16; i < 64; i++) {
        uint32_t s0 = sha256_rotr(w[i - 15], 7) ^ sha256_rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = sha256_rotr(w[i - 2], 17) ^ sha256_rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }

    a = ctx->state[0];
    b = ctx->state[1];
    c = ctx->state[2];
    d = ctx->state[3];
    e = ctx->state[4];
    f = ctx->state[5];
    g = ctx->state[6];
    h = ctx->state[7];

    for (i = 0; i < 64; i++) {
        uint32_t s1 = sha256_rotr(e, 6) ^ sha256_rotr(e, 11) ^ sha256_rotr(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t temp1 = h + s1 + ch + k_sha256_k[i] + w[i];
        uint32_t s0 = sha256_rotr(a, 2) ^ sha256_rotr(a, 13) ^ sha256_rotr(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t temp2 = s0 + maj;

        h = g;
        g = f;
        f = e;
        e = d + temp1;
        d = c;
        c = b;
        b = a;
        a = temp1 + temp2;
    }

    ctx->state[0] += a;
    ctx->state[1] += b;
    ctx->state[2] += c;
    ctx->state[3] += d;
    ctx->state[4] += e;
    ctx->state[5] += f;
    ctx->state[6] += g;
    ctx->state[7] += h;
}

static void sha256_init(sha256_ctx_t *ctx) {
    ctx->datalen = 0;
    ctx->bitlen = 0;
    ctx->state[0] = 0x6a09e667U;
    ctx->state[1] = 0xbb67ae85U;
    ctx->state[2] = 0x3c6ef372U;
    ctx->state[3] = 0xa54ff53aU;
    ctx->state[4] = 0x510e527fU;
    ctx->state[5] = 0x9b05688cU;
    ctx->state[6] = 0x1f83d9abU;
    ctx->state[7] = 0x5be0cd19U;
}

static void sha256_update(sha256_ctx_t *ctx, const uint8_t *buf, size_t len) {
    size_t i;
    for (i = 0; i < len; i++) {
        ctx->data[ctx->datalen++] = buf[i];
        if (ctx->datalen == 64) {
            sha256_transform(ctx, ctx->data);
            ctx->bitlen += 512U;
            ctx->datalen = 0;
        }
    }
}

static void sha256_final(sha256_ctx_t *ctx, uint8_t out_hash[32]) {
    size_t i = ctx->datalen;

    if (ctx->datalen < 56) {
        ctx->data[i++] = 0x80U;
        while (i < 56) {
            ctx->data[i++] = 0x00U;
        }
    } else {
        ctx->data[i++] = 0x80U;
        while (i < 64) {
            ctx->data[i++] = 0x00U;
        }
        sha256_transform(ctx, ctx->data);
        memset(ctx->data, 0, 56);
    }

    ctx->bitlen += (uint64_t)ctx->datalen * 8U;
    ctx->data[63] = (uint8_t)(ctx->bitlen);
    ctx->data[62] = (uint8_t)(ctx->bitlen >> 8);
    ctx->data[61] = (uint8_t)(ctx->bitlen >> 16);
    ctx->data[60] = (uint8_t)(ctx->bitlen >> 24);
    ctx->data[59] = (uint8_t)(ctx->bitlen >> 32);
    ctx->data[58] = (uint8_t)(ctx->bitlen >> 40);
    ctx->data[57] = (uint8_t)(ctx->bitlen >> 48);
    ctx->data[56] = (uint8_t)(ctx->bitlen >> 56);
    sha256_transform(ctx, ctx->data);

    for (i = 0; i < 8; i++) {
        out_hash[i * 4] = (uint8_t)(ctx->state[i] >> 24);
        out_hash[i * 4 + 1] = (uint8_t)(ctx->state[i] >> 16);
        out_hash[i * 4 + 2] = (uint8_t)(ctx->state[i] >> 8);
        out_hash[i * 4 + 3] = (uint8_t)(ctx->state[i]);
    }
}

static void sha256_to_hex(const uint8_t hash[32], char out_hex[65]) {
    static const char k_hex[] = "0123456789abcdef";
    size_t i;
    for (i = 0; i < 32; i++) {
        out_hex[i * 2] = k_hex[(hash[i] >> 4) & 0x0FU];
        out_hex[i * 2 + 1] = k_hex[hash[i] & 0x0FU];
    }
    out_hex[64] = '\0';
}

static void crc32_init(void) {
    uint32_t i;
    for (i = 0; i < 256; i++) {
        uint32_t c = i;
        int bit;
        for (bit = 0; bit < 8; bit++) {
            c = (c & 1U) ? (0xEDB88320U ^ (c >> 1)) : (c >> 1);
        }
        g_crc_table[i] = c;
    }
}

static uint32_t crc32_update(uint32_t crc, const uint8_t *buf, size_t len) {
    size_t i;
    uint32_t c = crc ^ 0xFFFFFFFFU;
    for (i = 0; i < len; i++) {
        c = g_crc_table[(c ^ buf[i]) & 0xFFU] ^ (c >> 8);
    }
    return c ^ 0xFFFFFFFFU;
}

static uint32_t crc32_compute(const uint8_t *buf, size_t len) {
    return crc32_update(0U, buf, len);
}

static char ascii_tolower(char c) {
    if (c >= 'A' && c <= 'Z') {
        return (char)(c - 'A' + 'a');
    }
    return c;
}

static int ascii_ieq_n(const char *a, size_t a_len, const char *b) {
    size_t i;
    for (i = 0; i < a_len; i++) {
        if (b[i] == '\0' || ascii_tolower(a[i]) != ascii_tolower(b[i])) {
            return 0;
        }
    }
    return b[a_len] == '\0';
}

static int ascii_iprefix_boundary(const char *str, const char *prefix) {
    size_t i = 0;
    while (prefix[i] != '\0') {
        if (str[i] == '\0' || ascii_tolower(str[i]) != ascii_tolower(prefix[i])) {
            return 0;
        }
        i++;
    }
    return str[i] == '\0' || str[i] == '\\';
}

static int is_invalid_windows_char(unsigned char ch) {
    return ch < 0x20U || ch == ':' || ch == '*' || ch == '?' || ch == '"' || ch == '<' || ch == '>' || ch == '|';
}

static int is_reserved_dos_device(const char *seg, size_t len) {
    size_t base_len = len;
    size_t i;
    for (i = 0; i < len; i++) {
        if (seg[i] == '.') {
            base_len = i;
            break;
        }
    }
    if (base_len == 3) {
        if (ascii_ieq_n(seg, 3, "con") || ascii_ieq_n(seg, 3, "prn") ||
            ascii_ieq_n(seg, 3, "aux") || ascii_ieq_n(seg, 3, "nul")) {
            return 1;
        }
    } else if (base_len == 4) {
        char d = seg[3];
        if (d >= '1' && d <= '9') {
            if (ascii_ieq_n(seg, 3, "com") || ascii_ieq_n(seg, 3, "lpt")) {
                return 1;
            }
        }
    }
    return 0;
}

static int is_forbidden_path_segment(const char *seg, size_t len) {
    static const char *const k_forbidden[] = {
        ".", "..", "flag", "flag.txt", ".flag", ".ssh",
        "checker", "verifier", "private", "secret", "secrets",
        "check6.exe", "verifier.py", "check_thinking.py",
        "windows", "winnt", "system32", "syswow64",
        "sam", "ntds.dit", "pagefile.sys", "hiberfil.sys"
    };
    size_t i;

    if (len == 0) {
        return 1;
    }
    if (seg[len - 1] == ' ' || seg[len - 1] == '.') {
        return 1;
    }
    for (i = 0; i < len; i++) {
        if (is_invalid_windows_char((unsigned char)seg[i])) {
            return 1;
        }
    }
    if (is_reserved_dos_device(seg, len)) {
        return 1;
    }
    if (len >= 14 && ascii_ieq_n(seg, 14, ".aisecedu-tmp-")) {
        return 1;
    }
    for (i = 0; i < sizeof(k_forbidden) / sizeof(k_forbidden[0]); i++) {
        if (ascii_ieq_n(seg, len, k_forbidden[i])) {
            return 1;
        }
    }
    return 0;
}

static int normalize_and_validate_lab_root_utf8(const char *raw, char *out_norm, size_t out_size) {
    static const char *const k_allowed_roots[] = {
        "C:\\CourseWork",
        "C:\\Courses",
        "C:\\Lab",
        "C:\\Course"
    };
    char buf[AISE_MAX_PATH_UTF8];
    size_t raw_len;
    size_t start = 0;
    size_t end;
    size_t out_len = 0;
    size_t i;
    int allowed = 0;

    if (!raw || !out_norm || out_size < 16) {
        return 0;
    }
    raw_len = strlen(raw);
    while (start < raw_len && (raw[start] == ' ' || raw[start] == '\t' || raw[start] == '\r' || raw[start] == '\n')) {
        start++;
    }
    end = raw_len;
    while (end > start && (raw[end - 1] == ' ' || raw[end - 1] == '\t' || raw[end - 1] == '\r' || raw[end - 1] == '\n')) {
        end--;
    }
    if (end - start < 4 || end - start >= sizeof(buf)) {
        return 0;
    }

    if ((raw[start] == '\\' && raw[start + 1] == '\\') || (raw[start] == '/' && raw[start + 1] == '/')) {
        return 0;
    }
    if (ascii_tolower(raw[start]) != 'c' || raw[start + 1] != ':' ||
        (raw[start + 2] != '\\' && raw[start + 2] != '/')) {
        return 0;
    }

    buf[out_len++] = 'C';
    buf[out_len++] = ':';
    buf[out_len++] = '\\';

    i = start + 3;
    while (i < end) {
        size_t seg_start;
        size_t seg_len;
        while (i < end && (raw[i] == '\\' || raw[i] == '/')) {
            i++;
        }
        if (i >= end) {
            break;
        }
        seg_start = i;
        while (i < end && raw[i] != '\\' && raw[i] != '/') {
            i++;
        }
        seg_len = i - seg_start;
        if (is_forbidden_path_segment(raw + seg_start, seg_len)) {
            return 0;
        }
        if (out_len > 3) {
            if (out_len + 1 >= sizeof(buf)) {
                return 0;
            }
            buf[out_len++] = '\\';
        }
        if (out_len + seg_len >= sizeof(buf)) {
            return 0;
        }
        memcpy(buf + out_len, raw + seg_start, seg_len);
        out_len += seg_len;
    }

    if (out_len <= 3 || out_len >= out_size) {
        return 0;
    }
    buf[out_len] = '\0';

    for (i = 0; i < sizeof(k_allowed_roots) / sizeof(k_allowed_roots[0]); i++) {
        if (ascii_iprefix_boundary(buf, k_allowed_roots[i])) {
            allowed = 1;
            break;
        }
    }
    if (!allowed) {
        return 0;
    }

    memcpy(out_norm, buf, out_len + 1);
    return 1;
}

static int validate_rel_path_utf8(const char *rel_utf8, char *out_norm, size_t out_size) {
    size_t len;
    size_t i = 0;
    size_t out_len = 0;

    if (!rel_utf8 || !out_norm || out_size < 2) {
        return 0;
    }
    len = strlen(rel_utf8);
    if (len == 0 || len >= out_size) {
        return 0;
    }
    if (rel_utf8[0] == '/' || rel_utf8[0] == '\\') {
        return 0;
    }
    if (strchr(rel_utf8, ':') != NULL || strstr(rel_utf8, "..") != NULL) {
        return 0;
    }

    while (i < len) {
        size_t seg_start = i;
        size_t seg_len;
        while (i < len && rel_utf8[i] != '/' && rel_utf8[i] != '\\') {
            i++;
        }
        seg_len = i - seg_start;
        if (seg_len == 0) {
            return 0;
        }
        if (is_forbidden_path_segment(rel_utf8 + seg_start, seg_len)) {
            return 0;
        }
        if (out_len > 0) {
            if (out_len + 1 >= out_size) {
                return 0;
            }
            out_norm[out_len++] = '\\';
        }
        if (out_len + seg_len >= out_size) {
            return 0;
        }
        memcpy(out_norm + out_len, rel_utf8 + seg_start, seg_len);
        out_len += seg_len;
        if (i < len) {
            i++;
            if (i == len) {
                return 0;
            }
        }
    }

    if (out_len == 0 || out_len >= out_size) {
        return 0;
    }
    out_norm[out_len] = '\0';
    return 1;
}

static int extract_json_string_field(const char *json, const char *key, char *out_val, size_t out_size) {
    char pattern[64];
    const char *p;
    size_t out_len = 0;
    int plen;

    if (!json || !key || !out_val || out_size < 2) {
        return 0;
    }
    plen = snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    if (plen <= 0 || (size_t)plen >= sizeof(pattern)) {
        return 0;
    }
    p = strstr(json, pattern);
    if (!p) {
        return 0;
    }
    p += plen;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') {
        p++;
    }
    if (*p != ':') {
        return 0;
    }
    p++;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') {
        p++;
    }
    if (*p != '"') {
        return 0;
    }
    p++;
    while (*p != '\0' && *p != '"') {
        char ch = *p++;
        if (ch == '\\') {
            if (*p == '\0') {
                return 0;
            }
            ch = *p++;
            if (ch == 'n') ch = '\n';
            else if (ch == 'r') ch = '\r';
            else if (ch == 't') ch = '\t';
        }
        if (out_len + 1 >= out_size) {
            return 0;
        }
        out_val[out_len++] = ch;
    }
    if (*p != '"' || out_len == 0) {
        return 0;
    }
    out_val[out_len] = '\0';
    return 1;
}

static int extract_manifest_root_utf8(const char *text, char *out_root, size_t out_size) {
    static const char *const k_keys[] = {
        "AISECEDU_LAB_ROOT", "studentRoot", "coursework_root", "lab_root"
    };
    char candidate[AISE_MAX_PATH_UTF8];
    size_t i;
    const char *p;

    if (!text || !out_root || out_size < 16) {
        return 0;
    }
    p = text;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') {
        p++;
    }
    if (*p == '{') {
        for (i = 0; i < sizeof(k_keys) / sizeof(k_keys[0]); i++) {
            if (extract_json_string_field(p, k_keys[i], candidate, sizeof(candidate))) {
                return normalize_and_validate_lab_root_utf8(candidate, out_root, out_size);
            }
        }
        return 0;
    }
    i = 0;
    while (p[i] != '\0' && p[i] != '\r' && p[i] != '\n' && i + 1 < sizeof(candidate)) {
        candidate[i] = p[i];
        i++;
    }
    candidate[i] = '\0';
    return normalize_and_validate_lab_root_utf8(candidate, out_root, out_size);
}

static size_t escape_json_string(const char *src, char *dst, size_t dst_size) {
    size_t out = 0;
    size_t i;
    if (!src || !dst || dst_size == 0) {
        return 0;
    }
    for (i = 0; src[i] != '\0'; i++) {
        char ch = src[i];
        if (ch == '\\' || ch == '"') {
            if (out + 2 >= dst_size) {
                break;
            }
            dst[out++] = '\\';
            dst[out++] = ch;
        } else if ((unsigned char)ch >= 0x20U) {
            if (out + 1 >= dst_size) {
                break;
            }
            dst[out++] = ch;
        }
    }
    dst[out] = '\0';
    return out;
}

#ifndef AISE_PORTABLE_CORE_ONLY

typedef struct {
    HANDLE port_handle;
    CRITICAL_SECTION tx_lock;
    HWND clipboard_hwnd;
    HWND next_viewer;
    uint32_t next_tx_seq;
    uint32_t last_rx_seq;
    uint32_t window_in_flight;
    uint32_t last_injected_clip_crc;
    DWORD last_injected_clip_tick;
    volatile LONG running;
    WCHAR coursework_root[MAX_PATH];
    char coursework_root_utf8[AISE_MAX_PATH_UTF8];
    HANDLE active_file;
    WCHAR active_tmp_path[MAX_PATH];
    WCHAR active_dst_path[MAX_PATH];
    uint32_t active_file_crc;
} agent_state_t;

static agent_state_t g_state;

static WCHAR wide_ascii_tolower(WCHAR c) {
    if (c >= L'A' && c <= L'Z') {
        return (WCHAR)(c - L'A' + L'a');
    }
    return c;
}

static BOOL wide_iprefix_subdir(const WCHAR *full, const WCHAR *root) {
    size_t i = 0;
    while (root[i] != L'\0') {
        if (full[i] == L'\0' || wide_ascii_tolower(full[i]) != wide_ascii_tolower(root[i])) {
            return FALSE;
        }
        i++;
    }
    return full[i] == L'\\' && full[i + 1] != L'\0';
}

static BOOL set_coursework_root_from_utf8(const char *raw_root) {
    char norm_utf8[AISE_MAX_PATH_UTF8];
    WCHAR wide_root[MAX_PATH];
    int converted;

    if (!normalize_and_validate_lab_root_utf8(raw_root, norm_utf8, sizeof(norm_utf8))) {
        return FALSE;
    }
    converted = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, norm_utf8, -1, wide_root, MAX_PATH);
    if (converted <= 0 || converted >= MAX_PATH) {
        return FALSE;
    }
    wcsncpy(g_state.coursework_root, wide_root, MAX_PATH - 1);
    g_state.coursework_root[MAX_PATH - 1] = L'\0';
    strncpy(g_state.coursework_root_utf8, norm_utf8, sizeof(g_state.coursework_root_utf8) - 1);
    g_state.coursework_root_utf8[sizeof(g_state.coursework_root_utf8) - 1] = '\0';
    return TRUE;
}

static BOOL load_lab_root_from_manifest_file(const char *manifest_path) {
    HANDLE fh;
    char buf[4096];
    DWORD bytes_read = 0;
    char parsed_root[AISE_MAX_PATH_UTF8];

    if (!manifest_path || manifest_path[0] == '\0') {
        return FALSE;
    }
    fh = CreateFileA(manifest_path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (fh == INVALID_HANDLE_VALUE) {
        return FALSE;
    }
    if (!ReadFile(fh, buf, sizeof(buf) - 1, &bytes_read, NULL)) {
        CloseHandle(fh);
        return FALSE;
    }
    CloseHandle(fh);
    buf[bytes_read] = '\0';
    if (!extract_manifest_root_utf8(buf, parsed_root, sizeof(parsed_root))) {
        return FALSE;
    }
    return set_coursework_root_from_utf8(parsed_root);
}

static void init_coursework_root(int argc, char **argv) {
    char env_val[AISE_MAX_PATH_UTF8];
    char manifest_env[MAX_PATH];
    DWORD n;
    int i;

    for (i = 1; i < argc; i++) {
        if (strncmp(argv[i], "--root=", 7) == 0) {
            if (set_coursework_root_from_utf8(argv[i] + 7)) {
                return;
            }
        }
    }
    if (argc > 2 && argv[2][0] != '-') {
        if (set_coursework_root_from_utf8(argv[2])) {
            return;
        }
    }
    n = GetEnvironmentVariableA("AISECEDU_LAB_ROOT", env_val, (DWORD)sizeof(env_val));
    if (n > 0 && n < sizeof(env_val)) {
        if (set_coursework_root_from_utf8(env_val)) {
            return;
        }
    }
    n = GetEnvironmentVariableA("AISECEDU_LAB_MANIFEST", manifest_env, (DWORD)sizeof(manifest_env));
    if (n > 0 && n < sizeof(manifest_env)) {
        if (load_lab_root_from_manifest_file(manifest_env)) {
            return;
        }
    }
    if (load_lab_root_from_manifest_file("C:\\ProgramData\\AISecEdu\\lab_root.conf") ||
        load_lab_root_from_manifest_file("C:\\AISecEdu\\lab_root.conf")) {
        return;
    }
    set_coursework_root_from_utf8(AISE_DEFAULT_LAB_ROOT_UTF8);
}

static BOOL write_all(HANDLE h, const uint8_t *buf, DWORD len) {
    DWORD written = 0;
    while (written < len) {
        DWORD chunk = 0;
        if (!WriteFile(h, buf + written, len - written, &chunk, NULL) || chunk == 0) {
            return FALSE;
        }
        written += chunk;
    }
    return TRUE;
}

static BOOL read_all(HANDLE h, uint8_t *buf, DWORD len) {
    DWORD total = 0;
    while (total < len) {
        DWORD chunk = 0;
        if (!ReadFile(h, buf + total, len - total, &chunk, NULL)) {
            return FALSE;
        }
        if (chunk == 0) {
            Sleep(5);
            continue;
        }
        total += chunk;
    }
    return TRUE;
}

static BOOL send_frame(uint8_t msg_type, uint16_t flags, uint32_t ack, const uint8_t *payload, uint32_t payload_len) {
    aise_header_t hdr;
    BOOL ok;

    if (payload_len > AISE_MAX_PAYLOAD) {
        return FALSE;
    }
    EnterCriticalSection(&g_state.tx_lock);
    hdr.magic = AISE_MAGIC;
    hdr.version = AISE_PROTO_VERSION;
    hdr.msg_type = msg_type;
    hdr.flags = flags;
    hdr.seq = ++g_state.next_tx_seq;
    hdr.ack = ack;
    hdr.payload_len = payload_len;
    hdr.crc32 = payload_len > 0 ? crc32_compute(payload, payload_len) : 0U;

    ok = write_all(g_state.port_handle, (const uint8_t *)&hdr, AISE_HEADER_SIZE);
    if (ok && payload_len > 0) {
        ok = write_all(g_state.port_handle, payload, payload_len);
    }
    LeaveCriticalSection(&g_state.tx_lock);
    return ok;
}

static BOOL safe_resolve_coursework_path(const char *rel_utf8, WCHAR *out_path, size_t out_chars) {
    char norm_rel[AISE_MAX_PATH_UTF8];
    WCHAR rel_w[MAX_PATH];
    WCHAR combined[MAX_PATH];
    WCHAR canon_root[MAX_PATH];
    WCHAR canon_target[MAX_PATH];
    int converted;
    DWORD root_len;
    DWORD target_len;

    if (!validate_rel_path_utf8(rel_utf8, norm_rel, sizeof(norm_rel))) {
        return FALSE;
    }
    converted = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, norm_rel, -1, rel_w, MAX_PATH);
    if (converted <= 0 || converted >= MAX_PATH) {
        return FALSE;
    }
    if (_snwprintf(combined, MAX_PATH, L"%s\\%s", g_state.coursework_root, rel_w) < 0) {
        return FALSE;
    }
    combined[MAX_PATH - 1] = L'\0';

    root_len = GetFullPathNameW(g_state.coursework_root, MAX_PATH, canon_root, NULL);
    target_len = GetFullPathNameW(combined, MAX_PATH, canon_target, NULL);
    if (root_len == 0 || root_len >= MAX_PATH || target_len == 0 || target_len >= MAX_PATH) {
        return FALSE;
    }
    while (root_len > 3 && canon_root[root_len - 1] == L'\\') {
        canon_root[--root_len] = L'\0';
    }
    if (!wide_iprefix_subdir(canon_target, canon_root)) {
        return FALSE;
    }
    if (target_len >= out_chars) {
        return FALSE;
    }
    wcsncpy(out_path, canon_target, out_chars - 1);
    out_path[out_chars - 1] = L'\0';
    return TRUE;
}

static BOOL path_has_reparse_point_within_root(const WCHAR *full_path) {
    WCHAR probe[MAX_PATH];
    size_t root_len = wcslen(g_state.coursework_root);
    size_t full_len = wcslen(full_path);
    size_t i;
    DWORD attrs;

    if (full_len >= MAX_PATH || root_len >= full_len) {
        return TRUE;
    }
    attrs = GetFileAttributesW(g_state.coursework_root);
    if (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0) {
        return TRUE;
    }
    wcsncpy(probe, full_path, MAX_PATH - 1);
    probe[MAX_PATH - 1] = L'\0';

    for (i = root_len + 1; i <= full_len; i++) {
        if (probe[i] == L'\\' || probe[i] == L'\0') {
            WCHAR saved = probe[i];
            probe[i] = L'\0';
            attrs = GetFileAttributesW(probe);
            probe[i] = saved;
            if (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0) {
                return TRUE;
            }
        }
    }
    return FALSE;
}

static void ensure_parent_dirs(const WCHAR *full_path) {
    WCHAR copy[MAX_PATH];
    WCHAR *p;

    wcsncpy(copy, full_path, MAX_PATH - 1);
    copy[MAX_PATH - 1] = L'\0';
    for (p = copy + 3; *p != L'\0'; p++) {
        if (*p == L'\\') {
            *p = L'\0';
            CreateDirectoryW(copy, NULL);
            *p = L'\\';
        }
    }
}

static BOOL send_unicode_text(const uint8_t *utf8_buf, uint32_t len) {
    int wide_len;
    WCHAR *wide;
    int i;

    if (len == 0 || len > AISE_MAX_TYPE_TEXT * 4) {
        return FALSE;
    }
    if (memchr(utf8_buf, 0, len) != NULL) {
        return FALSE;
    }
    wide_len = MultiByteToWideChar(CP_UTF8, 0, (const char *)utf8_buf, (int)len, NULL, 0);
    if (wide_len <= 0 || wide_len > (int)AISE_MAX_TYPE_TEXT) {
        return FALSE;
    }
    wide = (WCHAR *)HeapAlloc(GetProcessHeap(), 0, (SIZE_T)wide_len * sizeof(WCHAR));
    if (!wide) {
        return FALSE;
    }
    MultiByteToWideChar(CP_UTF8, 0, (const char *)utf8_buf, (int)len, wide, wide_len);

    for (i = 0; i < wide_len; i++) {
        INPUT inputs[2];
        ZeroMemory(inputs, sizeof(inputs));
        if (wide[i] == L'\n' || wide[i] == L'\r') {
            inputs[0].type = INPUT_KEYBOARD;
            inputs[0].ki.wVk = VK_RETURN;
            inputs[1].type = INPUT_KEYBOARD;
            inputs[1].ki.wVk = VK_RETURN;
            inputs[1].ki.dwFlags = KEYEVENTF_KEYUP;
            SendInput(2, inputs, sizeof(INPUT));
        } else {
            inputs[0].type = INPUT_KEYBOARD;
            inputs[0].ki.wScan = wide[i];
            inputs[0].ki.dwFlags = KEYEVENTF_UNICODE;
            inputs[1].type = INPUT_KEYBOARD;
            inputs[1].ki.wScan = wide[i];
            inputs[1].ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
            SendInput(2, inputs, sizeof(INPUT));
        }
    }
    HeapFree(GetProcessHeap(), 0, wide);
    return TRUE;
}

static BOOL apply_display_mode(uint32_t width, uint32_t height, uint32_t bpp) {
    DEVMODEA dm;
    LONG result;

    if (width < 800 || width > 1920 || height < 600 || height > 1200) {
        return FALSE;
    }
    if (bpp != 16 && bpp != 24 && bpp != 32) {
        bpp = 32;
    }
    ZeroMemory(&dm, sizeof(dm));
    dm.dmSize = sizeof(dm);
    if (!EnumDisplaySettingsA(NULL, ENUM_CURRENT_SETTINGS, &dm)) {
        return FALSE;
    }
    dm.dmPelsWidth = width;
    dm.dmPelsHeight = height;
    dm.dmBitsPerPel = bpp;
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_BITSPERPEL;
    result = ChangeDisplaySettingsA(&dm, CDS_UPDATEREGISTRY);
    return result == DISP_CHANGE_SUCCESSFUL;
}

static BOOL set_clipboard_utf8(const uint8_t *utf8_buf, uint32_t len) {
    int wide_len;
    HGLOBAL mem;
    WCHAR *dst;

    if (len > AISE_MAX_CLIPBOARD || memchr(utf8_buf, 0, len) != NULL) {
        return FALSE;
    }
    wide_len = MultiByteToWideChar(CP_UTF8, 0, (const char *)utf8_buf, (int)len, NULL, 0);
    if (wide_len < 0) {
        return FALSE;
    }
    mem = GlobalAlloc(GMEM_MOVEABLE, ((SIZE_T)wide_len + 1) * sizeof(WCHAR));
    if (!mem) {
        return FALSE;
    }
    dst = (WCHAR *)GlobalLock(mem);
    if (!dst) {
        GlobalFree(mem);
        return FALSE;
    }
    if (wide_len > 0) {
        MultiByteToWideChar(CP_UTF8, 0, (const char *)utf8_buf, (int)len, dst, wide_len);
    }
    dst[wide_len] = L'\0';
    GlobalUnlock(mem);

    g_state.last_injected_clip_crc = crc32_compute(utf8_buf, len);
    g_state.last_injected_clip_tick = GetTickCount();

    if (!OpenClipboard(g_state.clipboard_hwnd)) {
        GlobalFree(mem);
        return FALSE;
    }
    EmptyClipboard();
    if (!SetClipboardData(CF_UNICODETEXT, mem)) {
        GlobalFree(mem);
        CloseClipboard();
        return FALSE;
    }
    CloseClipboard();
    return TRUE;
}

static void broadcast_clipboard_if_changed(void) {
    HANDLE clip_data;
    const WCHAR *wide;
    int utf8_len;
    uint8_t *utf8_buf;
    uint32_t crc;
    DWORD now;

    if (!IsClipboardFormatAvailable(CF_UNICODETEXT)) {
        return;
    }
    if (!OpenClipboard(g_state.clipboard_hwnd)) {
        return;
    }
    clip_data = GetClipboardData(CF_UNICODETEXT);
    if (!clip_data) {
        CloseClipboard();
        return;
    }
    wide = (const WCHAR *)GlobalLock(clip_data);
    if (!wide) {
        CloseClipboard();
        return;
    }
    utf8_len = WideCharToMultiByte(CP_UTF8, 0, wide, -1, NULL, 0, NULL, NULL);
    if (utf8_len > 1 && (uint32_t)(utf8_len - 1) <= AISE_MAX_PAYLOAD) {
        utf8_buf = (uint8_t *)HeapAlloc(GetProcessHeap(), 0, (SIZE_T)utf8_len);
        if (utf8_buf) {
            WideCharToMultiByte(CP_UTF8, 0, wide, -1, (char *)utf8_buf, utf8_len, NULL, NULL);
            crc = crc32_compute(utf8_buf, (size_t)(utf8_len - 1));
            now = GetTickCount();
            if (!(crc == g_state.last_injected_clip_crc && (now - g_state.last_injected_clip_tick) < 2000U)) {
                send_frame(AISE_MSG_CLIPBOARD_EVENT, 0, g_state.last_rx_seq, utf8_buf, (uint32_t)(utf8_len - 1));
            }
            HeapFree(GetProcessHeap(), 0, utf8_buf);
        }
    }
    GlobalUnlock(clip_data);
    CloseClipboard();
}

static LRESULT CALLBACK clipboard_wnd_proc(HWND hwnd, UINT msg, WPARAM wparam, LPARAM lparam) {
    switch (msg) {
        case WM_CREATE:
            g_state.next_viewer = SetClipboardViewer(hwnd);
            return 0;
        case WM_CHANGECBCHAIN:
            if ((HWND)wparam == g_state.next_viewer) {
                g_state.next_viewer = (HWND)lparam;
            } else if (g_state.next_viewer != NULL) {
                SendMessageA(g_state.next_viewer, msg, wparam, lparam);
            }
            return 0;
        case WM_DRAWCLIPBOARD:
            broadcast_clipboard_if_changed();
            if (g_state.next_viewer != NULL) {
                SendMessageA(g_state.next_viewer, msg, wparam, lparam);
            }
            return 0;
        case WM_DESTROY:
            ChangeClipboardChain(hwnd, g_state.next_viewer);
            PostQuitMessage(0);
            return 0;
        default:
            return DefWindowProcA(hwnd, msg, wparam, lparam);
    }
}

static DWORD WINAPI clipboard_thread(LPVOID param) {
    WNDCLASSA wc;
    MSG msg;
    (void)param;

    ZeroMemory(&wc, sizeof(wc));
    wc.lpfnWndProc = clipboard_wnd_proc;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.lpszClassName = "AISecEduClipboardMonitor";
    RegisterClassA(&wc);

    g_state.clipboard_hwnd = CreateWindowExA(
        0, wc.lpszClassName, "AISecEduClipboard", 0, 0, 0, 0, 0, NULL, NULL, wc.hInstance, NULL);
    while (g_state.running && GetMessageA(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageA(&msg);
    }
    return 0;
}

static DWORD WINAPI file_watch_thread(LPVOID param) {
    HANDLE dir_handle;
    BYTE buffer[4096];
    DWORD bytes_returned = 0;
    (void)param;

    ensure_parent_dirs(g_state.coursework_root);
    CreateDirectoryW(g_state.coursework_root, NULL);
    dir_handle = CreateFileW(
        g_state.coursework_root,
        FILE_LIST_DIRECTORY,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        NULL,
        OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS,
        NULL);
    if (dir_handle == INVALID_HANDLE_VALUE) {
        return 1;
    }

    while (g_state.running) {
        if (!ReadDirectoryChangesW(
                dir_handle,
                buffer,
                sizeof(buffer),
                TRUE,
                FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_LAST_WRITE | FILE_NOTIFY_CHANGE_SIZE,
                &bytes_returned,
                NULL,
                NULL)) {
            Sleep(500);
            continue;
        }
        if (bytes_returned > 0) {
            FILE_NOTIFY_INFORMATION *info = (FILE_NOTIFY_INFORMATION *)buffer;
            for (;;) {
                char utf8_name[MAX_PATH * 3];
                int name_chars = (int)(info->FileNameLength / sizeof(WCHAR));
                int written = WideCharToMultiByte(
                    CP_UTF8, 0, info->FileName, name_chars, utf8_name, sizeof(utf8_name) - 1, NULL, NULL);
                if (written > 0) {
                    utf8_name[written] = '\0';
                    send_frame(AISE_MSG_FILE_WATCH_EVENT, (uint16_t)info->Action, g_state.last_rx_seq,
                               (const uint8_t *)utf8_name, (uint32_t)written);
                }
                if (info->NextEntryOffset == 0) {
                    break;
                }
                info = (FILE_NOTIFY_INFORMATION *)((BYTE *)info + info->NextEntryOffset);
            }
        }
    }
    CloseHandle(dir_handle);
    return 0;
}

static void close_active_file(BOOL delete_tmp) {
    if (g_state.active_file != INVALID_HANDLE_VALUE && g_state.active_file != NULL) {
        CloseHandle(g_state.active_file);
        g_state.active_file = INVALID_HANDLE_VALUE;
    }
    if (delete_tmp && g_state.active_tmp_path[0] != L'\0') {
        DeleteFileW(g_state.active_tmp_path);
    }
    g_state.active_tmp_path[0] = L'\0';
    g_state.active_dst_path[0] = L'\0';
    g_state.active_file_crc = 0U;
}

static BOOL handle_file_begin(const uint8_t *payload, uint32_t len) {
    char rel[MAX_PATH];
    if (len == 0 || len >= MAX_PATH || memchr(payload, 0, len) != NULL) {
        return FALSE;
    }
    memcpy(rel, payload, len);
    rel[len] = '\0';
    close_active_file(TRUE);
    if (!safe_resolve_coursework_path(rel, g_state.active_dst_path, MAX_PATH)) {
        return FALSE;
    }
    if (path_has_reparse_point_within_root(g_state.active_dst_path)) {
        return FALSE;
    }
    if (_snwprintf(g_state.active_tmp_path, MAX_PATH, L"%s.aisecedu.tmp", g_state.active_dst_path) < 0) {
        return FALSE;
    }
    ensure_parent_dirs(g_state.active_dst_path);
    g_state.active_file = CreateFileW(
        g_state.active_tmp_path,
        GENERIC_WRITE,
        0,
        NULL,
        CREATE_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        NULL);
    return g_state.active_file != INVALID_HANDLE_VALUE;
}

static BOOL handle_file_chunk(const uint8_t *payload, uint32_t len) {
    DWORD written = 0;
    if (g_state.active_file == INVALID_HANDLE_VALUE || g_state.active_file == NULL) {
        return FALSE;
    }
    if (!WriteFile(g_state.active_file, payload, len, &written, NULL) || written != len) {
        return FALSE;
    }
    g_state.active_file_crc = crc32_update(g_state.active_file_crc, payload, len);
    return TRUE;
}

static BOOL handle_file_commit(const uint8_t *payload, uint32_t len) {
    uint32_t expected_crc = 0U;
    BOOL moved;
    if (g_state.active_file == INVALID_HANDLE_VALUE || g_state.active_file == NULL) {
        return FALSE;
    }
    if (len >= 4) {
        memcpy(&expected_crc, payload, 4);
        if (expected_crc != 0U && expected_crc != g_state.active_file_crc) {
            close_active_file(TRUE);
            return FALSE;
        }
    }
    FlushFileBuffers(g_state.active_file);
    CloseHandle(g_state.active_file);
    g_state.active_file = INVALID_HANDLE_VALUE;
    moved = MoveFileExW(
        g_state.active_tmp_path,
        g_state.active_dst_path,
        MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
    if (!moved) {
        DeleteFileW(g_state.active_tmp_path);
    }
    g_state.active_tmp_path[0] = L'\0';
    g_state.active_dst_path[0] = L'\0';
    return moved;
}

static BOOL handle_file_pull_req(const aise_header_t *hdr, const uint8_t *payload) {
    char rel[MAX_PATH];
    WCHAR target_path[MAX_PATH];
    DWORD attrs;
    HANDLE fh;
    DWORD size_high = 0;
    DWORD size_low;
    uint32_t total_read = 0U;
    uint8_t chunk[AISE_MAX_PAYLOAD];
    sha256_ctx_t sha_ctx;
    uint8_t digest[32];
    char hex_digest[65];
    char eof_meta[256];
    int meta_len;

    if (hdr->payload_len == 0 || hdr->payload_len >= MAX_PATH || memchr(payload, 0, hdr->payload_len) != NULL) {
        return FALSE;
    }
    memcpy(rel, payload, hdr->payload_len);
    rel[hdr->payload_len] = '\0';

    if (!safe_resolve_coursework_path(rel, target_path, MAX_PATH)) {
        return FALSE;
    }
    if (path_has_reparse_point_within_root(target_path)) {
        return FALSE;
    }
    attrs = GetFileAttributesW(target_path);
    if (attrs == INVALID_FILE_ATTRIBUTES ||
        (attrs & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) != 0) {
        return FALSE;
    }

    fh = CreateFileW(
        target_path,
        GENERIC_READ,
        FILE_SHARE_READ,
        NULL,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN,
        NULL);
    if (fh == INVALID_HANDLE_VALUE) {
        return FALSE;
    }
    if (GetFileType(fh) != FILE_TYPE_DISK) {
        CloseHandle(fh);
        return FALSE;
    }
    size_low = GetFileSize(fh, &size_high);
    if (size_high != 0 || (size_low == INVALID_FILE_SIZE && GetLastError() != NO_ERROR) ||
        size_low > AISE_MAX_FILE_PULL_BYTES) {
        CloseHandle(fh);
        return FALSE;
    }

    sha256_init(&sha_ctx);
    for (;;) {
        DWORD bytes_read = 0;
        if (!ReadFile(fh, chunk, AISE_MAX_PAYLOAD, &bytes_read, NULL)) {
            CloseHandle(fh);
            return FALSE;
        }
        if (bytes_read == 0) {
            break;
        }
        if (bytes_read > AISE_MAX_FILE_PULL_BYTES - total_read) {
            CloseHandle(fh);
            return FALSE;
        }
        total_read += bytes_read;
        sha256_update(&sha_ctx, chunk, bytes_read);
        if (!send_frame(AISE_MSG_FILE_PULL_CHUNK, AISE_PULL_FLAG_DATA, hdr->seq, chunk, bytes_read)) {
            CloseHandle(fh);
            return FALSE;
        }
    }
    CloseHandle(fh);

    sha256_final(&sha_ctx, digest);
    sha256_to_hex(digest, hex_digest);
    meta_len = snprintf(
        eof_meta,
        sizeof(eof_meta),
        "{\"ok\":true,\"size\":%u,\"sha256\":\"%s\"}",
        (unsigned)total_read,
        hex_digest);
    if (meta_len <= 0 || (size_t)meta_len >= sizeof(eof_meta)) {
        return FALSE;
    }
    return send_frame(AISE_MSG_FILE_PULL_CHUNK, AISE_PULL_FLAG_EOF, hdr->seq, (const uint8_t *)eof_meta, (uint32_t)meta_len);
}

static void handle_frame(const aise_header_t *hdr, const uint8_t *payload) {
    BOOL ok = FALSE;
    g_state.last_rx_seq = hdr->seq;

    switch (hdr->msg_type) {
        case AISE_MSG_HELLO: {
            char escaped_root[AISE_MAX_PATH_UTF8 * 2];
            char resp[1024];
            int resp_len;
            if (hdr->payload_len > 0 && hdr->payload_len < AISE_MAX_PAYLOAD && memchr(payload, 0, hdr->payload_len) == NULL) {
                char hello_buf[AISE_MAX_PAYLOAD + 1];
                char requested_root[AISE_MAX_PATH_UTF8];
                memcpy(hello_buf, payload, hdr->payload_len);
                hello_buf[hdr->payload_len] = '\0';
                if (extract_manifest_root_utf8(hello_buf, requested_root, sizeof(requested_root))) {
                    set_coursework_root_from_utf8(requested_root);
                }
            }
            escape_json_string(g_state.coursework_root_utf8, escaped_root, sizeof(escaped_root));
            resp_len = snprintf(
                resp,
                sizeof(resp),
                "{\"agent\":\"win2k-c-agent\",\"version\":1,\"window\":%u,\"max_file_pull\":%u,\"coursework_root\":\"%s\"}",
                (unsigned)AISE_WINDOW_SIZE,
                (unsigned)AISE_MAX_FILE_PULL_BYTES,
                escaped_root);
            if (resp_len > 0 && (size_t)resp_len < sizeof(resp)) {
                send_frame(AISE_MSG_HELLO, 0, hdr->seq, (const uint8_t *)resp, (uint32_t)resp_len);
            }
            return;
        }
        case AISE_MSG_PING:
            send_frame(AISE_MSG_PONG, 0, hdr->seq, payload, hdr->payload_len);
            return;
        case AISE_MSG_TYPE_TEXT:
            ok = send_unicode_text(payload, hdr->payload_len);
            break;
        case AISE_MSG_DISPLAY_SET:
            if (hdr->payload_len >= 12) {
                uint32_t w = 0, h = 0, bpp = 32;
                memcpy(&w, payload, 4);
                memcpy(&h, payload + 4, 4);
                memcpy(&bpp, payload + 8, 4);
                ok = apply_display_mode(w, h, bpp);
            }
            break;
        case AISE_MSG_CLIPBOARD_SET:
            ok = set_clipboard_utf8(payload, hdr->payload_len);
            break;
        case AISE_MSG_FILE_PULL_REQ:
            ok = handle_file_pull_req(hdr, payload);
            break;
        case AISE_MSG_FILE_BEGIN:
            ok = handle_file_begin(payload, hdr->payload_len);
            break;
        case AISE_MSG_FILE_CHUNK:
            ok = handle_file_chunk(payload, hdr->payload_len);
            break;
        case AISE_MSG_FILE_COMMIT:
            ok = handle_file_commit(payload, hdr->payload_len);
            break;
        case AISE_MSG_TIME_SYNC:
            if (hdr->payload_len >= sizeof(SYSTEMTIME)) {
                SYSTEMTIME st;
                memcpy(&st, payload, sizeof(SYSTEMTIME));
                ok = SetSystemTime(&st);
            }
            break;
        case AISE_MSG_OPEN_DIR:
            if (hdr->payload_len > 0 && hdr->payload_len < MAX_PATH && memchr(payload, 0, hdr->payload_len) == NULL) {
                char rel[MAX_PATH];
                WCHAR target[MAX_PATH];
                memcpy(rel, payload, hdr->payload_len);
                rel[hdr->payload_len] = '\0';
                if (safe_resolve_coursework_path(rel, target, MAX_PATH) && !path_has_reparse_point_within_root(target)) {
                    ShellExecuteW(NULL, L"open", L"explorer.exe", target, NULL, SW_SHOWNORMAL);
                    ok = TRUE;
                }
            }
            break;
        default:
            ok = FALSE;
            break;
    }

    send_frame(ok ? AISE_MSG_ACK : AISE_MSG_NACK, 0, hdr->seq, NULL, 0);
}

static HANDLE open_transport_port(const char *port_name) {
    HANDLE h = CreateFileA(port_name, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) {
        return INVALID_HANDLE_VALUE;
    }
    SetupComm(h, AISE_WINDOW_SIZE, AISE_WINDOW_SIZE);
    DCB dcb;
    ZeroMemory(&dcb, sizeof(dcb));
    dcb.DCBlength = sizeof(dcb);
    if (GetCommState(h, &dcb)) {
        dcb.BaudRate = CBR_115200;
        dcb.ByteSize = 8;
        dcb.Parity = NOPARITY;
        dcb.StopBits = ONESTOPBIT;
        SetCommState(h, &dcb);
    }
    COMMTIMEOUTS to;
    ZeroMemory(&to, sizeof(to));
    to.ReadIntervalTimeout = 50;
    to.ReadTotalTimeoutConstant = 200;
    to.WriteTotalTimeoutConstant = 500;
    SetCommTimeouts(h, &to);
    return h;
}

int main(int argc, char **argv) {
    const char *port_name = (argc > 1 && strncmp(argv[1], "--root=", 7) != 0) ? argv[1] : "\\\\.\\COM2";
    uint8_t payload[AISE_MAX_PAYLOAD];
    aise_header_t hdr;
    HANDLE clip_thread;
    HANDLE watch_thread;

    crc32_init();
    ZeroMemory(&g_state, sizeof(g_state));
    InitializeCriticalSection(&g_state.tx_lock);
    g_state.running = 1;
    g_state.active_file = INVALID_HANDLE_VALUE;
    init_coursework_root(argc, argv);

    g_state.port_handle = open_transport_port(port_name);
    if (g_state.port_handle == INVALID_HANDLE_VALUE) {
        return 1;
    }

    clip_thread = CreateThread(NULL, 0, clipboard_thread, NULL, 0, NULL);
    watch_thread = CreateThread(NULL, 0, file_watch_thread, NULL, 0, NULL);

    while (g_state.running) {
        if (!read_all(g_state.port_handle, (uint8_t *)&hdr, AISE_HEADER_SIZE)) {
            Sleep(50);
            continue;
        }
        if (hdr.magic != AISE_MAGIC || hdr.version != AISE_PROTO_VERSION || hdr.payload_len > AISE_MAX_PAYLOAD) {
            send_frame(AISE_MSG_NACK, 0, hdr.seq, NULL, 0);
            continue;
        }
        if (hdr.payload_len > 0) {
            if (!read_all(g_state.port_handle, payload, hdr.payload_len)) {
                continue;
            }
            if (crc32_compute(payload, hdr.payload_len) != hdr.crc32) {
                send_frame(AISE_MSG_NACK, 0, hdr.seq, NULL, 0);
                continue;
            }
        }
        handle_frame(&hdr, payload);
    }

    close_active_file(TRUE);
    if (clip_thread) CloseHandle(clip_thread);
    if (watch_thread) CloseHandle(watch_thread);
    CloseHandle(g_state.port_handle);
    DeleteCriticalSection(&g_state.tx_lock);
    return 0;
}

#endif
