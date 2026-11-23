"""隔离 VLAN 的**当场只读核对**（P2，2026-11-19）。

页面加载仍只读配置备份；只有人点「当场核对」才走这里。行为边界：

- 只发一条 `display vlan <vid>`（`display` 族无副作用），不 `save`、不改配置；
- 取 per-host 锁（Redis），拿不到就返回 `unknown`，**不抢采集的锁**；
- 不写库、不覆盖 `config_backups`；
- 回显含 `does not exist` → `absent`；VID 表出现该 VLAN → `present`；
  其余一律 `unknown`，不猜。

**为什么不用 SNMP**：`.26`（`V200R010C00SPC600`）实测 Q-BRIDGE 静态表与
current 表对**不存在**的 VLAN 3500/3999 同样返回 `present`（`rowStatus=1`、
`egressPorts` 与 VLAN 1 相同、current 表把索引按 1..N 连续列出），而同一时刻
CLI `display vlan 3999` 回 `Error: The VLAN does not exist.`。两套取数直接矛盾，
且 CLI 是设备自己的权威口径 ⇒ 华为这个固件的 Q-BRIDGE 表不能用来证明 VLAN
存在。只读探针与原始回显见
`test/2026-11-19-isolate-vlan-26/evidence/vlan_oid_probe.json`。
"""
from __future__ import annotations

from datetime import datetime, timezone

from netpulse.host_lock import RedisHostLock, redis_client

CHECK_TIMEOUT_SEC = 40.0


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_vlan_display(text: str, vlan_id: int) -> dict:
    """`display vlan <vid>` 的回显 → `present` / `absent` / `unknown`。

    `present` 的判据是 **VID 表里有一行第一个字段等于该 VLAN**：
    `321  common  UT:GE0/0/1(U) ...`、`321  enable  default ...` 都算。
    不用子串（`VLAN 0321` 在描述列里也会出现，`313` 会被 `3130` 命中）。
    """
    if "does not exist" in text.lower():
        return {"kind": "absent", "error": None, "line": None}
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == str(vlan_id) and len(parts) >= 2:
            return {"kind": "present", "error": None, "line": line.strip()}
    snippet = " | ".join(text.strip().splitlines()[:3])[:200]
    return {"kind": "unrecognized", "error": f"回显无法判定: {snippet}", "line": None}


def check_vlan(switch, keys, *, vlan_id: int) -> dict:
    """在调用线程里跑完一次只读核对；返回 `kind` + `checked_at`。"""
    checked_at = _now()
    client = redis_client()
    if client is None:
        return {"kind": "lock_unavailable", "error": "redis_unavailable",
                "checked_at": checked_at}
    lock = RedisHostLock(client)
    try:
        acquired = lock.try_acquire(int(switch.id))
    except Exception as exc:  # noqa: BLE001
        return {"kind": "lock_unavailable", "error": type(exc).__name__,
                "checked_at": checked_at}
    if not acquired:
        return {"kind": "lock_busy", "error": "per_host_lock_busy",
                "checked_at": checked_at}

    channel = None
    try:
        from netpulse.enforce_service import close_channel, connect

        try:
            channel = connect(switch, keys)
        except Exception as exc:  # noqa: BLE001 —— 缺凭证/连不上都是「不知道」
            message = f"{type(exc).__name__}: {exc}"[:200]
            # 「没配 SSH 凭证」与「网络/认证失败」处置不同：前者去补档案，后者查设备，
            # 不能都写成 `no_credentials`。
            kind = "no_credentials" if "凭证" in str(exc) else "error"
            return {"kind": kind, "error": message, "checked_at": checked_at}
        text = channel.conn.send_command(
            f"display vlan {vlan_id}", read_timeout=CHECK_TIMEOUT_SEC)
        result = parse_vlan_display(str(text), vlan_id)
        result["checked_at"] = checked_at
        return result
    except Exception as exc:  # noqa: BLE001
        return {"kind": "error", "error": f"{type(exc).__name__}: {exc}"[:200],
                "checked_at": checked_at}
    finally:
        if channel is not None:
            from netpulse.enforce_service import close_channel

            close_channel(channel)
        try:
            lock.release(int(switch.id))
        except Exception:  # noqa: BLE001 —— 释放失败不改变这次只读结论
            pass
