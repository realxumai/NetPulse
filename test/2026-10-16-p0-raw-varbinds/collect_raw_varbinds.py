"""P0：把 LLDP / ARP / 接口表 / VLAN 的**原始 varbind** 无损落盘（**纯只读**）。

## 为什么必须重采，而不是直接用 `test/` 里已有的 raw

已有 raw 样本的值是 `str(value)`，**对 OctetString 有损**：
6 字节 MAC、非 ASCII 的端口描述 / 设备名都被打成乱码
（`snmp_raw_trimmed.json` 里那些 `<Çª` 与 `Ä¸´Tgp` **不是设备乱码，是客户端 `str()` 的结果**）。
离线要写解码与解析测试，**拿到的必须是字节本身**。

为此给 `netpulse.snmp_walk.walk_column()` 加了可选的 `row_sink` 回调
（默认 `None`，产品路径行为不变），由它把未 `str()` 的 pyasn1 原对象交出来。
**walk 仍然只有一份实现**（AGENTS.md 铁律），本脚本不自己发包。

## 每行落四个字段，够任何一种解码方式用

| 字段 | 用途 |
|---|---|
| `hex` | OctetString 的字节，`bytes.fromhex()` 即可还原原始值 |
| `text` / `text_encoding` | 猜出来的文本（utf-8 → gbk → latin-1），**猜的，不是权威** |
| `pretty` | pyasn1 的 `prettyPrint()`，类型与格式的权威 |
| `int` | 能转成整数的就转（Integer / Gauge / Counter） |
| `str` | 与历史 raw 保持同形，便于对照 |

## 用法

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 collect_raw_varbinds.py --ips 192.127.241.27
backend\\.venv\\Scripts\\python.exe -X utf8 collect_raw_varbinds.py            # 默认台账全量
backend\\.venv\\Scripts\\python.exe -X utf8 collect_raw_varbinds.py --cols lldp_rem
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
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

# 复用 10-15 采样脚本的库连接与预筛（**不重写**）：那边已经把
# 「从 credential_profiles 现解、不读 switches 快照」的纪律写死在实现里。
_spec = importlib.util.spec_from_file_location(
    "coll", ROOT / "test" / "2026-10-15-56813-sampling" / "collect_56813_samples.py")
coll = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(coll)

OUT = HERE / "raw"

# --------------------------------------------------------------------------- 列清单
# **OID 一律对着 vendor/mibs 原文核过**（`test/2026-10-15-oid-closure/check_oid_sources.py`
# 与 `resolve_oids.py`），不靠记忆、不照网上的编号。
COLUMNS: dict[str, tuple[str, str]] = {
    # 接口表：端口双字段（port_ifindex / port_name）都要靠它
    "if_name":        ("ifName",          "1.3.6.1.2.1.31.1.1.1.1"),
    "if_descr":       ("ifDescr",         "1.3.6.1.2.1.2.2.1.2"),
    "if_type":        ("ifType",          "1.3.6.1.2.1.2.2.1.3"),
    "if_admin":       ("ifAdminStatus",   "1.3.6.1.2.1.2.2.1.7"),
    "if_oper":        ("ifOperStatus",    "1.3.6.1.2.1.2.2.1.8"),
    "if_alias":       ("ifAlias",         "1.3.6.1.2.1.31.1.1.1.18"),
    # ARP：§4.4 网关选择要 PhysAddress × NetAddress × IfIndex 三列拼起来。
    # **四列的子列号是对着 `vendor/mibs/huawei/RFC1213-MIB` 原文核的**
    # （`ipNetToMediaEntry` 的 SEQUENCE 顺序是 IfIndex(1) / PhysAddress(2) /
    # NetAddress(3) / Type(4)）。我第一版把 IfIndex / NetAddress / Type 各多写了 1，
    # 是解析器 `verify_oids.py` 判出来的 —— 又一次「先查探针」。
    # **顺带订正一处历史标签错**：`snmp_raw_trimmed.json` 与
    # `collect_snmp.py` 把 `…4.22.1.3` 标成 `ipNetToMediaIfIndex`，
    # 按原文那是 **NetAddress（4 字节 IP）**；真正的 IfIndex 是 `…4.22.1.1`（整数）。
    "arp_phys":       ("ipNetToMediaPhysAddress", "1.3.6.1.2.1.4.22.1.2"),
    "arp_ifindex":    ("ipNetToMediaIfIndex",     "1.3.6.1.2.1.4.22.1.1"),
    "arp_net":        ("ipNetToMediaNetAddress",  "1.3.6.1.2.1.4.22.1.3"),
    "arp_type":       ("ipNetToMediaType",        "1.3.6.1.2.1.4.22.1.4"),
    # LLDP 九列。**列号本身是从 IEEE 802.1AB-2005 原文解出来的**
    # （`backend/tests/test_lldp_columns.py` 守着），PortId 是 **7** 不是 4。
    "lldp_rem_1":     ("lldpRemTimeMark",           "1.0.8802.1.1.2.1.4.1.1.1"),
    "lldp_rem_4":     ("lldpRemChassisIdSubtype",   "1.0.8802.1.1.2.1.4.1.1.4"),
    "lldp_rem_5":     ("lldpRemChassisId",          "1.0.8802.1.1.2.1.4.1.1.5"),
    "lldp_rem_6":     ("lldpRemPortIdSubtype",      "1.0.8802.1.1.2.1.4.1.1.6"),
    "lldp_rem_7":     ("lldpRemPortId",             "1.0.8802.1.1.2.1.4.1.1.7"),
    "lldp_rem_8":     ("lldpRemPortDesc",           "1.0.8802.1.1.2.1.4.1.1.8"),
    "lldp_rem_9":     ("lldpRemSysName",            "1.0.8802.1.1.2.1.4.1.1.9"),
    "lldp_loc_3":     ("lldpLocPortId",             "1.0.8802.1.1.2.1.3.7.1.3"),
    "lldp_loc_4":     ("lldpLocPortDesc",           "1.0.8802.1.1.2.1.3.7.1.4"),
    # **loc 两列的 0 行不是「设备没有这张表」**：`.27` 的读视图里只单独加了
    # `lldpRemEntry`（running-config 第 239 行，掩码 FFC0），`lldpLocPortTable`
    # 不在其中，而 LLDP 的根 `1.0.8802` 也不在 `internet`(1.3.6.1) 之下。
    # **这与 2011 子树那次正好相反**——那次是「不是视图限制，是 agent 没实装」。
    # 判「表在不在」要用 GETNEXT 看落点是否仍在 `1.0.8802` 内，不能拿 0 行反推。
    # VLAN：§5.5 隔离预检的**远端终点就是 dot1qVlanStaticName**，不是 switch_svis。
    # 两列的标签是对着 `vendor/mibs/huawei/Q-BRIDGE-MIB` 原文核的：
    # PVID 列的真名是 **`dot1qPvid`**（原文里**没有 `dot1qTpPvid` 这个名字**，
    # 解析器对它返回 None）；出端口列的真名是 **`dot1qVlanCurrentEgressPorts`（复数）**。
    # **OID 值两处都是对的，错的是名字**——与 ARP 那三条正好相反。
    "vlan_name":      ("dot1qVlanStaticName",       "1.3.6.1.2.1.17.7.1.4.3.1.1"),
    "vlan_egress":    ("dot1qVlanCurrentEgressPorts", "1.3.6.1.2.1.17.7.1.4.2.1.4"),
    "pvid_qbridge":   ("dot1qPvid",                 "1.3.6.1.2.1.17.7.1.4.5.1.1"),
    # Q-BRIDGE FDB（阶梯第①级）：本批固件全空，采它是为了留「表在但空」的对照
    "fdb_qbridge":    ("dot1qTpFdbPort",            "1.3.6.1.2.1.17.7.1.2.2.1.2"),
}

COL_GROUPS = {
    "if": ["if_name", "if_descr", "if_type", "if_admin", "if_oper", "if_alias"],
    "arp": ["arp_phys", "arp_ifindex", "arp_net", "arp_type"],
    "lldp_rem": ["lldp_rem_1", "lldp_rem_4", "lldp_rem_5", "lldp_rem_6",
                 "lldp_rem_7", "lldp_rem_8", "lldp_rem_9"],
    "lldp": ["lldp_rem_1", "lldp_rem_4", "lldp_rem_5", "lldp_rem_6",
             "lldp_rem_7", "lldp_rem_8", "lldp_rem_9", "lldp_loc_3", "lldp_loc_4"],
    "vlan": ["vlan_name", "vlan_egress", "pvid_qbridge"],
}

# **默认不采 `vlan_egress`**：它在有 VLAN 的设备上是 4094 行 PortList
# （每行 pretty+hex+text 约 1.5 KB），十台就是几十 MB，而离线夹具真正要的是
# `dot1qVlanStaticName`（§5.5 预检的远端终点）——`.27` 那 4 行样本够验解码。
# 要采就显式 `--cols vlan_egress`。
DEFAULT_SKIP = {"vlan_egress"}

# 大表（VLAN 4094 行）单独放宽 row_cap 之外的墙钟
SLOW = {"vlan_egress", "vlan_name"}

# --------------------------------------------------------------------------- 值编码
def encode(value) -> dict:
    """把一个 pyasn1 值编码成**可还原**的 dict。"""
    out: dict = {"pyasn1": type(value).__name__}
    # **`pretty` 对 OctetString 就是十六进制，与 `hex` 完全重复**（4094 行的
    # PortList 上这一项要占掉几 MB）。有 hex 就不记 pretty。
    has_octets = hasattr(value, "asOctets")
    if not has_octets:
        try:
            out["pretty"] = value.prettyPrint()
        except Exception as exc:                  # noqa: BLE001
            out["pretty"] = f"<prettyPrint failed: {exc}>"
    try:
        out["str"] = str(value)
    except Exception as exc:                      # noqa: BLE001
        out["str"] = f"<str failed: {exc}>"
    if has_octets:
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
                out["text"] = bytes(raw).decode("latin-1")   # 永不抛
                out["text_encoding"] = "latin-1"
    else:
        try:
            out["int"] = int(value)
        except Exception:                          # noqa: BLE001
            pass
    return out


# --------------------------------------------------------------------------- 单台
async def collect_one(item: dict, creds: dict, identity: dict,
                      cols: list[str], method: str) -> dict:
    userdata = _userdata(creds)
    result: dict = {
        "source": {"kind": "real", "collected_at": datetime.now().isoformat(timespec="seconds")},
        "switch_id": item["id"], "ip": item["ip"], "db_name": item["name"],
        "db_firmware": item["firmware"], "db_mac_source": item["mac_source"],
        "group": coll.classify(identity.get(coll.SYSOBJECTID, "")),
        "identity": identity, "method": method, "columns": {},
    }
    for key in cols:
        label, base = COLUMNS[key]
        sink: list[tuple[str, object]] = []
        t0 = time.perf_counter()
        try:
            rows, report = await walk_column(
                creds, userdata, base, method=method,
                timeout=90.0 if key in SLOW else 30.0,
                row_sink=lambda oid, value: sink.append((oid, value)))
        except Exception as exc:                   # noqa: BLE001
            result["columns"][key] = {
                "label": label, "oid_base": base, "method": method,
                "completed": False, "stop_reason": "probe_exception",
                "error": f"{type(exc).__name__}: {exc}", "rows": 0, "values": [],
                "seconds": round(time.perf_counter() - t0, 3),
            }
            continue
        seconds = round(time.perf_counter() - t0, 3)
        result["columns"][key] = {
            "label": label, "oid_base": base, "method": method,
            "completed": report["completed"], "stop_reason": report["stop_reason"],
            "error": report["error"], "crossed_mid_walk": report["crossed_mid_walk"],
            "requests": report["requests"], "rows": report_rows(rows), "values": [],
            "seconds": seconds,
        }
        result["columns"][key]["rows"] = len(sink)
        result["columns"][key]["values"] = [
            {"oid": oid, **encode(value)} for oid, value in sink
        ]
    return result


def report_rows(rows) -> int:
    return len(rows)


# --------------------------------------------------------------------------- 主流程
async def run(args) -> int:
    keys, switches = coll.load_switches()
    if args.ips:
        wanted = {ip.strip() for ip in args.ips.split(",") if ip.strip()}
        switches = [s for s in switches if s["ip"] in wanted]
    cols = ({k: v for k, v in COLUMNS.items() if k not in DEFAULT_SKIP}
            if not args.cols else
            {k: v for k, v in COLUMNS.items()
             if k in COL_GROUPS.get(args.cols, [args.cols])})
    print(f"台账 is_active {len(switches)} 台；本轮采 {len(cols)} 列 "
          f"（{args.method}）\n")

    OUT.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    summary, skipped = [], []

    for item in switches:
        if item["vendor"] != "huawei":
            skipped.append({"switch_id": item["id"], "ip": item["ip"],
                            "reason": "unknown_vendor"})
            continue
        if item["profile"] is None:
            skipped.append({"switch_id": item["id"], "ip": item["ip"],
                            "reason": "no_snmp_profile"})
            continue
        creds = _switch_probe_credentials(keys, item["ip"], item["profile"], None)
        identity, reason = await coll.prescreen(creds)
        if reason:
            skipped.append({"switch_id": item["id"], "ip": item["ip"],
                            "reason": reason.split(":")[0], "detail": reason[:120]})
            print(f"  [skip] {item['ip']:<16} {reason[:70]}")
            continue
        print(f"  采 {item['ip']} (id={item['id']}, fw={item['firmware']}) …")
        sample = await collect_one(item, creds, identity, list(cols), args.method)
        path = OUT / f"{stamp}-{item['id']}.json"
        path.write_text(json.dumps(sample, ensure_ascii=False, indent=1),
                        encoding="utf-8", newline="\n")   # 见 10-15 脚本同处注释
        for name, column in sample["columns"].items():
            flag = "" if column["completed"] else f"  ★{column['stop_reason']}"
            print(f"    {name:<14} rows={column['rows']:<5} "
                  f"{column['seconds']:>7.3f}s  completed={column['completed']}{flag}")
        print(f"    -> {path.name}")
        summary.append({"switch_id": item["id"], "ip": item["ip"],
                        "firmware": item["firmware"], "group": sample["group"],
                        "file": path.name,
                        "rows": {k: v["rows"] for k, v in sample["columns"].items()}})

    (OUT / f"index-{stamp}.json").write_text(
        json.dumps({"stamp": stamp, "method": args.method,
                    "columns": {k: list(v) for k, v in COLUMNS.items()},
                    "collected": summary, "skipped": skipped},
                   ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")
    print(f"\n落盘 {len(summary)} 台，跳过 {len(skipped)} 台 -> {OUT}\\index-{stamp}.json")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ips", default="")
    ap.add_argument("--cols", default="",
                    help="列名，或组名（if / arp / lldp_rem / lldp / vlan）；留空=全采")
    ap.add_argument("--method", default="bulk", choices=("bulk", "next"))
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())