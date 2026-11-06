"""A/B 两臂的唯一写入口。**默认不发任何命令**——必须同时给 `--arm` 与 `--confirm YES`。

```bash
# A 臂（对照，复现 10-16 的 inform 目的地）
backend/.venv/bin/python test/2026-11-05-trap-retest/apply_target.py --arm inform --action apply --confirm YES
# B 臂（只把目的地类型换成 trap，其余逐字不变）
backend/.venv/bin/python test/2026-11-05-trap-retest/apply_target.py --arm trap   --action apply --confirm YES
# 撤销（截断形态：版本与级别不许出现在 undo 里，10-14 对 inform 实测、11-05 对 trap 实测）
backend/.venv/bin/python test/2026-11-05-trap-retest/apply_target.py --arm trap   --action undo --confirm YES
```

## 命令形态（全部来自 V7 已实测的那两条，不自造）

- 正向：`snmp-agent target-host <inform|trap> address udp-domain <NAC> params securityname u1 v3 privacy`
- 撤销：`undo snmp-agent target-host <inform|trap> address udp-domain <NAC> params securityname u1`
- **只发这一条**。不发 `snmp-agent trap enable`（留不可撤销残留）、不发 `save`
  （V7 §21.6.5 步骤 5 与步骤 7）。目的地端口保持 VRP 缺省 **162**，
  由宿主机的 NAT 转到虚拟机 `4162`——**不赌 `udp-port` 这种没实测过的关键字**。

## 三道闸

1. **sysname 必须等于 `test`**，不符立即断开、一条命令都不发。
2. **下发前后各取一次 `display current-configuration` 的归一化 sha256**
   （归一化 = 去 VTY 横幅 + 把 `%^%#…%^%#` cipher 段替换成 `[cipher]`）。
   **2026-11-05 实测到原样哈希在连续两次读取下是稳定的**，但**跨时段会因真实配置漂移而变**
   （本轮就抓到 GE0/0/3 的 `authentication-profile hlnaca` 被别人删了），
   所以判据必须配**逐行 diff**，光看哈希会把别人的改动算成我们造成的。
3. **读回三项**（`IP-address` / `Type` / `Version`+`Level`）不一致立即撤销并回报 `failed`，
   回显一律走 `netpulse.cli_feedback.parse_cli_feedback` 判 `Error:`，
   **不用「无回显即成功」**（Netmiko 对不存在的命令不抛异常）。
"""

from __future__ import annotations

import argparse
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
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.cli_feedback import parse_cli_feedback  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172
EXPECT_SYSNAME = "test"
NAC = "192.127.32.11"        # 宿主机 NAT 入口
USER = "u1"
BANNER = ("Info: The max number of VTY", "of current VTY users on line",
          "The current login time is")


def _clean(raw: str) -> str:
    return "\n".join(ln for ln in raw.splitlines()
                     if not any(ln.strip().startswith(m) for m in BANNER)).strip()


def norm_sha(text: str) -> str:
    red = re.sub(r"%\^%#.*?%\^%#", "[cipher]", text, flags=re.S)
    return hashlib.sha256(red.encode("utf-8", "replace")).hexdigest()


def load_creds() -> dict:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        assert sw.ip_address == TARGET, "定位到的不是 .27"
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        return _switch_probe_credentials(keys, sw.ip_address, prof, sshp)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", choices=["inform", "trap"], required=True)
    ap.add_argument("--action", choices=["apply", "undo"], required=True)
    ap.add_argument("--confirm", default="", help="必须字面量 YES，否则拒绝执行")
    ap.add_argument("--baseline-sha", default="",
                    help="撤销时拿这个哈希当『回到原状』的判据（undo 该与最初基线比，不是与撤销那一刻的运行前值比）")
    args = ap.parse_args()
    if args.confirm != "YES":
        print("拒绝执行：这是写设备操作，需要 --confirm YES。")
        return 9

    add = (f"snmp-agent target-host {args.arm} address udp-domain {NAC} "
           f"params securityname {USER} v3 privacy")
    undo = f"undo snmp-agent target-host {args.arm} address udp-domain {NAC} params securityname {USER}"
    cmd = add if args.action == "apply" else undo

    from netmiko import ConnectHandler
    creds = load_creds()
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=40, fast_cli=False)
    res = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "arm": args.arm, "action": args.action, "cmd": cmd, "steps": []}
    try:
        ns = _clean(conn.send_command("display current-configuration | include sysname",
                                      read_timeout=30))
        res["sysname"] = ns
        print(f"sysname：{ns!r}")
        if EXPECT_SYSNAME not in ns:
            print("!! 不符 —— 断开，一条命令都不发"); return 2

        cfg0 = _clean(conn.send_command("display current-configuration", read_timeout=180))
        sha0 = norm_sha(cfg0)
        th0 = _clean(conn.send_command("display snmp-agent target-host", read_timeout=30))
        res["before"] = {"sha": sha0, "target_host": th0}
        print(f"前基线 sha {sha0[:16]}… · target-host {len(th0)} 字")

        sv = _clean(conn.send_command_timing("system-view"))
        print(f"system-view → {sv[:70]!r}")
        if "Enter system view" not in sv and "系统视图" not in sv:
            print("!! 没进系统视图，中止（未发任何写命令）"); return 3

        echo = _clean(conn.send_command_timing(cmd))
        feedback = parse_cli_feedback(echo)
        res["steps"].append({"cmd": cmd, "echo": echo, "feedback": str(feedback)})
        print(f"$ {cmd}\n  回显 {echo[:160]!r}\n  判据 {feedback}")

        conn.send_command_timing("return")
        th1 = _clean(conn.send_command("display snmp-agent target-host", read_timeout=30))
        st1 = _clean(conn.send_command("display snmp-agent statistics", read_timeout=60))
        inf1 = _clean(conn.send_command("display snmp-agent inform", read_timeout=30))
        conn.send_command_timing("system-view")
        res["readback"] = {"target_host": th1,
                           "pdu_lines": [ln.strip() for ln in st1.splitlines()
                                         if "PDU" in ln or "Notification" in ln],
                           "inform": inf1}
        print(f"\n读回 target-host：\n{th1 or '<空>'}")
        if args.action == "apply":
            want = ("IP-address", "Type", "Version", "Level")
            ok = all(any(w in ln for ln in th1.splitlines()) for w in want) and NAC in th1
            res["readback_ok"] = bool(ok)
            print(f"三项读回：{ok}")
            if not ok:
                print("!! 读回不一致 —— 立即撤销")
                e2 = _clean(conn.send_command_timing(undo))
                res["steps"].append({"cmd": undo, "echo": e2, "emergency": True})
                conn.send_command_timing("return")
                return 4
        else:
            res["readback_ok"] = (NAC not in th1)
            print(f"撤销后是否已无该目的地：{res['readback_ok']}")
        conn.send_command_timing("return")

        cfg1 = _clean(conn.send_command("display current-configuration", read_timeout=180))
        sha1 = norm_sha(cfg1)
        res["after"] = {"sha": sha1}
        diff = [ln for ln in re.sub(r"%\^%#.*?%\^%#", "[cipher]", cfg1, flags=re.S).splitlines()
                if ln.strip().startswith("snmp-agent target-host")]
        res["config_target_host_lines"] = diff
        print(f"\n后基线 sha {sha1[:16]}… （前 {sha0[:16]}…）")
        print(f"配置里的 target-host 行：{diff or '<无>'}")
        if args.action == "undo":
            # ★ undo 的正确基准是**最初的基线**，不是本次运行开始时那一版
            #   （那一版里正带着要撤掉的那行，比它必然不同——按它判会永远报「有残留」）
            if args.baseline_sha:
                back = sha1 == args.baseline_sha
                print(f"与最初基线一致（判据）：{back}  期望 {args.baseline_sha[:16]}… 实得 {sha1[:16]}…")
                res["back_to_original_baseline"] = back
                if not back:
                    print("⚠ 没回到最初基线 —— 逐行 diff 交人工判，不要当成成功")
            else:
                print("ℹ 未给 --baseline-sha：撤销是否回到原状**不判**（缺基准就不下结论）")
        return 0
    finally:
        try:
            conn.send_command_timing("return")
        except Exception:  # noqa: BLE001
            pass
        conn.disconnect()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        p = HERE / f"apply-{args.arm}-{args.action}-{stamp}.json"
        p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"留档：{p.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
