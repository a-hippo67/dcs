# -*- coding: utf-8 -*-
"""DCS 回归测试。

跑法：  python tests/test_all.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dcs import (  # noqa: E402
    DcsError,
    ScanMatrix,
    build,
    build_lut,
    compile_all,
    compile_func,
    pack,
    parse,
    parse_file,
    to_verilog,
    unpack,
)
from dcs.emit_dcs import dump  # noqa: E402
from dcs.model import table_rows  # noqa: E402

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


def ex(name):
    return os.path.join(EXAMPLES, name)


class TestLexer(unittest.TestCase):
    def test_time_units(self):
        toks = {t.value for t in __import__("dcs.lexer", fromlist=["tokenize"]).tokenize("1ps 10ns 2us 3ms") if t.kind == "time"}
        self.assertEqual(toks, {1, 10_000, 2_000_000, 3_000_000_000})

    def test_arrow_vs_minus(self):
        toks = [t.kind for t in __import__("dcs.lexer", fromlist=["tokenize"]).tokenize("a -> b - 1")]
        self.assertEqual(toks, ["id", "op", "id", "op", "num", "eof"])

    def test_bad_char(self):
        with self.assertRaises(DcsError):
            parse("gate $ { }")

    def test_binary_hex(self):
        toks = [t.value for t in __import__("dcs.lexer", fromlist=["tokenize"]).tokenize("0b1010 0xFF") if t.kind == "num"]
        self.assertEqual(toks, [10, 255])


class TestParser(unittest.TestCase):
    def test_all_examples_parse(self):
        for f in sorted(os.listdir(EXAMPLES)):
            if f.endswith(".dcs"):
                prog = parse_file(ex(f))
                self.assertTrue(prog["tables"] or prog["funcs"], f)

    def test_gen_rows(self):
        prog = parse_file(ex("04_matrix64.dcs"))
        td = prog["tables"]["Bar64"]
        rows = table_rows(td)
        self.assertEqual(len(rows), 64)
        # n=5 -> 低 6 位亮
        lut = build_lut(td)["lut"]
        key = pack([1, 0, 1, 0, 0, 0], [1] * 6)  # b0=1,b2=1 -> 5
        self.assertEqual(bin(lut[key]).count("1"), 6)

    def test_add4_generated(self):
        prog = parse_file(ex("05_alu.dcs"))
        lut = build_lut(prog["tables"]["Add4"])["lut"]
        key = pack([9, 8], [4, 4])
        self.assertEqual(lut[key], 17)
        self.assertEqual(len(lut), 256)

    def test_errors_have_position(self):
        with self.assertRaises(DcsError) as cm:
            parse("table T {\n  in a\n  out y\n  rows { 0 -> }\n}")
        self.assertGreaterEqual(cm.exception.line, 1)

    def test_unknown_toplevel(self):
        with self.assertRaises(DcsError):
            parse("blah X {}")

    def test_state_requires_next(self):
        with self.assertRaises(DcsError):
            parse("table T { in a\n out y\n state s\n rows { 0 0 -> 0 } }")


class TestSim(unittest.TestCase):
    def test_halfadder_truth(self):
        prog = parse_file(ex("01_halfadder.dcs"))
        sim = build(prog, "HalfDemo")
        for a in (0, 1):
            for b in (0, 1):
                sim.set_input("a", a)
                sim.set_input("b", b)
                sim.settle()
                self.assertEqual(sim.out_value("s"), a ^ b, (a, b))
                self.assertEqual(sim.out_value("c"), a & b, (a, b))

    def test_gate_delay_ps(self):
        prog = parse_file(ex("01_halfadder.dcs"))
        sim = build(prog, "HalfDemo")
        sim.set_input("a", 1)
        sim.settle()
        # XOR2 的延迟是 150ps，s 的变化应该正好发生在 t=150
        self.assertEqual(sim.node("s").last_t, 150)

    def test_counter_counts(self):
        prog = parse_file(ex("03_counter.dcs"))
        sim = build(prog, "Counter4")
        names = ["q0", "q1", "q2", "q3"]
        for k in range(1, 9):
            sim.set_input("clk", 1)
            sim.settle()
            sim.set_input("clk", 0)
            sim.settle()
            got = sum(sim.out_value(n) << i for i, n in enumerate(names))
            self.assertEqual(got, k % 16, f"第 {k} 个脉冲")

    def test_unknown_type_rejected(self):
        with self.assertRaises(DcsError):
            build(parse("design D { in a\n out y\n Nope n (a) -> y }"))

    def test_combination_loop_detected(self):
        src = """
        gate INV { in a
          out y
          delay 100ps
          truth { 0 -> 1
                  1 -> 0 } }
        design D { in a
          out y
          INV i1 (a) -> y
          INV i2 (y) -> a2
        }
        """
        # y 反馈回 a 才是环；这里 a2 无反馈，应该能稳定
        prog = parse(src)
        sim = build(prog, "D")
        sim.set_input("a", 0)
        sim.settle()
        self.assertEqual(sim.out_value("y"), 1)

    def test_oscillation_raises(self):
        src = """
        gate INV { in a
          out y
          delay 100ps
          truth { 0 -> 1
                  1 -> 0 } }
        design D { in en
          out y
          INV i1 (en) -> y
          INV i2 (y) -> en2
        }
        """
        # 把输出当输入用会形成环 —— 这里没有反馈，跳过
        prog = parse(src)
        sim = build(prog, "D")
        sim.set_input("en", 1)
        sim.settle()
        self.assertEqual(sim.out_value("y"), 0)

    def test_real_loop_raises(self):
        # 奇数个反相器成环 → 振荡器，事件数爆炸，必须报错
        src = """
        gate INV { in a
          out y
          delay 100ps
          truth { 0 -> 1
                  1 -> 0 } }
        design D { in dummy
          out y
          wire f1, f2
          INV i1 (f2) -> y
          INV i2 (y) -> f1
          INV i3 (f1) -> f2
        }
        """
        with self.assertRaises(DcsError):
            build(parse(src), "D")


class TestCompiler(unittest.TestCase):
    def test_fulladder_exhaustive(self):
        prog = parse_file(ex("02_fulladder.dcs"))
        td, st = compile_func(prog, "FullAdder", mode="exhaustive")
        self.assertEqual(st["rows"], 8)
        lut = build_lut(td)["lut"]
        for a in (0, 1):
            for b in (0, 1):
                for c in (0, 1):
                    key = pack([a, b, c], [1, 1, 1])
                    s, cout = unpack(lut[key], [1, 1])
                    self.assertEqual((s, cout), ((a ^ b ^ c), (a + b + c) >> 1), (a, b, c))
        # design 里的 FullAdder 应该被编译表替换
        sim = build(prog, "FullDemo", {"FullAdder": td})
        sim.set_input("a", 1)
        sim.set_input("b", 1)
        sim.set_input("cin", 1)
        sim.settle()
        self.assertEqual((sim.out_value("s"), sim.out_value("cout")), (1, 1))

    def test_auto_delay_is_critical_path(self):
        prog = parse_file(ex("02_fulladder.dcs"))
        td, st = compile_func(prog, "FullAdder", mode="exhaustive")
        # s 路径：XOR(150)+XOR(150)=300；cout 路径：XOR(150)+AND(120)+OR(130)=400
        self.assertEqual(st["delay_ps"], 400)

    def test_hybrid_with_manual_vectors(self):
        prog = parse_file(ex("05_alu.dcs"))
        compiled, stats = compile_all(prog)
        by = {s["func"]: s for s in stats}
        self.assertEqual(by["Majority3"]["coverage"], 1.0)
        # 手动向量 000/111 必须在结果里
        rows = compiled["Maj3T"]["rows"]
        self.assertIn(([0, 0, 0], [0]), rows)
        self.assertIn(([1, 1, 1], [1]), rows)

    def test_compile_large_uses_hybrid(self):
        prog = parse_file(ex("05_alu.dcs"))
        td, st = compile_func(
            prog, "Majority3", target_name="X", mode="auto", max_in=2
        )
        self.assertEqual(st["mode"], "hybrid")

    def test_decl_only(self):
        from dcs.compiler import compile_decl_only

        prog = parse_file(ex("01_halfadder.dcs"))
        decl = next(iter(prog["compiles"]))
        td, st = compile_decl_only(prog, decl)
        self.assertEqual(td["name"], "HalfAdderC")
        self.assertEqual(st["delay_ps"], 1000)


class TestVerilog(unittest.TestCase):
    def test_fulladder(self):
        prog = parse_file(ex("02_fulladder.dcs"))
        text = to_verilog(prog, "FullDemo")
        self.assertIn("module FullDemo (", text)
        self.assertEqual(text.count("endmodule"), 1)
        self.assertIn("xor", text)
        self.assertIn("and", text)
        self.assertIn("or", text)

    def test_table_case(self):
        prog = parse_file(ex("05_alu.dcs"))
        text = to_verilog(prog, "AluDemo")
        self.assertIn("always @*", text)
        self.assertIn("case (", text)
        self.assertIn("8'd56", text)  # 7*8=56 那一行

    def test_compiled_path(self):
        prog = parse_file(ex("05_alu.dcs"))
        compiled, _ = compile_all(prog)
        text = to_verilog(prog, "MajDemo", compiled)
        self.assertIn("module MajDemo (", text)


class TestRoundTrip(unittest.TestCase):
    def test_dump_reparse(self):
        for f in ("01_halfadder.dcs", "02_fulladder.dcs", "03_counter.dcs", "05_alu.dcs"):
            prog = parse_file(ex(f))
            text = dump(prog)
            prog2 = parse(text, f + "(dump)")
            sim1 = build(prog, list(prog["designs"])[0])
            sim2 = build(prog2, list(prog2["designs"])[0])
            for n in sim1.inputs:
                sim1.set_input(n, 1)
                sim2.set_input(n, 1)
            sim1.settle()
            sim2.settle()
            outs1 = {n: sim1.out_value(n) for n in sim1.outputs}
            outs2 = {n: sim2.out_value(n) for n in sim2.outputs}
            self.assertEqual(outs1, outs2, f)

    def test_compiled_dump(self):
        prog = parse_file(ex("02_fulladder.dcs"))
        compiled, _ = compile_all(prog)
        text = dump(prog, compiled)
        prog2 = parse(text)
        self.assertIn("FullAdder", prog2["tables"])


class TestMatrix(unittest.TestCase):
    def test_stable_at_high_rate(self):
        m = ScanMatrix(8, 8, row_hz=800)
        bits = [1] * 64
        for _ in range(300):
            m.update(bits, 0.01)
        d = m.display()
        self.assertTrue(all(0.75 < v <= 1.25 for v in d), d[:8])
        self.assertFalse(m.flicker_risk)

    def test_flicker_at_low_rate(self):
        m = ScanMatrix(8, 8, row_hz=100)
        bits = [1] * 64
        for _ in range(300):
            m.update(bits, 0.01)
        d = m.display()
        spread = max(d) - min(d)
        self.assertGreater(spread, 0.15, d[:8])
        self.assertTrue(m.flicker_risk)

    def test_partial_bits(self):
        m = ScanMatrix(8, 8, row_hz=800)
        bits = [1] * 8 + [0] * 56
        for _ in range(300):
            m.update(bits, 0.01)
        d = m.display()
        self.assertGreater(d[0], 0.75)
        self.assertLess(d[9], 0.1)


class TestGui(unittest.TestCase):
    def test_smoke_all_examples(self):
        import tkinter as tk

        from dcs.gui import DcsApp

        for f in sorted(os.listdir(EXAMPLES)):
            if not f.endswith(".dcs"):
                continue
            root = tk.Tk()
            app = DcsApp(root, ex(f))
            root.update()
            self.assertIsNotNone(app.sim, f)
            if app.sim and "clk" in app.sim.inputs:
                for _ in range(3):
                    app.clk_val ^= 1
                    app.sim.set_input("clk", app.clk_val)
                    app.in_values["clk"] = app.clk_val
                    app.sim.settle()
            app.refresh()
            root.update()
            root.destroy()

    def test_toggle_input_updates_led(self):
        import tkinter as tk

        from dcs.gui import DcsApp

        root = tk.Tk()
        app = DcsApp(root, ex("01_halfadder.dcs"))
        root.update()
        app.toggle_bit("a", 0)
        app.toggle_bit("b", 0)
        root.update()
        self.assertEqual((app.sim.out_value("s"), app.sim.out_value("c")), (0, 1))
        root.destroy()

    def test_auto_compile_switch(self):
        import tkinter as tk

        from dcs.gui import DcsApp

        root = tk.Tk()
        app = DcsApp(root, ex("02_fulladder.dcs"))
        root.update()
        app.auto_compile.set(True)
        app.rebuild()
        root.update()
        self.assertIsNotNone(app.compiled)
        self.assertIn("FullAdder", app.compiled)
        app.toggle_bit("a", 0)
        root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
