"""交叉验证：前端切出的每一段，后端 `iprange` 展开后必须与用户原意同一组地址。

**为什么两端都要验。** 这次的前端缺陷正是「前端改写、后端照单全收」造成的：
前端把 `10.51.6.62,192.127.8.2` 改写成 `10.51.6.62-192.127.8.2`，后端拿到一个
语法完全合法的区间，于是老老实实按区间一算——3058434501 个地址。
**任何一端单独看都没错**，只有把「用户写的」和「前端发的」放在一起比才看得出来。

两端都验要盯三件事：
  1. **不多**：前端提交出去的地址集合 ⊆ 用户写的集合（不多探，更不会多登记）；
  2. **不少**：一个都不落（前端静默丢地址同样是错的，而且更难发现）；
  3. **不超限**：每一段单独提交都能过后端 `SCAN_LIMIT`，否则还是那句整单拒绝。

只读，不连设备、不写库：全程只调用纯函数 `expand_ip_range` / `count_ip_range`。

用法：先跑 `node check_split.js`，本脚本读它最后一行的 JSON。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))

from netpulse.iprange import SCAN_LIMIT, count_ip_range, expand_ip_range  # noqa: E402

# 只用来算「用户原意」那个集合，**不是**提交给后端的请求大小。
# 单次提交仍然按 SCAN_LIMIT 判，两处不要混。
NO_LIMIT = 1 << 20

results: list[bool] = []


def step(label: str, ok: bool, extra: str = "") -> None:
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'} {label}{(' | ' + extra) if extra else ''}")


def frontend_batches() -> dict[str, list[str]]:
    out = subprocess.run(
        ["node", str(HERE / "check_split.js")],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    payload = [line for line in out.stdout.splitlines() if line.startswith("JSON ")]
    if not payload:
        raise SystemExit(f"check_split.js 没输出 JSON，先把它跑通：\n{out.stdout}\n{out.stderr}")
    return json.loads(payload[0][len("JSON "):])


def main() -> int:
    batches = frontend_batches()
    for original, parts in batches.items():
        if parts is None:
            continue
        # 「用户原意」要按放宽的上限展开：像 `10.1.1.1-10.1.1.60、10.1.1.0/24` 这种
        # 316 个地址的原样输入本来就超过单请求上限（**这正是前端要切分的原因**），
        # 用 SCAN_LIMIT 去算「原意」会先吃到后端的拒绝，算不出可比的集合。
        intended = set(expand_ip_range(original, limit=NO_LIMIT))
        submitted: set[str] = set()
        per_part_ok = True
        over_limit: list[str] = []
        for part in parts:
            # 这里必须用真实的 SCAN_LIMIT 判：前端切得再碎也不能让某一段超限被整单拒绝
            if count_ip_range(part) > SCAN_LIMIT:
                over_limit.append(part)
                per_part_ok = False
            submitted.update(expand_ip_range(part, limit=NO_LIMIT))

        extra = submitted - intended
        missing = intended - submitted
        label = original if len(original) < 46 else original[:43] + "…"
        step(
            f"每段都不超 SCAN_LIMIT（{len(parts)} 段）· {label}",
            per_part_ok,
            f"超限段：{over_limit[:2]}",
        )
        step(f"不多探 · {label}", not extra, f"多出 {sorted(extra)[:5]}")
        step(f"不漏地址 · {label}", not missing, f"漏掉 {sorted(missing)[:5]}")

    # 用户报的那一例单独点名：报错里那个 3058434501 必须消失
    key = "10.51.6.62,192.127.8.2"
    parts = batches[key]
    step(
        "用户报的那一例：2 个地址就是 2 个地址",
        len(parts) == 1 and count_ip_range(parts[0]) == 2,
        f"{parts} → {count_ip_range(parts[0])} 个",
    )

    print("-" * 60)
    print(f"合计 {len(results)} 项，通过 {sum(results)} 项")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
