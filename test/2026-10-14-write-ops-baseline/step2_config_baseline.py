"""第 2 步：抓全量配置基线存档。**仍然只跑 display。**

**为什么全量存档不能省**：后续每一次写入实验，收尾都要回答同一个问题——
「这台设备和做实验之前一模一样吗」。靠记忆或靠摘要回答不了，只能靠逐字节比对。
所以 running-configuration 要整份落盘，写入后整份再落一次，用文件比对，
不用人眼看。`display current-configuration` 只有 7541 字符，存两份没有代价；
等出了问题再想补基线，就补不回来了。

同时把候选实验端口的**单端口视图**也存一份——整份配置里端口段落是穿插的，
逐端口读出来的才是 V7 §5.6 快照那 7 个字段的真正来源（`link_type` /
`access_vlan` / `native_vlan` / `allowed_vlans` / `voice_vlan` / `admin_status`）。

**端口选择的安全边界**（从 step1 的 `display interface brief` 推出，写在这里免得后人误选）：
  - `GE0/0/1`、`GE0/0/48` 是 **up/up**，可能下挂真实设备 → **全程禁碰**
  - `Vlanif241`、`NULL0`、`MEth0/0/1` 是管理口/虚接口 → **禁碰**
  - `GE0/0/2~6` 是 **管理 up / 物理 down** → shutdown 实验的首选：
    admin 状态变化看得见（down→*down），而物理上本来就没链路，不会误伤任何东西
  - `GE0/0/7~46` 已是 `*down` → 改 VLAN/trunk 的首选：端口本来就关着，
    且这类实验本来也不影响链路
"""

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

BANNER_MARKS = (
    "Info: The max number of VTY",
    "of current VTY users on line",
    "The current login time is",
)

# shutdown 实验组：管理 up / 物理 down，看得见状态变化且不误伤
SHUTDOWN_CANDIDATES = ["GigabitEthernet0/0/2", "GigabitEthernet0/0/3",
                       "GigabitEthernet0/0/4", "GigabitEthernet0/0/5",
                       "GigabitEthernet0/0/6"]
# VLAN / trunk 实验组：已是 *down，本来就关着
VLAN_CANDIDATES = ["GigabitEthernet0/0/10", "GigabitEthernet0/0/11",
                   "GigabitEthernet0/0/12"]
# 禁碰组，只读不做任何写入
FORBIDDEN = ["GigabitEthernet0/0/1", "GigabitEthernet0/0/48",
             "Vlanif241", "NULL0", "MEth0/0/1"]


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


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
    # device_type='huawei_vrp' 由 step1 实测确认可用。V7 §九写的是 'huawei'，待更正。
    return ConnectHandler(
        device_type="huawei_vrp", host=TARGET,
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False,
    )


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    conn = connect(keys)
    try:
        print("抓全量 running-configuration …")
        raw = conn.send_command("display current-configuration", read_timeout=120)
        full = _clean(raw)
        (OUT / "baseline_running_config.txt").write_text(full, encoding="utf-8")
        print(f"  落盘 baseline_running_config.txt  {len(full)} 字符 "
              f"/ {len(full.splitlines())} 行")

        print()
        print("抓候选实验端口的单端口视图 …")
        report = []
        for port in SHUTDOWN_CANDIDATES + VLAN_CANDIDATES + FORBIDDEN:
            cmd = f"display current-configuration interface {port}"
            try:
                txt = _clean(conn.send_command(cmd, read_timeout=30))
            except Exception as exc:  # noqa: BLE001
                txt = f"!! FAILED {type(exc).__name__}: {exc}"
            (OUT / f"port_{port.replace('/', '_')}.txt").write_text(txt, encoding="utf-8")
            body = [ln for ln in txt.splitlines()
                    if ln.strip() and not ln.strip().startswith("!")]
            report.append((port, body))
            print(f"\n  --- {port} ---")
            for ln in body:
                print("     ", ln)

        # 基线汇总成一张表，写入实验前后各出一份，直接 diff 这张表
        print()
        print("=" * 78)
        print("基线汇总（后续每步前后各出一份，diff 这张表即可）")
        print("=" * 78)
        for port, body in report:
            joined = " | ".join(x.strip() for x in body if x.strip() != f"interface {port}")
            print(f"  {port:<24} {joined if joined else '(无额外配置 = 默认状态)'}")

    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
