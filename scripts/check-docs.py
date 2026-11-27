#!/usr/bin/env python3
"""文档分层校验（AGENTS.md「文档分层与计划管理」的机器判据）。

三态口径与 scripts/run-regression.sh 一致：
  OK    退出码 0，输出里没有 SKIP
  SKIP  退出码 0，环境不具备（本脚本只在 archive/ 不存在时 SKIP 第三条）
  FAIL  退出码非 0，只有断言失败才是 FAIL

用法：
  python3 scripts/check-docs.py             # 查当前仓库
  python3 scripts/check-docs.py --self-test # 反向用例：造一个违规目录树，必须报出 FAIL
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]  # 不写死仓库根（AGENTS：迁过路径会必然 ENOENT）

ROOT_ALLOWED = {
    "AGENTS.md",
    "CHANGELOG.md",
    "RUNBOOK.md",
}
ROOT_ALLOWED_PREFIX = "NetPulse 轻量级网络准入产品设计与技术方案 V"  # V3~V7
ROOT_ALLOWED_MAX_V = 7

# AGENTS.md 的五个状态值，别在这里发明第六个
STATUSES = ("提案", "待拍板", "进行中", "部分落地", "已落地")
DATED = re.compile(r"20\d{2}-\d{2}-\d{2}")
PKG_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*$")


def check_root_docs(root: Path) -> list[str]:
    bad = []
    for p in sorted(root.glob("*.md")):
        name = p.name
        if name in ROOT_ALLOWED:
            continue
        if name.startswith(ROOT_ALLOWED_PREFIX):
            m = re.search(r"V(\d+)\.md$", name)
            if m and 3 <= int(m.group(1)) <= ROOT_ALLOWED_MAX_V:
                continue
        bad.append(f"根目录多出 {name}（带日期或不在白名单）——应放 docs/changes/<包>/ 或 test/<日期>/")
    return bad


def check_packages(root: Path) -> list[str]:
    base = root / "docs" / "changes"
    bad = []
    if not base.is_dir():
        return ["docs/changes/ 不存在"]

    packages = [d for d in sorted(base.iterdir()) if d.is_dir() and d.name != "archive" and PKG_DIR.match(d.name)]
    stray = [d.name for d in sorted(base.iterdir()) if d.is_dir() and d.name not in {p.name for p in packages} and d.name != "archive"]
    for name in stray:
        bad.append(f"docs/changes/{name} 目录名不是 YYYY-MM-DD-<slug>")

    for pkg in packages:
        readme = pkg / "README.md"
        if not readme.is_file():
            bad.append(f"{pkg.name}/ 缺 README.md（状态卡）")
            continue
        text = readme.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^\|\s*状态\s*\|\s*([^|]+?)\s*\|", text, re.M)
        if not m:
            bad.append(f"{pkg.name}/README.md 没有「| 状态 |」行")
        elif not any(s in m.group(1) for s in STATUSES):
            bad.append(f"{pkg.name}/README.md 状态「{m.group(1)}」不在枚举 {STATUSES} 内")
        if "回写去向" not in text:
            bad.append(f"{pkg.name}/README.md 没写回写去向（V7 章节 / CHANGELOG / AGENTS）")

    index = base / "README.md"
    if index.is_file():
        listed = set(re.findall(r"\[(\d{4}-\d{2}-\d{2}-[a-z0-9-]+)\]\(", index.read_text(encoding="utf-8", errors="replace")))
        for pkg in packages:
            if pkg.name not in listed:
                bad.append(f"总表 docs/changes/README.md 漏了包 {pkg.name}（agent 读表拿授权，漏行等于没授权）")
        for name in sorted(listed - {p.name for p in packages}):
            bad.append(f"总表里引用了不存在的包 {name}")
    else:
        bad.append("缺 docs/changes/README.md 总表")
    return bad


def check_archive(root: Path) -> tuple[list[str], bool]:
    base = root / "docs" / "changes" / "archive"
    pkgs = [d for d in sorted(base.iterdir()) if d.is_dir()] if base.is_dir() else []
    if not pkgs:
        return [], True  # 环境不具备，不是失败
    bad = []
    for pkg in pkgs:
        readme = pkg / "README.md"
        if not readme.is_file():
            bad.append(f"archive/{pkg.name} 缺 README.md")
            continue
        text = readme.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^\|\s*状态\s*\|\s*([^|]+?)\s*\|", text, re.M)
        # 归档判据一：状态必须是「已落地」
        if not m or "已落地" not in m.group(1):
            bad.append(f"archive/{pkg.name} 状态不是「已落地」（未落地不该归档）")
        # 归档判据二：必须写明回写去向，且去向不能是空占位
        row = re.search(r"^\|\s*回写去向\s*\|\s*([^|]*?)\s*\|", text, re.M)
        if row is None or row.group(1) in ("", "—", "-", "TBD"):
            bad.append(f"archive/{pkg.name} 没写回写去向——归档的前提是「结论已回写 V7」，要能在 V7 里查到章节号")
    return bad, False


def run(root: Path) -> int:
    sections = [
        ("根目录白名单", check_root_docs(root), False),
        ("变更包结构", check_packages(root), False),
    ]
    arch_bad, arch_skipped = check_archive(root)
    sections.append(("归档判据", arch_bad, arch_skipped))

    total = 0
    for label, items, skipped in sections:
        total += len(items)
        if items:
            for msg in items:
                print(f"FAIL  {label}: {msg}")
        elif skipped:
            print(f"SKIP  {label}: archive/ 为空（尚无已归档包）")
        else:
            print(f"PASS  {label}")
    if total:
        print(f"\n结论：{total} 项不通过")
        return 1
    print("\n结论：全部判据通过")
    return 0


def self_test() -> int:
    """反向用例：造一棵违规树，三条判据必须各报一次。不报就是脚本自己没在工作。"""
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "NetPulse 某审计 2026-11-26.md").write_text("x", encoding="utf-8")
        pkg = root / "docs" / "changes" / "2026-11-26-demo"
        pkg.mkdir(parents=True)
        (pkg / "README.md").write_text("# 卡\n\n| 项 | 内容 |\n|---|---|\n| 状态 | 干完了 |\n", encoding="utf-8")
        (root / "docs" / "changes" / "README.md").write_text("# 总表\n\n（空）\n", encoding="utf-8")

        found = {
            "根目录": check_root_docs(root),
            "包结构": check_packages(root),
        }
        misses = []
        if not any("根目录多出" in m for m in found["根目录"]):
            misses.append("没抓到根目录新增带日期文档")
        if not any("不在枚举" in m for m in found["包结构"]):
            misses.append("没抓到非法状态值")
        if not any("漏了包" in m for m in found["包结构"]):
            misses.append("没抓到总表漏行")
        if not any("回写去向" in m for m in found["包结构"]):
            misses.append("没抓到缺回写去向")

        for m in misses:
            print(f"FAIL  反向用例: {m}")

        # 归档判据单独一轮：先注入两条违规，再给一份合规的当对照
        arc = root / "docs" / "changes" / "archive" / "2026-09-old"
        arc.mkdir(parents=True)
        (arc / "README.md").write_text("# 旧包\n\n| 项 | 内容 |\n|---|---|\n| 状态 | 进行中 |\n| 回写去向 | — |\n", encoding="utf-8")
        arch = check_archive(root)[0]
        if not any("不是「已落地」" in m for m in arch):
            misses.append("归档判据没抓到未落地就归档")
        if not any("没写回写去向" in m for m in arch):
            misses.append("归档判据没抓到空回写去向")
        (arc / "README.md").write_text("# 旧包\n\n| 项 | 内容 |\n|---|---|\n| 状态 | **已落地** |\n| 回写去向 | V7 §26.9 |\n", encoding="utf-8")
        arch_ok = check_archive(root)[0]
        if arch_ok:
            misses.append(f"合规归档被误报：{arch_ok}")
            print(f"FAIL  对照用例: 合规归档被误报 {arch_ok}")

        if misses:
            return 1
        print("PASS  反向用例: 6 项注入缺陷全部被抓到，合规对照不误报（脚本本身有判别力）")
        return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # GBK 控制台下别让打印打掉汇总
    except Exception:
        pass
    if "--self-test" in sys.argv:
        return self_test()
    return run(REPO)


if __name__ == "__main__":
    sys.exit(main())
