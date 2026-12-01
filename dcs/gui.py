"""DCS 图形界面：开关输入 + LED 输出 + 8x8 矩阵扫描面板。

运行方式：
    python -m dcs gui examples/04_matrix64.dcs
"""
import os
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .compiler import compile_all
from .errors import DcsError
from .matrix import ScanMatrix
from .parser import parse_file
from .sim import build
from .verilog import to_verilog

FONT = "Microsoft YaHei UI"
BG = "#eef0f4"
PANEL = "#ffffff"
BORDER = "#dde1e7"
TEXT = "#1f2328"
MUTED = "#6b7280"
ACCENT = "#2f6fed"
ON = "#ff3b30"
OFF = "#d7dbe1"


def _hex2rgb(c):
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def lerp_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    a, b = _hex2rgb(c1), _hex2rgb(c2)
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make_panel(parent, title, subtitle=None):
    outer = tk.Frame(parent, bg=BORDER)
    inner = tk.Frame(outer, bg=PANEL)
    inner.pack(fill="both", expand=True, padx=1, pady=1)
    head = tk.Frame(inner, bg=PANEL)
    head.pack(fill="x", padx=12, pady=(10, 4))
    tk.Label(head, text=title, bg=PANEL, fg=TEXT, font=(FONT, 10, "bold"), anchor="w").pack(side="left")
    if subtitle:
        tk.Label(head, text=subtitle, bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w").pack(side="left", padx=(8, 0))
    body = tk.Frame(inner, bg=PANEL)
    body.pack(fill="both", expand=True, padx=12, pady=(2, 10))
    return outer, body


class DcsApp:
    def __init__(self, root, path=None):
        self.root = root
        self.path = None
        self.prog = None
        self.sim = None
        self.design_name = None
        self.compiled = None
        self.compile_stats = []
        self.running = False
        self.in_values = {}
        self.bit_buttons = {}
        self.out_widgets = []
        self.matrix_cells = []
        self.matrix_src = None
        self.last_tick = time.perf_counter()
        self.clk_accum = 0.0
        self.clk_val = 0
        self.log_lines = 0

        self.auto_compile = tk.BooleanVar(value=False)
        self.clk_hz = tk.DoubleVar(value=4.0)
        self.scan_hz = tk.DoubleVar(value=600.0)

        root.title("DCS — Digital Current Script")
        root.configure(bg=BG)
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        s = self.scale
        root.geometry(f"{int(1360 * s)}x{int(820 * s)}")
        root.minsize(int(1040 * s), int(660 * s))

        self._build_chrome()
        if path:
            self.load(path)

    # ================= UI 骨架 =================
    def _build_chrome(self):
        s = self.scale
        # ---- 顶部标题条 ----
        head = tk.Frame(self.root, bg=PANEL, height=58)
        head.pack(fill="x")
        head.pack_propagate(False)
        left = tk.Frame(head, bg=PANEL)
        left.pack(side="left", padx=16)
        tk.Label(left, text="DCS", bg=PANEL, fg=TEXT, font=(FONT, 17, "bold")).pack(side="left")
        tk.Label(
            left, text="Digital Current Script", bg=PANEL, fg=MUTED, font=(FONT, 9)
        ).pack(side="left", padx=(8, 0), pady=(6, 0))
        self.file_label = tk.Label(head, text="（未打开文件）", bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.file_label.pack(side="left", padx=20)

        btns = tk.Frame(head, bg=PANEL)
        btns.pack(side="right", padx=12)
        self._btn(btns, "打开…", self.cmd_open).pack(side="left", padx=4)
        self._btn(btns, "重新载入", self.cmd_reload).pack(side="left", padx=4)
        self._btn(btns, "导出 Verilog", self.cmd_verilog).pack(side="left", padx=4)

        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")

        # ---- 工具条 ----
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=14, pady=8)

        tk.Label(bar, text="设计", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="left")
        self.design_box = ttk.Combobox(bar, state="readonly", width=18, font=(FONT, 9))
        self.design_box.pack(side="left", padx=(6, 14))
        self.design_box.bind("<<ComboboxSelected>>", lambda e: self.rebuild())

        tk.Checkbutton(
            bar,
            text="自动编译函数为真值表",
            variable=self.auto_compile,
            bg=BG,
            fg=TEXT,
            font=(FONT, 9),
            activebackground=BG,
            selectcolor=PANEL,
            command=self.rebuild,
        ).pack(side="left", padx=(0, 14))

        self._btn(bar, "编译函数", self.cmd_compile).pack(side="left", padx=4)
        self._btn(bar, "重新构建", self.rebuild).pack(side="left", padx=4)

        self.run_btn = self._btn(bar, "▶  运行", self.cmd_toggle_run)
        self.run_btn.pack(side="left", padx=(18, 4))
        for label, var, lo, hi, inc in (
            ("时钟 Hz", self.clk_hz, 0.2, 500, 1),
            ("扫描 Hz", self.scan_hz, 20, 4000, 20),
        ):
            tk.Label(bar, text=label, bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=(12, 4))
            sp = ttk.Spinbox(
                bar, from_=lo, to=hi, increment=inc, textvariable=var, width=7, font=(FONT, 9)
            )
            sp.pack(side="left")
            sp.bind("<Return>", lambda e: self._apply_scan())
            sp.bind("<<Increment>>", lambda e: self._apply_scan())
            sp.bind("<<Decrement>>", lambda e: self._apply_scan())

        # ---- 主体三栏 ----
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        body.grid_columnconfigure(0, weight=0, minsize=int(250 * s))
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(2, weight=0, minsize=int(308 * s))
        body.grid_rowconfigure(0, weight=1)

        self.in_panel, self.in_body = make_panel(body, "输入 · 开关", "点击方框切换 1/0")
        self.in_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        self.out_panel, self.out_body = make_panel(body, "输出 · LED", "亮 = 1")
        self.out_panel.grid(row=0, column=1, sticky="nsew", padx=(0, 10))

        self.mx_panel, self.mx_body = make_panel(body, "矩阵扫描", "MUX 行扫描 · 视觉暂留取平均")
        self.mx_panel.grid(row=0, column=2, sticky="nsew")

        self.matrix = ScanMatrix(8, 8, self.scan_hz.get())
        self.mx_canvas = tk.Canvas(
            self.mx_body, bg=PANEL, highlightthickness=0, height=int(290 * s)
        )
        self.mx_canvas.pack(fill="both", expand=True)
        self.mx_canvas.bind("<Configure>", lambda e: self._draw_matrix(force=True))

        # ---- 日志 ----
        logf = tk.Frame(self.root, bg=BG)
        logf.pack(fill="x", padx=14, pady=(0, 10))
        self.status = tk.Label(
            logf, text="就绪", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w"
        )
        self.status.pack(fill="x")
        self.log = tk.Text(
            logf, height=5, bg=PANEL, fg=TEXT, font=("Consolas", 9), relief="flat",
            highlightthickness=1, highlightbackground=BORDER, wrap="word",
        )
        self.log.pack(fill="x", pady=(4, 0))
        self.log.tag_configure("warn", foreground="#b45309")
        self.log.tag_configure("err", foreground="#c81e1e")
        self.log.tag_configure("ok", foreground="#0f766e")
        self.log.configure(state="disabled")

    def _btn(self, parent, text, cmd, width=None):
        b = tk.Button(
            parent, text=text, command=cmd, font=(FONT, 9), bg=PANEL, fg=TEXT,
            relief="solid", bd=1, padx=10, pady=4, activebackground="#eef2ff",
            highlightthickness=0, cursor="hand2",
        )
        if width:
            b.configure(width=width)
        return b

    # ================= 文件 / 构建 =================
    def logmsg(self, text, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def cmd_open(self):
        p = filedialog.askopenfilename(
            title="打开 DCS 文件", filetypes=[("DCS 源码", "*.dcs"), ("所有文件", "*.*")]
        )
        if p:
            self.load(p)

    def cmd_reload(self):
        if self.path:
            self.load(self.path)
        else:
            self.cmd_open()

    def load(self, path):
        self.path = path
        self.file_label.configure(text=os.path.basename(path))
        self.clear_log()
        self.compiled = None
        try:
            self.prog = parse_file(path)
        except DcsError as e:
            self.prog = None
            self.logmsg(f"解析失败：{e}", "err")
            self.status.configure(text="解析失败", fg="#c81e1e")
            return
        self.logmsg(f"已载入 {path}", "ok")
        from .model import table_rows

        for name, td in self.prog["tables"].items():
            self.logmsg(f"  表   {name}: {len(table_rows(td))} 行, delay={td['delay_ps']}ps")
        for name in self.prog["funcs"]:
            self.logmsg(f"  函数 {name}")
        names = list(self.prog["designs"].keys())
        if not names:
            self.logmsg("文件里没有 design，无法运行", "err")
            self.status.configure(text="没有 design", fg="#c81e1e")
            self.design_box["values"] = []
            self.design_box.set("")
            return
        self.design_box["values"] = names
        self.design_name = names[0]
        self.design_box.set(self.design_name)
        self.rebuild()

    def rebuild(self):
        if not self.prog:
            return
        name = self.design_box.get() or self.design_name
        if name not in self.prog["designs"]:
            return
        self.design_name = name
        self.compiled = None
        if self.auto_compile.get():
            try:
                t0 = time.perf_counter()
                self.compiled, self.compile_stats = compile_all(self.prog, max_in=12)
                dt = (time.perf_counter() - t0) * 1000
                self.logmsg(f"自动编译 {len(self.compile_stats)} 个函数（{dt:.0f} ms）", "ok")
                for st in self.compile_stats:
                    self.logmsg(
                        f"  {st['func']} → {st['table']}  {st['rows']}/{st['total']} 行"
                        f"  delay={st['delay_ps']}ps"
                    )
            except DcsError as e:
                self.compiled = None
                self.logmsg(f"编译失败，改用结构化展开：{e}", "err")
        try:
            self.sim = build(self.prog, name, self.compiled, warn=lambda m: self.logmsg("警告：" + m, "warn"))
        except DcsError as e:
            self.sim = None
            self.logmsg(f"构建失败：{e}", "err")
            self.status.configure(text="构建失败", fg="#c81e1e")
            return

        self.running = False
        self.run_btn.configure(text="▶  运行")
        self.in_values = {n: 0 for n in self.sim.inputs}
        self.clk_val = 0
        self.clk_accum = 0.0
        self.matrix = ScanMatrix(8, 8, self.scan_hz.get())
        self._build_inputs()
        self._build_outputs()
        self._setup_matrix()
        self.refresh()
        exp = "，已用编译表替换函数" if self.compiled else ""
        self.logmsg(
            f"design {name}: {len(self.sim.insts)} 个实例，{len(self.sim.nodes)} 个节点{exp}"
        )

    def _build_inputs(self):
        for w in self.in_body.winfo_children():
            w.destroy()
        self.bit_buttons = {}
        if not self.sim.inputs:
            tk.Label(self.in_body, text="这个 design 没有输入", bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
            return
        for name, node in self.sim.inputs.items():
            row = tk.Frame(self.in_body, bg=PANEL)
            row.pack(fill="x", pady=4)
            lbl = tk.Label(
                row, text=name + ("" if node.width == 1 else f"[{node.width}]"),
                bg=PANEL, fg=TEXT, font=(FONT, 10), anchor="w", width=8,
            )
            lbl.pack(side="left")
            if node.width <= 8:
                bits = tk.Frame(row, bg=PANEL)
                bits.pack(side="left")
                for bit in range(node.width - 1, -1, -1):
                    b = tk.Button(
                        bits, text="0", width=3, font=("Consolas", 10, "bold"),
                        bg=PANEL, fg=MUTED, relief="solid", bd=1, highlightthickness=0,
                        activebackground="#eef2ff", cursor="hand2",
                        command=lambda n=name, k=bit: self.toggle_bit(n, k),
                    )
                    b.pack(side="left", padx=1)
                    self.bit_buttons[(name, bit)] = b
            else:
                var = tk.StringVar(value="0")
                e = ttk.Entry(row, textvariable=var, width=18, font=("Consolas", 10))
                e.pack(side="left")
                e.bind("<Return>", lambda ev, n=name, v=var: self.set_from_entry(n, v))
                self.bit_buttons[(name, "entry")] = var

    def _build_outputs(self):
        for w in self.out_body.winfo_children():
            w.destroy()
        self.out_widgets = []
        if not self.sim.outputs:
            tk.Label(self.out_body, text="这个 design 没有输出", bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
            return
        for name, node in self.sim.outputs.items():
            row = tk.Frame(self.out_body, bg=PANEL)
            row.pack(fill="x", pady=5)
            tk.Label(
                row, text=name + ("" if node.width == 1 else f"[{node.width}]"),
                bg=PANEL, fg=TEXT, font=(FONT, 10), anchor="w", width=8,
            ).pack(side="left")
            show = min(node.width, 16)
            c = tk.Canvas(row, width=max(1, show) * 20 + 4, height=22, bg=PANEL,
                          highlightthickness=0)
            c.pack(side="left")
            dots = []
            for i in range(show):
                x = 4 + i * 20 + 8
                dots.append(c.create_oval(x - 7, 4, x + 7, 18, fill=OFF, outline=""))
            val = tk.Label(row, text="", bg=PANEL, fg=MUTED, font=("Consolas", 9))
            val.pack(side="left", padx=(8, 0))
            self.out_widgets.append((name, c, dots, val, node.width))

    def _setup_matrix(self):
        self.matrix_cells = []
        self.matrix_src = None
        m = self.sim.matrix
        if m:
            self.matrix = ScanMatrix(m["rows"], m["cols"], self.scan_hz.get())
            self.matrix_src = m["src"]
        self._draw_matrix(force=True)

    # ================= 交互 =================
    def toggle_bit(self, name, bit):
        v = self.in_values.get(name, 0) ^ (1 << bit)
        self.in_values[name] = v
        if self.sim:
            self.sim.set_input(name, v)
            try:
                self.sim.settle()
            except DcsError as e:
                self.logmsg(str(e), "err")
        self.refresh()

    def set_from_entry(self, name, var):
        txt = var.get().strip().replace("_", "")
        try:
            v = int(txt, 2) if set(txt) <= {"0", "1"} else int(txt, 0)
        except ValueError:
            self.logmsg(f"输入 {name} 的值 {txt!r} 不是合法数字", "err")
            return
        self.in_values[name] = v
        self.sim.set_input(name, v)
        self.sim.settle()
        self.refresh()

    def _apply_scan(self):
        try:
            self.matrix.set_row_hz(float(self.scan_hz.get()))
        except tk.TclError:
            pass

    def cmd_toggle_run(self):
        if not self.sim:
            return
        self.running = not self.running
        self.run_btn.configure(text="■  停止" if self.running else "▶  运行")
        if self.running:
            self.last_tick = time.perf_counter()
            self._tick()

    def _tick(self):
        if not self.running or not self.sim:
            return
        now = time.perf_counter()
        dt = now - self.last_tick
        self.last_tick = now
        if dt > 0.2:
            dt = 0.2

        # 时钟：如果 design 里有名为 clk 的输入，就自动翻转
        if "clk" in self.sim.inputs:
            try:
                hz = max(0.2, float(self.clk_hz.get()))
            except tk.TclError:
                hz = 4.0
            half = 1.0 / (2.0 * hz)
            self.clk_accum += dt
            guard = 0
            while self.clk_accum >= half and guard < 64:
                self.clk_accum -= half
                guard += 1
                self.clk_val ^= 1
                self.in_values["clk"] = self.clk_val
                self.sim.set_input("clk", self.clk_val)
                try:
                    self.sim.settle()
                except DcsError as e:
                    self.logmsg(str(e), "err")
                    self.running = False
                    self.run_btn.configure(text="▶  运行")
                    break

        self.matrix.update(self._matrix_bits(), dt)
        self._apply_scan()
        self.refresh()
        self.root.after(30, self._tick)

    def _matrix_bits(self):
        if not self.sim or not self.matrix_src:
            return [0] * self.matrix.n
        v = self.sim.get(self.matrix_src)
        n = self.matrix.n
        return [(v >> i) & 1 for i in range(n)]

    # ================= 渲染 =================
    def refresh(self):
        if not self.sim:
            return
        for name, c, dots, val, width in self.out_widgets:
            v = self.sim.out_value(name)
            for i, dot in enumerate(dots):
                on = (v >> i) & 1
                c.itemconfigure(dot, fill=ON if on else OFF)
            if width == 1:
                val.configure(text="1" if v else "0", fg=ON if v else MUTED)
            elif width <= 16:
                val.configure(text=f"{v}  0x{v:x}  {v:0{width}b}")
            else:
                val.configure(text=f"{v}  0x{v:x}  ({bin(v).count('1')} 个 1)")

        for (name, bit), b in self.bit_buttons.items():
            if bit == "entry":
                continue
            on = (self.in_values.get(name, 0) >> bit) & 1
            b.configure(
                text="1" if on else "0",
                bg="#ffe8e6" if on else PANEL,
                fg=ON if on else MUTED,
            )
        for (name, bit), var in list(self.bit_buttons.items()):
            if bit == "entry":
                var.set(bin(self.in_values.get(name, 0))[2:])

        self._draw_matrix()
        mx_info = self.matrix.describe() if self.matrix_src else "无矩阵输出"
        self.status.configure(
            text=(
                f"仿真时间 {self.sim.t / 1000:.3f} ns   事件 {self.sim.events}   "
                f"{mx_info}"
                + (f"   查表未命中 {self.sim.missing}" if self.sim.missing else "")
            ),
            fg="#b45309" if (self.matrix_src and self.matrix.flicker_risk) else MUTED,
        )

    def _draw_matrix(self, force=False):
        cv = self.mx_canvas
        w = cv.winfo_width()
        h = cv.winfo_height()
        if w < 50 or h < 50:
            return
        m = self.matrix
        if not self.matrix_src:
            if force or not getattr(self, "_mx_empty_drawn", False):
                cv.delete("all")
                self._mx_empty_drawn = True
                cv.create_text(
                    w / 2, h / 2, text="该 design 没有 matrix 声明",
                    fill=MUTED, font=(FONT, 10),
                )
            return
        self._mx_empty_drawn = False
        pad = 10
        cell = min((w - 2 * pad) / m.cols, (h - 2 * pad - 22) / m.rows)
        if cell <= 0:
            return
        if not self.matrix_cells or force:
            cv.delete("all")
            self.matrix_cells = []
            ox = (w - cell * m.cols) / 2
            oy = pad
            for r in range(m.rows):
                for c in range(m.cols):
                    i = r * m.cols + c
                    x0 = ox + c * cell
                    y0 = oy + (m.rows - 1 - r) * cell
                    rid = cv.create_rectangle(
                        x0 + 2, y0 + 2, x0 + cell - 2, y0 + cell - 2,
                        fill=OFF, outline="",
                    )
                    self.matrix_cells.append(rid)
            cv.create_text(
                w / 2, oy + m.rows * cell + 12,
                text=f"{m.rows}×{m.cols} 扫描 · {m.frame_hz:.0f} fps",
                fill=MUTED, font=(FONT, 8),
            )
        levels = m.display()
        for i, rid in enumerate(self.matrix_cells):
            lv = levels[i] if i < len(levels) else 0.0
            cv.itemconfigure(rid, fill=lerp_color("#e9ecf1", ON, lv))
        # 当前扫描行
        cv.delete("scanrow")
        if m.rows:
            ox = (w - cell * m.cols) / 2
            oy = pad
            r = m.scan_row
            y0 = oy + (m.rows - 1 - r) * cell
            cv.create_rectangle(
                ox, y0, ox + cell * m.cols, y0 + cell,
                outline="#2f6fed", width=1, dash=(2, 3), tags="scanrow",
            )

    # ================= 命令 =================
    def cmd_compile(self):
        if not self.prog:
            return
        try:
            t0 = time.perf_counter()
            self.compiled, stats = compile_all(self.prog, max_in=12)
            dt = (time.perf_counter() - t0) * 1000
        except DcsError as e:
            self.logmsg(f"编译失败：{e}", "err")
            return
        self.logmsg(f"编译完成（{dt:.0f} ms）：", "ok")
        for st in stats:
            self.logmsg(
                f"  {st['func']} → {st['table']}  mode={st['mode']}  "
                f"{st['rows']}/{st['total']} 行 ({st['coverage'] * 100:.1f}%)  "
                f"delay={st['delay_ps']}ps"
            )
        self.auto_compile.set(True)
        self.rebuild()

    def cmd_verilog(self):
        if not self.prog:
            return
        try:
            text = to_verilog(self.prog, self.design_name, self.compiled)
        except DcsError as e:
            self.logmsg(f"导出失败：{e}", "err")
            return
        base = os.path.splitext(os.path.basename(self.path or "design"))[0]
        p = filedialog.asksaveasfilename(
            title="导出 Verilog", defaultextension=".v", initialfile=base + ".v",
            filetypes=[("Verilog", "*.v")],
        )
        if not p:
            return
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        self.logmsg(f"已导出 {p}", "ok")


def main(path=None):
    if len(sys.argv) > 1 and sys.argv[1] not in ("-h", "--help"):
        path = sys.argv[1]
    root = tk.Tk()
    try:
        style = ttk.Style()
        style.theme_use("clam")
    except tk.TclError:
        pass
    app = DcsApp(root, path)
    root.mainloop()
    return app


if __name__ == "__main__":
    main()
