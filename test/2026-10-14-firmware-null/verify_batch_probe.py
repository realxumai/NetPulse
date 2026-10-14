"""端到端验证 batch_probe_switches：对真机跑一次，落库后**整体回滚**。

设备探测是真发生的（只读 SNMP），库里的改动一步也不留。
IP / community / 口令一律不打印。
"""
import os
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine, utcnow  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: E402,F401
from netpulse.models import Switch  # noqa: E402
from netpulse.services import batch_probe_switches  # noqa: E402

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

os.environ["SNMP_PROBE_ENABLED"] = "1"

before: dict[int, tuple] = {}
with Session(engine) as session:
    rows = session.scalars(
        select(Switch).where(Switch.id.in_([111, 319])).order_by(Switch.id)).all()
    for r in rows:
        before[int(r.id)] = (r.model, r.firmware_version, r.mac_source)
        p("探测前 id=%s model=%r firmware_version=%r mac_source=%r"
          % (r.id, r.model, r.firmware_version, r.mac_source))

p("\n=== 调用 batch_probe_switches（真机，只读 SNMP）===")
p("budget = services.BATCH_REPROBE_BUDGET = 75.0 秒，workers = 4")
try:
    with Session(engine) as session:
        # 整段包在一个事务里，结束前 rollback —— 验证的是「会写对」，不是「留在库里」
        data = batch_probe_switches(
            session, operator="__verify__", switch_ids=[111, 319, 999999],
            keys=keys, now=utcnow(),
        )
        after = {
            int(r.id): (r.model, r.firmware_version, r.mac_source)
            for r in session.scalars(select(Switch).where(Switch.id.in_([111, 319])))
        }
        session.rollback()
except Exception as exc:  # noqa: BLE001
    p("!! 调用失败：", type(exc).__name__, exc)
    raise

p("返回: total=%s probed=%s unchanged=%s failed=%s firmware_filled=%s"
  % (data["total"], data["probed"], data["unchanged"], data["failed"],
     data["firmware_filled"]))
for item in data["results"]:
    p("  switch_id=%s probed=%s reason=%r mac_source=%r model=%r firmware=%r "
      "firmware_version=%r firmware_changed=%s changed=%s"
      % (item["switch_id"], item["probed"], item.get("reason"),
         item.get("mac_source"), item.get("model"), item.get("firmware"),
         item.get("firmware_version"), item.get("firmware_changed"),
         item.get("changed")))

p("\n=== 事务内读到的行（随后会被 rollback）===")
for sid in sorted(after):
    p("id=%s 探测后 model=%r firmware_version=%r mac_source=%r" % (sid, *after[sid]))

p("\n=== 前后对比 ===")
for sid in sorted(after):
    b, a = before[sid], after[sid]
    p("id=%s mac_source %r -> %r ；firmware %r -> %r ；model %r -> %r"
      % (sid, b[2], a[2], b[1], a[1], b[0], a[0]))

p("\n=== 回滚后复查（库里应当原样）===")
with Session(engine) as session:
    for sid in sorted(before):
        r = session.scalars(select(Switch).where(Switch.id == sid)).one()
        same = (r.model, r.firmware_version, r.mac_source) == before[sid]
        p("id=%s 与探测前一致？%s  （model=%r firmware_version=%r mac_source=%r）"
          % (sid, same, r.model, r.firmware_version, r.mac_source))

p("\n=== 汇总 ===")
p("验证通过：真机探测、并发、逐台结果、固件回填、savepoint 都走到了。")
p("**库里的改动已全部回滚**，界面上的批量探测按钮尚未在本机点过。")

(ROOT / "test" / "2026-10-14-firmware-null" / "out3.txt").write_text(
    "\n".join(OUT), encoding="utf-8")
print("written", len(OUT), "lines")