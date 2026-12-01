# DCS — Digital Current Script

一个描述数字电路的小语言：**门 → 集成电路 → 真值表 → 可运行的顶层设计**，
带 ps 级延迟仿真、函数→真值表编译、Verilog 导出、Tkinter 图形界面（开关 + LED + 8x8 扫描矩阵）。

纯 Python 标准库实现（Tkinter GUI），零第三方依赖。

## 快速开始

```bash
# 图形界面（开关点一下，LED 就亮）
python run_gui.py examples/04_matrix64.dcs

# 命令行
python -m dcs run examples/02_fulladder.dcs --set a=1 --set b=1 --set cin=1
python -m dcs gui  examples/01_halfadder.dcs
```

## 目录

```
dcs/
  spec.md            语言规范（先看这个）
  run_gui.py         GUI 启动器
  dcs/
    lexer.py         词法
    parser.py        语法 → AST
    model.py         位向量打包 / 表达式求值 / LUT 构建
    sim.py           网表展开 + 事件驱动仿真（延迟语义见 spec §9）
    compiler.py      func → 真值表（穷举/随机/定向混合，自动关键路径延迟）
    verilog.py       导出 Verilog-2001
    emit_dcs.py      AST → .dcs 源码（编译产物固化）
    matrix.py        8x8 矩阵扫描的视觉暂留模型
    gui.py           Tkinter 界面
    cli.py           命令行
  examples/          5 个示例，从半加器到 64 格扫描矩阵
  tests/test_all.py  回归测试（33 项）
  tools/shot.py      GUI 截图（无头验证用）
```

## 测试

```bash
python tests/test_all.py     # 33 项，当前全绿
```

覆盖：词法/语法（含报错定位）、半加器真值、门延迟 ps 精确时刻、状态真值表计数、
穷举编译与关键路径延迟、手动测试规则、Verilog 结构、dump 回读一致性、
扫描矩阵（高帧率稳定 / 低帧率屏闪）、GUI 无头冒烟。

## 示例一览

| 文件 | 演示内容 |
| --- | --- |
| `01_halfadder.dcs` | gate + func + table + compile + design 全套 |
| `02_fulladder.dcs` | 层次化（func 套 func）+ 自动编译 |
| `03_counter.dcs` | 带状态真值表（下降沿 T 触发器 → 4 位计数） |
| `04_matrix64.dcs` | gen 脚本生成 64 行表 + 8x8 扫描矩阵 |
| `05_alu.dcs` | 256 行 gen 表 + hybrid 编译 + 手动测试规则 |
