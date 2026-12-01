"""DCS 数据模型层：位向量打包、表达式求值、把表定义变成查找表（LUT）。"""
from .errors import DcsError

DEFAULT_GATE_DELAY_PS = 100          # 门默认 100ps
DEFAULT_TABLE_DELAY_PS = 10_000      # 真值表默认 10ns


def pack(vals, widths):
    """把多个端口的整数拼成一个整数，第一个端口在最高位。"""
    v = 0
    for x, w in zip(vals, widths):
        v = (v << w) | (x & ((1 << w) - 1))
    return v


def unpack(v, widths):
    """pack 的逆运算。"""
    out = [0] * len(widths)
    for i in range(len(widths) - 1, -1, -1):
        w = widths[i]
        out[i] = v & ((1 << w) - 1)
        v >>= w
    return out


def apply_expr(node, env):
    """求值 gen / next 里的表达式。node 是 ('num',v) / ('var',n) / ('bin',..) / ('un',..)。"""
    tag = node[0]
    if tag == "num":
        return node[1]
    if tag == "var":
        name = node[1]
        if name not in env:
            raise DcsError(f"表达式引用了未定义的名字 {name!r}")
        return env[name]
    if tag == "un":
        op, e = node[1], node[2]
        v = apply_expr(e, env)
        return -v if op == "-" else (~v)
    op, a, b = node[1], apply_expr(node[2], env), apply_expr(node[3], env)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op in ("/", "%"):
        if b == 0:
            raise DcsError("表达式除以零")
        return a // b if op == "/" else a % b
    if op == "&":
        return a & b
    if op == "|":
        return a | b
    if op == "^":
        return a ^ b
    if op == "<<":
        return a << b
    if op == ">>":
        return a >> b
    if op == "==":
        return 1 if a == b else 0
    if op == "!=":
        return 1 if a != b else 0
    if op == "<":
        return 1 if a < b else 0
    if op == ">":
        return 1 if a > b else 0
    if op == "<=":
        return 1 if a <= b else 0
    if op == ">=":
        return 1 if a >= b else 0
    raise DcsError(f"未知运算符 {op!r}")


def expand_gen(stmts, env):
    """把 gen 的 for/yield 展开成一串 (left_vals, right_vals)。"""
    rows = []
    for s in stmts:
        if s[0] == "for":
            _, var, lo, hi, body = s
            for v in range(lo, hi + 1):
                e2 = dict(env)
                e2[var] = v
                rows.extend(expand_gen(body, e2))
        else:
            _, left, right = s
            rows.append(([apply_expr(e, env) for e in left], [apply_expr(e, env) for e in right]))
    return rows


def table_rows(td):
    """取表的全部数据行（显式 rows + gen 展开）。"""
    rows = list(td["rows"])
    if td.get("gen"):
        rows.extend(expand_gen(td["gen"], {}))
    return rows


def build_lut(td):
    """构造查找表。

    返回 dict：
      lut       : key(输入+状态打包) -> 输出打包值
      in_widths : 输入端口位宽
      st_widths : 状态端口位宽
      out_widths: 输出端口位宽
      delay     : 有效延迟(ps)
    """
    in_widths = [p["width"] for p in td["in"]]
    st_widths = [p["width"] for p in td["state"]]
    out_widths = [p["width"] for p in td["out"]]
    kw = in_widths + st_widths

    lut = {}
    for left, right in table_rows(td):
        if len(left) != len(kw):
            raise DcsError(f"表 {td['name']} 有一行的键值个数不对", td.get("line", 0))
        for v, w in zip(left, kw):
            if v < 0 or v >= (1 << w):
                raise DcsError(
                    f"表 {td['name']} 的键值 {v} 超出 {w} bit 范围", td.get("line", 0)
                )
        for v, w in zip(right, out_widths):
            if v < 0 or v >= (1 << w):
                raise DcsError(
                    f"表 {td['name']} 的输出值 {v} 超出 {w} bit 范围", td.get("line", 0)
                )
        key = pack(left, kw)
        val = pack(right, out_widths)
        lut[key] = val

    delay = td["delay_ps"]
    if delay is None:
        delay = DEFAULT_GATE_DELAY_PS if td["kind"] == "gate" else DEFAULT_TABLE_DELAY_PS
    total_in = sum(in_widths)
    return {
        "lut": lut,
        "in_widths": in_widths,
        "st_widths": st_widths,
        "out_widths": out_widths,
        "delay": delay,
        "in_bits": total_in,
        "key_bits": sum(kw),
    }


def sig_bits(td):
    """端口列表的总位宽。"""
    return sum(p["width"] for p in td)


def describe_port(p):
    return p["name"] if p["width"] == 1 else f"{p['name']}[{p['width']}]"
