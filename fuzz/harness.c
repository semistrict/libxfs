/* libFuzzer entry points. Each input is a list of patches for one image; see damage.blood. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* libxfs_fuzz.Target */
struct target {
    uint64_t at;
    uint64_t reader;
    uint32_t len;
    uint32_t crc;
    uint32_t kind;
};

extern int64_t libxfs_fuzz_targets(const uint8_t *path, size_t path_len, struct target *targets, size_t targets_len);
extern int64_t libxfs_fuzz_walk(const uint8_t *path, size_t path_len, const struct target *targets, size_t targets_len, const uint8_t *input, size_t input_len);
extern int64_t libxfs_fuzz_trap(const uint8_t *bytes, size_t len);
extern size_t LLVMFuzzerMutate(uint8_t *input, size_t len, size_t max_len);
extern int32_t blood_last_trap_code(void);
extern const char *blood_last_trap_msg(void);

#define MAX_TARGETS 65536
/* libxfs_fuzz.PATCH_LEN */
#define PATCH_LEN 9

static const char *image_path;
static struct target targets[MAX_TARGETS];
static size_t targets_len;

/* Blood keeps some memory for the next call, which is not a leak. */
const char *__asan_default_options(void) { return "detect_leaks=0:abort_on_error=1"; }

static void check(int64_t result) {
    if (result > 0) return;
    if (result == 0) fprintf(stderr, "BLOOD TRAP %d: %s\n", blood_last_trap_code(), blood_last_trap_msg());
    else fprintf(stderr, "could not read the image\n");
    abort();
}

int LLVMFuzzerInitialize(int *argc, char ***argv) {
    (void)argc;
    (void)argv;
    if (getenv("FUZZ_TRAP")) check(libxfs_fuzz_trap((const uint8_t *)"x", 1));
    image_path = getenv("FUZZ_IMAGE");
    if (!image_path) {
        fprintf(stderr, "set FUZZ_IMAGE to an unpacked image\n");
        exit(2);
    }
    int64_t found = libxfs_fuzz_targets((const uint8_t *)image_path, strlen(image_path), targets, MAX_TARGETS);
    check(found);
    targets_len = (size_t)found;
    fprintf(stderr, "%zu targets in %s\n", targets_len, image_path);
    return 0;
}

int LLVMFuzzerTestOneInput(const uint8_t *input, size_t len) {
    check(libxfs_fuzz_walk((const uint8_t *)image_path, strlen(image_path), targets, targets_len, input, len));
    return 0;
}

/* Half the time, writes one whole patch, since changing single bytes takes long to make a new one that
 * does something. Its value is often one that lengths and counts are not checked for. */
size_t LLVMFuzzerCustomMutator(uint8_t *input, size_t len, size_t max_len, unsigned int seed) {
    size_t patches = len / PATCH_LEN, room = max_len / PATCH_LEN;
    if (seed % 2 || room == 0) return LLVMFuzzerMutate(input, len, max_len);
    unsigned int r = seed;
    size_t which = (size_t)rand_r(&r) % (patches + 1);
    if (which >= room) which = room - 1;
    uint8_t *p = input + which * PATCH_LEN;
    for (int i = 0; i < PATCH_LEN; i++) p[i] = (uint8_t)(rand_r(&r) >> 7);
    int fill = rand_r(&r) % 5;
    if (fill == 0) memset(p + 5, 0xFF, 4);
    if (fill == 1) memset(p + 5, 0, 4);
    if (fill == 2) memset(p + 5, 0, 3);
    return which == patches ? (which + 1) * PATCH_LEN : len;
}
