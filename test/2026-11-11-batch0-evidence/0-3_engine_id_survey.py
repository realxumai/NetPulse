"""批次 0-3：A5 前置查库 —— switches.snmp_engine_id 形态普查（只读）。

问题（清单 A5）：`config_pack.normalize_engine_id()`（返回 ""）与
`trap_usm.normalize_engine_id()`（返回 None）两套归一化并存。若库里
`snmp_engine_id` 从不含 `.`/`-`/大小写不一致，则可安全统一到唯一出口。

本脚本只读普查：
  - 总台数、非空台数、NULL 台数
  - 含 `.` / `-` / 大小写混合（即既有大写又有小写字母）的命中清单
  - 不同值去重后的样本（脱敏：只给长度与字符类骨架，不落全值）

不写库、不连真机。
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))

from sqlalchemy import text

from netpulse.main import load_password
from netpulse.db import make_engine


def skeleton(v: str) -> str:
    """脱敏：把十六进制字符映射为类别，保留结构长度。"""
    out = []
    for ch in v:
        if ch.isdigit():
            out.append("d")
        elif ch.isalpha():
            out.append("A" if ch.isupper() else "a")
        else:
            out.append(ch)  # . / - 等原样保留
    return "".join(out)


def main() -> int:
    engine = make_engine(load_password())
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, snmp_engine_id FROM switches ORDER BY id")
        ).fetchall()

    total = len(rows)
    non_null = [r for r in rows if r[1] is not None]
    null_cnt = total - len(non_null)

    has_dot = []
    has_dash = []
    mixed_case = []
    for sid, val in non_null:
        v = str(val)
        if "." in v:
            has_dot.append(sid)
        if "-" in v:
            has_dash.append(sid)
        if any(c.islower() for c in v) and any(c.isupper() for c in v):
            mixed_case.append(sid)

    # 去重样本骨架
    seen = {}
    for sid, val in non_null:
        v = str(val)
        seen.setdefault(skeleton(v), []).append(sid)

    result = {
        "total_switches": total,
        "non_null_engine_id": len(non_null),
        "null_engine_id": null_cnt,
        "has_dot": has_dot,
        "has_dash": has_dash,
        "mixed_case": mixed_case,
        "distinct_skeletons": {
            skel: sids for skel, sids in sorted(seen.items())
        },
    }
    out = os.path.join(os.path.dirname(__file__), "0-3_engine_id_survey.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n[written] {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
