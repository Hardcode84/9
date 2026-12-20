/* SPDX-License-Identifier: Apache-2.0 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct Use Use;
typedef struct Phi Phi;
struct Use {
    Use *prev, *next;
    Phi *stmt;
    size_t *slot;
    size_t value, location;
};
struct Phi {
    size_t count, capacity;
    Use args[];
};
typedef struct {
    Use head;
    Phi *defs[3];
} Graph;

static void detach(Use *u)
{
    u->prev->next = u->next;
    u->next->prev = u->prev;
    u->prev = u->next = u;
}

static void insert(Use *at, Use *u)
{
    u->prev = at;
    u->next = at->next;
    u->next->prev = u;
    at->next = u;
}

static void relocate(Use *to, Use *from, Phi *phi)
{
    to->stmt = phi;
    to->slot = &to->value;
    to->value = from->value;
    to->location = from->location;
    if (to->value) {
        to->prev = from->prev;
        to->next = from->next;
        to->prev->next = to;
        to->next->prev = to;
    } else {
        to->prev = to->next = to;
    }
}

static int append(Graph *g, size_t id, size_t location)
{
    if (id >= 3)
        abort();
    Phi *p = g->defs[id];
    if (!p || p->count == p->capacity) {
        if (p && p->capacity > (SIZE_MAX - sizeof(Phi)) / sizeof(Use) / 2)
            return 0;
        size_t capacity = p ? p->capacity * 2 : 2;
        Phi *q = malloc(sizeof(*q) + capacity * sizeof(Use));
        if (!q)
            return 0;
        q->count = p ? p->count : 0;
        q->capacity = capacity;
        for (size_t i = 0; i < q->count; ++i)
            relocate(&q->args[i], &p->args[i], q);
        g->defs[id] = q;
        if (p)
            free(p);
        p = q;
    }
    Use *u = &p->args[p->count++];
    u->stmt = p;
    u->slot = &u->value;
    u->value = 1;
    u->location = location;
    insert(&g->head, u);
    return 1;
}

static void remove_arg(Phi *p, size_t i)
{
    if (!p || i >= p->count)
        abort();
    detach(&p->args[i]);
    if (i != --p->count)
        relocate(&p->args[i], &p->args[p->count], p);
}

static void dump(Graph *g, int print)
{
    size_t live = 0;
    for (size_t id = 0; id < 3; ++id) {
        Phi *p = g->defs[id];
        if (!p)
            continue;
        if (print)
            putchar('A' + (int)id);
        for (size_t i = 0; i < p->count; ++i) {
            Use *u = &p->args[i];
            if (u->stmt != p || u->slot != &u->value)
                abort();
            if (u->value) {
                ++live;
                if (u->prev->next != u || u->next->prev != u)
                    abort();
            } else if (u->prev != u || u->next != u)
                abort();
            if (print) {
                putchar('0' + (int)u->location);
                putchar(u->value ? 'x' : '0');
            }
        }
    }
    for (Use *u = g->head.next; u != &g->head; u = u->next) {
        if (!live || !u->stmt || !*u->slot)
            abort();
        --live;
    }
    if (live || g->head.prev->next != &g->head || g->head.next->prev != &g->head)
        abort();
    if (print)
        putchar('\n');
}

static Use *group(Use *first)
{
    Use *last = first;
    Phi *p = first->stmt;
    if (!p || !first->value)
        abort();
    for (size_t i = 0; i < p->count; ++i) {
        Use *u = &p->args[i];
        if (u != first && *u->slot) {
            if (last->next != u) {
                detach(u);
                insert(last, u);
            }
            last = u;
        }
    }
    return last;
}

static void rewrite(Graph *g, int stop, int print)
{
    Use marker = {0};
    marker.next = marker.prev = &marker;
    Use *u = g->head.next;
    while (u->stmt) {
        Use *last = group(u);
        detach(&marker);
        insert(last, &marker);
        if (print)
            putchar('[');
        while (u != &marker) {
            if (!u->stmt)
                abort();
            Use *next = u->next;
            if (print)
                putchar('0' + (int)u->location);
            detach(u);
            *u->slot = 0;
            if (stop) {
                if (print)
                    putchar('!');
                detach(&marker);
                return;
            }
            u = next;
        }
        if (print)
            putchar(']');
        u = marker.next;
    }
    detach(&marker);
}

static int run(int print)
{
    Graph g = {0};
    g.head.prev = g.head.next = &g.head;
    int status = 1;
    if (!append(&g, 0, 1) || !append(&g, 1, 2) || !append(&g, 0, 3) || !append(&g, 1, 4))
        goto end;
    if (!g.defs[0] || g.defs[0]->count <= 1)
        abort();
    const size_t *cache = &g.defs[0]->args[1].location;
    if (*cache != 3)
        abort();
    cache = NULL;
    if (!append(&g, 0, 5))
        goto end;
    dump(&g, print);
    remove_arg(g.defs[0], 1);
    dump(&g, print);
    rewrite(&g, 1, print);
    dump(&g, print);
    if (!append(&g, 2, 6))
        goto end;
    rewrite(&g, 0, print);
    dump(&g, print);
    status = 0;
end:
    while (g.head.next != &g.head)
        detach(g.head.next);
    for (size_t id = 0; id < 3; ++id)
        if (g.defs[id])
            free(g.defs[id]);
    return status;
}

int main(int argc, char **argv)
{
    (void)argv;
    size_t count = argc > 1 ? 100000 : 1;
    for (size_t i = 0; i < count; ++i)
        if (run(argc == 1))
            return 1;
    return 0;
}
