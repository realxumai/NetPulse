"""探查 .27（库内可写测试台）的在册状态与凭证可解密性。只读库，不发包。

用法（在仓库根）：
    backend\\.venv\\Scripts\\python.exe test\\2026-10-14-dot27-collection\\inspect_target.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-dot27-collection"
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    out = {}
    with Session(eng) as s:
        rows = s.scalars(select(Switch).order_by(Switch.id)).all()
        out["total_switches"] = len(rows)
        for x in rows:
            # 只挑测试台，不打印其他设备的 IP
            creds = _probe_credentials(keys, x)
            out.setdefault("targets", []).append({
                "id": int(x.id),
                "name": x.name,
                "ip_last_octet": str(x.ip_address).rsplit(".", 1)[-1],
                "vendor": x.vendor,
                "model": x.model,
                "firmware_version": x.firmware_version,
                "mac_source": x.mac_source,
                "snmp_version": x.snmp_version,
                "is_active": bool(x.is_active),
                "status": x.status,
                "arp_via_cli": bool(x.arp_via_cli),
                "creds_ok": bool(creds),
                "cred_keys": sorted(k for k in creds if k != "ip_address"),
            })
    HERE.mkdir(parents=True, exist_ok=True)
    (HERE / "inspect.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
