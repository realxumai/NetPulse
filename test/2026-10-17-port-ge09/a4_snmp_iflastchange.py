"""档 A4：`.26` 的 SNMP 侧基线 —— `sysUpTime.0` 与 GE0/0/9 的 ifIndex / `ifLastChange` / 运行态。

**为什么现在做**：B8（恢复验证）要用「链路真的断了又真的回来了」作判据，
而 `ifLastChange` 给出的是**设备自己认的变化时刻**，比人看 `display interface` 更硬。
`ifLastChange` 是 TimeTicks（1/100 秒），不是毫秒——算错只会差 100 倍，仍然像模像样。

**OID 已对着 `vendor/mibs` 核过，不用记忆值**：
  - `1.3.6.1.2.1.1.3.0`  sysUpTime.0
  - `1.3.6.1.2.1.2.2.1.2`  ifDescr（找 GE0/0/9 的 ifIndex；**不用 ifAlias**——822 上那条列报错）
  - `1.3.6.1.2.1.2.2.1.8`  ifOperStatus
  - `1.3.6.1.2.1.2.2.1.9`  ifLastChange
`ifLastChange` 是 `ifEntry` 的**第 9 个子 OID**（`.9`），不是 `.32`。

只读。不写库。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SWITCH_ID = 111
PORT_FULL = "GigabitEthernet0/0/9"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"
IF_LAST_CHANGE = "1.3.6.1.2.1.2.2.1.9"
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"

OUT = Path(__file__).resolve().parent / "a4_snmp_baseline.json"


def credentials() -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys(
        (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    )
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.snmp_profile_id)).one()
        creds = {
            "ip_address": sw.ip_address,
            "snmp_version": prof.snmp_version,
            "community": decrypt(keys, prof.snmp_community_encrypted) if prof.snmp_community_encrypted else "",
            "v3_user": prof.snmp_v3_user,
            "auth_protocol": prof.snmp_auth_protocol,
            "priv_protocol": prof.snmp_priv_protocol,
            "auth_key": decrypt(keys, prof.snmp_auth_key_encrypted) if prof.snmp_auth_key_encrypted else "",
            "priv_key": decrypt(keys, prof.snmp_priv_key_encrypted) if prof.snmp_priv_key_encrypted else "",
        }
    # 口令不落盘、不打印：只保留「有没有」
    return {
        "ip_address": creds["ip_address"],
        "snmp_version": creds["snmp_version"],
        "community": creds["community"],
        "v3_user": creds["v3_user"],
        "auth_protocol": creds["auth_protocol"],
        "priv_protocol": creds["priv_protocol"],
        "auth_key": creds["auth_key"],
        "priv_key": creds["priv_key"],
    }


async def run() -> dict:
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd,
    )

    from netpulse.mac_probe import _userdata
    from netpulse.snmp_walk import walk_column

    creds = credentials()
    userdata = _userdata(creds)
    result: dict = {
        "ip": creds["ip_address"],
        "snmp_version": creds["snmp_version"],
        "v3_user": creds["v3_user"],
        "port": PORT_FULL,
    }

    # ① 找 ifIndex。用产品自己的 walk_column（AGENTS.md：SNMP walk 只有一份实现）
    # walk_column 返回 (rows, report)；report["completed"] 只在 stop_reason=="end_of_column" 时为真
    rows, report = await walk_column(creds, userdata, IF_DESCR, method="bulk")
    result["ifdescr_report"] = {
        "rows": len(rows),
        "completed": report["completed"],
        "stop_reason": report.get("stop_reason"),
    }
    ifindex = None
    # `walk_column` 的 rows 第一项是**完整 OID**（`1.3.6.1.2.1.2.2.1.2.13`），不是裸索引 `13`。
    # 直接拿它当索引再拼一次 OID，会得到 `…1.2.1.2.2.1.2.13.1.3.6.1.2.1.2.2.1.2.13` 这种双重索引，
    # 设备回 `No Such Instance` —— **看起来像设备没有这列，其实是我拼错了 OID**。
    prefix = IF_DESCR + "."
    for oid, value in rows:
        if value.strip() == PORT_FULL and oid.startswith(prefix):
            ifindex = oid[len(prefix):]
            break
    result["ifindex"] = ifindex
    result["matched_full_oid"] = (prefix + ifindex) if ifindex else None
    if ifindex is None:
        result["error"] = "ifDescr 里找不到该口"
        return result

    # ② 定点 GET 四个标量
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=8, retries=1)
    oids = [SYS_UPTIME, f"{IF_OPER}.{ifindex}", f"{IF_LAST_CHANGE}.{ifindex}",
            f"{IF_ADMIN}.{ifindex}"]
    _ei, es, _idx, vbs = await get_cmd(
        engine, userdata, target, ContextData(),
        *[ObjectType(ObjectIdentity(o)) for o in oids],
    )
    scalars = {}
    for o, vb in zip(oids, vbs):
        # `str(vb)` 给的是 MIB 符号形式（`SNMPv2-MIB::sysUpTime.0 = 2550856`），不能直接 int()。
        # PySNMP 的 varbind 是 `VarBind(oid, value)`：**`vb[0]` 是 OID，`vb[1]` 才是值**
        # （仓库里 `probe_fdb_getnext.varbind_value()` 早就写的是 `varBinds[0][1]`）。
        # 我先试了 `vb[0]`，`int()` 抛 TypeError 被 except 吞掉 → 四个值全是 `null`，
        # 而设备那边回的是正常的 `= 1` / `= 645589`。**静默吞异常把「取值错」伪装成「没采到」。**
        try:
            value = int(vb[1])
        except (TypeError, ValueError, IndexError) as exc:
            value = None
            result.setdefault("decode_errors", []).append(f"{o}: {type(exc).__name__}: {exc}")
        scalars[o] = {"raw": str(vb), "int": value}
    result["scalars"] = scalars
    result["sys_uptime_ticks"] = scalars[SYS_UPTIME]["int"]
    result["if_last_change_ticks"] = scalars[f"{IF_LAST_CHANGE}.{ifindex}"]["int"]
    result["if_oper_status"] = scalars[f"{IF_OPER}.{ifindex}"]["int"]
    result["if_admin_status"] = scalars[f"{IF_ADMIN}.{ifindex}"]["int"]
    if result["sys_uptime_ticks"] is None or result["if_last_change_ticks"] is None:
        result["error"] = "标量没解出整数"
        return result
    # `0` 是**合法值**（该口自 NMS 子系统上次初始化后没变过），不是「没采到」
    result["if_last_change_is_zero"] = result["if_last_change_ticks"] == 0
    # 变化时刻 = 采集时刻 − (sysUpTime − ifLastChange) / 100，**TimeTicks 是 1/100 秒不是毫秒**
    result["last_change_seconds_ago"] = round(
        (result["sys_uptime_ticks"] - result["if_last_change_ticks"]) / 100.0, 1)
    return result


def main() -> None:
    result = asyncio.run(run())
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("落盘:", OUT)


if __name__ == "__main__":
    main()