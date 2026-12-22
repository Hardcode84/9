/* SPDX-License-Identifier: Apache-2.0 */
#include "script.h"
#include <stdio.h>
#include <stdlib.h>

int main(void)
{
    const size_t capacity = 1048576;
    const uint64_t args[] = {0, 0};
    CrustScriptError error;
    CrustScriptModule *m;
    CrustScript *s;
    CrustScriptResult result;
    size_t n;
    char *source = malloc(capacity);
    if (!source)
        return EXIT_FAILURE;
    n = fread(source, 1, capacity, stdin);
    if (!feof(stdin) || ferror(stdin)) {
        free(source);
        return EXIT_FAILURE;
    }
    m = crust_script_compile(source, n, 65536, NULL, &error);
    free(source);
    s = m ? crust_script_create(m, crust_script_data_start(m), 16, NULL, 0, &error) : NULL;
    if (!crust_script_release(m)) {
        fprintf(stderr, "cannot release script storage\n");
        return EXIT_FAILURE;
    }
    if (!s) {
        fprintf(stderr, "at %zu: %s\n", error.offset, error.message);
        return EXIT_FAILURE;
    }
    CrustScriptStatus status = crust_script_start(s, "main", args, 2, &result);
    if (!crust_script_destroy(s)) {
        fprintf(stderr, "cannot release script storage\n");
        return EXIT_FAILURE;
    }
    if (status != CRUST_SCRIPT_DONE) {
        fprintf(stderr, "at %zu: %s\n", result.offset, result.reason);
        return EXIT_FAILURE;
    }
    printf("%llu\n", (unsigned long long)result.value);
    return 0;
}
