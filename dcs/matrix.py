"""矩阵扫描显示模型（8x8 MUX 扫描）。

现实里的做法：64 个 LED 只用 8 根行线 + 8 根列线 = 16 个 IO，
同一时刻只点亮一行的 8 个 LED，快速轮转，靠视觉暂留看成整幅画面。

这里做的是"诚实"的数值模拟：
  * LED 在自己的行时隙内才可能亮，占空比 = 1/rows；
  * 眼睛用一阶低通（时间常数 eye_s）积分亮度；
  * 扫描太慢 → 亮度出现可见波动 → 屏闪。
所以把 row_hz 调低，界面上的格子会真的开始抖。
"""
import math


class ScanMatrix:
    def __init__(self, rows=8, cols=8, row_hz=600.0, eye_s=0.04):
        self.rows = rows
        self.cols = cols
        self.row_hz = float(row_hz)
        self.eye_s = float(eye_s)
        self.n = rows * cols
        self.levels = [0.0] * self.n
        self.phase = 0.0
        self.scan_row = 0

    # ---------- 参数 ----------
    @property
    def frame_hz(self):
        return self.row_hz / self.rows

    @property
    def duty(self):
        return 1.0 / self.rows

    @property
    def flicker_risk(self):
        return self.frame_hz < 50.0

    def set_row_hz(self, hz):
        self.row_hz = max(1.0, float(hz))

    # ---------- 积分 ----------
    def update(self, bits, dt_s):
        """bits: 长度 n 的 0/1 列表（不足补 0）。dt_s: 距离上一帧的真实秒数。"""
        if dt_s <= 0:
            return
        n = self.n
        rows, cols = self.rows, self.cols
        # 子步长：保证每个行时隙至少被切 4 刀
        slot = 1.0 / max(1e-9, self.row_hz)
        steps = int(math.ceil(dt_s / (slot / 4.0)))
        steps = max(1, min(steps, 240))
        h = dt_s / steps
        k = 1.0 - math.exp(-h / max(1e-6, self.eye_s))
        bits = list(bits[:n]) + [0] * max(0, n - len(bits))
        for _ in range(steps):
            self.phase = (self.phase + h * self.row_hz) % rows
            r = int(self.phase) % rows
            base = r * cols
            for i in range(n):
                on = 1.0 if (base <= i < base + cols and bits[i]) else 0.0
                self.levels[i] += (on - self.levels[i]) * k
        self.scan_row = int(self.phase) % rows

    # ---------- 读数 ----------
    def display(self):
        """归一化到 0..1 的显示亮度（把 1/rows 的占空比补偿回来）。"""
        d = self.duty
        return [min(1.0, min(1.25, b / d)) if d else 0.0 for b in self.levels]

    def mean_level(self):
        if not self.levels:
            return 0.0
        return sum(self.levels) / len(self.levels)

    def reset(self):
        self.levels = [0.0] * self.n
        self.phase = 0.0

    def describe(self):
        return (
            f"{self.rows}x{self.cols} 扫描  row={self.row_hz:.0f}Hz  "
            f"frame={self.frame_hz:.1f}Hz  duty=1/{self.rows}"
            + ("  ⚠ 屏闪风险" if self.flicker_risk else "")
        )
