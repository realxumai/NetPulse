"""批次 0-1：A2 对拍 —— 两套 target-host 解析口径在真库备份上的分歧（只读）。

问题（清单 A2）：`switch_capability.parse_target_hosts()`（宽松，只要求
`address udp-domain`）与 `config_pack.target_host_entries()`（严格，还要求
`securityname` 且字段数 >= 8）两套口径并存，能力页与下发前置可能判得不一样。

本脚本对真库 `config_backups` **每台最新一份**（先建 `switch_id -> backup`
映射再 `.get()`，防笛卡尔积），同时跑两套解析，输出三类计数：
  - 两套一致（都认 / 都不认）
  - 仅宽松口径认（有 target-host 行但缺 securityname 或字段数不足）
  - 仅严格口径认（理论不该出现，出现即告警）

管理 IP 不落产品包：清单只输出 switch_id 与行数，行原文用「去掉 IP 后的
结构骨架」脱敏。不连真机、不写库。
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))

from netpulse.main import load_password
from netpulse.db import make_engine
from netpulse import switch_capability as sc
from netpulse import config_pack as cp

from sqlalchemy import text

_IP_RX = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


def mask_line(line: str) -> str:
    """把行里的 IP 替换为 <ip>，保留结构。"""
    return _IP_RX.sub("<ip>", line)


def main() -> int:
    engine = make_engine(load_password())
    with engine.connect() as conn:
        # 每台最新一份：switch_id -> (id, content)
        rows = conn.execute(
            text("""
            SELECT cb.switch_id, cb.id, cb.content
            FROM config_backups cb
            JOIN (
                SELECT switch_id, MAX(created_at) AS latest
                FROM config_backups
                GROUP BY switch_id
            ) latest ON cb.switch_id = latest.switch_id
                     AND cb.created_at = latest.latest
            ORDER BY cb.switch_id
            """)
        ).fetchall()

    consistent = 0
    loose_only = 0
    strict_only = 0
    loose_only_detail = []   # (switch_id, 宽松认行数, 严格认行数, 结构骨架)
    strict_only_detail = []

    for switch_id, backup_id, content in rows:
        config_text = content or ""
        loose = sc.parse_target_hosts(config_text)
        strict = cp.target_host_entries(config_text)
        loose_n = len(loose)
        strict_n = len(strict)

        if (loose_n == 0) == (strict_n == 0):
            consistent += 1
        elif loose_n > 0 and strict_n == 0:
            loose_only += 1
            # 找出「宽松认、严格不认」的那几行，输出结构骨架
            skeletons = []
            for line in _lines(config_text):
                parts = line.split()
                if parts[:2] == ["snmp-agent", "target-host"]:
                    ok_loose = ("udp-domain" in parts) and parts[2] in ("trap", "inform")
                    ok_strict = (
                        len(parts) >= 8
                        and parts[2] in ("trap", "inform")
                        and "udp-domain" in parts
                        and "securityname" in parts
                    )
                    if ok_loose and not ok_strict:
                        skeletons.append(mask_line(line))
            loose_only_detail.append({
                "switch_id": switch_id,
                "loose_rows": loose_n,
                "strict_rows": strict_n,
                "skeletons": skeletons,
            })
        else:
            strict_only += 1
            strict_only_detail.append({"switch_id": switch_id,
                                       "loose_rows": loose_n,
                                       "strict_rows": strict_n})

    result = {
        "total_switches_with_backup": len(rows),
        "consistent": consistent,
        "loose_only": loose_only,
        "strict_only": strict_only,
        "loose_only_detail": loose_only_detail,
        "strict_only_detail": strict_only_detail,
    }
    out = os.path.join(os.path.dirname(__file__), "0-1_target_host_diff.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n[written] {out}")
    return 0


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


if __name__ == "__main__":
    sys.exit(main())
