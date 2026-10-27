"""换机后重新采集 3172（192.127.241.27）的**登记信息**。

走服务层 `probe_mac_source()`（等价页面上的「重新探测采集路径」）：
一趟 SNMP 读 sysName / sysDescr（型号+固件）/ ENTITY-MIB 整机序列号 / FDB 探测，
把结论**落库**并写 `audit_logs.action='switch.probe_mac_source'`。
**只读设备，不下发任何配置命令，不结算、不动 `last_collect_time`。**

换机之后最要紧的不是「名字对不对」，而是 `firmware_version` ——
它是 `SHUTDOWN_TESTED_FIRMWARES` 的键，也就是 R1 固件闸门。
脚本会把「换前 / 换后」并排列出来，并直接判定新固件在不在实测清单里。

用法：
    cd backend
    .\\.venv\\Scripts\\python.exe ..\\test\\2026-10-27-progress-review\\refresh_3172_identity.py
"""

from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import text  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.checks import SHUTDOWN_TESTED_FIRMWARES  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import utcnow  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.services import probe_mac_source  # noqa: E402

IP = "192.127.241.27"
FIELDS = ("name", "model", "firmware_version", "serial_number", "mac_source",
          "mac_source_checked_at", "last_collect_time", "status")


def snapshot(session, sid: int) -> dict:
    sw = session.get(models.Switch, sid)
    return {f: getattr(sw, f, None) for f in FIELDS}


def show(tag: str, data: dict) -> None:
    print(f"\n--- {tag} ---")
    for k, v in data.items():
        print(f"  {k:20} {v}")


def main_() -> int:
    engine = db.make_engine(main.load_password())
    keys = load_keys(main.load_master().decode("ascii"))
    with db.Session(engine) as s:
        sw = s.query(models.Switch).filter(models.Switch.ip_address == IP).one_or_none()
        if sw is None:
            print(f"库里没有 {IP}")
            return 2
        sid = sw.id
        before = snapshot(s, sid)
        show(f"换机前（库里记的，id={sid}）", before)

        print("\n>>> 开始探测设备（SNMP 只读，一趟最多几十秒）……")
        try:
            data = probe_mac_source(
                s, operator="admin", switch_id=sid, keys=keys,
                now=utcnow(), ip_source="127.0.0.1")
            s.commit()
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            print(f"!! 探测失败：{type(exc).__name__}: {exc}")
            return 3

        print("\n>>> 探测返回：")
        for k, v in data.items():
            print(f"  {k:22} {v}")

        after = snapshot(s, sid)

    # ---- 差异
    print("\n########## 登记信息变化 ##########")
    changed = False
    for f in FIELDS:
        b, a = before.get(f), after.get(f)
        if b != a:
            changed = True
            print(f"  >< {f:22} {b!r}  ->  {a!r}")
    if not changed:
        print("  （没有变化）")

    # ---- 固件闸门（换机后最要紧的一条）
    fw = (after.get("firmware_version") or "").strip()
    print("\n########## R1 固件闸门 ##########")
    print(f"  新固件 = {fw or '(空/没读到)'}")
    print(f"  实测清单 = {sorted(SHUTDOWN_TESTED_FIRMWARES)}")
    print("  判定 = " + ("PASS 在清单内，shutdown 命令可发送"
                        if fw in SHUTDOWN_TESTED_FIRMWARES
                        else "FAIL 不在清单内 → 执行器会拒绝下发（sendable=false）"))

    # ---- 端口表与角色（换机后可能整片对不上）
    with db.Session(engine) as s:
        print("\n########## 端口表（换机前采的，还没刷新） ##########")
        print("  端口行数", s.execute(text("select count(*) from switch_ports where switch_id=:s"),
                                     {"s": sid}).scalar())
        for r in s.execute(text("""select role, count(*) from switch_ports
                                   where switch_id=:s group by role order by role"""),
                           {"s": sid}).all():
            print(f"  role={r[0]:12} {r[1]}")
        print("\n  仍在库里的策略：")
        for r in s.execute(text("""select id,name,scope_type,switch_id,action,enabled
                                   from block_policies where switch_id=:s"""), {"s": sid}).all():
            print(f"  {r}")
        print("\n  白名单条目（与设备无关，仍生效）：")
        for r in s.execute(text("""select id,mac_address,device_name,status from whitelists
                                   where mac_address in
                                     (select mac_address from device_ledger where current_switch_id=:s)"""),
                           {"s": sid}).all():
            print(f"  {r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_())
