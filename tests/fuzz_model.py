# SPDX-License-Identifier: Apache-2.0
"""Generate typed, terminating programs and compute their expected observations."""

import operator
import random
from dataclasses import dataclass

from run import TYPES, wrapped

KINDS = tuple(name for name in TYPES if not name.endswith("size"))
BINARY = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "&": operator.and_,
    "|": operator.or_,
    "^": operator.xor,
    "<<": operator.lshift,
    ">>": operator.rshift,
}
COMPARE = {"<": operator.lt, "==": operator.eq, ">=": operator.ge, "!=": operator.ne}
HEADER = "// SPDX-License-Identifier: Apache-2.0\n"
MAIN = "fn main(argc:i32,argv:**u8)->i32"


class Choices:
    """Named choices let a reduction delete a subtree without shifting later choices."""

    def __init__(self, seed, replay=None):
        self.random = random.Random(seed)
        self.replay = replay
        self.values = {}
        self.features = set()

    def draw(self, key, limit):
        if self.replay is None:
            value = self.random.randrange(limit)
        else:
            value = self.replay.get(key, 0) % limit
        if value:
            self.values[key] = value
        return value

    def pick(self, key, options):
        return options[self.draw(key, len(options))]

    def number(self, path, kind):
        bits, signed = TYPES[kind]
        value = self.draw(path + ".value", 1 << bits)
        return wrapped(
            self.pick(
                path, (0, 1, -1, 1 << (bits - 1), (1 << (bits - 1)) - 1, value, value, value, value)
            ),
            bits,
            signed,
        )


@dataclass(frozen=True)
class Expr:
    kind: str
    op: str
    args: tuple

    def source(self):
        if self.op == "name":
            return self.args[0]
        if self.op == "literal":
            return f"({self.args[0]}{self.kind})"
        left = self.args[0].source()
        if self.op == "as":
            return f"({left} as {self.kind})"
        if len(self.args) == 1:
            return f"({self.op}({left}))"
        return f"({left} {self.op} {self.args[1].source()})"

    def evaluate(self, env):
        if self.op == "name":
            return env[self.args[0]]
        if self.op == "literal":
            return self.args[0]
        a = self.args[0].evaluate(env)
        if self.op == "&&":
            return a and self.args[1].evaluate(env)
        if self.op == "||":
            return a or self.args[1].evaluate(env)
        if len(self.args) == 1:
            value = {"~": ~a, "-": -a, "as": a}[self.op]
        else:
            b = self.args[1].evaluate(env)
            if self.op in COMPARE:
                return COMPARE[self.op](a, b)
            if self.op in ("/", "%"):
                q = abs(a) // abs(b) * (-1 if (a < 0) != (b < 0) else 1)
                value = q if self.op == "/" else a - q * b
            else:
                value = BINARY[self.op](a, b)
        return wrapped(value, *TYPES[self.kind])


def expression(c, path, kind, depth, scope):
    names = tuple(name for name, t in scope.items() if t == kind)
    ops = ("name", "literal") if names else ("literal",)
    if depth:
        ops += (*BINARY, "/", "%", "as", "~", "neg")
    op = c.pick(path, ops)
    c.features.add(f"{kind}:{op}")
    if op == "name":
        return Expr(kind, op, (c.pick(path + ".var", names),))
    if op == "literal":
        return Expr(kind, op, (c.number(path + ".num", kind),))
    src = c.pick(path + ".from", KINDS) if op == "as" else kind
    left = expression(c, path + ".l", src, depth - 1, scope)
    c.features.add(f"{op}/{left.op}")
    if op in ("as", "~", "neg"):
        return Expr(kind, "-" if op == "neg" else op, (left,))
    if op in ("<<", ">>"):
        right = Expr(kind, "literal", (c.draw(path + ".shift", TYPES[kind][0]),))
    elif op in ("/", "%"):
        # A nonzero positive divisor also excludes signed minimum divided by -1.
        right = Expr(kind, "literal", (1 + c.draw(path + ".div", 31),))
    else:
        right = expression(c, path + ".r", kind, depth - 1, scope)
    return Expr(kind, op, (left, right))


def predicate(c, key, kind, scope):
    return Expr(
        "bool",
        c.pick(key, tuple(COMPARE)),
        tuple(expression(c, key + suffix, kind, 1, scope) for suffix in (".a", ".b")),
    )


@dataclass(frozen=True)
class Local:
    name: str
    init: Expr
    update: Expr | None
    condition: Expr | None
    iterations: int

    def execute(self, env):
        env[self.name] = self.init.evaluate(env)
        if self.update and (not self.condition or self.condition.evaluate(env)):
            for _ in range(self.iterations):
                env[self.name] = self.update.evaluate(env)

    def source(self):
        text = f"var {self.name}:{self.init.kind}={self.init.source()};"
        if not self.update:
            return text
        statement = f"{self.name}={self.update.source()};"
        if self.iterations > 1:
            i = f"counter_{self.name}"
            statement = (
                f"var {i}:usize=0usize; while {i}<{self.iterations}usize{{"
                f"{statement}{i}={i}+1usize;}}"
            )
        if self.condition:
            statement = f"if {self.condition.source()}{{{statement}}}"
        return text + "\n" + statement


def local(c, name, kind, scope):
    t = c.pick(name + ".type", (kind, kind, *KINDS))
    init = expression(c, name + ".init", t, 2, scope)
    scope[name] = t
    if not c.draw(name + ".mutate", 3):
        return Local(name, init, None, None, 0)
    condition = predicate(c, name + ".when", t, scope) if c.draw(name + ".guard", 2) else None
    iterations = 1 + c.draw(name + ".count", 4)
    update = expression(c, name + ".update", t, 2, scope)
    c.features.add(f"update/{t}/{bool(condition)}/{iterations}")
    return Local(name, init, update, condition, iterations)


@dataclass
class Program:
    kind: str
    locals: list[Local]
    test: Expr
    yes: Expr
    no: Expr
    steps: int
    inputs: list[tuple[int, int]]
    place: str
    indirect: bool
    nested: bool
    zero_offset: bool

    def expected(self, a, b):
        cells = [a, b]
        for i in range(self.steps):
            index = i % 2
            env = {"a": cells[index], "b": cells[1 - index]}
            for binding in self.locals:
                binding.execute(env)
            branch = self.yes if self.test.evaluate(env) else self.no
            cells[index] = branch.evaluate(env)
        return cells

    def mix(self, alternate):
        t = self.kind
        lines = [f"fn mix(a:{t},b:{t})->{t}{{"]
        lines.extend(binding.source() for binding in self.locals)
        test, yes, no = self.test.source(), self.yes, self.no
        if alternate:
            test, yes, no = f"!({test})", no, yes
        lines.extend([f"if {test} {{return {yes.source()};}}", f"return {no.source()};", "}"])
        return "\n".join(lines)

    def source(self, expected, alternate=False):
        t = self.kind
        parts = [HEADER, self.mix(alternate)]
        call = "op" if self.indirect else "mix"
        fields = f"v:{t};tag:u8;" if self.zero_offset else f"tag:u8;v:{t};"
        parts.append(f"record Cell {{{fields}}}")
        if self.nested:
            parts.append("record Box {index:u32; cell:Cell;}")
        item = "Box" if self.nested else "Cell"
        field = "cell.v" if self.nested else "v"
        values = []
        for i, name in enumerate(("a", "b")):
            value = f"make Cell{{tag:{i}u8,v:{name}}}"
            if self.nested:
                value = f"make Box{{index:{i}u32,cell:{value}}}"
            values.append(value)
        if self.place == "select":
            parts.append(
                f"fn select(p:*{item},cursor:*usize)->*{item}{{"
                "var old:usize=*cursor; *cursor=old+1usize; return &p[old%2usize];}"
            )
        parts.extend(
            [
                f"fn trial(a:{t},b:{t},op:fn({t},{t})->{t},x:{t},y:{t})->bool{{",
                f"var arr:[{item};{'2' if alternate else '_'}]="
                + (f"make [{item};2]" if alternate else "")
                + "{"
                + ",".join(values)
                + "};",
                "var i:usize=0usize;",
                f"while i < {self.steps}usize {{",
                "var j:usize=i%" + ("2usize;" if alternate else "countof(arr);"),
            ]
        )
        dest = f"arr[j].{field}"
        other = f"arr[1usize-j].{field}"
        if self.place == "select":
            dest = f"select(&arr[0usize],&i)->{field}"
            # The right operand must observe the increment performed by the destination.
            other = f"arr[i%2usize].{field}"
        elif self.place == "pointer":
            parts.append(f"var p:*{item}=&arr[j];")
            dest = f"p->{field}"
        elif self.place == "copy":
            parts.append(f"var copy:{item}=arr[j];")
            dest = f"copy.{field}"
        parts.append(f"{dest}={call}(arr[j].{field},{other});")
        if self.place == "copy":
            parts.append("arr[j]=copy;")
        if self.place != "select":
            parts.append("i=i+1usize;")
        tag = "cell.tag" if self.nested else "tag"
        parts.extend(
            [
                "}",
                f"return arr[0usize].{field}==x && arr[1usize].{field}==y && "
                f"arr[0usize].{tag}==0u8 && arr[1usize].{tag}==1u8 && "
                f"i=={self.steps}usize;",
                "}",
                "fn probe()->i32{",
            ]
        )
        for n, ((a, b), (x, y)) in enumerate(zip(self.inputs, expected, strict=True), 1):
            parts.append(f"if !trial({a}{t},{b}{t},mix,{x}{t},{y}{t}){{return {n}i32;}}")
        parts.extend(["return 0i32;}", MAIN + "{return probe();}"])
        return "\n".join(parts) + "\n"


def generate(c):
    kind = c.pick("type", KINDS)
    scope = {"a": kind, "b": kind}
    locals_ = [local(c, f"v{i}", kind, scope) for i in range(c.draw("locals", 5))]
    cond = predicate(c, "cond", kind, scope)
    if c.draw("short", 2):
        cond = Expr(
            "bool", c.pick("logic", ("&&", "||")), (cond, predicate(c, "more", kind, scope))
        )
    yes = expression(c, "yes", kind, 3, scope)
    no = expression(c, "no", kind, 3, scope)
    place = c.pick("place", ("index", "pointer", "copy", "select"))
    indirect = bool(c.draw("indirect", 2))
    nested = bool(c.draw("nested", 2))
    zero_offset = bool(c.draw("offset", 2))
    c.features.add(f"{kind}/{place}/{indirect}/{nested}/{zero_offset}/{cond.op}")
    inputs = [
        (c.number(f"a{i}", kind), c.number(f"b{i}", kind)) for i in range(1 + c.draw("inputs", 6))
    ]
    return Program(
        kind,
        locals_,
        cond,
        yes,
        no,
        1 + c.draw("steps", 6),
        inputs,
        place,
        indirect,
        nested,
        zero_offset,
    )


def variants(program, choices, expected):
    """Emit positive controls and single-error inputs from one typed program."""
    t = program.kind
    a, b = program.inputs[0]
    valid = program.source(expected)
    bad, diagnostic = choices.pick(
        "reject",
        (
            ("true", "type mismatch"),
            ("missing", "unknown name"),
            ("1i32+", "expected an expression"),
        ),
    )
    bits = TYPES[t][0]
    op, rhs = choices.pick("trap", (("/", 0), ("%", 0), ("<<", bits), (">>", bits)))
    trapped = (
        HEADER
        + program.mix(False)
        + "\n"
        + MAIN
        + f"{{mix({a}{t},{b}{t}) {op} {rhs}{t};return 0i32;}}\n"
    )
    owned = (
        HEADER
        + program.mix(False)
        + f"""
fn update(dst:mut {t},src:mut {t})->unit{{dst=mix(dst,src);}}
{MAIN}{{var a:{t}={a}{t};var b:{t}={b}{t};update(mut a,mut b);return 0i32;}}
"""
    )
    # This text can have any parse result. Only the two readers consume it.
    start = choices.draw("edit.start", len(valid))
    stop = start + 1 + choices.draw("edit.size", min(12, len(valid) - start))
    token = choices.pick("edit.token", ("", "/*", "(", "]", "_", "0i8", "fn", '"', "\0"))
    return {
        "base": (valid, ""),
        "alternate": (program.source(expected, True), ""),
        "edited": (valid[:start] + token + valid[stop:], ""),
        "reject": (valid + "fn bad()->i32{return " + bad + ";}\n", diagnostic),
        "trap": (trapped, "invalid integer operation"),
        "owned": (owned, ""),
        "conflict": (
            owned.replace("mut a,mut b", "mut a,mut a"),
            "access conflicts with an active payload loan",
        ),
    }
