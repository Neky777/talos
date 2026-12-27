// Write a deterministic transcript for byte-for-byte comparison across archives.
#include "ichor.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void record(const void *p, size_t n) {
    assert(fwrite(p, 1, n, stdout) == n);
}

static uint64_t frame(uint64_t handle, uint64_t since) {
    ichor_IchorView view = {0};
    ichor_IchorResume state = {0};
    uint8_t dirty[12] = {0};
    uint64_t rev = ichor_changes(handle, since, &view, dirty, sizeof dirty);
    assert(rev && view.cols <= 120 && view.rows <= sizeof dirty);
    assert(ichor_resume_state(handle, 0, &state) == rev);
    record(&rev, sizeof rev);
    record(&view, sizeof view);
    record(&state, sizeof state);
    record(dirty, view.rows);
    for (uint32_t y = 0; y < view.history_rows + view.rows; ++y) {
        ichor_IchorCell cells[120] = {0};
        assert(ichor_read_row(handle, y, cells, view.cols) == rev);
        uint32_t wrapped = ichor_soft_wrapped(handle, y);
        record(&wrapped, sizeof wrapped);
        record(cells, view.cols * sizeof *cells);
        for (uint32_t x = 0; x < view.cols; ++x) {
            if (!cells[x].mark) continue;
            uint32_t tail[32] = {0};
            uint64_t n = ichor_cluster(handle, y, x, tail, 32);
            assert(n <= 32);
            record(&n, sizeof n);
            record(tail, n * sizeof *tail);
        }
    }
    return rev;
}

int main(void) {
    static const char *parts[] = {
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz  ",
        "\033[3G\033[5P\033[2@ \033[7X\r\n", "\033[38;2;80;90;10mЯзык 中文 👩🏽‍💻\033[0m",
        "Á̧ 🇷🇺 👨‍👩‍👧‍👦 हिन्दी\r\n", "\033[?1049h\033[2Jalternative\r\n",
        "\033[?1049l", "at the edge\360\237", "\377\376\301\200", "\r\033[42m\033[K\033[0m",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\r\n",
    };
    const uint32_t widths[] = {1, 4, 8, 15, 16, 79, 80, 120};
    assert(blood_thread_enter() == 0);
    uint64_t handle = ichor_create(80, 7, 8);
    assert(handle);
    uint64_t rev = 0;
    uint32_t seed = 929;
    for (unsigned i = 0; i < 512; ++i) {
        if (i % 16 == 0) assert(ichor_resize(handle, widths[(i / 16) % 8], 4 + i / 16 % 9));
        const uint8_t *at = (const uint8_t *)parts[i % (sizeof parts / sizeof *parts)];
        size_t left = strlen((const char *)at);
        while (left) {
            seed = seed * 1664525u + 1013904223u;
            size_t len = 1 + seed % 23;
            if (len > left) len = left;
            assert(ichor_feed(handle, at, len));
            at += len;
            left -= len;
        }
        rev = frame(handle, rev);
    }
    assert(ichor_finish(handle));
    frame(handle, rev);
    assert(ichor_destroy(handle));
    blood_thread_leave();
    return 0;
}
