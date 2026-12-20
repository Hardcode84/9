/* SPDX-License-Identifier: Apache-2.0 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct Value Value;
typedef struct Use Use;
typedef struct Hook Hook;
typedef struct {
    Value *first;
} Block;
typedef struct {
    Block blocks[2];
    bool print;
} Body;
typedef struct {
    Hook *hook;
    Value *old, *replacement;
} Notice;
struct Hook {
    Hook *next, **prev;
    Value *subject;
    void (*callback)(Notice *, bool);
};
struct Use {
    Value *value;
    Use *next, **prev;
    Value *parent;
};
struct Value {
    Value *next, **prev;
    Block *parent;
    Use *users, *ops;
    Hook *hooks;
    size_t count;
    int name;
};

static void unlink_hook(Hook *h)
{
    if (!h->prev)
        return;
    *h->prev = h->next;
    if (h->next)
        h->next->prev = h->prev;
    h->next = NULL;
    h->prev = NULL;
    h->subject = NULL;
}

static void link_hook(Hook **slot, Hook *h, Value *v)
{
    h->next = *slot;
    if (h->next)
        h->next->prev = &h->next;
    h->prev = slot;
    *slot = h;
    h->subject = v;
}

static void notify(Value *old, Value *replacement, bool print)
{
    Hook marker = {0};
    for (Hook *h = old->hooks; h; h = marker.next) {
        unlink_hook(&marker);
        link_hook(&h->next, &marker, old);
        Notice event = {h, old, replacement};
        h->callback(&event, print);
        if (!replacement && h->subject)
            abort();
    }
    unlink_hook(&marker);
}

static size_t uses(Value *v)
{
    size_t count = 0;
    for (Use *u = v->users; u; u = u->next)
        ++count;
    return count;
}

static void check_event(Notice *e)
{
    if (e->hook->subject != e->old)
        abort();
    if (e->replacement) {
        if (e->old->name != 'A' || e->replacement->name != 'C' || uses(e->old) != 2)
            abort();
    } else if (uses(e->old))
        abort();
}

static void once(Notice *e, bool print)
{
    check_event(e);
    unlink_hook(e->hook);
    if (print)
        putchar('U');
}

static void follow(Notice *e, bool print)
{
    check_event(e);
    unlink_hook(e->hook);
    if (e->replacement) {
        link_hook(&e->replacement->hooks, e->hook, e->replacement);
        if (print)
            putchar('F');
    } else {
        if (e->old->name != 'C')
            abort();
        if (print)
            putchar('T');
    }
}

static void stay(Notice *e, bool print)
{
    check_event(e);
    if (e->replacement) {
        if (print)
            putchar('S');
    } else {
        if (e->old->name != 'A')
            abort();
        unlink_hook(e->hook);
        if (print)
            putchar('D');
    }
}

static void bind(Use *u, Value *v)
{
    u->value = v;
    u->next = v->users;
    if (u->next)
        u->next->prev = &u->next;
    u->prev = &v->users;
    v->users = u;
}

static void detach(Use *u)
{
    *u->prev = u->next;
    if (u->next)
        u->next->prev = u->prev;
    u->value = NULL;
    u->next = NULL;
    u->prev = NULL;
}

static bool append(Value *user, Value *v)
{
    size_t n = user->count;
    if (n >= SIZE_MAX / sizeof(Use))
        return false;
    Use *ops = malloc((n + 1) * sizeof(Use));
    if (!ops)
        return false;
    for (size_t i = 0; i < n; ++i) {
        Use *u = &ops[i];
        *u = user->ops[i];
        *u->prev = u;
        if (u->next)
            u->next->prev = &u->next;
    }
    if (user->ops)
        free(user->ops);
    user->ops = ops;
    user->count = n + 1;
    ops[n].parent = user;
    bind(&ops[n], v);
    return true;
}

static void push(Block *block, Value *v)
{
    v->parent = block;
    v->next = block->first;
    if (v->next)
        v->next->prev = &v->next;
    v->prev = &block->first;
    block->first = v;
}

static void unlink_value(Value *v)
{
    *v->prev = v->next;
    if (v->next)
        v->next->prev = v->prev;
}

static Value *insert(Block *block, int name)
{
    Value *v = malloc(sizeof(Value));
    if (v) {
        *v = (Value){.name = name};
        push(block, v);
    }
    return v;
}

static void disconnect(Value *v)
{
    for (size_t i = 0; i < v->count; ++i)
        detach(&v->ops[i]);
    v->count = 0;
}

static void erase(Value *v, bool print)
{
    if (v->users)
        abort();
    unlink_value(v);
    disconnect(v);
    if (v->hooks)
        notify(v, NULL, print);
    if (v->hooks)
        abort();
    if (v->ops)
        free(v->ops);
    free(v);
}

static void destroy(Body *body)
{
    for (size_t b = 0; b < 2; ++b)
        for (Value *v = body->blocks[b].first; v; v = v->next)
            disconnect(v);
    for (size_t b = 0; b < 2; ++b)
        while (body->blocks[b].first)
            erase(body->blocks[b].first, body->print);
}

static void replace(Value *old, Value *replacement, bool print)
{
    if (old == replacement)
        abort();
    if (old->hooks)
        notify(old, replacement, print);
    while (old->users) {
        Use *u = old->users;
        detach(u);
        bind(u, replacement);
    }
    erase(old, print);
}

static void dump(Body *body)
{
    for (size_t b = 0; b < 2; ++b) {
        Block *block = &body->blocks[b];
        if (body->print && b)
            putchar('|');
        for (Value *v = block->first; v; v = v->next) {
            if (v->parent != block || *v->prev != v)
                abort();
            if (body->print) {
                putchar(v->name);
                putchar('(');
            }
            for (size_t i = 0; i < v->count; ++i) {
                Use *u = &v->ops[i];
                if (u->parent != v || *u->prev != u)
                    abort();
                if (body->print)
                    putchar(u->value->name);
            }
            if (body->print)
                putchar(')');
        }
    }
}

static int run(bool print)
{
    Body body = {.print = print};
    Block *left = &body.blocks[0], *right = &body.blocks[1];
    Hook a = {.callback = stay}, b = {.callback = once}, c = {.callback = follow};
    int status = 1;
    Value *old = insert(left, 'A');
    if (!old)
        goto done;
    Value *user = insert(right, 'B');
    if (!user || !append(user, old))
        goto done;
    Value *replacement = insert(left, 'C');
    if (!replacement || !append(replacement, user) || !append(user, old) ||
        !append(user, replacement))
        goto done;
    if (user->ops[0].value != old || old->users != &user->ops[1] ||
        old->users->next != &user->ops[0])
        abort();
    link_hook(&old->hooks, &a, old);
    link_hook(&old->hooks, &b, old);
    link_hook(&old->hooks, &c, old);
    replace(old, replacement, print);
    if (left->first != replacement || a.subject || b.subject || c.subject != replacement)
        abort();
    unlink_value(user);
    push(left, user);
    if (!insert(right, 'D'))
        goto done;
    if (uses(replacement) != 3 || uses(user) != 1)
        abort();
    dump(&body);
    status = 0;
done:
    destroy(&body);
    if (a.subject || b.subject || c.subject)
        abort();
    if (print && !status)
        putchar('\n');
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
