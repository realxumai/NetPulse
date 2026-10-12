"""把 snmp_raw.json 归集成报告要用的数字，并修正之前解析错的字段。

不连设备，纯本地分析。
"""

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
raw = json.loads((HERE / "snmp_raw.json").read_text(encoding="utf-8"))


def after(oid: str, prefix: str) -> str:
    return oid[len(prefix):] if oid.startswith(prefix) else oid


def token(mac_hex: str) -> str:
    """把 OctetString 形式的 MAC 换成稳定令牌。

    采集时 varbind 的值是 6 个原始字节，str() 出来的是按 latin-1 解出的
    6 个字符，不是十六进制。所以 6 字符就按「每字符一个字节」还原成 hex。
    """
    import hashlib
    clean = mac_hex.strip()
    if len(clean) == 6 and all(ord(c) < 256 for c in clean):
        norm = ":".join(f"{b:02x}" for b in clean.encode("latin-1"))
    else:
        clean = clean.lower().replace(" ", "")
        parts = clean.split(":") if ":" in clean else [clean[i:i + 2] for i in range(0, len(clean), 2)]
        if len(parts) != 6:
            return "m?" + repr(clean)[:10]
        norm = ":".join(p.zfill(2) for p in parts)
    return "m" + hashlib.md5(norm.encode()).hexdigest()[:8]


def token_ip(address: str) -> str:
    """把 IPv4 换成稳定令牌。

    ARP 里的地址是业务网段里的真实终端地址，不该随报告落盘。这里用和 MAC
    同样的做法：换成一个稳定的短令牌，跨来源对账（同一台终端在 ARP 与 FDB 里
    是不是同一个）仍然成立，但还原不出原地址，连网段都不暴露。
    """
    import hashlib
    return "i" + hashlib.md5(address.strip().encode()).hexdigest()[:8]


ARP_PREFIX = "1.3.6.1.2.1.4.22.1.2."
ARP_IFINDEX = "1.3.6.1.2.1.4.22.1.3."

ifnames = {oid.rsplit(".", 1)[-1]: val for oid, val in raw["tables"]["ifName"]}
ifoper = {oid.rsplit(".", 1)[-1]: val.rsplit("=", 1)[-1].strip() for oid, val in raw["tables"]["ifOperStatus"]}
ifadmin = {oid.rsplit(".", 1)[-1]: val.rsplit("=", 1)[-1].strip() for oid, val in raw["tables"]["ifAdminStatus"]}
ifalias = {oid.rsplit(".", 1)[-1]: val.rsplit("=", 1)[-1].strip() for oid, val in raw["tables"]["ifAlias"]}
ifdescr = {oid.rsplit(".", 1)[-1]: val.rsplit("=", 1)[-1].strip() for oid, val in raw["tables"]["ifDescr"]}
iftype = {oid.rsplit(".", 1)[-1]: val.rsplit("=", 1)[-1].strip() for oid, val in raw["tables"]["ifType"]}

idx_by_index = {int(k): k for k in ifnames}
types = {}
for k, v in iftype.items():
    types.setdefault(v, []).append(k)

arp = []
ifindex_by_arp = {}
# 索引结构是 <ifIndex>.<ip1>.<ip2>.<ip3>.<ip4>，共 5 段。
# 不能按最后一个点切，那样会得到 "0.0.0.1" 这种非数字。
for oid, val in raw["tables"]["ipNetToMediaPhysAddress"]:
    parts = after(oid, ARP_PREFIX).split(".")
    if len(parts) != 5:
        continue
    item_index, octets = parts[0], parts[1:]
    ip = token_ip(".".join(octets))
    mac = token(val.rsplit("=", 1)[-1].strip())
    arp.append({"ip": ip, "ifIndex": int(item_index), "mac": mac})
    ifindex_by_arp[int(item_index)] = ip
for oid, val in raw["tables"]["ipNetToMediaIfIndex"]:
    ifindex_by_arp[int(after(oid, ARP_IFINDEX).rsplit(".", 1)[-1])] = None

vlan_names = [(oid.rsplit(".", 1)[-1], val.rsplit("=", 1)[-1].strip())
              for oid, val in raw["tables"]["dot1qVlanStaticName"]]
named = [(vid, name) for vid, name in vlan_names if name]
vlan_egress_bits = {oid.rsplit(".", 1)[-1]: len(val.rsplit("=", 1)[-1].strip())
                    for oid, val in raw["tables"]["dot1qVlanStaticEgressPort"]}

report = {
    "scalars": {k: v.rsplit("=", 1)[-1].strip() for k, v in raw["scalars"].items()},
    "interfaces": {
        "ifNumber": raw["scalars"]["ifNumber"].rsplit("=", 1)[-1].strip(),
        "ifName_rows": len(ifnames),
        "ifIndex_min": min(idx_by_index) if idx_by_index else None,
        "ifIndex_max": max(idx_by_index) if idx_by_index else None,
        "按类型": {t: len(v) for t, v in sorted(types.items())},
        "Vlanif": [ifnames[str(i)] for i in idx_by_index if ifnames[str(i)].startswith("Vlanif")],
        "上联候选(有描述的端口)": [
            {"ifIndex": int(idx_by_index[k]), "ifName": ifnames[k], "alias": ifalias.get(k, "")}
            for k in sorted(idx_by_index, key=lambda x: int(x))
            if ifalias.get(k) and ifoper.get(k) == "1" and not ifnames[k].startswith("Vlanif")
        ],
    },
    "arp": {
        "rows": len(arp),
        "distinct_macs": len({a["mac"] for a in arp}),
        "distinct_ifindex": len({a["ifIndex"] for a in arp}),
        "按接口分布": {},
        "sample": sorted(arp, key=lambda x: x["ip"])[:10],
    },
    "vlan": {
        "static_name_rows": len(vlan_names),
        "named_vlans": len(named),
        "named_sample": named[:12],
        "egress_bit_len_set": sorted(set(vlan_egress_bits.values()))[:6],
    },
    "fdb": {
        "dot1qTpFdbPort_rows": len(raw["tables"]["dot1qTpFdbPort"] or []),
        "dot1dTpFdbPort_rows": len(raw["tables"]["dot1dTpFdbPort"] or []),
        "dot1dBasePortIfIndex_rows": len(raw["tables"]["dot1dBasePortIfIndex"] or []),
    },
    "lldp": {
        "locPort_rows": len(raw["tables"]["lldpLocPortId"] or []),
        "remSysName_rows": len(raw["tables"]["lldpRemSysName"] or []),
    },
    "timing": raw["timing"],
    "errors": raw["errors"],
}

for item in arp:
    key = ifnames.get(str(item["ifIndex"]), f"ifIndex {item['ifIndex']}")
    report["arp"]["按接口分布"][key] = report["arp"]["按接口分布"].get(key, 0) + 1

(HERE / "report_data.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=1))