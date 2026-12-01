"""DCS 编译器：把 func（结构化集成电路）仿真成真值表。

编译 = 枚举/抽样输入向量 → 逐个仿真求稳态 → 记录输出 → 生成 table 定义。
支持：
  * auto       输入位宽和 <= max_in 就穷举，否则混合策略
  * exhaustive 穷举
  * random N   随机 N 条 + 手动向量
  * vectors    只用手动向量
  * hybrid     手动向量 + 边界向量 + 随机
延迟自动取电路的关键路径长度（可被 compile 块里的 delay 覆盖）。
"""
import random
from collections import defaultdict, deque

from .errors import DcsError
from .model import pack, unpack
from .sim import build_func


def all_vectors(widths):
    total = 1 << sum(widths)
    for k in range(total):
        yield unpack(k, widths)


def edge_vectors(widths):
    """定向测试向量：全 0、全 1、独热、单点反相。用来覆盖特殊情况。"""
    n = len(widths)
    yield [0] * n
    yield [(1 << w) - 1 for w in widths]
    for i, w in enumerate(widths):
        for bit in range(w):
            v = [0] * n
            v[i] = 1 << bit
            yield v
        full = [(1 << w2) - 1 for w2 in widths]
        for bit in range(w):
            v = list(full)
            v[i] = ((1 << w) - 1) ^ (1 << bit)
            yield v


def critical_path(sim, out_names):
    """静态关键路径：网表上最长延迟路径（ps）。

    比"看输出最后变化时刻"可靠 —— 输出一直不变时也能算出真实延迟。
    """
    insts = sim.insts
    if not insts:
        return 0
    index = {id(inst): i for i, inst in enumerate(insts)}
    n = len(insts)
    indeg = [0] * n
    succ = [[] for _ in range(n)]
    producer = {}
    for inst in insts:
        for node in inst.out_nodes:
            producer[id(node)] = inst
    for inst in insts:
        seen = set()
        for node in inst.in_nodes:
            p = producer.get(id(node))
            if p is None or p is inst:
                continue
            pi = index[id(p)]
            if pi in seen:
                continue
            seen.add(pi)
            succ[pi].append(index[id(inst)])
            indeg[index[id(inst)]] += 1
    ready = [0] * n
    q = deque(i for i in range(n) if indeg[i] == 0)
    done = 0
    while q:
        i = q.popleft()
        done += 1
        inst = insts[i]
        for j in succ[i]:
            ready[j] = max(ready[j], ready[i] + inst.delay)
            indeg[j] -= 1
            if indeg[j] == 0:
                q.append(j)
    if done != n:
        raise DcsError("电路存在组合环，无法编译成真值表（请在环上插入带 state 的表）")

    # 输出节点到达时间 = 驱动它的实例的 ready + delay
    best = 0
    for nm in out_names:
        node = sim.outputs.get(nm)
        if node is None:
            continue
        p = producer.get(id(node))
        if p is not None:
            best = max(best, ready[index[id(p)]] + p.delay)
    if best == 0:
        best = max((inst.delay for inst in insts), default=0)
    return best


def compile_func(
    program,
    func_name,
    target_name=None,
    mode="auto",
    vectors=None,
    random_n=256,
    delay_ps=None,
    max_in=12,
    compiled=None,
    warn=None,
    seed=12345,
):
    sim, f = build_func(program, func_name, compiled, warn)
    widths = [p["width"] for p in f["in"]]
    names = [p["name"] for p in f["in"]]
    bits = sum(widths)

    mode = (mode or "auto").lower()
    if mode == "full":
        mode = "exhaustive"
    if mode == "auto":
        mode = "exhaustive" if bits <= max_in else "hybrid"

    # compile 块里的 vectors 是扁平的一串数，这里按输入个数切片；
    # 也接受调用方直接传 [[..],[..]] 形式，统一拍平再切。
    raw = list(vectors or [])
    flat = []
    for v in raw:
        if isinstance(v, (list, tuple)):
            flat.extend(v)
        else:
            flat.append(v)
    vectors = []
    if flat:
        k = max(1, len(f["in"]))
        vectors = [flat[i:i + k] for i in range(0, len(flat) - k + 1, k)]
    if mode == "exhaustive":
        vecs = list(all_vectors(widths))
    elif mode == "vectors":
        vecs = vectors
    elif mode == "random":
        rng = random.Random(seed)
        vecs = list(vectors)
        vecs += [[rng.randrange(1 << w) for w in widths] for _ in range(random_n)]
    else:  # hybrid
        rng = random.Random(seed)
        vecs = list(vectors)
        vecs += list(edge_vectors(widths))
        vecs += [[rng.randrange(1 << w) for w in widths] for _ in range(random_n)]

    rows = []
    seen = set()
    for vals in vecs:
        if len(vals) != len(widths):
            raise DcsError(f"编译向量 {vals} 的长度与 func 输入个数不符（应为 {len(widths)}）")
        for v, w in zip(vals, widths):
            if v < 0 or v >= (1 << w):
                raise DcsError(f"编译向量里的值 {v} 超出 {w} bit 范围")
        key = pack(vals, widths)
        if key in seen:
            continue
        seen.add(key)
        sim.reset()
        for nm, v in zip(names, vals):
            sim.set_input(nm, v)
        sim.settle()
        outs = [sim.out_value(p["name"]) for p in f["out"]]
        rows.append((list(vals), outs))

    path = critical_path(sim, [p["name"] for p in f["out"]])
    delay = delay_ps if delay_ps is not None else max(1, path)

    td = {
        "kind": "table",
        "name": target_name or func_name,
        "in": [dict(p) for p in f["in"]],
        "out": [dict(p) for p in f["out"]],
        "state": [],
        "delay_ps": delay,
        "rows": rows,
        "gen": None,
        "next": None,
        "line": f.get("line", 0),
        "compiled_from": func_name,
        "compile_mode": mode,
    }
    coverage = len(rows) / float(1 << bits) if bits else 1.0
    stats = {
        "func": func_name,
        "table": td["name"],
        "mode": mode,
        "rows": len(rows),
        "total": 1 << bits,
        "coverage": coverage,
        "delay_ps": delay,
    }
    return td, stats


def func_order(program):
    """按依赖关系给 func 排序（被依赖的在前），顺带检测递归。"""
    funcs = program["funcs"]
    deps = {
        name: {i["type"] for i in f["insts"] if i["type"] in funcs}
        for name, f in funcs.items()
    }
    order = []
    state = {}

    def visit(name, stack):
        st = state.get(name)
        if st == 1:
            cycle = " -> ".join(stack[stack.index(name):] + [name])
            raise DcsError(f"func 递归依赖：{cycle}")
        if st == 2:
            return
        state[name] = 1
        stack.append(name)
        for d in sorted(deps[name]):
            visit(d, stack)
        stack.pop()
        state[name] = 2
        order.append(name)

    for name in funcs:
        visit(name, [])
    return order


def compile_all(program, max_in=12, warn=None):
    """把文件里所有 func 编译成同名真值表（含显式 compile 声明的设置）。"""
    decls = {c["func"]: c for c in program.get("compiles", [])}
    compiled = {}
    stats = []
    for name in func_order(program):
        c = decls.get(name, {})
        td, st = compile_func(
            program,
            name,
            target_name=name,
            mode=c.get("mode", "auto"),
            vectors=c.get("vectors", []),
            random_n=c.get("random", 256),
            delay_ps=c.get("delay_ps"),
            max_in=c.get("max_in", max_in),
            compiled=compiled,
            warn=warn,
        )
        compiled[name] = td
        stats.append(st)
        alias = c.get("as")
        if alias and alias != name:
            copy = dict(td)
            copy["name"] = alias
            compiled[alias] = copy
            stats.append(dict(st, table=alias))
    return compiled, stats


def compile_decl_only(program, decl, compiled=None, warn=None):
    return compile_func(
        program,
        decl["func"],
        target_name=decl["as"],
        mode=decl.get("mode", "auto"),
        vectors=decl.get("vectors", []),
        random_n=decl.get("random", 256),
        delay_ps=decl.get("delay_ps"),
        max_in=decl.get("max_in", 12),
        compiled=compiled,
        warn=warn,
    )
