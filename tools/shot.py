"""给 GUI 拍张图（无头验证用）。

python tools/shot.py examples/04_matrix64.dcs out.png [clk_edges]
"""
import ctypes
import os
import sys
import tkinter as tk

from PIL import ImageGrab

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dcs.gui import DcsApp  # noqa: E402


def _dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _window_rect(root):
    import ctypes

    hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
    rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
    if rect is None:
        from ctypes import wintypes

        rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "examples/01_halfadder.dcs"
    out = sys.argv[2] if len(sys.argv) > 2 else "shot.png"
    edges = int(sys.argv[3]) if len(sys.argv) > 3 else 12

    _dpi_aware()
    root = tk.Tk()
    app = DcsApp(root, path)
    root.update()
    app.logmsg("screenshot mode", "ok")

    if app.sim and "clk" in app.sim.inputs:
        for _ in range(edges):
            app.clk_val ^= 1
            app.sim.set_input("clk", app.clk_val)
            app.in_values["clk"] = app.clk_val
            app.sim.settle()
    # 让矩阵扫描积分几帧
    for _ in range(40):
        app.matrix.update(app._matrix_bits(), 0.03)
        root.update()
    app.refresh()
    root.attributes("-topmost", True)
    root.lift()
    root.update_idletasks()
    root.update()

    img_all = ImageGrab.grab(all_screens=True)
    sw, sh = img_all.size
    lw = root.winfo_screenwidth()
    lh = root.winfo_screenheight()
    sx = sw / float(lw)
    sy = sh / float(lh)
    # 客户区原点 + 边框/标题栏修正
    x = int((root.winfo_rootx() - 8) * sx)
    y = int((root.winfo_rooty() - 31) * sy)
    w = int((root.winfo_width() + 16) * sx)
    h = int((root.winfo_height() + 39) * sy)
    img = img_all.crop((max(0, x), max(0, y), max(0, x) + w, max(0, y) + h))
    img.save(out)
    print(f"saved {out} {img.size}")
    root.destroy()


if __name__ == "__main__":
    main()
