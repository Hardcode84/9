/* SPDX-License-Identifier: Apache-2.0 */
#ifndef CRUST_SCRIPT_H
#define CRUST_SCRIPT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct CrustScriptModule CrustScriptModule;
typedef struct CrustScript CrustScript;
typedef struct CrustScriptView CrustScriptView;

typedef uint32_t CrustScriptStatus;
enum { CRUST_SCRIPT_DONE, CRUST_SCRIPT_YIELDED, CRUST_SCRIPT_TRAPPED, CRUST_SCRIPT_INVALID };

typedef struct {
    size_t offset;
    char message[512];
    bool in_interface;
} CrustScriptError;

/* On yield or trap, offset counts bytes from the start of the selected source. */
typedef struct {
    uint64_t value;
    size_t offset;
    const char *reason;
    bool in_interface;
} CrustScriptResult;

typedef struct {
    size_t offset, size, alignment;
} CrustScriptInput;

typedef struct {
    size_t offset;
    bool in_interface;
} CrustScriptLocation;

/* Compilation, execution, polls and imports share the thread's floating-point environment.
 * For Crust arithmetic, use round-to-nearest with ties to even, masked exceptions and subnormals.
 * Set these controls before compilation, initialization, start and resume.
 * Restore them in callbacks that change them.
 * Save and restore exception flags in the host if necessary. */

/* Polls and imports must return normally. Catch host exceptions inside the callback.
 * Use the Crust pointer ABI. Borrow view as CrustScriptView *, args as
 * const uint64_t * and result as uint64_t * until return. Return false to trap. */
typedef bool (*CrustScriptCallback)(void *user, void *view, void *args, size_t count, void *result);

typedef struct {
    const char *name;
    CrustScriptCallback call;
    void *user;
} CrustScriptBinding;

/* The trusted interface can declare imports, records, constants, helpers and inputs.
 * Offsets are byte positions in the indicated source. */
CrustScriptModule *crust_script_compile(const void *source, size_t length, size_t arena_size,
                                        const char *interface_source, CrustScriptError *error);
/* On failure the caller retains the reference and can retry. */
bool crust_script_release(CrustScriptModule *module);
size_t crust_script_data_start(const CrustScriptModule *module);

/* Query an interface input declared with var and uninit. */
bool crust_script_input(const CrustScriptModule *module, const char *name,
                        CrustScriptInput *layout);
/* Get the current call site during an import callback. */
bool crust_script_view_location(const CrustScriptView *view, CrustScriptLocation *location);

/* Reserve host transfers from data_start through data_end exclusive.
 * Both stacks have fixed capacities. */
CrustScript *crust_script_create(CrustScriptModule *module, size_t data_end, size_t frame_count,
                                 const CrustScriptBinding *bindings, size_t binding_count,
                                 CrustScriptError *error);
/* Stop all users, including interrupt senders, before destruction.
 * If destruction fails, retain the handle and retry destruction. */
bool crust_script_destroy(CrustScript *script);

/* Save an idle, uninitialized or yielded instance. Zero means failure.
 * Keep the instance unchanged between the size query and the copy.
 * The copy returns the number of bytes written. Discard partial output on failure. */
size_t crust_script_snapshot_size(CrustScript *script);
size_t crust_script_snapshot(CrustScript *script, void *data, size_t capacity,
                             CrustScriptError *error);
/* Supply the original capacities and fresh import bindings. Install polling before execution.
 * The host must authenticate externally supplied snapshots and keep data stable during restore. */
CrustScript *crust_script_restore(CrustScriptModule *module, size_t data_end, size_t frame_count,
                                  const void *data, size_t length,
                                  const CrustScriptBinding *bindings, size_t binding_count,
                                  CrustScriptError *error);

/* Host copies must fit the logical arena. Only instance writes can set inputs from the host.
 * A script can change all arena bytes, including inputs and constants, through aliases. */
bool crust_script_write(CrustScript *script, size_t offset, const void *data, size_t length);
bool crust_script_read(CrustScript *script, size_t offset, void *data, size_t length);
bool crust_script_view_write(CrustScriptView *view, size_t offset, const void *data, size_t length);
bool crust_script_view_read(CrustScriptView *view, size_t offset, void *data, size_t length);

/* If the module has root statements, initialize each instance once before start.
 * Install bindings, inputs and polling first. Resume a yielded initializer with resume. */
bool crust_script_has_initializer(const CrustScriptModule *module);
CrustScriptStatus crust_script_initialize(CrustScript *script, CrustScriptResult *result);

/* Arguments and results are scalar bit patterns. Pass arena offsets for pointers.
 * Use a null result pointer when only the status is required. */
CrustScriptStatus crust_script_start(CrustScript *script, const char *function,
                                     const uint64_t *args, size_t count, CrustScriptResult *result);
CrustScriptStatus crust_script_resume(CrustScript *script, CrustScriptResult *result);
/* Set the poll function on an idle or suspended instance. Return true to yield.
 * Pass NULL to use only explicit interrupt requests. */
bool crust_script_set_poll(CrustScript *script, bool (*callback)(void *), void *user);
void crust_script_interrupt(CrustScript *script);
#endif
