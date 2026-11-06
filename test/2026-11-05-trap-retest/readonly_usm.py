"""2026-11-05 只读臂的**补充段**：把两条没读到的东西读回来，并存一份**新基线**。

上一条 `readonly_probe.py` 跑出了三个预期外的读数，必须补：

1. **`display snmp-agent local-engineid` 实得 `8000DDED033CC786DE2240`**，
   而 V7 §15.10.1.3（2026-10-16）记的是 `8000DDED033CC786D87450`，
   `backend/tests/test_trap_usm.py:31` 还把后者写成「**这是真机值**」。
   → 要把 `u1` 现在**实际绑定**的 engineID 读回来，才能判断变的是设备还是记录。
2. **`display snmp-agent usm-user v3` 报 `Too many parameters`** —— 命令形态我写错了，
   这条在 V7 §15.10.1.3 里有真实输出形态，本轮按 `?` 之外最保守的方式重试两种写法。
3. **running config 的 sha256 与 10-16 记录的基线 `3963c554…` 不同**（本轮是 `310fe78f…`），
   说明设备在 10-16 之后被动过。**不能拿 10 月的基线当现状**
   ——写臂必须在「本轮取的新基线」上做前后比对。

本脚本仍然**一条写命令都不发**（只读 + 全量取配置）。
存盘时把 cipher 段替换成 `[cipher]` 再落文件（AGENTS：口令类不明文入库）。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from netmiko import ConnectHandler  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172
EXPECT_SYSNAME = "test"
OCT_BASELINE_PREFIX = "3963c554"   # V7 / step0 记录的 2026-10-16 基线前缀

READS = [
    "display snmp-agent usm-user",
    "display snmp-agent usm-user v3 u1",
    "display snmp-agent group v3",
    "display snmp-agent local-engineid",
    "display snmp-agent target-host",
]

BANNER = ("Info: The max number of VTY", "of current VTY users on line",
          "The current login time is")


def _clean(raw: str) -> str:
    return "\n".join(ln for ln in raw.splitlines()
                     if not any(ln.strip().startswith(m) for m in BANNER)).strip()


def redact(text: str) -> str:
    """华为 cipher 段形如 %^%#…%^%#，落盘前替换。"""
    return re.sub(r"%\^%#.*?%\^%#", "[cipher]", text, flags=re.S)


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        assert sw.ip_address == TARGET, f"id={SWITCH_ID} 的 IP 与预期不符"
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)

    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=40, fast_cli=False)
    out: dict = {"collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "reads": []}
    try:
        ns = _clean(conn.send_command("display current-configuration | include sysname",
                                      read_timeout=30))
        print(f"sysname 核对：期望 {EXPECT_SYSNAME!r} 实得 {ns!r}")
        if EXPECT_SYSNAME not in ns:
            print("  !! 不符 —— 断开"); return 2

        for cmd in READS:
            text = _clean(conn.send_command(cmd, read_timeout=60))
            out["reads"].append({"cmd": cmd, "text": redact(text)})
            print(f"\n$ {cmd}\n{text[:520]}")

        cfg = _clean(conn.send_command("display current-configuration", read_timeout=180))
        digest = hashlib.sha256(cfg.encode("utf-8", "replace")).hexdigest()
        out["config_sha256"] = digest
        out["config_lines"] = len(cfg.splitlines())
        out["october_baseline_prefix"] = OCT_BASELINE_PREFIX
        out["baseline_changed_vs_october"] = not digest.startswith(OCT_BASELINE_PREFIX)
        print("\n" + "=" * 78)
        print(f"新基线：{digest[:16]}…（{out['config_lines']} 行）· "
              f"10-16 记录的前缀是 {OCT_BASELINE_PREFIX}… · "
              f"{'★ 已变，写臂必须用本轮这份新基线' if out['baseline_changed_vs_october'] else '未变'}")
        (HERE / "baseline-config-redacted.txt").write_text(redact(cfg) + "\n", encoding="utf-8")
        return 0
    finally:
        conn.disconnect()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        p = HERE / f"readonly-usm-{stamp}.json"
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"留档：{p.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
