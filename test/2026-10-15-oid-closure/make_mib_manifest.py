"""生成/校验 `vendor/mibs/MANIFEST.sha256` —— 把「厂商原文一个字都不改」变成可离线核对的证据。

## 为什么需要它

`vendor/mibs/README.md` 里写着「这里只放原文，一个字都不改」，但**这句承诺此前没有任何可核对物**：
新补的四份（`LLDP-MIB` / `IF-MIB` / 两份 `IANA*`）的 sha256 只在拉取时**打印**出来，
读者要核对得自己 `Get-FileHash` 再和 README 里的片段比 —— 能做，但没有一个固定的比对基准，
**也没有任何东西会在有人改动原文时报警**。

现在把基准钉成 `MANIFEST.sha256`，格式与 `sha256sum` 输出一致，于是：

- **离线可核**：`sha256sum -c vendor/mibs/MANIFEST.sha256`（Linux / Git Bash），
  或 PowerShell 里跑本脚本的 `--verify` —— 都不需要联网、不需要 MIB 解析器；
- **CI 可判**：`backend/tests/test_vendor_mib_bytes.py` 读同一份清单，
  **谁改了原文、谁新增了没登记的 MIB，测试就红**。

## 用法

- `python make_mib_manifest.py` —— **只校验**，有漂移退出 1（不写文件）
- `python make_mib_manifest.py --write` —— 重新生成清单

**`--write` 不是「改错了就重新生成一下」的按钮。** 先回答：
① 这个改动是**合法替换**（来源变了/换了个更权威的版本）还是**误改**？
② 来源与 URL 记进 `vendor/mibs/README.md` 了吗？
③ CHANGELOG 记了吗？**回答不了就别写。** 测试红的用意正是让你停在这里。

## 范围

**只钉 `huawei/` 下的 MIB 正文**（无扩展名的那些文件）。`README.md`、`check_closure.py`
与本目录的清单文件本身是维护产物，会随文档演进 —— 它们不属于「原文」，排除在外。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MIBS = REPO / "vendor" / "mibs"
MANIFEST = MIBS / "MANIFEST.sha256"

# 维护产物，不钉（钉了每次改文档都要更新清单，那会把闸变成噪音）
MAINTAINED = {"README.md", "check_closure.py", "MANIFEST.sha256"}


def originals() -> list[Path]:
    """所有 MIB 原文：除维护产物（README / 检查脚本 / 清单自身）之外的文件。"""
    return sorted(path for path in MIBS.rglob("*")
                  if path.is_file() and path.name not in MAINTAINED)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative(path: Path) -> str:
    # **用 `/` 写清单**：Windows 上 `Path` 默认反斜杠，写进清单后
    # `sha256sum -c` 和 Git Bash 都认不了，而且同一份清单换台机器就对不上。
    return path.relative_to(REPO).as_posix()


def load() -> dict[str, str]:
    if not MANIFEST.exists():
        return {}
    out: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # sha256sum 格式：<64 位十六进制> 两个空格 <路径>；也兼容 `*` 前缀（二进制标记）
        digest_part, _, rel = line.partition("  ")
        if rel.startswith("*"):
            rel = rel[1:]
        out[rel] = digest_part.lower()
    return out


def verify() -> int:
    recorded = load()
    if not recorded:
        print(f"★ 清单不存在或为空：{MANIFEST}")
        print("  首次生成用 `--write`，之后不要再随手重写。")
        return 1
    on_disk = {relative(path): digest(path) for path in originals()}
    missing = sorted(set(recorded) - set(on_disk))     # 登记了，文件没了
    extra = sorted(set(on_disk) - set(recorded))       # 新增原文却没登记
    changed = sorted(rel for rel in recorded
                     if rel in on_disk and recorded[rel] != on_disk[rel])
    print(f"清单 {len(recorded)} 条 / 磁盘 {len(on_disk)} 份原文")
    for rel in changed:
        print(f"★ 内容变了：{rel}\n    清单 {recorded[rel][:16]}…\n    磁盘 {on_disk[rel][:16]}…")
    for rel in missing:
        print(f"★ 登记了但文件不在：{rel}")
    for rel in extra:
        print(f"★ 有原文没登记：{rel}")
    if changed or missing or extra:
        print("\n**不要为了让它变绿就改清单**：先确认是合法替换还是误改，")
        print("合法替换要把来源/URL 记进 README、并记 CHANGELOG。")
        return 1
    print(f"全部一致 —— {len(on_disk)} 份原文与登记的字节完全相同。")
    return 0


def write() -> int:
    paths = originals()
    lines = [f"{digest(path)}  {relative(path)}" for path in paths]
    # **`newline="\\n"`**：本轮刚踩过 `write_text` 不传它会把清单写成 CRLF 的坑，
    # 而 `vendor/mibs/**` 是 `-text`（git 不做行尾归一化），CRLF 会**原样进仓库**。
    MANIFEST.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"已写入 {MANIFEST.relative_to(REPO).as_posix()}（{len(lines)} 条，LF）")
    print("改动清单前先回答脚本文档里那三个问题。")
    return 0


if __name__ == "__main__":
    if "--write" in sys.argv:
        raise SystemExit(write())
    raise SystemExit(verify())
