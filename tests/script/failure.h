/* SPDX-License-Identifier: Apache-2.0 */
#ifndef CRUST_SCRIPT_FAILURE_H
#define CRUST_SCRIPT_FAILURE_H
#include "script.h"
#include <stdio.h>
#include <stdlib.h>

#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            fprintf(stderr, "%s:%d: %s failed\n", __FILE__, __LINE__, #x);                         \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)

enum Failure {
    NONE,
    MAP,
    SEAL,
    FLUSH,
    REGISTER_TABLE,
    DELETE_TABLE,
    UNMAP,
    RETIRE,
    DATA_MAP,
    DATA_UNMAP,
    QUERY,
    BAD_REPLY,
    ALL_PAGES,
    PARTIAL,
    NO_PROGRESS,
    CLOSE_QUERY,
    INTERRUPTED
};
extern enum Failure failure;
extern const enum Failure publication_failures[], release_failures[];
enum { PAGE_BYTES = 4096, LARGE_ARENA = 4 * 1024 * 1024, MAPPED_BYTES = LARGE_ARENA + PAGE_BYTES };
extern size_t maps, queries;
extern unsigned char *arena;
void check_platform_pages(CrustScript *s, unsigned char *image, size_t n);
void check_query_failure(CrustScript *s, enum Failure mode, unsigned char *image, size_t n);
void check_script_stack(void);
#endif
