"""对每台在册交换机跑一次真实的 MAC 采集路径探测，写回 switches 并留审计。

走的是产品自己的 netpulse.services.probe_mac_source，不是临时脚本，
所以写进去的 mac_source 是探测结论、不是人手填的。

只读设备：SNMP 只做 GETNEXT；CLI 只跑 display mac-address。不改任何配置。
"""

import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

# 探测要连设备，与采集同一个开关。一期默认关着，这里只为探测临时打开。
os.environ.setdefault("SNMP_COLLECT_ENABLED", "1")

from sqlalchemy import select  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import probe_mac_source  # noqa: E402

OPERATOR = "mac-probe"


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    now = datetime.utcnow()

    with make_engine_session(eng) as session:
        switches = session.scalars(
            select(Switch).where(Switch.is_active == 1).order_by(Switch.id)).all()
        print(f"探测 {len(switches)} 台在册交换机\n")

        for sw in switches:
            before = sw.mac_source or "unknown"
            print("=" * 66)
            print(f"[{sw.id}] {sw.name}  {sw.ip_address}   探测前={before}")
            print("=" * 66)
            try:
                data = probe_mac_source(
                    session, operator=OPERATOR, switch_id=int(sw.id),
                    keys=keys, now=now, ip_source="127.0.0.1")
            except Exception as exc:  # noqa: BLE001
                print(f"  失败: {type(exc).__name__}: {exc}\n")
                continue
            session.commit()

            print(f"  probed            {data['probed']}")
            print(f"  reason            {data.get('reason') or '-'}")
            print(f"  mac_source        {before} -> {data['mac_source']}")
            print(f"  mac_via_snmp      {data['mac_via_snmp']}")
            print(f"  checked_at        {data['mac_source_checked_at']}")
            print(f"  changed           {data.get('changed')}")
            print()

    return 0


def make_engine_session(engine):
    from sqlalchemy.orm import Session

    class _Ctx:
        def __enter__(self):
            self.s = Session(engine)
            return self.s

        def __exit__(self, *exc):
            self.s.close()
            return False

    return _Ctx()


if __name__ == "__main__":
    sys.exit(main())