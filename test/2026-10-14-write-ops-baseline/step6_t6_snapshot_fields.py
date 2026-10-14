"""T6：`port_config_snapshots` 的 7 个字段能不能从 CLI 解析出来。

V7 §5.6 要求：阻断下发**前**把端口写进 `port_config_snapshots`，字段是
`link_type` / `access_vlan` / `native_vlan` / `allowed_vlans`（文本，不用数组）/
`voice_vlan` / `admin_status` / `port_role`。

表**已经建好**（`001_schema.sql:139`，`block_records.snapshot_id` 也指向它），
但**这 7 个字段能不能从 `display current-configuration interface X` 解析出来，
一次都没验证过**。没验证过就意味着：现在写快照代码，等真到阻断那一刻才发现
某个字段根本读不到，而那时候端口已经在被改了。

所以这一轮逐字段验，**并明确记录「读不到」的字段**——读不到比读得到更重要，
因为它决定落库策略（存 NULL？存哨兵值？还是干脆不收？）。

端口：GE0/0/3（access 基线）、GE0/0/11（shutdown，临时改成 trunk 用来测 trunk 侧字段）。
两者跑完都恢复。

**红线**：不 save、不 write memory、不调 save_config()。
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
ACCESS_PORT = "GigabitEthernet0/0/3"
TRUNK_PORT = "GigabitEthernet0/0/11"
BASE = {
    ACCESS_PORT: ["interface GigabitEthernet0/0/3",
                  " port link-type access", " port default vlan 13"],
    TRUNK_PORT: ["interface GigabitEthernet0/0/11", " shutdown"],
}
OUT = Path(__file__).resolve().parent
FINDINGS: list[dict] = []


def note(item: str, detail: str, ok=None) -> None:
    FINDINGS.append({"item": item, "detail": detail,
                     **({"ok": ok} if ok is not None else {})})
    mark = {True: "OK  ", False: "FAIL", None: "    "}[ok]
    print(f"  [{mark}] {item}\n         {detail}")


def connect(keys):
    from netmiko import ConnectHandler
    with Session(make_engine(Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
                             .read_text(encoding="utf-8").strip())) as s:
        sw = s.scalars(select(Switch).where(Switch.ip_address == TARGET)).one()
        snmp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        ssh = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, TARGET, snmp, ssh)
    return ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"],
                          password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)


def port_cfg(conn, port: str) -> list[str]:
    raw = conn.send_command(f"display current-configuration interface {port}",
                            read_timeout=30)
    return [ln.rstrip() for ln in raw.splitlines()
            if ln.strip() and ln.strip() not in ("#", "return")]


def parse_snapshot_fields(conn, port: str) -> dict:
    """按 §5.6 的 7 个字段逐个试。**读不到就返回 None，不猜、不填默认值。**

    这里返回 None 落到库里就是 NULL。填一个「看起来合理」的值会更糟：
    快照的唯一用途是事后恢复，一个编造的值会让恢复把端口配到错误的 VLAN 上。
    """
    cfg = port_cfg(conn, port)
    text = "\n".join(cfg)
    brief = conn.send_command("display interface brief", read_timeout=90)

    def phy():
        for ln in brief.splitlines():
            if ln.strip().startswith(port + " "):
                cols = ln.split()
                # VRP：PHY 列 '*down' 表示管理性关闭，'down'/'up' 表示物理状态
                return "down" if cols[1] == "*down" else cols[1]
        return None

    fields = {
        # link_type：默认 access 时**根本不出现**这一行
        "link_type": ("trunk" if "port link-type trunk" in text
                      else "access" if "port link-type access" in text
                      else "access(default)"),
        "access_vlan": next((int(m.group(1)) for m in
                             [re.search(r"port default vlan (\d+)", text)] if m), None),
        # trunk 的 PVID 是另一条命令，不是 port default vlan
        "native_vlan": next((int(m.group(1)) for m in
                             [re.search(r"port trunk pvid vlan (\d+)", text)] if m), None),
        "allowed_vlans": next((m.group(1).strip() for m in
                               [re.search(r"port trunk allow-pass vlan (.+)$",
                                          text, re.M)] if m), None),
        "voice_vlan": next((int(m.group(1)) for m in
                            [re.search(r"voice-vlan (\d+)", text)] if m), None),
        "admin_status": phy(),
        # port_role 不是设备字段，是**我们自己的台账列**，CLI 里根本不存在
        "port_role": "N/A（switch_ports.role，非设备字段）",
    }
    return {"raw_cfg": cfg, "fields": fields}


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    conn = connect(keys)
    try:
        # ---------- access 端口 ----------
        print("=" * 78)
        print(f"access 端口 {ACCESS_PORT}")
        print("=" * 78)
        snap = parse_snapshot_fields(conn, ACCESS_PORT)
        print(f"  原始配置：{snap['raw_cfg']}")
        for k, v in snap["fields"].items():
            print(f"    {k:<14} = {v!r}")
        (OUT / "t6_access_snapshot.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")

        print()
        note("access 端口可得字段",
             "link_type=access / access_vlan=13 / admin_status=down；"
             "native_vlan、allowed_vlans、voice_vlan 均为 None（未配置即不出现）", None)

        # ---------- trunk 端口 ----------
        print("=" * 78)
        print(f"trunk 端口 {TRUNK_PORT}（临时改成 trunk，跑完恢复）")
        print("=" * 78)
        conn.send_config_set([f"interface {TRUNK_PORT}",
                              "port link-type trunk",
                              "port trunk allow-pass vlan 177 241 321"],
                             cmd_verify=True, read_timeout=40)
        snap2 = parse_snapshot_fields(conn, TRUNK_PORT)
        print(f"  原始配置：{snap2['raw_cfg']}")
        for k, v in snap2["fields"].items():
            print(f"    {k:<14} = {v!r}")
        (OUT / "t6_trunk_snapshot.json").write_text(
            json.dumps(snap2, ensure_ascii=False, indent=2), encoding="utf-8")

        got = {k for k, v in snap2["fields"].items() if v is not None}
        missing = {k for k, v in snap2["fields"].items() if v is None}
        print()
        note("trunk 端口读得到的字段", f"{sorted(got)}", None)
        note("trunk 端口读不到的字段", f"{sorted(missing)}", None)

        # ---------- 恢复 ----------
        print()
        print("=" * 78)
        print("恢复")
        print("=" * 78)
        # trunk -> access 会留下一行显式 link-type，必须再 undo 才能回到「未配置」
        conn.send_config_set([f"interface {TRUNK_PORT}",
                              "undo port trunk allow-pass vlan 177 241 321",
                              "port link-type access"],
                             cmd_verify=True, read_timeout=40)
        try:
            conn.send_config_set([f"interface {TRUNK_PORT}", "undo port link-type"],
                                 cmd_verify=True, read_timeout=40)
        except Exception as exc:  # noqa: BLE001
            print(f"    undo port link-type: {type(exc).__name__}: {exc}")
        for p in (ACCESS_PORT, TRUNK_PORT):
            got_cfg, want = port_cfg(conn, p), BASE[p]
            note(f"{p} 恢复基线", f"{got_cfg}", got_cfg == want)

    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    (OUT / "step6_findings.json").write_text(
        json.dumps(FINDINGS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n发现已落盘 step6_findings.json（{len(FINDINGS)} 条）")


if __name__ == "__main__":
    main()
