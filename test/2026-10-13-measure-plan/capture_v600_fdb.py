"""第 1 批 1.6：取 V600（407 / Huawei YunShan OS / V600R023C00SPC500）的
`display mac-address` 原文，并用锁定版 ntc-templates 解析。

只跑一条只读命令，不进任何配置视图、不 SET、不 save。

三件事一次做完：
  1. 抓原文落夹具（V200 那份已有，见 2026-10-12-device-verify/fdb_raw_display.txt）
  2. 用锁定版 ntc-templates 的 huawei_vrp_display_mac-address 解析
  3. 与同刻 SNMP（hwdbDynFdbTable）逐条对账——407 走 snmp_l2mam，两侧都能取到

抓之前要做的检查：407 的 SSH 档案是否可用、走的是哪条 KEX。
"""

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
OUT = ROOT / "test" / "2026-10-13-measure-plan"
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402

TARGET_ID = 407
CMD = "display mac-address"

# VRP 登录横幅。按**行首无空格**匹配才对——之前按 stripped 匹配会漏掉
# 首行，因为它本身就是行首。
BANNER_MARKERS = (
    "Info: The max number of VTY users on line",
    "Info: The current login time is",
    "Info: The number of VTY users",
)


def strip_banner(raw: str) -> str:
    lines = raw.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("Info: ") and any(m.split(":")[0] + ":" in ln for m in BANNER_MARKERS):
            start = i + 1
    out = []
    for ln in lines[start:]:
        if any(m.split(":")[0] + ":" in ln for m in BANNER_MARKERS):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())

    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == TARGET_ID)).one_or_none()
        if sw is None:
            print("找不到 407")
            return 1
        creds = _probe_credentials(keys, sw)
        print(f"[{sw.id}] {sw.name}  {sw.ip_address}")
        print(f"      型号={sw.model}  MAC 采集路径={sw.mac_source}")

    from netmiko import ConnectHandler
    import paramiko

    t0 = time.perf_counter()
    conn = ConnectHandler(
        device_type="huawei_vrp",
        host=creds["ip_address"],
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"],
        password=creds["ssh_password"],
        conn_timeout=20, timeout=60, fast_cli=False,   # fast_cli=False 走翻页处理
    )
    tcp = time.perf_counter() - t0
    print(f"      SSH 建立 {tcp:.2f}s")
    print(f"      paramiko {paramiko.__version__}  实际 KEX={conn.paramiko_kex if hasattr(conn, 'paramiko_kex') else '?'}")

    try:
        # 先看一眼 V600 上这条命令存不存在、写法对不对
        for probe_cmd in (CMD, "display mac-address dynamic"):
            try:
                out = conn.send_command(probe_cmd, read_timeout=90)
                print(f"      「{probe_cmd}」返回 {len(out)} 字符")
                if "Unrecognized" in out or "Wrong parameter" in out or "Error:" in out:
                    print(f"        -> 命令不被接受：{out.strip()[:120]}")
                    continue
                raw = out
                break
            except Exception as exc:
                print(f"      「{probe_cmd}」异常：{type(exc).__name__}: {exc}")
                raw = None
        if raw is None:
            print("两种写法都失败")
            return 2
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    text = strip_banner(raw)
    fixture = OUT / "fdb_raw_display_v600_407.txt"
    fixture.write_text(text, encoding="utf-8", newline="\n")
    print(f"\n原文已落盘 {fixture.name}：{len(text)} 字符 / {len(text.splitlines())} 行")

    # ---- ntc-templates 解析 ----
    from ntc_templates.parse import parse_output

    print("\n--- 用锁定版 ntc-templates 的 huawei_vrp_display_mac-address 解析 ---")
    parsed = []
    try:
        parsed = parse_output(platform="huawei_vrp", command=CMD, data=text)
        print(f"解析出 {len(parsed)} 条")
    except Exception as exc:
        print(f"解析失败：{type(exc).__name__}: {exc}")
        print("模板对 V600 可能不适用，需要锁 V600 专用模板或改用 CLI 分支以外的路径")

    if parsed:
        cols = list(parsed[0].keys())
        print(f"列：{cols}")
        no_port = [r for r in parsed if not r.get("destination_port")]
        no_vlan = [r for r in parsed if not r.get("vlan_id")]
        print(f"缺端口 {len(no_port)} 条，缺 VLAN {len(no_vlan)} 条")
        vlans = sorted({int(r["vlan_id"]) for r in parsed if r.get("vlan_id")})
        ports = sorted({r["destination_port"] for r in parsed if r.get("destination_port")})
        print(f"VLAN {len(vlans)} 个：{vlans}")
        print(f"端口 {len(ports)} 个：{ports}")
        print("前 3 条：")
        for r in parsed[:3]:
            print("   ", json.dumps(r, ensure_ascii=False))
        (OUT / "fdb_parsed_v600_407.json").write_text(
            json.dumps(parsed, ensure_ascii=False, indent=1), encoding="utf-8")

    print()
    print("下一步要做的：与同刻 SNMP hwdbDynFdbTable 逐条对账。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
