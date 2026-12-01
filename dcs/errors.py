"""DCS 统一错误类型。"""


class DcsError(Exception):
    """带源码位置的错误。line/col 从 1 开始。"""

    def __init__(self, msg, line=0, col=0, path=None):
        self.msg = msg
        self.line = line
        self.col = col
        self.path = path
        if path and line:
            loc = f"{path}:{line}:{col}"
        elif line:
            loc = f"第 {line} 行 第 {col} 列"
        else:
            loc = ""
        super().__init__(f"{loc}: {msg}" if loc else msg)

    def brief(self):
        return self.msg
