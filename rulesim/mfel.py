"""Reference parser/evaluator for the challenge's MFEL subset (instructor use).

Grammar (lowest to highest precedence):
  expr      := or
  or        := and ( '||' and )*
  and       := equality ( '&&' equality )*
  equality  := relational ( ('=='|'!='|'==='|'!=='|'=') relational )*
  relational:= concat ( ('<'|'<='|'>'|'>=') concat )*
  concat    := additive ( '&' additive )*
  additive  := mult ( ('+'|'-') mult )*
  mult      := power ( ('*'|'/'|'%') power )*
  power     := unary ( '^' power )?
  unary     := ('!'|'-'|'+') unary | postfix
  postfix   := primary ( '.' IDENT | '[' expr ']' )*
  primary   := NUMBER | STRING | IDENT | IDENT '(' args? ')' | '(' expr ')'
"""
import math
import re

FUNCS_GENERAL = {"IF", "AND", "OR", "NOT", "ABS", "INT", "ROUND", "MAX", "MIN", "IN", "IS_SET",
                 "COUNT", "SUM", "THERE_EXISTS", "FOR_ALL"}
FUNCS_CPQ = {"PROD_COUNT", "PROD_QTY", "PROD_LIST_TOTAL", "PROD_SYSTEM_TOTAL", "PROD_NET_TOTAL", "HAS_PROD",
             "CAT_COUNT", "CAT_QTY", "CAT_LIST_TOTAL", "CAT_SYSTEM_TOTAL", "CAT_NET_TOTAL", "HAS_CAT", "QTY",
             "PROD_IN_CAT"}
ARITY = {"IF": (3, 3), "AND": (1, 99), "OR": (1, 99), "NOT": (1, 1), "ABS": (1, 1), "INT": (1, 1),
         "ROUND": (1, 2), "MAX": (1, 99), "MIN": (1, 99), "IN": (2, 2), "IS_SET": (1, 1), "COUNT": (1, 1),
         "SUM": (1, 2), "THERE_EXISTS": (3, 3), "FOR_ALL": (3, 3), "QTY": (0, 1), "PROD_IN_CAT": (2, 2)}
for f in FUNCS_CPQ - {"QTY", "PROD_IN_CAT"}:
    ARITY[f] = (1, 2)


class MfelError(Exception):
    pass


TOKEN_RE = re.compile(r"""\s*(?:
    (?P<num>\d+(?:\.\d+)?|\.\d+) |
    (?P<str>'(?:[^']|'')*'|"(?:[^"\\]|\\.)*") |
    (?P<id>[A-Za-z_][A-Za-z0-9_]*) |
    (?P<op>===|!==|==|!=|<=|>=|&&|\|\||[-+*/%^&!<>=().,\[\]])
)""", re.X)


def tokenize(s):
    pos, out = 0, []
    s = s.rstrip()
    while pos < len(s):
        m = TOKEN_RE.match(s, pos)
        if not m or m.end() == pos:
            raise MfelError(f"Unexpected character at position {pos}: {s[pos:pos+10]!r}")
        pos = m.end()
        kind = m.lastgroup
        val = m.group(kind)
        if kind == "str":
            if val[0] == "'":
                val = val[1:-1].replace("''", "'")
            else:
                val = bytes(val[1:-1], "utf-8").decode("unicode_escape")
        out.append((kind, val))
    out.append(("eof", None))
    return out


class Parser:
    def __init__(self, text):
        self.t = tokenize(text)
        self.i = 0

    def peek(self):
        return self.t[self.i]

    def take(self, kind=None, val=None):
        k, v = self.t[self.i]
        if (kind and k != kind) or (val is not None and v != val):
            raise MfelError(f"Expected {val or kind}, got {v!r}")
        self.i += 1
        return v

    def at(self, *ops):
        k, v = self.peek()
        return k == "op" and v in ops

    def parse(self):
        e = self.or_()
        if self.peek()[0] != "eof":
            raise MfelError(f"Unexpected token {self.peek()[1]!r}")
        return e

    def binary(self, sub, ops):
        left = sub()
        while self.at(*ops):
            op = self.take()
            left = ("bin", op, left, sub())
        return left

    def or_(self): return self.binary(self.and_, ("||",))
    def and_(self): return self.binary(self.eq, ("&&",))
    def eq(self): return self.binary(self.rel, ("==", "!=", "===", "!==", "="))
    def rel(self): return self.binary(self.cat, ("<", "<=", ">", ">="))
    def cat(self): return self.binary(self.add, ("&",))
    def add(self): return self.binary(self.mul, ("+", "-"))
    def mul(self): return self.binary(self.pow, ("*", "/", "%"))

    def pow(self):
        base = self.unary()
        if self.at("^"):
            self.take()
            return ("bin", "^", base, self.pow())
        return base

    def unary(self):
        if self.at("!", "-", "+"):
            op = self.take()
            return ("un", op, self.unary())
        return self.postfix()

    def postfix(self):
        e = self.primary()
        while self.at(".", "["):
            if self.take() == ".":
                e = ("member", e, self.take("id"))
            else:
                idx = self.or_()
                self.take("op", "]")
                e = ("index", e, idx)
        return e

    def primary(self):
        k, v = self.peek()
        if k == "num":
            self.take()
            return ("num", float(v))
        if k == "str":
            self.take()
            return ("str", v)
        if k == "id":
            self.take()
            if self.at("("):
                self.take()
                args = []
                if not self.at(")"):
                    args.append(self.or_())
                    while self.at(","):
                        self.take()
                        args.append(self.or_())
                self.take("op", ")")
                name = v.upper()
                if name not in FUNCS_GENERAL | FUNCS_CPQ:
                    raise MfelError(f"Unknown function {v}")
                lo, hi = ARITY[name]
                if not lo <= len(args) <= hi:
                    raise MfelError(f"{name} takes {lo}-{hi} arguments, got {len(args)}")
                if name in ("THERE_EXISTS", "FOR_ALL") and args[1][0] != "var":
                    raise MfelError(f"{name}: second argument must be a variable name")
                return ("call", name, args)
            return ("var", v)
        if self.at("("):
            self.take()
            e = self.or_()
            self.take("op", ")")
            return e
        raise MfelError(f"Unexpected token {v!r}")


def parse(text):
    return Parser(text).parse()


def free_vars(node, bound=()):
    """Variables referenced (excluding lambda-bound names)."""
    t = node[0]
    if t == "var":
        return set() if node[1] in bound else {node[1]}
    if t in ("num", "str"):
        return set()
    if t == "bin":
        return free_vars(node[2], bound) | free_vars(node[3], bound)
    if t == "un":
        return free_vars(node[2], bound)
    if t == "member":
        return free_vars(node[1], bound)
    if t == "index":
        return free_vars(node[1], bound) | free_vars(node[2], bound)
    if t == "call":
        if node[1] in ("THERE_EXISTS", "FOR_ALL"):
            var = node[2][1][1]
            return free_vars(node[2][0], bound) | free_vars(node[2][2], bound + (var,))
        out = set()
        for a in node[2]:
            out |= free_vars(a, bound)
        return out
    return set()


def string_args(node, out=None):
    """Collect (function, argindex, literal) for CPQ functions, for referential checks."""
    out = [] if out is None else out
    if node[0] == "call":
        for i, a in enumerate(node[2]):
            if a[0] == "str":
                out.append((node[1], i, a[1]))
            string_args(a, out)
    elif node[0] in ("bin",):
        string_args(node[2], out); string_args(node[3], out)
    elif node[0] in ("un",):
        string_args(node[2], out)
    elif node[0] in ("member", "index"):
        string_args(node[1], out)
    return out


# ---------------------------------------------------------------- evaluation
def truthy(v):
    if isinstance(v, (list, dict)):
        return True
    return not (v == "" or v == 0 or v == "0" or v is None)


def num(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def is_num(v):
    if isinstance(v, (int, float)):
        return True
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


class Env:
    """ctx: dict of variables. cpq: object providing CPQ aggregate functions."""

    def __init__(self, ctx, cpq):
        self.ctx, self.cpq = ctx, cpq


def ev(node, env):
    t = node[0]
    if t == "num":
        return node[1]
    if t == "str":
        return node[1]
    if t == "var":
        if node[1] not in env.ctx:
            raise MfelError(f"Undefined variable {node[1]}")
        return env.ctx[node[1]]
    if t == "member":
        obj = ev(node[1], env)
        return obj.get(node[2], "") if isinstance(obj, dict) else ""
    if t == "index":
        obj = ev(node[1], env)
        i = int(num(ev(node[2], env)))
        return obj[i] if isinstance(obj, list) and 0 <= i < len(obj) else ""
    if t == "un":
        v = ev(node[2], env)
        return {"!": lambda: 0 if truthy(v) else 1, "-": lambda: -num(v), "+": lambda: num(v)}[node[1]]()
    if t == "bin":
        op = node[1]
        if op == "&&":
            return 1 if truthy(ev(node[2], env)) and truthy(ev(node[3], env)) else 0
        if op == "||":
            return 1 if truthy(ev(node[2], env)) or truthy(ev(node[3], env)) else 0
        a, b = ev(node[2], env), ev(node[3], env)
        if op == "&":
            return f"{a}{b}"
        if op in ("+", "-", "*", "/", "%", "^"):
            a, b = num(a), num(b)
            if op == "/" and b == 0:
                return 0
            if op == "+": return a + b
            if op == "-": return a - b
            if op == "*": return a * b
            if op == "/": return a / b if b else 0
            if op == "%": return math.fmod(a, b) if b else 0
            return a ** b
        if op in ("===", "!=="):
            same = type(a) == type(b) and a == b
            return 1 if same == (op == "===") else 0
        if is_num(a) and is_num(b) and not (isinstance(a, str) and isinstance(b, str)):
            a, b = num(a), num(b)
        else:
            a, b = str(a), str(b)
        r = {"==": a == b, "=": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
        return 1 if r else 0
    if t == "call":
        name, args = node[1], node[2]
        if name in ("THERE_EXISTS", "FOR_ALL"):
            arr = ev(args[0], env)
            var = args[1][1]
            arr = arr if isinstance(arr, list) else [arr]
            res = []
            for x in arr:
                sub = Env(dict(env.ctx, **{var: x}), env.cpq)
                res.append(truthy(ev(args[2], sub)))
            return 1 if (any(res) if name == "THERE_EXISTS" else all(res)) else 0
        if name == "IF":
            return ev(args[1], env) if truthy(ev(args[0], env)) else ev(args[2], env)
        vals = [ev(a, env) for a in args]
        if name == "AND": return 1 if all(truthy(v) for v in vals) else 0
        if name == "OR": return 1 if any(truthy(v) for v in vals) else 0
        if name == "NOT": return 0 if truthy(vals[0]) else 1
        if name == "ABS": return abs(num(vals[0]))
        if name == "INT": return float(math.floor(num(vals[0])))
        if name == "ROUND":
            d = int(num(vals[1])) if len(vals) > 1 else 0
            return float(round(num(vals[0]) + 1e-12, d))
        if name == "MAX": return max(num(v) for v in vals)
        if name == "MIN": return min(num(v) for v in vals)
        if name == "IN": return 1 if (vals[0] in vals[1] if isinstance(vals[1], list) else vals[0] == vals[1]) else 0
        if name == "IS_SET": return 1 if vals[0] not in ("", None) else 0
        if name == "COUNT": return float(len(vals[0])) if isinstance(vals[0], list) else 1.0
        if name == "SUM":
            arr = vals[0] if isinstance(vals[0], list) else [vals[0]]
            return sum(num(x.get(vals[1], 0)) if len(vals) > 1 else num(x) for x in arr)
        return env.cpq.call(name, vals)
    raise MfelError(f"Bad node {t}")


def evaluate(text, ctx, cpq):
    return ev(parse(text), Env(ctx, cpq))
