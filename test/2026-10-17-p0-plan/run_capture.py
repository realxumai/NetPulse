"""插拔实验的采集编排：PySNMP 接收器 + pktmon 抓包 + 对照 GET，三件事同一进程、同一时间轴。

## 为什么要编成一个进程

计划的 §0.2 要求「时钟对齐以设备侧时间戳为锚」，而实际落地时更省事的做法是
**让三个采集器共用一个 `time.time()` 基准**。分三个进程起的话，
落盘时刻各自来自不同进程的时钟启动偏移，配对时要额外校正。

## 为什么必须「流式落盘」而不是跑完再写

交互协议是握手式的：我发一条指令 → **等用户操作并确认** → 我立刻读「收到几条」→ 再发下一条。
所以落盘不能等到最后。**每收到一条立刻 append 一行 NDJSON 并 flush**，
我随时读 `received.ndjson` 的行数就是当前条数。

## engineID 传法（**两个方向都要能试**）

`.27` 的 `u1` 绑定 `8000DDED033CC786D87450`，而 `display snmp-agent local-engineid`
显示**设备自己的也是同一个值**。按 10-16 的推断，接收端**必须显式传**它：
不传则 PySNMP 按**本地** engineID 派生密钥，与设备用作 `msgAuthoritativeEngineID`
的值不一致 → **静默丢弃，一个包都不报错**。

⚠ 但这个推断的依据是「设备侧确实绑了同一个值」，**回环实验给的是相反的结论**。
所以 `--engine-id` 支持 `none`（不传）。**本轮先传，若整轮零包再跑一轮不传的**——
**只试一个方向就下结论，会把两种可能混成一种。**

## pktmon 的作用不是「留证据」，是「归因必需项」

`.27` 没有 trap 历史缓冲（`display snmp-agent trap ?` 只有 `all` / `feature-name`），
所以失败时**「设备不发」与「我们收不到」不可区分**。
有抓包就能分开：抓到 = 设备发了我们没收；没抓到 = 包没到网卡。

```powershell
# 后台起，默认 40 分钟
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-17-p0-plan\\run_capture.py --seconds 2400
# 第二种 engineID 传法
backend\\.venv\\Scripts\\python.exe -X utf8 ... run_capture.py --engine-id none --seconds 900
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(HERE))
# **收端与凭据组装复用 10-16 那一批，不重写一份**：`catch_device_inform.py` 的
# `encode`（hex 权威 / text 猜）与 `load_usm`（从库里取档案 + 解密）是同一套，
# 复制过来就会各自漂移。用 importlib 按路径加载，**不改那个文件**。
import importlib.util  # noqa: E402

_ci_spec = importlib.util.spec_from_file_location(
    "catch_device_inform",
    ROOT / "test" / "2026-10-16-p0-raw-varbinds" / "catch_device_inform.py")
_ci = importlib.util.module_from_spec(_ci_spec)
_ci_spec.loader.exec_module(_ci)

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

# 复用 10-16 那一批的收端实现（见上方 importlib 加载处的说明）
encode, load_usm = _ci.encode, _ci.load_usm

TARGET = "192.127.241.27"
SWITCH_ID = 3172
RECV_BIND = "192.127.32.20"


async def pktmon_start(etl: Path, ports: list[int]) -> list[str]:
    """按给定端口过滤并开抓。**先 filter remove**：上一次残留的 filter 会让这次抓不到。

    ★ **必须同时抓一个「一定有流量」的端口当对照**。只抓 162 的话，
    「零包」有两种完全不同的原因：① 设备没发 ② **过滤器根本没生效**。
    161 上每 5 秒就有一次我们自己的 GET 响应，抓到它才证明过滤器在工作。
    这与 10-16 排掉「抓包工具坏了」用的是同一招（对照实验）。
    """
    log = []
    cmds = [["pktmon", "filter", "remove"]]
    cmds += [["pktmon", "filter", "add", "-p", str(p)] for p in ports]
    cmds.append(["pktmon", "start", "--capture", "--pkt-size", "0",
                 "--file-name", str(etl)])
    for args in cmds:
        p = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await p.communicate()
        log.append({"args": args, "rc": p.returncode,
                    "out": out.decode("utf-8", "replace").strip()[:300]})
    return log


async def pktmon_stop(etl: Path, pcap: Path) -> list[str]:
    log = []
    for args in (["pktmon", "stop"],
                 ["pktmon", "etl2pcap", str(etl), "-o", str(pcap)]):
        p = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await p.communicate()
        log.append({"args": args, "rc": p.returncode,
                    "out": out.decode("utf-8", "replace").strip()[:300]})
    return log


async def control_get(creds: dict, ndjson: Path, stop: asyncio.Event, every: float) -> dict:
    """对照组：每 `every` 秒 GET 一次 sysName.0。

    **它的作用是排除「我们这一侧整个坏了」**：若它全成功而 162 零收，
    那么「设备没发」与「我们收不到」之间，至少可以排除「网络与工具都坏了」。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd)
    from netpulse.mac_probe import _userdata

    ok = bad = 0
    first = last_ok = None
    while not stop.is_set():
        eng = SnmpEngine()
        try:
            target = await UdpTransportTarget.create(
                (creds["ip_address"], 161), timeout=5, retries=0)
            err_i, err_s, _i, vbs = await asyncio.wait_for(
                get_cmd(eng, _userdata(creds), target, ContextData(),
                        ObjectType(ObjectIdentity("1.3.6.1.2.1.1.5.0"))),
                timeout=10)
            rec = {"t": round(time.time(), 3), "ok": bool(not err_i and not err_s),
                   "err": str(err_i) if err_i else None,
                   "val": str(vbs[0][1]) if vbs else None}
            if rec["ok"]:
                ok += 1
                last_ok = rec["t"]
            else:
                bad += 1
        except Exception as exc:  # noqa: BLE001
            bad += 1
            rec = {"t": round(time.time(), 3), "ok": False,
                   "err": f"{type(exc).__name__}: {exc}"}
        finally:
            eng.close_dispatcher()
        with ndjson.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"kind": "get", **rec}, ensure_ascii=False) + "\n")
        if first is None:
            first = rec["t"]
        try:
            await asyncio.wait_for(stop.wait(), timeout=every)
        except asyncio.TimeoutError:
            pass
    return {"ok": ok, "bad": bad, "first": first, "last_ok": last_ok}


async def receiver(creds: dict, ndjson: Path, bind: str, port: int,
                   engine_id: str | None, stop: asyncio.Event, errors: Path) -> dict:
    """PySNMP 接收端。**收端 API 是 `entity/rfc3413/ntfrcv` 的 `NotificationReceiver`，
    不是 hlapi**（`hlapi/v3arch/asyncio/` 下只有 `ntforg`，没有接收接口）。

    **整个函数体包在 try 里**：第一版裸跑，任务抛异常后被 `asyncio.wait` 静默吞掉，
    表现为「对照 GET 正常收、就是一条 inform 没有」——**探针自己死了却看起来像设备不发**。
    这与插拔没插紧是同一类假阴性，所以**任何收端异常都必须立刻可见**。
    """
    from pysnmp.entity import config, engine
    from pysnmp.entity.rfc3413 import ntfrcv
    from pysnmp.carrier.asyncio.dgram import udp

    counter = {"n": 0}
    snmp_engine = None
    try:
        # ★ **惰性 lookup，不要把整个映射的字面量构造出来。**
        # 第一版写成 `priv = {"3DES": config.USM_PRIV_CBC56_3DES, …}` 直接崩了：
        # 字典字面量会求值**全部** key，于是炸在一个 `.27` 用不到的协议上。
        # `catch_device_inform.py` 用的是 `getattr(config, PRIV_PROTO[name])`，
        # 只求值一个 key，所以它跑 AES-128 从来没碰到过——**照抄形似而改变了求值时机**。
        #
        # ★ 而且那个 key 本身就是**错的**：PySNMP 7.1.30 里 3DES 的常量是
        # `USM_PRIV_CBC168_3DES`（见 site-packages/pysnmp/entity/config.py:36/94），
        # **没有 `USM_PRIV_CBC56_3DES`**。惰性求值把这个错误掩盖了很久。
        AUTH_PROTO = {"MD5": "USM_AUTH_HMAC96_MD5", "SHA": "USM_AUTH_HMAC96_SHA"}
        PRIV_PROTO = {"DES": "USM_PRIV_CBC56_DES", "3DES": "USM_PRIV_CBC168_3DES",
                      "AES-128": "USM_PRIV_CFB128_AES",
                      "AES-192": "USM_PRIV_CFB192_AES",
                      "AES-256": "USM_PRIV_CFB256_AES"}
        snmp_engine = engine.SnmpEngine()
        transport = udp.UdpTransport().open_server_mode((bind, port))
        config.add_transport(snmp_engine, udp.DOMAIN_NAME, transport)

        kwargs = {}
        if engine_id:
            from pysnmp.proto import rfc1902
            # **必须传 OctetString，且 hexValue 不带 `0x`** —— 带前缀 pyasn1 报 ValueError，
            # 传裸字符串静默失败（AGENTS.md 已实测）。
            kwargs["securityEngineId"] = rfc1902.OctetString(hexValue=engine_id)
        config.add_v3_user(snmp_engine, creds["v3_user"],
                           getattr(config, AUTH_PROTO[creds["auth_protocol"]]),
                           creds["auth_key"],
                           getattr(config, PRIV_PROTO[creds["priv_protocol"]]),
                           creds["priv_key"], **kwargs)

        def on_notification(cb_engine, state_ref, ctx_eid, ctx_name, var_binds, cb_ctx):
            counter["n"] += 1
            rec = {"kind": "inform", "seq": counter["n"],
                   "at": datetime.now().isoformat(timespec="milliseconds"),
                   "t": round(time.time(), 3), "state_ref": str(state_ref),
                   "security_engine_id": ctx_eid.prettyPrint() if ctx_eid else None,
                   "security_name": ctx_name.prettyPrint() if ctx_name else None,
                   "varbinds": [{"oid": str(n), **encode(v)} for n, v in var_binds]}
            # ★ 流式落盘 + flush：握手协议要求我能在你确认后立刻读到条数
            with ndjson.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(f"[{rec['at']}] 收到 #{counter['n']}  varbind={len(var_binds)}  "
                  f"engineID={rec['security_engine_id']}", flush=True)

        ntfrcv.NotificationReceiver(snmp_engine, on_notification)
        print(f"接收端已在 {bind}:{port} 监听（USM {creds['v3_user']}/"
              f"{creds['auth_protocol']}/{creds['priv_protocol']}，"
              f"engineID = {engine_id or '**不传**'}）", flush=True)
        errors.write_text("", encoding="utf-8")   # 清掉上一次的错误
        await stop.wait()
    except Exception as exc:  # noqa: BLE001
        import traceback
        tb = traceback.format_exc()
        errors.write_text(tb, encoding="utf-8", newline="\n")
        print(f"!! 接收端异常：{type(exc).__name__}: {exc}\n{tb}", flush=True)
        raise
    finally:
        if snmp_engine is not None:
            try:
                snmp_engine.close_dispatcher()
            except Exception:  # noqa: BLE001
                pass
    return {"received": counter["n"]}


async def amain(a) -> int:
    # `load_usm` 返回的是**加了 `meta` 键的凭据 dict**，不是二元组
    creds = load_usm(SWITCH_ID)
    meta = creds["meta"]
    creds["ip_address"] = meta["ip"]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = HERE / f"run-{stamp}"
    run_dir.mkdir(exist_ok=True)
    ndjson = run_dir / "received.ndjson"
    ndjson.touch()
    etl, pcap = run_dir / "ports.etl", run_dir / "ports.pcapng"
    pcap_ports = [int(x) for x in a.pcap_ports.split(",") if x.strip()]
    marker = run_dir / "CURRENT"
    marker.write_text(run_dir.name, encoding="utf-8", newline="\n")

    summary = {"started_at": datetime.now().isoformat(timespec="seconds"),
               "device": meta, "bind": RECV_BIND, "port": a.port,
               "engine_id": a.engine_id or "未传", "seconds": a.seconds,
               "pktmon": []}

    print(f"产物目录 {run_dir}", flush=True)
    summary["pcap_ports"] = pcap_ports
    summary["pktmon"] += await pktmon_start(etl, pcap_ports)
    for e in summary["pktmon"]:
        print(f"  pktmon {e['args'][:3]} rc={e['rc']} {e['out'][:90]}", flush=True)

    stop = asyncio.Event()
    errors = run_dir / "receiver-error.txt"
    tasks = [asyncio.create_task(receiver(creds, ndjson, RECV_BIND, a.port,
                                          None if a.engine_id == "none" else a.engine_id,
                                          stop, errors)),
             asyncio.create_task(control_get(creds, ndjson, stop, a.every))]
    print(f"运行 {a.seconds:.0f} 秒；Ctrl-C 可随时结束。"
          f"\n收包计数实时文件：{ndjson}", flush=True)

    # ★ 监视器：接收器一死就立刻报。**不监视的话，「接收端崩了」与「设备没发」
    # 两种零包长得一模一样** —— 而本轮的全部判据都建立在零包有意义之上。
    async def watch() -> None:
        while True:
            await asyncio.sleep(2)
            if tasks[0].done():
                exc = tasks[0].exception()
                print(f"!! 接收端已退出（{type(exc).__name__ if exc else '正常'}）", flush=True)
                stop.set()
                return
            if tasks[1].done():
                print("!! 对照 GET 协程意外结束", flush=True)
                stop.set()
                return

    watcher = asyncio.create_task(watch())
    try:
        done, pending = await asyncio.wait(tasks, timeout=a.seconds,
                                           return_when=asyncio.ALL_COMPLETED)
        for t in pending:
            t.cancel()
    except asyncio.CancelledError:
        pass
    finally:
        stop.set()
        watcher.cancel()
        await asyncio.sleep(0.3)
        summary["pktmon"] += await pktmon_stop(etl, pcap)
    summary["receiver_error"] = errors.read_text(encoding="utf-8")[:2000] \
        if errors.exists() and errors.stat().st_size else None

    summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
    summary["pcap_bytes"] = pcap.stat().st_size if pcap.exists() else None
    lines = [json.loads(x) for x in ndjson.read_text(encoding="utf-8").splitlines() if x.strip()]
    summary["n_inform"] = sum(1 for x in lines if x["kind"] == "inform")
    summary["n_get"] = sum(1 for x in lines if x["kind"] == "get")
    summary["n_get_ok"] = sum(1 for x in lines if x["kind"] == "get" and x.get("ok"))
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print(f"\n收尾：INFORM {summary['n_inform']} 条 / 对照 GET {summary['n_get_ok']}"
          f"/{summary['n_get']} 成功 / pcap {summary['pcap_bytes']} 字节", flush=True)
    print(f"-> {run_dir}", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=162)
    ap.add_argument("--seconds", type=float, default=2400)
    ap.add_argument("--every", type=float, default=5.0, help="对照组 GET 间隔")
    ap.add_argument("--engine-id", default="none",
                    help="'none' 表示不传 securityEngineId。"
                         "★ **INFORM 接收端默认就该不传**：权威引擎在接收方，"
                         "PySNMP 用自己的本地 engineID 派生密钥并回应 discovery。"
                         "传设备侧的 engineID 会让 usmUserEntry 索引对不上 → 静默丢弃。")
    ap.add_argument("--pcap-ports", default="161,162",
                    help="pktmon 抓这些端口。★ 必须含一个一定有流量的端口当对照。")
    return asyncio.run(amain(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())