"""只读验收：`ignored_type` 的 OID 明细（V7 §30.23，2026-11-10）。

## 它回答什么

`ignored_type` 以前只有总数，后来加了「按源 IP」——仍答不出**是哪一类事件**。
本脚本读 listener 发布在 Redis 的那份快照，把两个维度并排打出来：

- `ignored_by_source`：谁在发；
- `ignored_by_oid`   ：哪一类（OID）、各几条、分别由谁发。

## 三态必须分开读

```
None  = 这个 listener 进程没有上报这一项（旧版本代码，需重启）
{}    = 上报了，但一条被忽略的事件都没有
明细  = 真的有
```

`None` 折成 `{}` 就是「没数据」被读成「没有事件」——这正是要避免的那种同形。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-ignored-oid/verify_ignored_oid.py
    .venv/bin/python ../test/2026-11-10-trap-ignored-oid/verify_ignored_oid.py --json

**只读**：不写 Redis、不连设备、不碰库。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from netpulse import trap_stats                                   # noqa: E402
from netpulse.host_lock import redis_client                       # noqa: E402


def _text(value):
    """Redis 客户端未开 `decode_responses`，读回来可能是 bytes。

    只影响本脚本的显示：`b'2026-…'` 打印出来像个缺陷，而它只是编码形态。
    **不改** `read_published` 的返回类型——那是 api 与 listener 共用的契约，
    为了好看去改它，等于让「谁负责解码」这件事多一个所有者。
    """
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return repr(value)
    return value


def main() -> int:
    client = redis_client()
    published = trap_stats.read_published(client)
    if published is None:
        print("读取不到计数快照：listener 可能没在跑（或从未上报）。")
        print("这不是「没有忽略事件」——先确认 netpulse-trap-listener 状态。")
        return 2

    counts = published.get("counts") or {}
    by_source = published.get("ignored_by_source")
    by_oid = published.get("ignored_by_oid")

    if "--json" in sys.argv:
        print(json.dumps({
            "published_at": _text(published.get("published_at")),
            "ignored_type_total": counts.get("ignored_type", 0),
            "ignored_by_source": by_source,
            "ignored_by_oid": by_oid,
        }, ensure_ascii=False, indent=2))
        return 0

    print("快照时刻：", _text(published.get("published_at")))
    print("packets_seen =", published.get("packets_seen"),
          "decoded_ok =", published.get("decoded_ok"),
          "ignored_type =", counts.get("ignored_type", 0))

    print("\n[按来源] ", end="")
    if by_source is None:
        print("None（该进程没上报这一项）")
    elif not by_source:
        print("{}（上报了，但没有忽略事件）")
    else:
        print(", ".join(f"{ip}×{n}" for ip, n in
                        sorted(by_source.items(), key=lambda kv: -kv[1])))

    print("\n[按 OID]")
    if by_oid is None:
        print("  None —— 当前 listener 进程**没有上报 OID 明细**。")
        print("  这是「旧版本代码」，不是「没有忽略事件」：")
        print("  在有 OID 分桶的代码里，一条都没忽略会是 `{}`（下面那种）。")
        print("  ⇒ 需要重启 `netpulse-trap-listener`（宿主机执行）。")
        return 3
    if not by_oid:
        print("  {} —— 上报了，但一条被忽略的事件都没有。")
        return 0

    total = sum(int(item.get("count") or 0) for item in by_oid.values())
    for oid, item in sorted(by_oid.items(),
                            key=lambda kv: -int(kv[1].get("count") or 0)):
        sources = item.get("sources") or {}
        source_text = ("来自 " + "、".join(f"{ip}×{n}" for ip, n in sorted(sources.items()))
                       if sources else "来源未记录")
        print(f"  {item.get('count')} 条  {oid}  {source_text}")
    print(f"\n  合计 {total} 条，分属 {len(by_oid)} 个 OID。")

    if trap_stats.IGNORED_OID_OVERFLOW in by_oid:
        print(f"  注意：有 {by_oid[trap_stats.IGNORED_OID_OVERFLOW].get('count')} 条"
              f"落在 `{trap_stats.IGNORED_OID_OVERFLOW}`，说明 OID 种类超过上限"
              f"（{trap_stats.IGNORED_OID_LIMIT}）——需要按源设备逐个看。")

    print("\n查名字：去该台设备上 `display snmp-agent trap all` 对照 Trap-Name 列"
          "（本项目不猜 OID 的名字）。")
    global_total = int(counts.get("ignored_type") or 0)
    if total != global_total:
        print(f"\n**对不上**：明细合计 {total} != ignored_type 总数 {global_total}。"
              "分桶与总数不一致说明有计数漏记，按缺陷处理。")
        return 4
    print(f"对账：明细合计 {total} == ignored_type 总数 {global_total} ✔")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
