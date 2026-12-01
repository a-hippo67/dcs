"""DCS 语法分析：递归下降，输出纯 dict 组成的 AST。

顶层声明（顺序无关）：
  gate NAME { ... }        基本门（ps 级延迟）
  table NAME { ... }       真值表（ns 级延迟）
  func NAME { ... }        集成电路（运行时展开）
  compile FUNC as NAME {}  把 func 编译成 table
  design NAME { ... }      可运行顶层（带输入开关/输出 LED）

设计要点：
  * 真值表每个"行"靠已知端口个数切分，不依赖换行，所以换行/缩进自由。
  * 值一律是十进制/0x/0b 整数，每个端口一个数，多 bit 端口写成 0b1010 或十进制。
"""
from .errors import DcsError
from .lexer import tokenize

BIN_PREC = {
    "|": 1,
    "^": 2,
    "&": 3,
    "==": 4,
    "!=": 4,
    "<": 5,
    ">": 5,
    "<=": 5,
    ">=": 5,
    "<<": 6,
    ">>": 6,
    "+": 7,
    "-": 7,
    "*": 8,
    "/": 8,
    "%": 8,
}

COMPILE_MODES = {"auto", "exhaustive", "full", "random", "vectors", "hybrid"}


class Parser:
    def __init__(self, toks, path=None):
        self.toks = toks
        self.i = 0
        self.path = path

    # ---------------- token helpers ----------------
    def tok(self, k=0):
        j = self.i + k
        if j >= len(self.toks):
            return self.toks[-1]
        return self.toks[j]

    def at_op(self, op):
        t = self.tok()
        return t.kind == "op" and t.value == op

    def at_id(self, *names):
        t = self.tok()
        return t.kind == "id" and (not names or t.value in names)

    def at_kind(self, kind):
        return self.tok().kind == kind

    def err(self, msg, tok=None):
        t = tok or self.tok()
        raise DcsError(msg, t.line, t.col, self.path)

    def eat_op(self, op):
        t = self.tok()
        if t.kind != "op" or t.value != op:
            self.err(f"期望 {op!r}，实际是 {t.value!r}")
        self.i += 1

    def eat_id(self, name=None):
        t = self.tok()
        if t.kind != "id":
            self.err(f"期望标识符{' ' + name if name else ''}，实际是 {t.value!r}")
        if name and t.value != name:
            self.err(f"期望 {name!r}，实际是 {t.value!r}")
        self.i += 1
        return t.value

    def expect_num(self):
        t = self.tok()
        if t.kind != "num":
            self.err(f"期望整数，实际是 {t.value!r}")
        self.i += 1
        return t.value

    def expect_time(self):
        t = self.tok()
        if t.kind != "time":
            self.err(f"期望时间（如 120ps / 5ns），实际是 {t.value!r}")
        self.i += 1
        return t.value

    # ---------------- program ----------------
    def program(self):
        prog = {"tables": {}, "funcs": {}, "designs": {}, "compiles": [], "order": []}
        while not self.at_kind("eof"):
            t = self.tok()
            if t.kind != "id":
                self.err(f"顶层只允许声明，实际遇到 {t.value!r}")
            kw = t.value
            if kw in ("gate", "table"):
                d = self.parse_table(kw)
                if d["name"] in prog["tables"]:
                    self.err(f"重复定义 {d['name']!r}")
                prog["tables"][d["name"]] = d
                prog["order"].append(("table", d["name"]))
            elif kw == "func":
                d = self.parse_func()
                if d["name"] in prog["funcs"]:
                    self.err(f"重复定义 func {d['name']!r}")
                prog["funcs"][d["name"]] = d
                prog["order"].append(("func", d["name"]))
            elif kw == "design":
                d = self.parse_design()
                if d["name"] in prog["designs"]:
                    self.err(f"重复定义 design {d['name']!r}")
                prog["designs"][d["name"]] = d
                prog["order"].append(("design", d["name"]))
            elif kw == "compile":
                prog["compiles"].append(self.parse_compile())
            else:
                self.err(f"未知的顶层声明 {kw!r}（可用 gate/table/func/compile/design）")
        return prog

    # ---------------- ports ----------------
    def parse_ports(self):
        ports = []
        while True:
            t = self.tok()
            name = self.eat_id()
            width = 1
            if self.at_op("["):
                self.eat_op("[")
                width = self.expect_num()
                self.eat_op("]")
                if width <= 0 or width > 64:
                    raise DcsError("端口位宽必须在 1..64 之间", t.line, t.col, self.path)
            ports.append({"name": name, "width": width})
            if self.at_op(","):
                self.eat_op(",")
                continue
            break
        # 重名检查
        seen = set()
        for p in ports:
            if p["name"] in seen:
                raise DcsError(f"端口 {p['name']!r} 重复", 0, 0, self.path)
            seen.add(p["name"])
        return ports

    # ---------------- table / gate ----------------
    def parse_table(self, kind):
        kw_tok = self.tok()
        self.i += 1
        name = self.eat_id()
        d = {
            "kind": kind,
            "name": name,
            "in": [],
            "out": [],
            "state": [],
            "delay_ps": None,
            "rows": [],
            "gen": None,
            "next": None,
            "line": kw_tok.line,
        }
        self.eat_op("{")
        while not self.at_op("}"):
            if self.at_kind("eof"):
                self.err("表定义没有闭合的 '}'")
            if self.at_id("in"):
                self.eat_id()
                d["in"] = self.parse_ports()
            elif self.at_id("out"):
                self.eat_id()
                d["out"] = self.parse_ports()
            elif self.at_id("state"):
                self.eat_id()
                d["state"] = self.parse_ports()
            elif self.at_id("delay"):
                self.eat_id()
                d["delay_ps"] = self.expect_time()
            elif self.at_id("truth", "rows"):
                self.eat_id()
                if not d["in"]:
                    self.err("truth/rows 之前必须先声明 in")
                if not d["out"]:
                    self.err("truth/rows 之前必须先声明 out")
                self.eat_op("{")
                while not self.at_op("}"):
                    left = [self.expect_num() for _ in range(len(d["in"]) + len(d["state"]))]
                    self.eat_op("->")
                    right = [self.expect_num() for _ in range(len(d["out"]))]
                    d["rows"].append((left, right))
                self.eat_op("}")
            elif self.at_id("gen"):
                self.eat_id()
                if not d["in"] or not d["out"]:
                    self.err("gen 之前必须先声明 in / out")
                d["gen"] = self.parse_gen(len(d["in"]), len(d["out"]))
            elif self.at_id("next"):
                self.eat_id()
                if not d["state"]:
                    self.err("next 之前必须先声明 state")
                self.eat_op("{")
                assigns = []
                while not self.at_op("}"):
                    sname = self.eat_id()
                    self.eat_op("=")
                    assigns.append((sname, self.expr()))
                    if self.at_op(";"):
                        self.eat_op(";")
                self.eat_op("}")
                d["next"] = assigns
            else:
                self.err(f"table 内不认识的字段 {self.tok().value!r}")
        self.eat_op("}")
        if not d["in"]:
            self.err(f"{kind} {name} 没有声明 in")
        if not d["out"] and not d["state"]:
            self.err(f"{kind} {name} 没有声明 out")
        if d["state"] and not d["next"]:
            self.err(f"{kind} {name} 有 state 但没有 next，状态不会更新")
        return d

    # ---------------- gen ----------------
    def parse_gen(self, nin, nout):
        self.eat_op("{")
        stmts = self.gen_stmts(nin, nout)
        self.eat_op("}")
        return stmts

    def gen_stmts(self, nin, nout):
        out = []
        while not self.at_op("}"):
            if self.at_kind("eof"):
                self.err("gen 块没有闭合的 '}'")
            if self.at_id("for"):
                self.eat_id()
                var = self.eat_id()
                self.eat_id("in")
                lo = self.expect_num()
                self.eat_op("..")
                hi = self.expect_num()
                self.eat_op("{")
                body = self.gen_stmts(nin, nout)
                self.eat_op("}")
                out.append(("for", var, lo, hi, body))
            elif self.at_id("yield"):
                self.eat_id()
                left = [self.expr()]
                while self.at_op(","):
                    self.eat_op(",")
                    left.append(self.expr())
                self.eat_op("->")
                right = []
                if nout:
                    right.append(self.expr())
                    while self.at_op(","):
                        self.eat_op(",")
                        right.append(self.expr())
                if len(left) != nin:
                    self.err(f"yield 左边有 {len(left)} 个值，但表声明了 {nin} 个输入")
                if len(right) != nout:
                    self.err(f"yield 右边有 {len(right)} 个值，但表声明了 {nout} 个输出")
                out.append(("yield", left, right))
            else:
                self.err(f"gen 内只允许 for / yield，遇到 {self.tok().value!r}")
        return out

    # ---------------- func ----------------
    def parse_func(self):
        kw_tok = self.tok()
        self.i += 1
        name = self.eat_id()
        d = {"name": name, "in": [], "out": [], "wire": [], "insts": [], "line": kw_tok.line}
        self.eat_op("{")
        while not self.at_op("}"):
            if self.at_kind("eof"):
                self.err("func 没有闭合的 '}'")
            if self.at_id("in"):
                self.eat_id()
                d["in"] = self.parse_ports()
            elif self.at_id("out"):
                self.eat_id()
                d["out"] = self.parse_ports()
            elif self.at_id("wire"):
                self.eat_id()
                d["wire"] = self.parse_ports()
            else:
                d["insts"].append(self.parse_inst())
        self.eat_op("}")
        if not d["in"]:
            self.err(f"func {name} 没有声明 in")
        if not d["out"]:
            self.err(f"func {name} 没有声明 out")
        return d

    def parse_inst(self):
        t = self.tok()
        type_name = self.eat_id()
        inst_name = self.eat_id()
        self.eat_op("(")
        args = self.parse_arg_list()
        self.eat_op(")")
        self.eat_op("->")
        outs = []
        if self.at_op("("):
            self.eat_op("(")
            outs = self.parse_out_list()
            self.eat_op(")")
        else:
            outs = [self.eat_id()]
        return {
            "type": type_name,
            "name": inst_name,
            "args": args,
            "outs": outs,
            "line": t.line,
            "col": t.col,
        }

    def parse_arg_list(self):
        args = []
        if self.at_op(")"):
            return args
        while True:
            t = self.tok()
            if t.kind == "num":
                self.i += 1
                args.append({"const": t.value, "name": None})
            elif t.kind == "id":
                self.i += 1
                args.append({"const": None, "name": t.value})
            else:
                self.err(f"实例参数只能是信号名或常量，遇到 {t.value!r}")
            if self.at_op(","):
                self.eat_op(",")
                continue
            break
        return args

    def parse_out_list(self):
        outs = []
        while True:
            outs.append(self.eat_id())
            if self.at_op(","):
                self.eat_op(",")
                continue
            break
        return outs

    # ---------------- design ----------------
    def parse_design(self):
        kw_tok = self.tok()
        self.i += 1
        name = self.eat_id()
        d = {
            "name": name,
            "in": [],
            "out": [],
            "wire": [],
            "insts": [],
            "matrix": None,
            "line": kw_tok.line,
        }
        self.eat_op("{")
        while not self.at_op("}"):
            if self.at_kind("eof"):
                self.err("design 没有闭合的 '}'")
            if self.at_id("in"):
                self.eat_id()
                d["in"] = self.parse_ports()
            elif self.at_id("out"):
                self.eat_id()
                d["out"] = self.parse_ports()
            elif self.at_id("wire"):
                self.eat_id()
                d["wire"] = self.parse_ports()
            elif self.at_id("matrix", "scan"):
                self.eat_id()
                rows = self.expect_num()
                cols = self.expect_num()
                self.eat_op("=")
                src = self.eat_id()
                if rows * cols > 256:
                    self.err("矩阵最大 16x16")
                d["matrix"] = {"rows": rows, "cols": cols, "src": src}
            else:
                d["insts"].append(self.parse_inst())
        self.eat_op("}")
        if not d["out"]:
            self.err(f"design {name} 没有声明 out")
        return d

    # ---------------- compile ----------------
    def parse_compile(self):
        kw_tok = self.tok()
        self.i += 1
        func = self.eat_id()
        self.eat_id("as")
        target = self.eat_id()
        c = {
            "func": func,
            "as": target,
            "mode": "auto",
            "vectors": [],
            "random": 256,
            "delay_ps": None,
            "max_in": 12,
            "line": kw_tok.line,
        }
        self.eat_op("{")
        while not self.at_op("}"):
            t = self.tok()
            if t.kind != "id":
                self.err(f"compile 内只允许字段，遇到 {t.value!r}")
            f = t.value
            self.i += 1
            if f == "mode":
                mode = self.eat_id()
                if mode not in COMPILE_MODES:
                    self.err(f"未知的编译模式 {mode!r}（可用 {sorted(COMPILE_MODES)}）")
                c["mode"] = mode
            elif f == "vectors":
                self.eat_op("{")
                # 每条向量位数 = 该 func 的输入位宽和，稍后校验
                c["vectors"].append(self._read_vector_group())
                self.eat_op("}")
            elif f == "random":
                c["random"] = self.expect_num()
            elif f == "delay":
                c["delay_ps"] = self.expect_time()
            elif f == "max_in":
                c["max_in"] = self.expect_num()
            else:
                self.err(f"compile 内不认识的字段 {f!r}")
        self.eat_op("}")
        return c

    def _read_vector_group(self):
        vals = []
        while not self.at_op("}"):
            vals.append(self.expect_num())
        return vals

    # ---------------- expressions ----------------
    def expr(self, minprec=0):
        left = self.unary()
        while True:
            t = self.tok()
            if t.kind != "op" or t.value not in BIN_PREC:
                break
            prec = BIN_PREC[t.value]
            if prec < minprec:
                break
            op = t.value
            self.i += 1
            right = self.expr(prec + 1)
            left = ("bin", op, left, right)
        return left

    def unary(self):
        t = self.tok()
        if t.kind == "op" and t.value in ("-", "~"):
            self.i += 1
            return ("un", t.value, self.unary())
        return self.primary()

    def primary(self):
        t = self.tok()
        if t.kind == "num":
            self.i += 1
            return ("num", t.value)
        if t.kind == "id":
            self.i += 1
            return ("var", t.value)
        if t.kind == "op" and t.value == "(":
            self.i += 1
            e = self.expr()
            self.eat_op(")")
            return e
        self.err(f"表达式里出现无法解析的记号 {t.value!r}")


def parse(src, path=None):
    return Parser(tokenize(src, path), path).program()


def parse_file(path):
    with open(path, "r", encoding="utf-8") as f:
        return parse(f.read(), path)
