"""提交前的敏感信息扫描（只读）。

扫两样：
1. `test/` 里的真机原文（配置回显、证据文件）里有没有**明文**口令 / community；
2. `backend/` 的代码里有没有**硬编码**的口令 / community。

**密文（`cipher` / `irreversible-cipher`）不算明文**，但要单独报出来让人看。
**MAC 与端口描述里的员工姓名按 AGENTS.md 不脱敏**（它们是复核采集解析的依据），
所以这两类不算命中。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".venv", "__pycache__", ".git", ".runtime", "node_modules"}

# VRP 配置里的明文口令 / 团体字（排除密文与策略类关键字）
PLAIN_VRP = re.compile(
    r"snmp-agent community\s+(?:read|write)\s+(?!cipher)\S+"
    r"|password\s+(?!cipher|irreversible-cipher|policy|expire|authentication|type)\S+",
    re.IGNORECASE,
)
# 代码里硬编码
HARDCODED = re.compile(
    r"""(?:password|passwd|community|secret|token|api_key)\s*=\s*["'][^"']{3,}["']""",
    re.IGNORECASE,
)
# 密文（单独报，让人判断要不要提交）
CIPHER = re.compile(r"(?:cipher|irreversible-cipher)\s+(\S+)", re.IGNORECASE)

TEXT_SUFFIX = {".py", ".txt", ".json", ".log", ".out", ".md", ".js", ".html", ".css", ".sql"}


def main() -> int:
    plain_hits = []
    cipher_hits = []
    hard_hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIX:
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        relative = path.relative_to(ROOT)
        for number, line in enumerate(text.splitlines(), start=1):
            if PLAIN_VRP.search(line):
                plain_hits.append((relative, number, line.strip()[:120]))
            if HARDCODED.search(line):
                hard_hits.append((relative, number, line.strip()[:120]))
            for match in CIPHER.finditer(line):
                cipher_hits.append((relative, number, match.group(1)[:60]))

    print(f"=== 明文口令 / community（{len(plain_hits)} 处）===")
    for item in plain_hits[:20]:
        print(f"  {item[0]}:{item[1]}: {item[2]}")
    print(f"=== 代码里硬编码（{len(hard_hits)} 处）===")
    for item in hard_hits[:20]:
        print(f"  {item[0]}:{item[1]}: {item[2]}")
    print(f"=== 密文串（{len(cipher_hits)} 处，只报前 10）===")
    for item in cipher_hits[:10]:
        print(f"  {item[0]}:{item[1]}: {item[2]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
