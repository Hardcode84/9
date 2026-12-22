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

enum Failure { NONE, MAP, SEAL, FLUSH, REGISTER_TABLE, DELETE_TABLE, UNMAP, RETIRE };
extern enum Failure failure;
extern const enum Failure publication_failures[], release_failures[];
extern size_t maps;
void check_script_stack(void);
#endif
