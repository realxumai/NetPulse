"""T7 阶段一：下发 shutdown、拿到证据、然后重启。

**为什么拆成两个脚本**：上一版把下发、reboot、等待、验证塞在一个 try 里，
中途 `note()` 一崩，`shutdown` 已经发出去了而恢复代码没跑到，端口就停在半个状态。
写入类实验里这是真实风险——**写动作与记录动作必须分离**，
而且**验证脚本要能独立反复跑**，不能因为记录失败就连带影响设备状态。

阶段一做完就退出，不做等待。阶段二（step7c）独立负责等设备回来并读回。

**reboot 的两次提问**：
    Configuration has been modified, save or not? [Y/N]:
    This system will reboot! Continue? [Y/N]:
第一次**必须答 N**——答 Y 就等于 save_config()，把 shutdown 写进启动配置，
整个实验前提作废，还会留下「重启后端口仍是 down」的假象。

证据实时落盘，不等最后。红线：不 save、不 write memory、不调 save_config()。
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
PORT = "GigabitEthernet0/0/6"
BASELINE = ["interface GigabitEthernet0/0/6",
            " port link-type access", " port default vlan 13"]
OUT = Path(__file__).resolve().parent
LOG = OUT / "step7_phase1.log"
EVENTS: list[dict] = []


def log(msg: str) -> None:
    print(msg, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(msg + "\n")


def event(item: str, detail: str, ok=None) -> None:
    EVENTS.append({"item": item, "detail": detail,
                   **({"ok": ok} if ok is not None else {})})
    log(f"    [{'OK  ' if ok else 'FAIL' if ok is False else '    '}] {item}")
    log(f"           {detail}")
    # 实时落盘：脚本中途崩溃也不丢证据
    (OUT / "step7_phase1_events.json").write_bytes(
        json.dumps(EVENTS, ensure_ascii=False, indent=2).encode("utf-8"))


def segment(text: str, port: str) -> str:
    """段落边界是行首 `#`。整份配置只在末尾有一个 `return`（step4 栽过）。"""
    out, grab = [], False
    for ln in text.splitlines():
        s = ln.strip()
        if s == f"interface {port}":
            grab = True
            out.append(ln.rstrip())
            continue
        if grab:
            if s == "#" or s.startswith("interface "):
                break
            out.append(ln.rstrip())
    return "\n".join(out)


def main() -> int:
    LOG.write_text("", encoding="utf-8")
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    from netmiko import ConnectHandler
    with Session(make_engine(Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
                             .read_text(encoding="utf-8").strip())) as s:
        sw = s.scalars(select(Switch).where(Switch.ip_address == TARGET)).one()
        snmp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        ssh = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, TARGET, snmp, ssh)

    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET, port=22,
                          username=creds["ssh_username"],
                          password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)

    def cfg():
        raw = conn.send_command(f"display current-configuration interface {PORT}",
                                read_timeout=30)
        return [ln.rstrip() for ln in raw.splitlines()
                if ln.strip() and ln.strip() not in ("#", "return")]

    log("=" * 78)
    log("T7 阶段一：下发 shutdown + 取证 + 重启")
    log("=" * 78)

    start = cfg()
    log(f"    起点：{start}")
    if start != BASELINE:
        log("  起点不是基线，**中止，不做任何写入**")
        conn.disconnect()
        return 1

    # 1) 下发
    conn.send_config_set([f"interface {PORT}", "shutdown"],
                         cmd_verify=True, read_timeout=30)
    after = cfg()
    log(f"    下发后：{after}")

    # 2) 取证 —— running 必须有、saved 必须没有
    running = conn.send_command("display current-configuration", read_timeout=120)
    saved = conn.send_command("display saved-configuration", read_timeout=120)
    (OUT / "t7_running_before_reboot.txt").write_bytes(running.encode("utf-8"))
    (OUT / "t7_saved_before_reboot.txt").write_bytes(saved.encode("utf-8"))

    r_seg, s_seg = segment(running, PORT), segment(saved, PORT)
    log(f"    running 段：{r_seg.splitlines()}")
    log(f"    saved   段：{s_seg.splitlines()}")
    r_has = any(ln.strip() == "shutdown" for ln in r_seg.splitlines())
    s_has = any(ln.strip() == "shutdown" for ln in s_seg.splitlines())
    event("shutdown 在 running 中", str(r_has), r_has)
    event("shutdown 不在 saved 中（不保存的静态证明）", str(s_has), not s_has)

    if not (r_has and not s_has):
        log("\n  静态证明不成立，**不重启**（重启也说明不了问题）")
        conn.disconnect()
        return 1

    # 3) 重启
    log("")
    log("=" * 78)
    log("执行 reboot（save or not → N；Continue → Y）")
    log("=" * 78)
    try:
        out = conn.send_command("reboot", expect_string=r"save or not", read_timeout=25)
        for ln in out.splitlines():
            log(f"      | {ln}")
        log("    → 答 N")
        conn.write_channel("N\n")
        out2 = conn.read_until_pattern(pattern=r"Continue\?", timeout=25)
        log(f"      | {out2.strip()}")
        log("    → 答 Y")
        conn.write_channel("Y\n")
        log("    重启指令已发出")
    except Exception as exc:  # noqa: BLE001
        event("reboot 交互", f"{type(exc).__name__}: {exc}", False)
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    log("")
    log("阶段一完成。请运行 step7c_phase2_verify.py 等设备回来并验证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
