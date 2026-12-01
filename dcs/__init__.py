"""DCS —— Digital Current Script：一个描述数字电路的小语言 + 仿真器 + 编译 + GUI。"""

from .compiler import (  # noqa: F401
    compile_all,
    compile_decl_only,
    compile_func,
    critical_path,
    func_order,
)
from .errors import DcsError  # noqa: F401
from .lexer import tokenize  # noqa: F401
from .matrix import ScanMatrix  # noqa: F401
from .model import build_lut, pack, unpack  # noqa: F401
from .parser import parse, parse_file  # noqa: F401
from .sim import Sim, build, build_func  # noqa: F401
from .verilog import to_verilog  # noqa: F401

__version__ = "0.1.0"
__all__ = [
    "DcsError",
    "parse",
    "parse_file",
    "build",
    "build_func",
    "Sim",
    "compile_all",
    "compile_func",
    "to_verilog",
    "ScanMatrix",
]
