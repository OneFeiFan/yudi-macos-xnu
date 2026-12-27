// SPDX-License-Identifier: GPL-2.0-or-later
// Test-only callback. No simulated frame can pass as a GPU result.
#include "air.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static bool save(const struct air_module *m, const char *path)
{
    assert(m->count > 5 && m->words[0] == 0x07230203 && m->entry && *m->entry);
    FILE *f = fopen(path, "wb");
    assert(f);
    size_t n = fwrite(m->words, 4, m->count, f);
    printf("%s entry=%s words=%zu\n", path, m->entry, m->count);
    return !fclose(f) && n == m->count;
}
static bool accept(void *ctx, const struct air_module *v, const struct air_module *f)
{
    ++*(unsigned *)ctx;
    return save(v, "vs.spv") && save(f, "fs.spv");
}
static bool forbidden(void *ctx, const struct air_module *v, const struct air_module *f)
{
    (void)ctx; (void)v; (void)f;
    abort();
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    assert(file && !fseek(file, 0, SEEK_END));
    long n = ftell(file);
    assert(n > 4 && n < (16<<20) && !fseek(file, 0, SEEK_SET));
    void *bytes = malloc(n);
    assert(bytes && fread(bytes, 1, n, file) == (size_t)n && !fclose(file));
#define ENTRY(s) (struct air_source){bytes, n, s, sizeof(s)-1}
    struct air_source v = ENTRY("cfb_dn_full"), f = ENTRY("cfb_dn_red_early");
    unsigned calls = 0;
    assert(yudi_air_compile(&v, &f, &calls, accept) && calls == 1);
    struct air_source bad = ENTRY("cfb_dn_count");
    assert(!yudi_air_compile(&v, &bad, NULL, forbidden));
    bad = ENTRY("absent");
    assert(!yudi_air_compile(&v, &bad, NULL, forbidden));
    bad = ENTRY("cfb_dn_full");
    bad.len = 8;
    assert(!yudi_air_compile(&bad, &f, NULL, forbidden));
    assert(!yudi_air_compile(&f, &v, NULL, forbidden));
    free(bytes);
    puts("AIR positive and missing binding, entry, truncated, swapped-stage refusals passed");
}
