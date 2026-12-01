"""DCS 仿真内核：把 design 展开成网表，用事件堆做带延迟的仿真。

延迟语义：某个实例的某个输入在 t 时刻变化 → 该实例在 t+delay 时刻重新求值 →
输出若变化，则在同一时刻提交并调度下游（下游再各自加自己的 delay）。
所以 delay 就是"输入变化到输出变化"的传播延迟。
"""
import heapq
from collections import deque

from .errors import DcsError
from .model import (
    DEFAULT_GATE_DELAY_PS,
    apply_expr,
    build_lut,
    pack,
    unpack,
)


class Node:
    __slots__ = ("name", "width", "value", "last_t", "consumers", "drivers")

    def __init__(self, name, width):
        self.name = name
        self.width = width
        self.value = 0
        self.last_t = 0
        self.consumers = []
        self.drivers = []

    @property
    def mask(self):
        return (1 << self.width) - 1

    def __repr__(self):
        return f"<Node {self.name}[{self.width}]={self.value}>"


class Inst:
    __slots__ = (
        "name",
        "kind",
        "delay",
        "in_nodes",
        "out_nodes",
        "lut",
        "key_widths",
        "out_widths",
        "state_init",
        "state_vals",
        "next_specs",
        "names",
        "missing",
    )

    def __init__(self, name, kind, delay, in_nodes, out_nodes, info):
        self.name = name
        self.kind = kind
        self.delay = delay
        self.in_nodes = in_nodes
        self.out_nodes = out_nodes
        self.lut = info["lut"]
        self.key_widths = info["in_widths"] + info["st_widths"]
        self.out_widths = info["out_widths"]
        self.state_init = [0] * len(info["st_widths"])
        self.state_vals = list(self.state_init)
        self.next_specs = []
        self.names = ([], [], [])
        self.missing = 0

    def __repr__(self):
        return f"<Inst {self.name} {self.kind} d={self.delay}ps>"


class Sim:
    def __init__(self, insts, nodes, inputs, outputs, matrix=None):
        self.insts = insts
        self.nodes = nodes
        self.inputs = inputs
        self.outputs = outputs
        self.matrix = matrix
        self.t = 0
        self.heap = []
        self.seq = 0
        self.events = 0
        self.missing = 0
        self.log = deque(maxlen=4000)
        self._seeded = False

    # ---------- 基础 ----------
    def node(self, name):
        return self.nodes.get(name)

    def input_names(self):
        return list(self.inputs.keys())

    def output_names(self):
        return list(self.outputs.keys())

    def get(self, name):
        n = self.nodes.get(name)
        return 0 if n is None else n.value

    def out_value(self, name):
        n = self.outputs.get(name)
        return 0 if n is None else n.value

    def in_value(self, name):
        n = self.inputs.get(name)
        return 0 if n is None else n.value

    def set_input(self, name, value):
        node = self.inputs.get(name)
        if node is None:
            raise DcsError(f"没有名为 {name!r} 的输入")
        value &= node.mask
        if node.value == value:
            return False
        self._drive(node, value, self.t)
        return True

    def _drive(self, node, value, t):
        node.value = value
        node.last_t = t
        self.log.append((t, node.name, value))
        for c in node.consumers:
            self.seq += 1
            heapq.heappush(self.heap, (t + c.delay, self.seq, c))

    def _schedule_all(self, t=0):
        for inst in self.insts:
            self.seq += 1
            heapq.heappush(self.heap, (t, self.seq, inst))

    def seed(self):
        """建立初值：所有实例先算一遍，让常量输入也能传播开。"""
        if self._seeded:
            return
        self._seeded = True
        self._schedule_all(0)
        self.settle()

    # ---------- 求值 ----------
    def _eval(self, inst):
        vals = [n.value for n in inst.in_nodes]
        key = pack(vals + inst.state_vals, inst.key_widths)
        out = inst.lut.get(key)
        if out is None:
            inst.missing += 1
            self.missing += 1
            out = 0
        newvals = unpack(out, inst.out_widths)

        changed = False
        for node, v in zip(inst.out_nodes, newvals):
            if node.value != v:
                changed = True
                self._drive(node, v, self.t)

        if inst.next_specs:
            in_names, out_names, st_names = inst.names
            env = {}
            for i, nm in enumerate(in_names):
                env[nm] = vals[i] if i < len(vals) else 0
            for i, nm in enumerate(out_names):
                env[nm] = newvals[i] if i < len(newvals) else 0
            for i, nm in enumerate(st_names):
                env[nm] = inst.state_vals[i]
            st = list(inst.state_vals)
            for idx, expr in inst.next_specs:
                st[idx] = apply_expr(expr, env) & ((1 << inst.key_widths[len(inst.in_nodes) + idx]) - 1)
            inst.state_vals = st
        return changed

    def settle(self, max_events=400_000):
        """跑到事件队列空。返回本次处理的事件数。"""
        n = 0
        while self.heap:
            t, _, inst = heapq.heappop(self.heap)
            if t < self.t:
                t = self.t
            self.t = t
            self._eval(inst)
            n += 1
            self.events += 1
            if n > max_events:
                raise DcsError("仿真事件过多，疑似存在组合环（反馈未加寄存器）")
        return n

    def run(self, dt_ps, max_events=400_000):
        """推进 dt_ps 的仿真时间。"""
        target = self.t + dt_ps
        n = 0
        while self.heap and self.heap[0][0] <= target:
            t, _, inst = heapq.heappop(self.heap)
            self.t = t
            self._eval(inst)
            n += 1
            if n > max_events:
                raise DcsError("仿真事件过多，疑似存在组合环")
        self.t = max(self.t, target)
        return n

    # ---------- 复位（编译用） ----------
    def reset(self):
        self.heap.clear()
        self.t = 0
        self.events = 0
        self.missing = 0
        self._seeded = True  # 复位后自己负责调度
        for name, node in self.nodes.items():
            node.value = 0
            node.last_t = 0
        for inst in self.insts:
            inst.state_vals = list(inst.state_init)
            inst.missing = 0
        self._schedule_all(0)

    def snapshot(self):
        return {name: node.value for name, node in self.inputs.items()}

    # ---------- 静态信息 ----------
    def critical_path(self):
        """各输出节点最后一次变化的时刻 = 从输入到该输出的最长延迟。"""
        if not self.outputs:
            return 0
        return max(n.last_t for n in self.outputs.values())


class Netlist:
    """把 design / func 展开成 Inst 列表。"""

    def __init__(self, program, compiled=None, warn=None):
        self.prog = program
        self.compiled = compiled or {}
        self.nodes = {}
        self.insts = []
        self.lut_cache = {}
        self.warn = warn or (lambda msg: None)

    def new_node(self, name, width):
        if name in self.nodes:
            return self.nodes[name]
        n = Node(name, width)
        self.nodes[name] = n
        return n

    def const_node(self, value, width):
        name = f"#c{value}_{width}"
        if name in self.nodes:
            return self.nodes[name]
        n = Node(name, width)
        n.value = value & n.mask
        self.nodes[name] = n
        return n

    def resolve_out(self, name, env, prefix):
        if name in env:
            return env[name]
        node = self.new_node(prefix + name if prefix else name, 1)
        env[name] = node
        return node

    def arg_node(self, ref, width, env, ctx):
        if ref["const"] is not None:
            return self.const_node(ref["const"], width)
        nm = ref["name"]
        if nm not in env:
            raise DcsError(f"{ctx}: 引用了不存在的信号 {nm!r}")
        return env[nm]

    def _table_info(self, td):
        key = td["name"]
        info = self.lut_cache.get(key)
        if info is None:
            info = build_lut(td)
            info["td"] = td
            self.lut_cache[key] = info
        return info

    def emit(self, tname, args, outs, env, prefix="", line=0):
        # 1) 编译产物优先
        if tname in self.compiled:
            td = self.compiled[tname]
            return self._emit_table(td, args, outs, env, prefix, line)
        prog = self.prog
        if tname in prog["tables"]:
            return self._emit_table(prog["tables"][tname], args, outs, env, prefix, line)
        if tname in prog["funcs"]:
            return self._expand_func(prog["funcs"][tname], args, outs, env, prefix, line)
        raise DcsError(f"未知的元件类型 {tname!r}（既不是 gate/table 也不是 func）", line)

    def _emit_table(self, td, args, outs, env, prefix, line):
        if len(args) != len(td["in"]):
            raise DcsError(
                f"{td['name']}: 需要 {len(td['in'])} 个输入，实际给了 {len(args)} 个", line
            )
        if len(outs) != len(td["out"]):
            raise DcsError(
                f"{td['name']}: 需要 {len(td['out'])} 个输出，实际给了 {len(outs)} 个", line
            )
        info = self._table_info(td)
        in_nodes = []
        for ref, port in zip(args, td["in"]):
            in_nodes.append(self.arg_node(ref, port["width"], env, td["name"]))
        out_nodes = []
        for nm in outs:
            node = self.resolve_out(nm, env, prefix)
            if node.drivers:
                self.warn(f"信号 {node.name} 被多处驱动（{node.drivers[0]} 和 {td['name']}）")
            node.drivers.append(td["name"])
            out_nodes.append(node)

        inst = Inst(td["name"], td["kind"], info["delay"], in_nodes, out_nodes, info)
        inst.names = (
            [p["name"] for p in td["in"]],
            [p["name"] for p in td["out"]],
            [p["name"] for p in td["state"]],
        )
        if td.get("next"):
            idx = {p["name"]: i for i, p in enumerate(td["state"])}
            for sname, expr in td["next"]:
                if sname not in idx:
                    raise DcsError(f"{td['name']}: next 里引用了未声明的 state {sname!r}", line)
                inst.next_specs.append((idx[sname], expr))
        for n in in_nodes:
            n.consumers.append(inst)
        self.insts.append(inst)
        return inst

    def _expand_func(self, f, args, outs, env, prefix, line):
        if len(args) != len(f["in"]):
            raise DcsError(
                f"func {f['name']}: 需要 {len(f['in'])} 个输入，实际给了 {len(args)} 个", line
            )
        if len(outs) != len(f["out"]):
            raise DcsError(
                f"func {f['name']}: 需要 {len(f['out'])} 个输出，实际给了 {len(outs)} 个", line
            )
        inner = {}
        for ref, port in zip(args, f["in"]):
            inner[port["name"]] = self.arg_node(ref, port["width"], env, f["name"])
        for nm, port in zip(outs, f["out"]):
            node = self.resolve_out(nm, env, prefix)
            if node.drivers:
                self.warn(f"信号 {node.name} 被多处驱动（{node.drivers[0]} 和 func {f['name']}）")
            node.drivers.append(f"func:{f['name']}")
            inner[port["name"]] = node
        for p in f["wire"]:
            if p["name"] in inner:
                raise DcsError(f"func {f['name']}: wire {p['name']!r} 与端口重名", line)
            inner[p["name"]] = self.new_node(prefix + p["name"], p["width"])
        for inst in f["insts"]:
            self.emit(
                inst["type"],
                inst["args"],
                inst["outs"],
                inner,
                prefix=prefix + inst["name"] + ".",
                line=inst["line"],
            )
        # 检查输出端口是否都被驱动
        for p in f["out"]:
            if not inner[p["name"]].drivers:
                self.warn(f"func {f['name']}: 输出 {p['name']} 没有驱动")
        return None


def build(program, design_name=None, compiled=None, warn=None):
    """构建一个可运行的仿真对象。"""
    designs = program["designs"]
    if not designs:
        raise DcsError("文件里没有 design，无法运行")
    if design_name is None:
        design_name = next(iter(designs))
    if design_name not in designs:
        raise DcsError(f"没有名为 {design_name!r} 的 design（可用：{list(designs)}）")
    d = designs[design_name]

    nl = Netlist(program, compiled, warn)
    inputs = {}
    for p in d["in"]:
        inputs[p["name"]] = nl.new_node(p["name"], p["width"])
    outputs = {}
    for p in d["out"]:
        outputs[p["name"]] = nl.new_node(p["name"], p["width"])
    env = {}
    env.update(inputs)
    env.update(outputs)
    for p in d["wire"]:
        env[p["name"]] = nl.new_node(p["name"], p["width"])

    for inst in d["insts"]:
        nl.emit(
            inst["type"],
            inst["args"],
            inst["outs"],
            env,
            prefix=inst["name"] + ".",
            line=inst["line"],
        )

    for p in d["out"]:
        if not outputs[p["name"]].drivers:
            (warn or (lambda m: None))(f"design 输出 {p['name']} 没有驱动")

    sim = Sim(nl.insts, nl.nodes, inputs, outputs, matrix=d["matrix"])
    sim.seed()
    return sim


def build_func(program, func_name, compiled=None, warn=None):
    """把单个 func 单独展开成可仿真的网表（编译成真值表时用）。

    输入端口名保留原名，输出端口名以 'out.' 前缀建节点，避免和内部信号重名。
    """
    if func_name not in program["funcs"]:
        raise DcsError(f"没有名为 {func_name!r} 的 func")
    f = program["funcs"][func_name]
    nl = Netlist(program, compiled, warn)
    inputs = {}
    for p in f["in"]:
        inputs[p["name"]] = nl.new_node("in." + p["name"], p["width"])
    outputs = {}
    for p in f["out"]:
        outputs[p["name"]] = nl.new_node("out." + p["name"], p["width"])
    env = {}
    env.update(inputs)
    env.update(outputs)
    for p in f["wire"]:
        env[p["name"]] = nl.new_node("w." + p["name"], p["width"])
    for inst in f["insts"]:
        nl.emit(
            inst["type"],
            inst["args"],
            inst["outs"],
            env,
            prefix=inst["name"] + ".",
            line=inst["line"],
        )
    for p in f["out"]:
        if not outputs[p["name"]].drivers:
            (warn or (lambda m: None))(f"func {func_name}: 输出 {p['name']} 没有驱动")
    sim = Sim(nl.insts, nl.nodes, inputs, outputs)
    sim.seed()
    return sim, f
