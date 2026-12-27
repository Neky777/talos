// Measure only feed + finish. Compare all retained cells after stopping the clock.
#include "ichor.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static uint64_t now(void) {
    struct timespec ts;
    assert(clock_gettime(CLOCK_MONOTONIC, &ts) == 0);
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

int main(void) {
    assert(fseek(stdin, 0, SEEK_END) == 0);
    long bytes = ftell(stdin);
    assert(bytes > 0);
    size_t size = (size_t)bytes;
    rewind(stdin);
    uint8_t *input = malloc(size);
    assert(input && fread(input, 1, size, stdin) == size);
    uint64_t handle = ichor_create(120, 32, 1200);
    assert(handle);
    uint64_t start = now();
    for (size_t i = 0; i < size; i += 16384) {
        size_t count = size - i < 16384 ? size - i : 16384;
        assert(ichor_feed(handle, input + i, count));
    }
    assert(ichor_finish(handle));
    uint64_t elapsed = now() - start;
    ichor_IchorView view;
    assert(ichor_active_view(handle, &view));
    assert(fwrite(&view, sizeof view, 1, stdout) == 1);
    for (uint32_t i = 0; i < view.history_rows + view.rows; ++i) {
        ichor_IchorCell row[120];
        assert(ichor_read_row(handle, i, row, 120));
        assert(fwrite(row, sizeof row, 1, stdout) == 1);
    }
    assert(ichor_destroy(handle));
    free(input);
    fprintf(stderr, "%" PRIu64 "\n", elapsed);
    return 0;
}
