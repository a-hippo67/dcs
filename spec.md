# DCS 语言规范（Digital Current Script）

版本 0.1 · 2026-11-25

DCS 用"电路的写法"来描述数字逻辑：**门 → 集成电路 → 真值表 → 可运行的顶层设计**。
它自带仿真器（带 ps 级延迟）、编译器（函数 → 真值表）、Verilog 导出和图形界面。

---

## 1. 顶层声明（顺序无关）

```dcs
gate   NAME { ... }        # 基本门，ps 级延迟
table  NAME { ... }        # 真值表，ns 级延迟
func   NAME { ... }        # 集成电路，运行时按结构展开
compile FUNC as NAME { }   # 把 func 编译成真值表
design NAME { ... }        # 可运行顶层（GUI 的开关和 LED）
```

注释：`#` 或 `//` 到行尾。缩进、换行自由。

## 2. 端口

```
in  a, b            # 1 位
out s[4]            # 4 位总线，取值 0..15
state qs, qp        # 状态端口（记忆）
```

每个端口一个整数，多 bit 端口写成十进制 / `0b1010` / `0x1F`。
真值表每一行的**键 = 输入端口 + 状态端口**（第一个端口在最高位），**值 = 输出端口**。

## 3. 变量：基本门（gate）

```dcs
gate AND2 {
  in a, b
  out y
  delay 120ps          # 可省略，默认 100ps
  truth {
    0 0 -> 0
    0 1 -> 0
    1 0 -> 0
    1 1 -> 1
  }
}
```

## 4. 函数：集成电路（func）

运行时按结构展开成网表。可以实例化 gate、table、**其他 func**（层次化）。

```dcs
func FullAdder {
  in a, b, cin
  out s, cout
  wire t1, t2, t3                     # 中间连线，可省略（未声明的名字自动建线）
  HalfAdder h1 (a, b)    -> (t1, t2)  # 多输出
  HalfAdder h2 (t1, cin) -> s         # 单输出简写
  OR2       u  (t2, t3)  -> cout
}
```

实例参数只能是信号名或常量：`(a, 0, 0b11)`。

## 5. 真值表（table）—— 三种生成方式

```dcs
table HalfAdderT {
  in a, b
  out s, c
  delay 250ps               # 可省略，默认 10ns
  rows {                    # ① 直接定义
    0 0 -> 0 0
    0 1 -> 1 0
    1 0 -> 1 0
    1 1 -> 0 1
  }
}
```

**② 脚本生成**（gen 支持 `for var in lo..hi` 嵌套、四则/移位/比较表达式）：

```dcs
table Add4 {
  in a[4], b[4]
  out s[5]
  gen {
    for i in 0..255 {
      yield (i & 15), ((i >> 4) & 15) -> ((i & 15) + ((i >> 4) & 15))
    }
  }
}
```

**③ 函数编译**：见第 7 节 `compile`。

## 6. 扩展真值表：带历史的真值表（state）

键里带状态，同一组输入在不同历史下输出不同 —— 0→1 边沿检测这类行为：

```dcs
table TFF {                 # 下降沿 T 触发器
  in clk
  out q
  state qi, qp              # qi=输出记忆, qp=上一拍 clk 电平
  delay 5ns
  rows {
    # clk qi qp -> q
    0    0   0   ->  0
    0    0   1   ->  1        # 下降沿，翻转
    0    1   0   ->  1
    0    1   1   ->  0        # 下降沿，翻转
    1    0   0   ->  0
    1    0   1   ->  0
    1    1   0   ->  1
    1    1   1   ->  1
  }
  next {
    qi = q          # 状态更新表达式，可用 输入/输出/旧状态
    qp = clk
  }
}
```

## 7. 编译：func → 真值表

```dcs
compile FullAdder as FullAdderT {
  mode auto          # auto | exhaustive | random | vectors | hybrid
  vectors {          # 手动测试规则，定向覆盖特殊情况
    1 1 1
    0 0 0
  }
  random 256         # 随机向量条数
  max_in 12          # 输入超过几位就不穷举
  delay 2ns          # 省略则自动取电路关键路径
}
```

* `auto`：输入总位数 ≤ max_in 就穷举，否则 hybrid。
* `hybrid`：手动向量 + 边界向量（全0/全1/独热/单点反相）+ 随机。
* 没覆盖到的组合在仿真时输出 0 并计数警告（GUI 状态栏显示"查表未命中"）。

## 8. 可运行顶层（design）

```dcs
design Matrix64 {
  in clk
  out bar[64]
  TFF  t0 (clk) -> b0
  ...
  Bar64 u (b0, b1, b2, b3, b4, b5) -> bar
  matrix 8 8 = bar     # 把 64 位输出接到 8x8 扫描矩阵面板
}
```

`in` 端口 → GUI 里的开关（点击切换）；`out` 端口 → LED。
若输入里有名为 `clk` 的端口，"运行"时会按设定频率自动翻转。

## 9. 延迟

| 对象     | 默认        | 修改方式          |
| -------- | ----------- | ----------------- |
| gate     | 100 ps      | `delay 120ps`     |
| table    | 10 ns       | `delay 5ns`       |
| 编译产物 | 关键路径(自动) | `compile` 块里的 `delay` |

时间单位：`ps` / `ns` / `us` / `ms`，内部统一为整数 ps。
仿真按事件驱动：输入在 t 变化 → 实例在 t+delay 重新求值 → 输出变化再驱动下游。

## 10. 运行

```bash
python -m dcs run     examples/02_fulladder.dcs --set a=1 --set b=1
python -m dcs table   examples/01_halfadder.dcs
python -m dcs compile examples/02_fulladder.dcs -o out.dcs
python -m dcs verilog examples/05_alu.dcs -o out.v
python -m dcs check   examples/04_matrix64.dcs
python -m dcs gui     examples/04_matrix64.dcs
```

GUI 里可以勾选 **自动编译函数为真值表** —— 所有 func 先编译成表再构建网表，
跟结构化展开两条路都走得通，结果一致（有回归测试保证）。

## 11. 变换为 Verilog

`python -m dcs verilog file.dcs -o out.v`

* 能等价于标准门（and/or/xor/nand/nor/xnor/not/buf）的实例 → 直接用 Verilog 原语；
* 其余表 → `always @* + case`；
* func 层次会被内联（扁平化），带状态的表暂不翻译（会留注释警告）。
* 生成的是 Verilog-2001 文本，机器上如装有 iverilog 可直接编译验证。

## 12. 已知边界

* 实例参数不支持位选 `a[3]`；位级行为请写在真值表里。
* 三态 / X 态未建模；未查表命中按 0 处理并计数。
* 组合环（奇数个反相器成环）会在仿真时报"事件过多"错误，属于电路写错了。
