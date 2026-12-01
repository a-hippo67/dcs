"""DCS 词法分析。

记号种类：num / time / id / op / eof
时间统一折算成整数 ps（1ps 为最小刻度），避免浮点累积误差。
"""
import re

from .errors import DcsError

TIME_UNITS = {"ps": 1, "ns": 1_000, "us": 1_000_000, "ms": 1_000_000_000}

_MASTER = re.compile(
    r"(?P<ws>[ \t\r\f\v]+)"
    r"|(?P<nl>\n)"
    r"|(?P<cmt>\#[^\n]*|//[^\n]*)"
    r"|(?P<time>\d+(?:\.\d+)?(?:ps|ns|us|ms)\b)"
    r"|(?P<num>0[xX][0-9A-Fa-f]+|0[bB][01]+|\d+)"
    r"|(?P<id>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<op>->|\.\.|<<|>>|<=|>=|==|!=|[-+*/%&|^~()\[\]{},=<>!])"
)


class Tok:
    __slots__ = ("kind", "value", "line", "col")

    def __init__(self, kind, value, line, col):
        self.kind = kind
        self.value = value
        self.line = line
        self.col = col

    def __repr__(self):
        return f"{self.kind}:{self.value}@{self.line}:{self.col}"


def _to_int(text):
    t = text.lower()
    if t.startswith("0x"):
        return int(t, 16)
    if t.startswith("0b"):
        return int(t, 2)
    return int(t, 10)


def tokenize(src, path=None):
    toks = []
    pos = 0
    line = 1
    col = 1
    n = len(src)
    while pos < n:
        m = _MASTER.match(src, pos)
        if not m:
            raise DcsError(f"无法识别的字符 {src[pos]!r}", line, col, path)
        kind = m.lastgroup
        text = m.group()
        if kind in ("ws", "cmt"):
            pos = m.end()
            col += len(text)
            continue
        if kind == "nl":
            pos = m.end()
            line += 1
            col = 1
            continue
        if kind == "time":
            mm = re.fullmatch(r"(\d+(?:\.\d+)?)(ps|ns|us|ms)", text)
            num, unit = mm.group(1), mm.group(2)
            val = int(round(float(num) * TIME_UNITS[unit]))
            toks.append(Tok("time", val, line, col))
        elif kind == "num":
            toks.append(Tok("num", _to_int(text), line, col))
        elif kind == "id":
            toks.append(Tok("id", text, line, col))
        else:
            toks.append(Tok("op", text, line, col))
        pos = m.end()
        col += len(text)
    toks.append(Tok("eof", None, line, col))
    return toks
