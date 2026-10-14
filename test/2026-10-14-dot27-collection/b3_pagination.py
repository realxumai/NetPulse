"""B3：`display current-configuration` 的分页边界（Netmiko 是否处理完分页）。

§15.1 的通用项要求「CLI 侧还要看分页是否被 Netmiko 驱动处理完」，这一条在本机
一直没测过——此前的基线只记了耗时 2.09 秒与约 275 行，没验过**拿到的是不是整份**。

## 判据（三条，缺一不可）

1. **文本里不许残留 `-- More --`**。VRP 的分页提示一旦没被驱动吃掉，就会原样留在
   输出里，表现为配置中间夹着一行提示符——**最坏的情况是配置被截断在提示符处**，
   后面的内容全部丢失，而调用方看到的是「成功返回了」。
2. **首尾必须完整**：开头是 `sysname`，结尾是最后一个 `return`（VRP 的 running-config
   以独立一行 `return` 结束）。截断会让结尾消失。
3. **行数与字符数落在预期量级**。本机此前实测约 275 行；偏差过大说明不是同一份。

## 与「残表」是同一类风险

`snmp_walk.walk_column` 的模块文档写了「残表和『表就这么小』在返回值上长得一模一样」。
CLI 侧是同一个坑的另一副面孔：**截断的配置和完整的配置在 `send_command` 的返回值上
也长得一模一样**——都是一个 str，没有 `completed` 字段可看。所以只能靠内容判据。

只发 display，不下发任何配置命令。
"""

import json
import pathlib
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
CMD = "display current-configuration"
MORE_MARK = re.compile(r"--\s*More\s*--|More\s*\(", re.I)


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.ip_address == TARGET)).one()
        from netpulse.models import CredentialProfile
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        ssh_prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, TARGET, prof, ssh_prof)

    from netmiko import ConnectHandler
    conn = ConnectHandler(
        device_type="huawei_vrp", host=TARGET,
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False,
    )
    out: dict = {"target_last_octet": TARGET.rsplit(".", 1)[-1], "cmd": CMD,
                 "device_type": "huawei_vrp"}
    try:
        # 跑三次：分页处理是随机性问题（包边界决定提示符落在哪），
        # **跑一次没复现不等于没问题**，这里取三次的一致性。
        runs = []
        for i in range(3):
            t0 = time.perf_counter()
            raw = conn.send_command(CMD, read_timeout=90)
            sec = time.perf_counter() - t0
            lines = raw.splitlines()
            more = MORE_MARK.findall(raw)
            runs.append({
                "run": i + 1, "seconds": round(sec, 3),
                "chars": len(raw), "lines": len(lines),
                "more_markers": len(more),
                "first_nonempty": next((l.strip() for l in lines if l.strip()), ""),
                "last_nonempty": next((l.strip() for l in reversed(lines) if l.strip()), ""),
                "ends_with_return": any(l.strip() == "return"
                                        for l in lines[-3:]),
            })
            print(f"  第 {i + 1} 次  {sec:5.2f}s  {len(raw):>6} 字符 "
                  f"{len(lines):>4} 行  '-- More --' 残留 {len(more)} 处")
            print(f"        首行 {runs[-1]['first_nonempty']!r}")
            print(f"        末行 {runs[-1]['last_nonempty']!r}"
                  f"  末三行内含 return = {runs[-1]['ends_with_return']}")
        out["runs"] = runs

        # 留一份完整原文，供 ntc-templates 与后续逐字节复核——
        # 只留统计等于把证据扔了（step1 的注释里就是这么写的）。
        raw_full = conn.send_command(CMD, read_timeout=90)
        (HERE / "running_config_full.txt").write_text(raw_full, encoding="utf-8")

        # 与 10-14 写入实验时留档的基线比：行数与首行是否还一致
        base_path = ROOT / "test" / "2026-10-14-write-ops-baseline" / "baseline_running_config.txt"
        if base_path.exists():
            base = base_path.read_text(encoding="utf-8")
            out["baseline_compare"] = {
                "baseline_chars": len(base),
                "baseline_lines": len(base.splitlines()),
                "now_chars": len(raw_full),
                "now_lines": len(raw_full.splitlines()),
                "same_char_count": len(base) == len(raw_full),
            }
            print(f"\n  与 10-14 写入实验基线比："
                  f"基线 {len(base.splitlines())} 行 / {len(base)} 字符，"
                  f"本次 {len(raw_full.splitlines())} 行 / {len(raw_full)} 字符")

        out["verdict"] = {
            "no_more_markers": all(r["more_markers"] == 0 for r in runs),
            "stable_line_count": len({r["lines"] for r in runs}) == 1,
            "ends_with_return": all(r["ends_with_return"] for r in runs),
            "starts_with_sysname": all(r["first_nonempty"].startswith("sysname")
                                       for r in runs),
        }
        print(f"\n  判定：无分页残留 = {out['verdict']['no_more_markers']}"
              f"   三次行数一致 = {out['verdict']['stable_line_count']}"
              f"   结尾有 return = {out['verdict']['ends_with_return']}"
              f"   开头是 sysname = {out['verdict']['starts_with_sysname']}")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    (HERE / "b3_pagination.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/b3_pagination.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
