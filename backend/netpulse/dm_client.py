"""让 dmPython 在 connect 前找得到加密库。

wheel 里的 dmssl/ssleay32.dll 依赖 libcrypto-3-x64.dll，但 wheel 没有带上这个文件。
"""

import os
from pathlib import Path

_READY = False


def prepare() -> None:
    global _READY
    if _READY:
        return
    import dmPython

    base = Path(dmPython.__file__).resolve().parent
    native = Path(__file__).resolve().parents[2] / "vendor" / "native" / "win_amd64"
    for folder in (base, base / "dmssl", native):
        if not folder.is_dir():
            continue
        os.add_dll_directory(str(folder))
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
    _READY = True
