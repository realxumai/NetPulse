"""华为 `display mac-address` 的 CLI 回退。只放行已经过门槛的固件。

含建链的 `T` 中位是 15.402 秒（2026-10-15，n=10）。这个数是现场耗时，
不拿来乘 `K_ssh`，也不写进副本数公式。本模块不开 SSH，只解析已经拿到的原文。
"""

from __future__ import annotations

# 10-15 按固件各一份，加上更早的 V200R010。锁定模板四列齐全、缺端口 0、缺 VLAN 0。
# V600R023C00SPC500 有原文，模板吃不下，不在这张表里。
CLI_GATE_FIRMWARES = frozenset({
    "V100R006C05",
    "V200R008C00SPC500",
    "V200R010C00SPC600",
    "V200R011C10SPC600",
    "V200R019C00SPC500",
    "V200R019C10SPC500",
    "V200R020C10SPC500",
    "V200R021C00SPC100",
    "V200R021C01SPC200",
    "V200R021C10SPC600",
    "V200R022C00SPC500",
})

V600_BLOCKED = "V600R023C00SPC500"


def parse_cli_mac(text: str, firmware_version: str | None) -> list[dict]:
    """返回 `{mac, port_name, vlan}`。缺端口或模板失败是采集失败，不是空表。"""
    from netpulse.mac import normalize_mac
    from netpulse.snmp_source import CollectionFailed, CollectionNotReady

    if firmware_version == V600_BLOCKED or not firmware_version:
        raise CollectionNotReady(
            "CLI 回退仍关闭：锁定版 ntc-templates 过不了 V600R023C00SPC500 的输出"
            "（表头多 4 行、列名多 Age、结尾是 `Total items: N` 而非模板认的 "
            "`Total items displayed = N`），§4.3「该固件样本未通过前不得进入 CLI 回退」"
            "把它挡在外面。空固件版本同样不走 CLI。")
    if firmware_version not in CLI_GATE_FIRMWARES:
        raise CollectionNotReady(
            f"固件 {firmware_version} 不在已过门槛的 CLI 清单里，"
            "§4.3 样本未通过前不得进入 CLI 回退")
    from ntc_templates.parse import parse_output

    try:
        parsed = parse_output(platform="huawei_vrp", command="display mac-address", data=text or "")
    except Exception as exc:
        raise CollectionFailed("cli_parse", str(exc)) from exc
    rows = []
    for item in parsed:
        port = (item.get("destination_port") or "").strip()
        vlan = (item.get("vlan_id") or "").strip()
        mac_raw = (item.get("destination_address") or "").strip()
        if not port or not vlan or not mac_raw:
            raise CollectionFailed(
                "cli_incomplete",
                "条目缺端口、VLAN 或 MAC，不用残表结算")
        try:
            mac = normalize_mac(mac_raw)
            vlan_id = int(vlan)
        except ValueError as exc:
            raise CollectionFailed("cli_incomplete", str(exc)) from exc
        rows.append({"mac": mac, "port_name": port, "vlan": vlan_id})
    return rows
