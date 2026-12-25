/* SPDX-License-Identifier: Apache-2.0 */
#ifndef CRUST_SCRIPT_INTEGRATION_H
#define CRUST_SCRIPT_INTEGRATION_H

#include "script.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            fprintf(stderr, "integration line %d failed: %s\n", __LINE__, #x);                     \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)

enum {
    COUNT = 4096,
    RUNS = 256,
    P = 64,
    V = P + 8 * COUNT,
    END = V + 8 * COUNT,
    INTEGRATION_BYTES = 131072
};

static CrustScript *instance(CrustScriptModule *m, double *positions, double *velocities,
                             size_t count)
{
    CrustScriptError error;
    CrustScript *s = crust_script_create(m, END, 2, NULL, 0, &error);
    CHECK(s);
    CHECK(crust_script_write(s, P, positions, count * 8));
    CHECK(crust_script_write(s, V, velocities, count * 8));
    return s;
}

static size_t read_source(char *source, size_t capacity)
{
    FILE *f = fopen("tests/script/integrate.crs", "rb");
    size_t n;
    CHECK(f);
    n = fread(source, 1, capacity, f);
    CHECK(feof(f) && !ferror(f) && fclose(f) == 0);
    return n;
}
#endif
