"""把 AST（以及编译产物）重新输出成 .dcs 源码。

用途：`dcs compile -o out.dcs` —— 把 func 编译出来的真值表固化成文件。
输出保证能被本项目的 parser 重新读回来（round-trip）。
"""
from .model import table_rows

_OP_PREC = {
    "|": 1, "^": 2, "&": 3, "==": 4, "!=": 4,
    "<": 5, ">": 5, "<=": 5, ">=": 5,
    "<<": 6, ">>": 6, "+": 7, "-": 7, "*": 8, "/": 8, "%": 8,
}


def expr_str(node, parent_prec=0):
    tag = node[0]
    if tag == "num":
        return str(node[1])
    if tag == "var":
        return node[1]
    if tag == "un":
        return f"{node[1]}{expr_str(node[2], 9)}"
    op, a, b = node[1], node[2], node[3]
    prec = _OP_PREC.get(op, 0)
    s = f"{expr_str(a, prec)} {op} {expr_str(b, prec + 1)}"
    return f"({s})" if prec < parent_prec else s


def _ports(ps):
    return ", ".join(p["name"] if p["width"] == 1 else f"{p['name']}[{p['width']}]" for p in ps)


def _delay(ps):
    if ps is None:
        return None
    if ps % 1_000_000 == 0:
        return f"{ps // 1_000_000}ms"
    if ps % 1_000 == 0:
        return f"{ps // 1_000}ns"
    return f"{ps}ps"


def dump_table(td, indent="  "):
    L = [f"{td['kind']} {td['name']} {{"]
    L.append(f"{indent}in {_ports(td['in'])}")
    L.append(f"{indent}out {_ports(td['out'])}")
    if td.get("state"):
        L.append(f"{indent}state {_ports(td['state'])}")
    if td.get("delay_ps"):
        L.append(f"{indent}delay {_delay(td['delay_ps'])}")
    rows = table_rows(td)
    L.append(f"{indent}rows {{")
    for left, right in rows:
        L.append(f"{indent}  " + " ".join(str(v) for v in left) + " -> " + " ".join(str(v) for v in right))
    L.append(f"{indent}}}")
    if td.get("next"):
        L.append(f"{indent}next {{")
        for name, e in td["next"]:
            L.append(f"{indent}  {name} = {expr_str(e)}")
        L.append(f"{indent}}}")
    L.append("}")
    return "\n".join(L)


def _inst(i, indent):
    args = ", ".join(
        (str(a["const"]) if a["const"] is not None else a["name"]) for a in i["args"]
    )
    if len(i["outs"]) == 1:
        outs = i["outs"][0]
    else:
        outs = "(" + ", ".join(i["outs"]) + ")"
    return f"{indent}{i['type']} {i['name']} ({args}) -> {outs}"


def dump_func(f):
    L = [f"func {f['name']} {{"]
    L.append(f"  in {_ports(f['in'])}")
    L.append(f"  out {_ports(f['out'])}")
    if f.get("wire"):
        L.append(f"  wire {_ports(f['wire'])}")
    for i in f["insts"]:
        L.append(_inst(i, "  "))
    L.append("}")
    return "\n".join(L)


def dump_design(d):
    L = [f"design {d['name']} {{"]
    if d["in"]:
        L.append(f"  in {_ports(d['in'])}")
    L.append(f"  out {_ports(d['out'])}")
    if d.get("wire"):
        L.append(f"  wire {_ports(d['wire'])}")
    for i in d["insts"]:
        L.append(_inst(i, "  "))
    if d.get("matrix"):
        m = d["matrix"]
        L.append(f"  matrix {m['rows']} {m['cols']} = {m['src']}")
    L.append("}")
    return "\n".join(L)


def dump(prog, compiled=None, extra_tables=None):
    parts = []
    for name, td in prog["tables"].items():
        parts.append(dump_table(td))
    seen = set(prog["tables"])
    for name, td in (compiled or {}).items():
        if name in seen or td["name"] in seen:
            continue
        if td.get("compiled_from") and td["name"] != td["compiled_from"]:
            continue
        seen.add(name)
        parts.append(f"# 由 func {td.get('compiled_from', '?')} 编译而来（{td.get('compile_mode', '?')}）")
        parts.append(dump_table(td))
    for f in prog["funcs"].values():
        parts.append(dump_func(f))
    for d in prog["designs"].values():
        parts.append(dump_design(d))
    return "\n\n".join(parts) + "\n"
