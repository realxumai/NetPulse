"""在开发库上执行 sql/dm8/ 下的增量脚本。

不用 disql：脚本里的中文注释会触发 GBK 预扫描问题。dmPython 逐句执行绕过它。

用法（在 backend 目录）：
    .venv\\Scripts\\python.exe ..\\test\\apply_sql.py sql/dm8/004_mac_source.sql
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SKIP = {"COMMIT", "SELECT", "UPDATE", "INSERT", "DELETE"}


def split_statements(sql: str) -> list[str]:
    """按分号切句，保留跨行的单条语句，去掉 -- 注释。"""
    lines = []
    for line in sql.splitlines():
        stripped = line.split("--", 1)[0].rstrip()
        if stripped.strip():
            lines.append(stripped)
    body = "\n".join(lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def main() -> int:
    path = Path(sys.argv[1])
    if not path.is_absolute():
        path = (ROOT / path).resolve() if not path.exists() else path.resolve()
    script = path.read_text(encoding="utf-8")

    pw = Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pw)

    statements = split_statements(script)
    print(f"{path.name}: {len(statements)} 句\n")

    with engine.connect() as conn:
        for stmt in statements:
            head = " ".join(stmt.split())[:96]
            verb = stmt.split()[0].upper()
            try:
                conn.exec_driver_sql(stmt)
                flag = "读" if verb == "SELECT" else "ok"
                extra = ""
                if verb == "SELECT":
                    rows = list(conn.exec_driver_sql(stmt))
                    extra = "  " + str([tuple(r) for r in rows])
                print(f"  [{flag}] {head}{extra}")
            except Exception as exc:
                print(f"  [失败] {head}\n         {type(exc).__name__}: {exc}")
                conn.rollback()
                return 1
        conn.commit()
    print("\n已提交")
    return 0


if __name__ == "__main__":
    sys.exit(main())