"""第 1 步：只读基线调研。**这一步不下发任何写入命令。**

目的：在 192.127.241.27（S5735S-S48T4X-A，测试写入专用机）上拿到写入实验的
**起点事实**。没有这份基线，后面每一次写入都无法回答「恢复干净了没有」——
而恢复不干净恰恰是写入类操作最危险的失败模式（设备重启后端口回不到原配置）。

读的东西分四类：
  1. 身份与版本 —— 决定命令集。VRP 不同大版本的端口隔离命令不一样。
  2. 端口清单   —— 挑实验端口。**必须挑空闲端口**，下挂着真设备的端口一 shutdown
                   就是断网事故，而这台机器上可能还挂着测试机。
  3. 配置基线   —— 端口的 link-type / vlan / shutdown 状态，写入实验的对照组。
  4. 启动配置   —— 「不保存」这条硬约束的验证前提：要能证明 running 与 saved 不一致。

**安全边界**：本脚本只跑 display 命令。V7 明写禁止 `save_config()`，
本目录后续任何脚本都不得调用，也不得手工敲 `save` / `write memory`。
"""

import json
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
OUT = Path(__file__).resolve().parent

# 登录横幅要滤掉，否则比对基线时每次都不一样（登录时间会变）
BANNER_MARKS = (
    "Info: The max number of VTY",
    "of current VTY users on line",
    "The current login time is",
)


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


def _run(conn, cmd: str, read_timeout: int = 60) -> dict:
    """跑一条 display，同时把 raw 与清洗后的文本都留档。

    **raw 必须留**：ntc-templates / 正则以后要复核，只留解析结果等于把证据扔了。
    """
    try:
        raw = conn.send_command(cmd, read_timeout=read_timeout)
        return {"cmd": cmd, "ok": True, "raw": raw, "text": _clean(raw)}
    except Exception as exc:  # noqa: BLE001 — 探针不许因为一条命令挂掉就整个失败
        return {"cmd": cmd, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pwd)

    with Session(engine) as s:
        sw = s.scalars(select(Switch).where(
            Switch.ip_address == TARGET)).one()
        # **档案 id 取自 switches 行上的引用，不写死。** 这台绑的是
        # snmp_profile_id=152 / ssh_profile_id=151，写死任何一个都迟早会错位。
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        # **第 4 个参数是 ssh_profile，不是 None。** 传 None 会拿到 ssh_username=None，
        # 设备侧表现为 `No authentication methods available`——看起来像「认证方式不支持」，
        # 实际是探针根本没提供认证。第 1 版就栽在这里，先查探针再查设备。
        ssh_prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, TARGET, prof, ssh_prof)

    print(f"目标 {TARGET}  {sw.model}  SSH档案 {prof.id} ({prof.name})")
    print(f"  SSH 用户 = {creds.get('ssh_username')!r}  端口 = {creds.get('ssh_port')}")
    print()

    # V7 §九写的是 device_type='huawei'，mac_probe.py 实际用 'huawei_vrp'。
    # 两个都试，记录哪个真能登——写入命令的 driver 行为与 platform 相关。
    from netmiko import ConnectHandler
    conn = None
    used = None
    for plat in ("huawei_vrp", "huawei"):
        try:
            conn = ConnectHandler(
                device_type=plat, host=TARGET,
                port=int(creds.get("ssh_port") or 22),
                username=creds["ssh_username"], password=creds["ssh_password"],
                conn_timeout=15, timeout=30, fast_cli=False,
            )
            used = plat
            break
        except Exception as exc:  # noqa: BLE001
            print(f"  device_type={plat:<12} 登录失败: {type(exc).__name__}: {exc}")
    if conn is None:
        print("\n!! 两种 device_type 都登不上，终止")
        return
    print(f"  device_type={used}  ← 实测可用（V7 §九记的 'huawei' 待更正）\n")

    results = []
    try:
        print("=" * 78)
        print("① 身份与版本")
        print("=" * 78)
        for cmd in ("display version", "display current-configuration | include sysname"):
            r = _run(conn, cmd)
            results.append(r)
            if r["ok"]:
                for ln in r["text"].splitlines()[:14]:
                    print("   ", ln)
                print()

        print("=" * 78)
        print("② 端口清单（挑空闲端口用）")
        print("=" * 78)
        r = _run(conn, "display interface brief", read_timeout=90)
        results.append(r)
        if r["ok"]:
            lines = r["text"].splitlines()
            print(f"    共 {len(lines)} 行")
            for ln in lines[:10]:
                print("   ", ln)
            (OUT / "display_interface_brief.txt").write_text(r["raw"], encoding="utf-8")
            print(f"    已留档 display_interface_brief.txt")

        print()
        print("=" * 78)
        print("③ 配置基线（写入实验的对照组）")
        print("=" * 78)
        r = _run(conn, "display current-configuration | include interface", read_timeout=90)
        results.append(r)
        if r["ok"]:
            ifaces = [ln.strip() for ln in r["text"].splitlines()
                      if ln.strip().startswith("interface ")]
            print(f"    配置里出现 {len(ifaces)} 个 interface")
            for ln in ifaces[:12]:
                print("   ", ln)
            (OUT / "interface_list.txt").write_text("\n".join(ifaces), encoding="utf-8")

        print()
        print("=" * 78)
        print("④ 启动配置（「不保存」这条硬约束的验证前提）")
        print("=" * 78)
        # 只取头部：整份启动配置几十 KB，这里只需要确认它可读、并记下时间戳
        r = _run(conn, "display saved-configuration", read_timeout=90)
        results.append(r)
        if r["ok"]:
            txt = r["text"]
            print(f"    可读，{len(txt)} 字符")
            for ln in txt.splitlines()[:8]:
                print("   ", ln)
            (OUT / "saved_configuration_head.txt").write_text(
                "\n".join(txt.splitlines()[:40]), encoding="utf-8")

    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    # 结果整体落盘，后续脚本与 NOTES 直接引用，不靠记忆
    (OUT / "step1_results.json").write_text(
        json.dumps([{"cmd": r["cmd"], "ok": r["ok"],
                     **({"error": r["error"]} if not r["ok"] else {"chars": len(r["text"])})}
                    for r in results],
                   ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    print("=" * 78)
    print("汇总")
    print("=" * 78)
    for r in results:
        if r["ok"]:
            print(f"    OK    {r['cmd']}")
        else:
            print(f"    FAIL  {r['cmd']}  {r['error']}")


if __name__ == "__main__":
    main()
