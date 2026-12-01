"""DCS GUI 启动器。

    python run_gui.py                     # 空界面，进去后点"打开…"
    python run_gui.py examples/xx.dcs     # 直接载入
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dcs.gui import main  # noqa: E402

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
