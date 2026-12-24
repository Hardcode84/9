/* SPDX-License-Identifier: Apache-2.0 */
#include "script.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            fprintf(stderr, "program line %d failed: %s\n", __LINE__, #x);                         \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)

static size_t comparisons;
int __real_strcmp(const char *, const char *);
int __wrap_strcmp(const char *, const char *);

int __wrap_strcmp(const char *a, const char *b)
{
    ++comparisons;
    return __real_strcmp(a, b);
}

static const char api[] = "record Flight { step:u64; time:f64; altitude:f32; index:u32; }"
                          "var flight:Flight=uninit; var event:u32=uninit;"
                          "const BOOSTERS_EMPTY:u32=7u32;"
                          "fn dispatch(cb:fn()->unit)->unit {cb();}"
                          "extern fn onEvent(kind:u32,handler:fn()->unit)->unit=\"reg\";"
                          "fn command()->unit {dropBoosters();}"
                          "extern fn dropBoosters()->unit=\"drop\";"
                          "extern fn eachNthTick(period:u32,handler:fn()->unit)->unit=\"tick\";";

static const char guest[] =
    "record State { counter:u64; text:*u8; }"
    "var state:State=make State {counter:flight.step,text:\"ok\"};"
    "var table:[fn()->unit;2]=uninit;"
    "{var i:usize=0usize; while i<2usize {table[i]=guide; i=i+1usize;}};"
    "table[1usize]=release_boosters;"
    "fn release_boosters()->unit {if event==BOOSTERS_EMPTY {state.counter=state.counter+1u64; "
    "command();}}"
    "onEvent(BOOSTERS_EMPTY,table[flight.index as usize]);"
    "fn guide()->unit {if flight.time as f32==flight.altitude {state.counter=state.counter*10u64;}}"
    "eachNthTick(1u32,table[0usize]);"
    "fn counter()->u64 {if state.text[0usize]!=\"ok\"[0usize] {trap;} return state.counter;}"
    "fn layout()->usize {return offsetof(Flight,altitude);}"
    "fn overwrite()->unit {var p:*u64=&flight.step; *p=99u64;}";

typedef struct {
    uint64_t step;
    double time;
    float altitude;
    uint32_t index;
} Flight;

typedef struct {
    uint64_t handler, tick;
    size_t input, drops;
    CrustScriptLocation location;
} Host;

static size_t site(const char *source, const char *text)
{
    const char *at = strstr(source, text);
    CHECK(at);
    return (size_t)(at - source);
}

static bool subscribe(void *user, void *view, void *input, size_t count, void *output)
{
    Host *h = user;
    const uint64_t *args = input;
    (void)output;
    CHECK(count == 2);
    CHECK(crust_script_view_location(view, &h->location));
    CHECK(!crust_script_view_write(view, h->input, args, 8));
    if (!args[1])
        return false;
    if (args[0] == 7 && !h->handler) {
        h->handler = args[1];
        return true;
    }
    if (args[0] == 1 && h->handler && !h->tick) {
        h->tick = args[1];
        return true;
    }
    return false;
}

static bool drop(void *user, void *view, void *input, size_t count, void *output)
{
    Host *h = user;
    (void)input;
    (void)output;
    CHECK(!count && crust_script_view_location(view, &h->location));
    h->drops++;
    return true;
}

static CrustScriptModule *compile(const char *source, const char *interface)
{
    CrustScriptError e;
    CrustScriptModule *m = crust_script_compile(source, strlen(source), 4096, interface, &e);
    if (!m)
        fprintf(stderr, "%s at %zu: %s\n", e.in_interface ? "interface" : "script", e.offset,
                e.message);
    CHECK(m);
    return m;
}

static CrustScript *pad(CrustScriptModule *m, Host *h, Flight *f)
{
    CrustScriptBinding bindings[] = {
        {"drop", drop, h}, {"tick", subscribe, h}, {"reg", subscribe, h}};
    CrustScriptInput layout;
    CrustScript *s;
    size_t end = crust_script_data_start(m);
    CHECK(crust_script_input(m, "flight", &layout));
    CHECK(layout.alignment == 8 && layout.size == sizeof(*f) && layout.offset % 8 == 0);
    h->input = layout.offset;
    CHECK(!crust_script_input(m, "state", &layout));
    CHECK(end >= h->input + sizeof(*f) + 4 + 32 && end % 8 == 0);
    CHECK(!crust_script_create(m, end - 1, 4, bindings, 3, NULL));
    s = crust_script_create(m, end, 4, bindings, 3, NULL);
    CHECK(s && !crust_script_write(s, h->input - 1, f, sizeof(*f)));
    CHECK(crust_script_write(s, h->input, f, sizeof(*f)));
    CHECK(crust_script_start(s, "counter", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_resume(s, NULL) == CRUST_SCRIPT_INVALID);
    return s;
}

static bool pause_here(void *user)
{
    (void)user;
    return true;
}

static void initialize(CrustScript *s, Host *h)
{
    CrustScriptResult r;
    size_t i;
    CHECK(crust_script_set_poll(s, pause_here, NULL));
    CHECK(crust_script_initialize(s, &r) == CRUST_SCRIPT_YIELDED);
    CHECK(!r.in_interface && r.offset == site(guest, "var state"));
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_start(s, "counter", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    for (i = 0; i < 2; ++i) {
        CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_YIELDED);
        CHECK(!r.in_interface && r.offset == site(guest, "while") && !h->handler);
    }
    CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_YIELDED);
    CHECK(!r.in_interface && r.offset == site(guest, "onEvent(") + strlen("onEvent"));
    CHECK(!h->location.in_interface && h->location.offset == r.offset && h->handler && !h->tick);
    CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_YIELDED);
    CHECK(!r.in_interface && r.offset == site(guest, "eachNthTick(") + strlen("eachNthTick"));
    CHECK(h->tick && h->tick != h->handler);
    CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_DONE && !r.value);
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_set_poll(s, NULL, NULL));
}

static uint64_t query(CrustScript *s, const char *name)
{
    CrustScriptResult r;
    CHECK(crust_script_start(s, name, NULL, 0, &r) == CRUST_SCRIPT_DONE);
    return r.value;
}

static void controllers(void)
{
    CrustScriptModule *m = compile(guest, api);
    Host a = {0}, b = {0}, retry = {0};
    Flight f = {4, 16.5, 0, 1};
    CrustScriptInput event;
    CrustScriptResult r;
    CrustScript *s = pad(m, &a, &f);
    CrustScript *t = pad(m, &b, &f);
    uint32_t kind = 7;
    uint64_t bad = 0;
    CHECK(crust_script_has_initializer(m) && crust_script_input(m, "event", &event));
    CHECK(event.size == sizeof(kind) && event.alignment == 4);
    initialize(s, &a);
    CHECK(crust_script_initialize(t, NULL) == CRUST_SCRIPT_DONE && b.handler && b.tick);
    CHECK(query(s, "layout") == offsetof(Flight, altitude));
    CHECK(crust_script_write(s, event.offset, &kind, sizeof(kind)));
    crust_script_interrupt(s);
    CHECK(crust_script_start(s, "dispatch", &a.handler, 1, &r) == CRUST_SCRIPT_YIELDED);
    CHECK(r.in_interface && r.offset == site(api, "fn dispatch"));
    CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_DONE && a.drops == 1 && !b.drops);
    CHECK(a.location.in_interface &&
          a.location.offset == site(api, "dropBoosters(") + strlen("dropBoosters"));
    CHECK(query(s, "counter") == 5 && query(t, "counter") == 4);
    f.altitude = 16.5f;
    CHECK(crust_script_write(s, a.input, &f, sizeof(f)));
    CHECK(crust_script_start(s, "dispatch", &a.tick, 1, NULL) == CRUST_SCRIPT_DONE);
    CHECK(query(s, "counter") == 50 && query(t, "counter") == 4);
    CHECK(crust_script_start(s, "overwrite", NULL, 0, &r) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_read(s, a.input, &f, sizeof(f)) && f.step == 99);
    CHECK(crust_script_read(t, b.input, &f, sizeof(f)) && f.step == 4);
    CHECK(crust_script_start(t, "dispatch", &bad, 1, &r) == CRUST_SCRIPT_TRAPPED);
    CHECK(r.in_interface && r.offset == site(api, "cb();") + 2);
    CHECK(crust_script_destroy(s) && crust_script_destroy(t));
    s = pad(m, &retry, &f);
    CHECK(crust_script_release(m));
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_DONE && retry.handler);
    CHECK(query(s, "counter") == 4 && crust_script_destroy(s));
}

static void failed_init(void)
{
    const char source[] = "fn f()->unit {} onEvent(7u32,f); onEvent(7u32,f);";
    CrustScriptModule *m = compile(source, api);
    Host h = {0};
    CrustScriptBinding b[] = {{"reg", subscribe, &h}, {"tick", subscribe, &h}, {"drop", drop, &h}};
    CrustScript *s = crust_script_create(m, 512, 2, b, 3, NULL);
    CrustScriptResult r;
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_initialize(s, &r) == CRUST_SCRIPT_TRAPPED && h.handler);
    CHECK(!r.in_interface && r.offset == site(source, "; onEvent(") + strlen("; onEvent"));
    CHECK(!strcmp(r.reason, "host operation failed"));
    CHECK(crust_script_start(s, "f", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_resume(s, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_destroy(s));
}

static void imported_handler(void)
{
    const char source[] = "onEvent(BOOSTERS_EMPTY,dropBoosters);";
    CrustScriptModule *m = compile(source, api);
    Host h = {0};
    CrustScriptBinding b[] = {{"reg", subscribe, &h}, {"tick", subscribe, &h}, {"drop", drop, &h}};
    CrustScript *s = crust_script_create(m, 512, 2, b, 3, NULL);
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_DONE && h.handler);
    CHECK(crust_script_start(s, "dispatch", &h.handler, 1, NULL) == CRUST_SCRIPT_DONE);
    CHECK(h.drops == 1 && h.location.in_interface && h.location.offset == site(api, "cb();") + 2);
    CHECK(crust_script_destroy(s));
}

static void backward_edges(void)
{
    const char source[] = "var i:usize=0usize; while i<1usize {i=i+1usize; continue;};"
                          "{label again; i=i+1usize; if i<3usize {goto again;}};";
    CrustScriptModule *m = compile(source, NULL);
    CrustScript *s = crust_script_create(m, 16, 1, NULL, 0, NULL);
    CrustScriptResult r;
    CHECK(s && crust_script_release(m) && crust_script_set_poll(s, pause_here, NULL));
    CHECK(crust_script_initialize(s, &r) == CRUST_SCRIPT_YIELDED && r.offset == 0);
    CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_YIELDED &&
          r.offset == site(source, "continue"));
    CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_YIELDED && r.offset == site(source, "goto"));
    CHECK(crust_script_resume(s, &r) == CRUST_SCRIPT_DONE && crust_script_destroy(s));
}

static void lookup(void)
{
    const char interface[] = "fn z()->u64{return 1001u64;}"
                             "fn a()->u64{return 1002u64;}"
                             "fn middle()->u64{return 1003u64;}";
    char source[16384], name[16];
    size_t i, n = 0;
    uint64_t arg = 0;
    CrustScriptModule *m;
    CrustScript *s;
    for (i = 257; i > 0; --i) {
        int bytes =
            snprintf(source + n, sizeof(source) - n, "fn func%zu()->u64{return %zuu64;}", i, i);
        CHECK(bytes > 0 && (size_t)bytes < sizeof(source) - n);
        n += (size_t)bytes;
    }
    m = compile(source, interface);
    s = crust_script_create(m, 8, 1, NULL, 0, NULL);
    CHECK(s && crust_script_release(m));
    /* At most two comparisons for three interface names and nine for 257 script names. */
    comparisons = 0;
    CHECK(query(s, "middle") == 1003 && comparisons > 0 && comparisons <= 2);
    comparisons = 0;
    CHECK(query(s, "a") == 1002 && comparisons <= 2);
    comparisons = 0;
    CHECK(query(s, "z") == 1001 && comparisons <= 2);
    comparisons = 0;
    CHECK(crust_script_start(s, "func", NULL, 0, NULL) == CRUST_SCRIPT_INVALID &&
          comparisons <= 11);
    CHECK(crust_script_start(s, "func1", &arg, 1, NULL) == CRUST_SCRIPT_INVALID);
    for (i = 1; i <= 257; ++i) {
        int bytes = snprintf(name, sizeof(name), "func%zu", i);
        CHECK(bytes > 0 && (size_t)bytes < sizeof(name));
        comparisons = 0;
        CHECK(query(s, name) == i && comparisons <= 11);
    }
    CHECK(crust_script_destroy(s));
}

static void roots(void)
{
    const char root[] = "  var n:u64=uninit; {var x:u64=n; if x!=0u64 {trap;}};";
    CrustScriptModule *m = compile(root, NULL);
    CrustScript *s = crust_script_create(m, 16, 1, NULL, 0, NULL);
    CrustScript *t = crust_script_create(m, 4096, 1, NULL, 0, NULL);
    CrustScriptResult r;
    CHECK(s && t && crust_script_release(m));
    CHECK(crust_script_initialize(s, &r) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_start(s, "missing", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_initialize(t, &r) == CRUST_SCRIPT_TRAPPED && r.offset == 2);
    CHECK(!strcmp(r.reason, "script stack exhausted"));
    CHECK(crust_script_destroy(s) && crust_script_destroy(t));
    m = compile("fn f()->u64 {return 1u64;}", NULL);
    CHECK(!crust_script_has_initializer(m));
    s = crust_script_create(m, 8, 1, NULL, 0, NULL);
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_INVALID && query(s, "f") == 1);
    CHECK(crust_script_destroy(s));
}

static void array_counts(void)
{
    const char source[] = "const ids:[u32;_]={7u32,9u32,};const n:usize=countof(ids);"
                          "var globals:[usize;_]={n,3usize,4usize};"
                          "fn size()->usize{var scratch:[u8;7]=uninit;"
                          "return countof(globals)+countof(scratch)+globals[0usize];}";
    CrustScriptModule *m = compile(source, NULL);
    CrustScript *s = crust_script_create(m, crust_script_data_start(m), 2, NULL, 0, NULL);
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_DONE);
    CHECK(query(s, "size") == 12 && crust_script_destroy(s));
}

static void order(void)
{
    const char source[] = "fn first()->u64 {return later;}"
                          "var before:u64=first(); var later:u64=2u64;"
                          "later=later+3u64; var after:u64=first();"
                          "fn read()->u64 {return before+after;}";
    CrustScriptModule *m = compile(source, NULL);
    CrustScript *s = crust_script_create(m, crust_script_data_start(m), 2, NULL, 0, NULL);
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_DONE);
    CHECK(query(s, "read") == 5 && crust_script_destroy(s));
}

static void reject(const char *source, const char *interface, bool trusted)
{
    CrustScriptError e;
    CHECK(!crust_script_compile(source, strlen(source), 4096, interface, &e));
    CHECK(e.message[0] && e.in_interface == trusted);
}

int main(void)
{
    controllers();
    lookup();
    roots();
    order();
    array_counts();
    failed_init();
    imported_handler();
    backward_edges();
    reject("flight.step=1u64;", api, false);
    reject("fn f()->unit {event=0u32;}", api, false);
    reject("var event:u32=uninit;", api, false);
    reject("fn dispatch()->unit {}", api, false);
    reject("fn f(x:u32)->unit {} onEvent(1u32,f);", api, false);
    reject("var n:usize=later; var later:usize=1usize;", NULL, false);
    reject("var a:[u8;4096]=uninit;", NULL, false);
    reject("return 1i32;", NULL, false);
    reject("if true {return 1i32;};", NULL, false);
    reject("fn f()->unit {}", "var item:u32=0u32;", true);
    reject("fn f()->unit {}", "var item:[u8;4096]=uninit;", true);
    reject("fn f()->unit {}", "fn helper()->unit {f();}", true);
    puts("script: instance globals, typed dispatch, host inputs and initialization passed");
    return 0;
}
