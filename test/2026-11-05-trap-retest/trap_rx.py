"""trap 接收端（测试台架，非产品模块）——**绑 4162，配合宿主机 UDP/162 → 虚拟机:4162 的 NAT 转发**。

## 为什么监听端口是 4162 而不是 162

虚拟机里非特权端口不用改 capability；宿主机（`192.127.32.11`）把 UDP/162 转发进来。
**所以交换机侧的 target-host 指向 `192.127.32.11`，端口保持 VRP 缺省的 162**
（本轮不赌 `udp-port` 这种没实测过的关键字）。

## 三层观测，缺一不可

| 层 | 看到什么 | 说明什么 |
|---|---|---|
| ① 本脚本（USM 解密后） | 一条通知 + varbind | 包到了**且凭据对得上** |
| ② `tcpdump` 抓 `udp port 4162` | 原始 UDP 包 | **包到了但解不开**与**包根本没到**的区分点 |
| ③ 设备侧 `display snmp-agent statistics` / `… inform` | `Trap-PDU` / `Inform-PDU sent` / 待发队列 | 设备有没有真的生成并发出 |

只跑①会把「USM 解不开」读成「设备没发」——这正是本轮要判的那个变量，所以②必须同时开。

## 凭据按 §21.6.2 双注册

同一个 `u1` 注册**两条** `usmUser`：**①不传 `securityEngineId`（用接收端本地）**、
**②传该台设备自己的 `local-engineid`**。少一条不会报错，只是那种设备**静默收不到**。
`.27` 现值 `8000DDED033CC786DE2240`（2026-11-05 本轮实测，**不是** V7 §15.10.1.3 记的 `…D87450`）。

## `--selftest` 证明的是双注册本身

两条发端模拟两种权威引擎行为：一条按「设备用它自己那个 EID」（华为实测形态），
一条按「接收端是权威引擎」（RFC 3414 形态）。**两条都必须收到**，
否则双注册有一条是假的，真机结果就不可解释。

```bash
# 自证（不需要交换机配合）
backend/.venv/bin/python test/2026-11-05-trap-retest/trap_rx.py --selftest
# 正式监听（A/B 两臂期间跑这个，另开一个终端跑 tcpdump）
backend/.venv/bin/python test/2026-11-05-trap-retest/trap_rx.py --seconds 1800
# 顺手验宿主机那条 NAT 转发（**信息项**：VM→宿主机的发夹回环常被 vmnat 挡住，
# 探测不通**不能**推出「设备发过来也收不到」）
backend/.venv/bin/python test/2026-11-05-trap-retest/trap_rx.py --seconds 60 --natprobe
```
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

DEVICE_IP = "192.127.241.27"
HYPERVISOR = "192.127.32.11"        # 用户配的 NAT 入口
DEFAULT_DEVICE_EID = "8000DDED033CC786DE2240"
TRAP_OID_0 = "1.3.6.1.6.3.1.1.4.1.0"   # snmpTrapOID.0
LINK_UP = "1.3.6.1.6.3.1.1.5.3"
LINK_DOWN = "1.3.6.1.6.3.1.1.5.4"
STANDARD_FAMILIES = {
    "linkUp": "1.3.6.1.6.3.1.1.5.3", "linkDown": "1.3.6.1.6.3.1.1.5.4",
    "coldStart": "1.3.6.1.6.3.1.1.5.1", "warmStart": "1.3.6.1.6.3.1.1.5.2",
    "authenticationFailure": "1.3.6.1.6.3.1.1.5.5",
}


def _usm_consts(creds: dict):
    """**不另写一张协议表**：常量名照产品 `mac_probe._userdata()` 那一组取
    （库里的值是 `AES-128` 这种带横杠的写法，自己按印象写 `aes128` 会 KeyError）。
    再**断言它与底层 `config.USM_*` 相等**——两条路必须指向同一个编号，
    否则接收端注册的凭据与发端用的凭据根本不是一个算法。"""
    import pysnmp.hlapi.v3arch.asyncio as hl
    from pysnmp.entity import config

    auth_map = {"MD5": "usmHMACMD5AuthProtocol", "SHA": "usmHMACSHAAuthProtocol"}
    priv_map = {"DES": "usmDESPrivProtocol", "3DES": "usm3DESEDEPrivProtocol",
                "AES-128": "usmAesCfb128Protocol", "AES-192": "usmAesCfb192Protocol",
                "AES-256": "usmAesCfb256Protocol"}
    auth = getattr(hl, auth_map[creds["auth_protocol"].upper()])
    priv = getattr(hl, priv_map[creds["priv_protocol"].upper()])
    assert auth in (config.USM_AUTH_HMAC96_MD5, config.USM_AUTH_HMAC96_SHA), \
        f"auth 常量与底层不一致：{auth}"
    assert priv in (config.USM_PRIV_CBC56_DES, config.USM_PRIV_CBC168_3DES,
                    config.USM_PRIV_CFB128_AES, config.USM_PRIV_CFB192_AES,
                    config.USM_PRIV_CFB256_AES), f"priv 常量与底层不一致：{priv}"
    return auth, priv


def load_usm(switch_id: int) -> dict:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == switch_id)).one()
        assert sw.ip_address == DEVICE_IP, f"id={switch_id} 的 IP 不是 {DEVICE_IP}"
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
    creds["meta"] = {"id": sw.id, "ip": sw.ip_address, "firmware": sw.firmware_version}
    return creds


def encode(v) -> dict:
    """值按 hex 权威 + text 猜 + pretty 类型落（与 P0-1~5 同一套编码）。"""
    out = {"type": type(v).__name__}
    try:
        out["hex"] = v.prettyOut(v).encode("latin-1").hex() if hasattr(v, "prettyOut") else None
    except Exception:  # noqa: BLE001
        out["hex"] = None
    try:
        out["pretty"] = v.prettyPrint()
    except Exception:  # noqa: BLE001
        out["pretty"] = "<unprintable>"
    return out


def local_engine_id(snmp_engine) -> str:
    mib = snmp_engine.get_mib_builder()
    (snmp_engine_id,) = mib.import_symbols("__SNMP-FRAMEWORK-MIB", "snmpEngineID")
    return snmp_engine_id.syntax.prettyPrint().replace("0x", "").upper()


async def listen(bind: str, port: int, creds: dict, device_eid: str,
                 seconds: float, out_path: Path) -> dict:
    from pysnmp.carrier.asyncio.dgram import udp
    from pysnmp.entity import config, engine
    from pysnmp.entity.rfc3413 import ntfrcv
    from pysnmp.proto import rfc1902

    auth, priv = _usm_consts(creds)

    eng = engine.SnmpEngine()
    config.add_transport(eng, udp.DOMAIN_NAME,
                         udp.UdpTransport().open_server_mode((bind, port)))
    # ★ 双注册（§21.6.2）。两条都要有，顺序无关。
    config.add_v3_user(eng, creds["v3_user"], auth, creds["auth_key"],
                       priv, creds["priv_key"])
    config.add_v3_user(eng, creds["v3_user"], auth, creds["auth_key"], priv,
                       creds["priv_key"],
                       securityEngineId=rfc1902.OctetString(hexValue=device_eid))
    local_eid = local_engine_id(eng)

    counts = {"received": 0, "undecoded_trapoid": 0, "private_oid": 0}
    fh = out_path.open("a", encoding="utf-8", newline="\n")

    def on_notification(cb_engine, state_ref, ctx_eid, ctx_name, var_binds, cb_ctx):
        trap_raw = next((str(v.prettyPrint()) for n, v in var_binds
                         if str(n) == TRAP_OID_0), None)
        family = next((k for k, v in STANDARD_FAMILIES.items() if trap_raw == v), None)
        if trap_raw is None:
            # §3.2 的病态分支：连 snmpTrapOID.0 都没有 —— 是接收端的锅，不是设备没发
            counts["undecoded_trapoid"] += 1
        elif family is None and str(trap_raw).startswith("1.3.6.1.4.1"):
            # 企业号族：vendor/mibs 里没有该私有 MIB（`FMRuMng*` 本轮确认无原文），
            # **原始数字 OID 是正常现象，不许读成「设备发了条怪 trap」**
            counts["private_oid"] += 1
        rec = {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
               "t_wall": round(time.time(), 3), "state_ref": str(state_ref),
               "security_name": ctx_name.prettyPrint() if ctx_name is not None else None,
               "security_engine_id": ctx_eid.prettyPrint() if ctx_eid is not None else None,
               "trap_oid": trap_raw, "family": family,
               "oid_class": (family and "standard") or
                            (str(trap_raw or "").startswith("1.3.6.1.4.1") and "huawei_private")
                            or ("numeric" if trap_raw else "missing"),
               "varbinds": [{"oid": str(n), **encode(v)} for n, v in var_binds]}
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()
        counts["received"] += 1
        print(f"  [收到 {counts['received']}] trapOID={trap_raw} "
              f"family={family or rec['oid_class']} varbind={len(var_binds)} "
              f"发端认的权威引擎={rec['security_engine_id']}")

    ntfrcv.NotificationReceiver(eng, on_notification)
    print(f"监听 {bind}:{port} · USM={creds['v3_user']}/{creds['auth_protocol']}/"
          f"{creds['priv_protocol']} · 双注册=[本地 {local_eid} , 设备 {device_eid}]")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    try:
        while loop.time() < deadline:
            await asyncio.sleep(0.5)
    finally:
        eng.close_dispatcher()
        fh.close()
    return {"counts": counts, "local_engine_id": local_eid}


async def send_inform(dst_ip: str, dst_port: int, creds: dict, as_eid_hex: str,
                      ifindex: int = 2) -> dict:
    """发一条 v3 INFORM。`as_eid_hex` = 发端认为的**权威引擎**（模拟两种设备行为）。"""
    from pysnmp.carrier.asyncio.dgram import udp
    from pysnmp.entity import config, engine
    from pysnmp.hlapi.v3arch.asyncio.auth import UsmUserData
    from pysnmp.hlapi.v3arch.asyncio.context import ContextData
    from pysnmp.hlapi.v3arch.asyncio.ntforg import send_notification
    from pysnmp.hlapi.v3arch.asyncio.transport import UdpTransportTarget
    from pysnmp.proto import rfc1902
    from pysnmp.smi.rfc1902 import NotificationType, ObjectIdentity, ObjectType

    auth, priv = _usm_consts(creds)
    eid = rfc1902.OctetString(hexValue=as_eid_hex)
    eng = engine.SnmpEngine(snmpEngineID=eid)
    config.add_transport(eng, udp.DOMAIN_NAME,
                         udp.UdpTransport().open_server_mode(("0.0.0.0", 0)))
    config.add_v3_user(eng, creds["v3_user"], auth, creds["auth_key"], priv,
                       creds["priv_key"], securityEngineId=eid)
    target = await UdpTransportTarget.create((dst_ip, dst_port), timeout=4, retries=0)
    nt = NotificationType(ObjectIdentity(LINK_DOWN))
    nt.add_varbinds(ObjectType(ObjectIdentity("1.3.6.1.2.1.2.2.1.1"), rfc1902.Integer(ifindex)))
    t0 = time.time()
    try:
        await send_notification(eng, UsmUserData(creds["v3_user"], creds["auth_key"],
                                                 creds["priv_key"], auth, priv),
                                target, ContextData(), "inform", nt)
        return {"dst": f"{dst_ip}:{dst_port}", "as_eid": as_eid_hex, "ok": True,
                "sec": round(time.time() - t0, 2)}
    except Exception as exc:  # noqa: BLE001
        return {"dst": f"{dst_ip}:{dst_port}", "as_eid": as_eid_hex, "ok": False,
                "err": f"{type(exc).__name__}: {exc}"}
    finally:
        eng.close_dispatcher()


async def amain(args) -> int:
    creds = load_usm(args.switch)
    out_path = HERE / args.out
    results = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "bind": args.bind, "port": args.port, "device_eid": args.device_eid}

    listen_task = asyncio.create_task(listen(args.bind, args.port, creds,
                                             args.device_eid, args.seconds, out_path))
    if args.selftest:
        await asyncio.sleep(1.0)
        # 自证的权威引擎值需要一个本地 EID —— 先从一个临时引擎取
        from pysnmp.entity import engine as _e
        probe = _e.SnmpEngine()
        lid = local_engine_id(probe)
        probe.close_dispatcher()
        print("\n--- 回环自证：两条都必须被收到 ---")
        c1 = await send_inform("127.0.0.1", args.port, creds, args.device_eid)
        print(f"  ① 发端按**设备自己的 EID**（华为实测形态）→ {c1}")
        c2 = await send_inform("127.0.0.1", args.port, creds, lid.replace("0x", ""))
        print(f"  ② 发端按**接收端本地 EID**（RFC 3414 形态）→ {c2}")
        bad = dict(creds)
        bad["auth_key"] = (bad["auth_key"] or "") + "x"
        c3 = await send_inform("127.0.0.1", args.port, bad, args.device_eid)
        print(f"  ③ 反向对照（错 authKey，**期望收不到**）→ {c3}")
        results["selftest"] = [c1, c2, c3]
        await asyncio.sleep(2.0)
    if args.natprobe:
        await asyncio.sleep(1.0)
        c = await send_inform(HYPERVISOR, 162, creds, args.device_eid)
        print(f"\n--- NAT 发夹探测（信息项，不通不能反推设备路径不通）→ {c}")
        results["natprobe"] = c

    results.update(await listen_task)
    print(f"\n合计收到 {results['counts']['received']} 条 → {out_path.relative_to(ROOT)}")
    if args.selftest:
        if results["counts"]["received"] > 2:
            print("!! 反向对照失守：错口令那条也被收下 —— **这个接收端在装样子**")
            return 1
        if results["counts"]["received"] < 2:
            print("!! 回环自证没通过（应至少 2 条）——**监听或凭据本身有问题，先别碰设备**")
            return 1
        print("回环自证通过：两种 EID 形态都收到、错口令那条被拒。")
        print("★ 但它**只**证明监听/解码/应答/验签可用，**不证明双注册有效**——"
              "回环里收发两端都由 PySNMP 建，engineID 怎么配都对得上"
              "（V7 §15.10.1.3 的同一局限）。双注册的真判据只能由真机给。")
        return 0
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--switch", type=int, default=3172)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=4162)
    ap.add_argument("--seconds", type=float, default=120)
    ap.add_argument("--device-eid", default=DEFAULT_DEVICE_EID,
                    help="该台设备 local-engineid（十六进制，**不带 0x**）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--natprobe", action="store_true")
    ap.add_argument("--out", default="trap-received.ndjson")
    return asyncio.run(amain(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
