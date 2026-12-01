"""DCS 命令行入口。

  python -m dcs run     examples/02_fulladder.dcs --set a=1 --set b=1
  python -m dcs table   examples/02_fulladder.dcs FullAdderT
  python -m dcs compile examples/02_fulladder.dcs -o out.dcs
  python -m dcs verilog examples/02_fulladder.dcs -o out.v
  python -m dcs gui     examples/01_halfadder.dcs
"""
import argparse
import sys

from .compiler import compile_all, compile_func
from .errors import DcsError
from .model import table_rows
from .parser import parse_file
from .sim import build
from .verilog import to_verilog


def _fmt_val(v, w):
    if w == 1:
        return str(v)
    return f"{v} (0b{v:0{w}b})"


def _emit_table(td, out):
    ins = [f"{p['name']}{'' if p['width'] == 1 else '[' + str(p['width']) + ']'}" for p in td["in"]]
    ins += [f"${p['name']}" for p in td["state"]]
    outs = [f"{p['name']}{'' if p['width'] == 1 else '[' + str(p['width']) + ']'}" for p in td["out"]]
    delay = td["delay_ps"]
    out.write(f"table {td['name']}  ({' '.join(ins)} -> {' '.join(outs)})  delay={delay}ps\n")
    rows = table_rows(td)
    for left, right in rows:
        out.write("  " + " ".join(f"{v:>4}" for v in left) + "  ->  " + " ".join(f"{v:>6}" for v in right) + "\n")
    out.write(f"  # {len(rows)} 行\n")


def cmd_run(args):
    prog = parse_file(args.file)
    sim = build(prog, args.design)
    for kv in args.set or []:
        if "=" not in kv:
            raise DcsError(f"--set 需要 name=value 形式，收到 {kv!r}")
        k, v = kv.split("=", 1)
        sim.set_input(k.strip(), int(v, 0))
    sim.settle()
    if args.trace:
        sim.run(args.trace)
    print(f"design: {args.design or '(默认)'}")
    for name, node in sim.inputs.items():
        print(f"  in  {name:<10} = {_fmt_val(node.value, node.width)}")
    for name, node in sim.outputs.items():
        print(f"  out {name:<10} = {_fmt_val(node.value, node.width)}")
    print(f"  仿真时间 {sim.t} ps，处理 {sim.events} 个事件")
    if sim.missing:
        print(f"  ⚠ 有 {sim.missing} 次查表未命中（真值表没有覆盖该组合）")


def cmd_table(args):
    prog = parse_file(args.file)
    if args.name:
        names = [args.name]
    else:
        names = list(prog["tables"].keys())
    for n in names:
        if n not in prog["tables"]:
            raise DcsError(f"没有名为 {n!r} 的表")
        _emit_table(prog["tables"][n], sys.stdout)


def cmd_compile(args):
    prog = parse_file(args.file)
    compiled, stats = compile_all(prog, max_in=args.max_in, warn=lambda m: print("warn:", m))
    lines = []
    for td in compiled.values():
        if td.get("compiled_from") and td["name"] != td["compiled_from"]:
            continue
        _emit_table(td, sys.stderr if args.verbose else open(__import__("os").devnull, "w"))
        lines.append(td)
    print(f"编译完成：{len(stats)} 项")
    for st in stats:
        print(
            f"  {st['func']:<14} -> {st['table']:<14} mode={st['mode']:<10} "
            f"{st['rows']}/{st['total']} 行 ({st['coverage'] * 100:.1f}%)  delay={st['delay_ps']}ps"
        )
    if args.out:
        from .emit_dcs import dump
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(dump(prog, compiled))
        print(f"已写出 {args.out}")


def cmd_verilog(args):
    prog = parse_file(args.file)
    compiled = None
    if args.compiled:
        compiled, _ = compile_all(prog, warn=lambda m: print("warn:", m))
    text = to_verilog(prog, args.design, compiled)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"已写出 {args.out}")
    else:
        sys.stdout.write(text)


def cmd_check(args):
    prog = parse_file(args.file)
    for name in prog["designs"]:
        sim = build(prog, name)
        print(f"design {name}: {len(sim.insts)} 个实例, {len(sim.nodes)} 个节点, OK")
    for name, td in prog["tables"].items():
        print(f"table  {name}: {len(table_rows(td))} 行, delay={td['delay_ps']}ps")


def cmd_gui(args):
    from .gui import main as gui_main

    gui_main(args.file)


def main(argv=None):
    p = argparse.ArgumentParser(prog="dcs", description="Digital Current Script 工具链")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="跑一次仿真并打印结果")
    r.add_argument("file")
    r.add_argument("--design")
    r.add_argument("--set", action="append", help="设置输入，如 --set a=1")
    r.add_argument("--trace", type=int, help="额外推进多少 ps")
    r.set_defaults(func=cmd_run)

    t = sub.add_parser("table", help="打印真值表")
    t.add_argument("file")
    t.add_argument("name", nargs="?")
    t.set_defaults(func=cmd_table)

    c = sub.add_parser("compile", help="把 func 编译成真值表")
    c.add_argument("file")
    c.add_argument("-o", "--out")
    c.add_argument("--max-in", type=int, default=12)
    c.add_argument("-v", "--verbose", action="store_true")
    c.set_defaults(func=cmd_compile)

    v = sub.add_parser("verilog", help="导出 Verilog")
    v.add_argument("file")
    v.add_argument("--design")
    v.add_argument("-o", "--out")
    v.add_argument("--compiled", action="store_true", help="先把 func 编译成表再导出")
    v.set_defaults(func=cmd_verilog)

    k = sub.add_parser("check", help="解析 + 构建检查")
    k.add_argument("file")
    k.set_defaults(func=cmd_check)

    g = sub.add_parser("gui", help="打开图形界面")
    g.add_argument("file")
    g.set_defaults(func=cmd_gui)

    args = p.parse_args(argv)
    try:
        args.func(args)
    except DcsError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
