"""P0-5 接收端：收**真机**华为交换机发来的 INFORM/TRAP，把解码后的 varbind 无损落盘。

## 为什么必须补这个

`backend/tests/fixtures/trap_negative.json` 的 `caveat` 写着：
「**真机华为交换机发来的 trap 能否被收下仍未测（阻塞 §21.6 apply 的 1~5 条）**」。
现有 6 个用例**全是本地回环自造**——回环发不出华为的 varbind 组合
（`linkUp`/`linkDown` + 真实 `sysName` 填充 + 时标 + 企业号前缀），
所以离线写 §3.3 接收侧与防自激环过滤时**没有任何真机原文可对照**。

## 三个必须照抄不照猜的点（都来自 AGENTS.md 的实测记录）

1. **接收端不传 `securityEngineId`** —— INFORM 的权威引擎在**接收方**。
   实测：**不传 → 收得到**；传错 → 静默收不到。
   ⚠ 「一条 usmUser 收全网」的确切含义是「engineID 只配一次（或干脆不传）」，
   **不是「engineID 可以随便填」**。
2. **USM 用户注册走 `config.add_v3_user`**，auth/priv 协议用 `config.USM_*` 常量。
3. **不用自己写应答** —— `ntfrcv.py` 的 `process_pdu` 对 `CONFIRMED_CLASS_PDUS`
   已内置 `return_response_pdu`（10-14 实测发送端拿到了应答）。

## 值怎么落

与 P0-1~4 同一套编码（`hex` 权威、`text` 猜、`pretty` 类型）：
**`prettyPrint()` 对非 ASCII 会打成乱码**，所以字节一律另存 hex。

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 catch_device_inform.py --seconds 90
```
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402  先导入，否则 dm 方言不注册
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "coll", ROOT / "test" / "2026-10-15-56813-sampling" / "collect_56813_samples.py")
coll = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(coll)

# **协议映射不重写**：与 `netpulse.mac_probe._userdata()` 同一张表。
AUTH_PROTO = {"MD5": "USM_AUTH_HMAC96_MD5", "SHA": "USM_AUTH_HMAC96_SHA"}
PRIV_PROTO = {"DES": "USM_PRIV_CBC56_DES", "3DES": "USM_PRIV_CBC56_3DES",
              "AES-128": "USM_PRIV_CFB128_AES", "AES-192": "USM_PRIV_CFB192_AES",
              "AES-256": "USM_PRIV_CFB256_AES"}


def encode(value) -> dict:
    out = {"pyasn1": type(value).__name__}
    try:
        out["pretty"] = value.prettyPrint()
    except Exception as exc:                      # noqa: BLE001
        out["pretty"] = f"<prettyPrint failed: {exc}>"
    if hasattr(value, "asOctets"):
        try:
            raw = value.asOctets()
        except Exception:                          # noqa: BLE001
            raw = None
        if isinstance(raw, (bytes, bytearray)):
            out["hex"] = bytes(raw).hex()
            for enc in ("utf-8", "gbk"):
                try:
                    out["text"] = bytes(raw).decode(enc)
                    out["text_encoding"] = enc
                    break
                except UnicodeDecodeError:
                    continue
            else:
                out["text"] = bytes(raw).decode("latin-1")
                out["text_encoding"] = "latin-1"
    else:
        try:
            out["int"] = int(value)
        except Exception:                          # noqa: BLE001
            pass
        out["str"] = str(value)
    return out


def load_usm(switch_id: int) -> dict:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pwd)
    with Session(engine) as session:
        sw = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        prof = session.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = session.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        meta = {"id": sw.id, "ip": sw.ip_address, "model": sw.model,
                "firmware": sw.firmware_version, "name": sw.name,
                "snmp_profile_id": sw.snmp_profile_id}
    if creds.get("snmp_version") != "v3":
        raise SystemExit(f"{switch_id} 的 SNMP 档案不是 v3，INFORM 这条路线用不了")
    creds["meta"] = meta
    return creds


async def listen(creds: dict, bind: str, port: int, seconds: float,
                 engine_id_hex: str | None) -> dict:
    from pysnmp.entity import config, engine
    from pysnmp.entity.rfc3413 import ntfrcv
    from pysnmp.carrier.asyncio.dgram import udp

    auth = getattr(config, AUTH_PROTO[creds["auth_protocol"]])
    priv = getattr(config, PRIV_PROTO[creds["priv_protocol"]])

    snmp_engine = engine.SnmpEngine()
    transport = udp.UdpTransport().open_server_mode((bind, port))
    config.add_transport(snmp_engine, udp.DOMAIN_NAME, transport)
    # engineID **要不要传，取决于设备侧的 usm-user 有没有绑定它**（2026-10-16 实测）：
    #   不传 → PySNMP 按**本地** engineID 派生密钥；
    #   `.27` 的 `u1` 绑了 `8000DDED033CC786D87450`（= 它自己的 local-engineid），
    #   设备发 INFORM 时用它当 msgAuthoritativeEngineID，两边不一致 → **静默丢弃**。
    # 这与回环实验的结论（不传就能收）不矛盾：**回环里发送端与接收端由同一个 PySNMP
    # 建、engineID 怎么配都对得上**，真机上「发送端是华为自己的栈」才是变量。
    # **回环能证明 API 怎么调，不能证明真机行为。**
    kwargs = {}
    if engine_id_hex:
        from pysnmp.proto import rfc1902
        # **必须传 OctetString，且 hexValue 不带 `0x` 前缀**（AGENTS.md 已实测：
        # 带前缀 pyasn1 报 ValueError；传裸字符串静默失败）
        kwargs["securityEngineId"] = rfc1902.OctetString(hexValue=engine_id_hex)
    config.add_v3_user(snmp_engine, creds["v3_user"], auth, creds["auth_key"],
                       priv, creds["priv_key"], **kwargs)

    received: list[dict] = []

    def on_notification(cb_engine, state_ref, ctx_eid, ctx_name, var_binds, cb_ctx):
        received.append({
            "at": datetime.now().isoformat(timespec="seconds"),
            "t_wall": round(time.time(), 3),
            "state_ref": str(state_ref),
            "security_engine_id": ctx_eid.prettyPrint() if ctx_eid is not None else None,
            "security_name": ctx_name.prettyPrint() if ctx_name is not None else None,
            "varbinds": [{"oid": str(n), **encode(v)} for n, v in var_binds],
        })
        print(f"  [收到] state_ref={state_ref} varbind 数={len(var_binds)} "
              f"engineID={ctx_eid.prettyPrint() if ctx_eid is not None else None}")

    ntfrcv.NotificationReceiver(snmp_engine, on_notification)
    print(f"已在 {bind}:{port} 监听（USM {creds['v3_user']} / "
          f"{creds['auth_protocol']} / {creds['priv_protocol']}，"
          f"engineID = {engine_id_hex or '**不传**'}），等 {seconds:.0f} 秒 …")

    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    try:
        while loop.time() < deadline:
            await asyncio.sleep(0.5)
    finally:
        snmp_engine.close_dispatcher()
    return {"received": received}


async def amain(args) -> int:
    creds = load_usm(args.switch)
    payload = {
        "source": {"kind": "real_device", "collected_at":
                   datetime.now().isoformat(timespec="seconds")},
        "device": creds["meta"],
        "listener": {"bind": args.bind, "port": args.port,
                     "securityEngineId": args.engine_id or "未传（用本地 engineID）",
                     "user": creds["v3_user"],
                     "auth": creds["auth_protocol"], "priv": creds["priv_protocol"]},
    }
    payload.update(await listen(creds, args.bind, args.port, args.seconds, args.engine_id))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = HERE / f"inform-{stamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                    encoding="utf-8", newline="\n")
    print(f"\n收到 {len(payload['received'])} 条 -> {path.name}")
    return 0 if payload["received"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--switch", type=int, default=3172)
    ap.add_argument("--bind", default="192.127.32.20")
    ap.add_argument("--port", type=int, default=162)
    ap.add_argument("--seconds", type=float, default=90)
    ap.add_argument("--engine-id", default="",
                    help="接收端要用的 securityEngineId（十六进制，**不带 0x**）。"
                         "设备侧 usm-user 绑了 engineID 时必须传，否则静默丢包")
    return asyncio.run(amain(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())