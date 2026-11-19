"""后端离线全量回归的 runner（V7 §30.27）。

**为什么不能直接 `unittest discover -s tests -t tests`**：`test_dm.py` 的批量写
用例在「库里最近 300 秒没人写」时会被 `dm_batch_guard` 放行，然后按水位线删
`task_runs`（2026-11-04 实测丢过约 55 行真机轮次）；`test_offline_rest.py`
的 `ReplayDmTests` 与 `test_running_config.py` 的 `ApplyLinkDmTests` 甚至没有
这道闸门。它们是**在线连库套件**，不属于离线回归，必须由单独入口显式调用。

本 runner 只排除这三组，其余与 `discover -s tests -t tests` 完全一致；不连
设备、不写真库。末行 `RESULT …` 给 `run-regression.sh` 解析，避免把「零散
skip」误判成「整批没跑」。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
TESTS = BACKEND / "tests"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(TESTS))

#: 整批在线连库套件（模块名前缀）。
ONLINE_MODULE_PREFIXES = ("test_dm.",)
#: 混在离线测试文件里的在线连库类。
ONLINE_CLASS_PARTS = ("ReplayDmTests", "ApplyLinkDmTests")

_excluded = 0


def keep(test) -> bool:
    global _excluded
    ident = test.id()
    if ident.startswith(ONLINE_MODULE_PREFIXES) or any(
            part in ident for part in ONLINE_CLASS_PARTS):
        _excluded += 1
        return False
    return True


def filtered(suite):
    out = unittest.TestSuite()
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            out.addTest(filtered(item))
        elif keep(item):
            out.addTest(item)
    return out


def main() -> int:
    suite = unittest.TestLoader().discover(
        str(TESTS), pattern="test_*.py", top_level_dir=str(TESTS))
    result = unittest.TextTestRunner(verbosity=1).run(filtered(suite))
    ok = 1 if result.wasSuccessful() else 0
    print(
        f"RESULT ran={result.testsRun} ok={ok} skipped={len(result.skipped)} "
        f"failures={len(result.failures)} errors={len(result.errors)} "
        f"online_excluded={_excluded}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
