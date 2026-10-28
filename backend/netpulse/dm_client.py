"""让 dmPython 在 connect 前找得到加密库。

Windows（wheel 为 win_amd64）下：dmssl/ssleay32.dll 依赖 libcrypto-3-x64.dll，
但 wheel 没有带上这个文件，要用 vendor/native/win_amd64 补，并显式登记 dll 目录。
Linux（manylinux wheel）下加密库已随 wheel 自带，靠 rpath 就能加载，
这里不做任何目录登记，路径按 Windows 独立判断不参与。
"""

import os
import sys
from pathlib import Path

_READY = False

_ON_WINDOWS = sys.platform == "win32"


def prepare() -> None:
    global _READY
    if _READY:
        return
    import dmPython

    if not _ON_WINDOWS:
        # Linux 轮子（manylinux_2_17）自带 .so，不需要 PATH / dll 目录兜底。
        _READY = True
        return
    base = Path(dmPython.__file__).resolve().parent
    native = Path(__file__).resolve().parents[2] / "vendor" / "native"
    native = native / "win_amd64"
    for folder in (base, base / "dmssl", native):
        if not folder.is_dir():
            continue
        os.add_dll_directory(str(folder))
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
    _READY = True
