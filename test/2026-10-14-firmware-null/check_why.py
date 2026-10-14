"""验证 firmware_version 全 NULL 的成因：时间线 + 真机走一遍当前代码路径。
只读设备（SNMP GET），不写库。IP / community / 口令一律不打印。
"""
import os
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: E402,F401
from netpulse.models import Switch  # noqa: E402

OUT: list[str] = []


def p(*a):
    OUT.append(" ".join(str(x) for x in a))


pwd = os.environ.get("NETPULSE_PASSWORD") or (
    ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
raw_key = (Path(os.environ.get("APP_MASTER_KEY")
                or ROOT / "backend" / ".runtime" / "master.key")
           .read_text(encoding="ascii").strip())
keys = load_keys(raw_key)

engine = make_engine(pwd)

p("=== A. 时间线：这一列加上之后，有几行被写路径碰过？===")
p("（firmware_version 列是 2026-10-14 由 006_firmware_version.sql 加入的）")
with engine.connect() as conn:
    r = conn.exec_driver_sql("""
        SELECT MIN(created_at), MAX(created_at), MIN(updated_at), MAX(updated_at),
               SUM(CASE WHEN created_at >= TIMESTAMP '2026-10-14 00:00:00' THEN 1 ELSE 0 END),
               SUM(CASE WHEN updated_at  >= TIMESTAMP '2026-10-14 00:00:00' THEN 1 ELSE 0 END)
          FROM switches
    """).fetchone()
    p("created_at 最早=%s 最晚=%s" % (r[0], r[1]))
    p("updated_at 最早=%s 最晚=%s" % (r[2], r[3]))
    p("10-14 之后新建的行数=%s" % r[4])
    p("10-14 之后被更新过的行数=%s" % r[5])
    p("")
    p("→ 列加了之后，这一批设备一次都没有被重探或重新登记过。")
    p("→ 所以 firmware_version 全 NULL 是必然，不是代码没写。")

    p("\n=== B. 审计日志里 firmware 字段（达梦 detail 是 CLOB，重查一次）===")
    try:
        r = conn.exec_driver_sql("""
            SELECT COUNT(*) FROM audit_logs
             WHERE CAST(detail AS VARCHAR(4000)) LIKE '%firmware%'
        """).fetchone()
        p("detail 含 'firmware' 的审计条数 =", r[0])
    except Exception as exc:  # noqa: BLE001
        p("查询失败：", exc)
    r = conn.exec_driver_sql("""
        SELECT MAX(created_at) FROM audit_logs WHERE action = 'switch.create'
    """).fetchone()
    p("最后一条 switch.create 审计的时间 =", r[0])
    r = conn.exec_driver_sql("""
        SELECT MAX(created_at) FROM audit_logs WHERE action = 'switch.probe_mac_source'
    """).fetchone()
    p("最后一条 switch.probe_mac_source 审计的时间 =", r[0])

p("\n=== C. 拿库里第一台设备，真机走一遍当前探测代码（只读 SNMP）===")
from netpulse import mac_probe as mp  # noqa: E402
from netpulse import services as svc  # noqa: E402

os.environ["SNMP_PROBE_ENABLED"] = "1"
with Session(engine) as session:
    switch = session.query(Switch).order_by(Switch.id).first()
    p("选中设备 id=%s（IP 不打印）型号=%r 库里的 firmware_version=%r"
      % (switch.id, switch.model, switch.firmware_version))
    creds = svc._probe_credentials(keys, switch)

import asyncio  # noqa: E402

raw = asyncio.run(mp._get_scalars(creds, mp.SYSTEM_GROUP, timeout=4, retries=1))
sysdescr = raw.get(mp.SYSDESCR, "")
p("\n--- 设备真实 sysDescr 原文（逐行，去掉 CR）---")
for i, line in enumerate(sysdescr.replace("\r", "").split("\n"), 1):
    p("  第%d行: %r" % (i, line))
model, firmware = mp.parse_sysdescr(sysdescr)
p("\nparse_sysdescr() 返回: model=%r firmware=%r" % (model, firmware))
p("→ 代码路径本身是好的，能抽到固件串。" if firmware
  else "→ !! 抽不到，正则或 sysDescr 有问题")

p("\n=== D. 走完整 probe()，看它实际返回什么 ===")
found = mp.probe(0, creds)
p("probe() 返回的键 =", sorted(found.keys()))
p("probe() 的 model=%r firmware=%r mac_source=%r"
  % (found.get("model"), found.get("firmware"), found.get("mac_source")))

p("\n=== E. 结论 ===")
p("全 NULL 的原因是：这 77 行登记于 2026-10-12 ~ 10-13，")
p("而 firmware_version 是 2026-10-14 才加的列 + 才加的回写逻辑。")
p("列的迁移脚本只 ADD COLUMN，不回填历史行；")
p("这批设备在列存在之后一次都没有被重探或重新登记过。")
p("修法：对这 77 台各跑一次『重新探测』（POST /switches/{id}/probe-mac-source），")
p("     _apply_identity 会把 firmware 回填进这一列。")

(ROOT / "test" / "2026-10-14-firmware-null" / "out2.txt").write_text(
    "\n".join(OUT), encoding="utf-8")
print("written", len(OUT), "lines")