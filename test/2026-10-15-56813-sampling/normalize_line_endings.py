"""把本目录已落盘的样本/判据 JSON 就地归一成 LF，并**报告而不是静默处理**。

## 为什么会有这个脚本

`Path.write_text()` 默认走 `open(mode="w")`，Windows 上把 `\n` 翻成 `\r\n`。
本轮采集与对拍**没有传 `newline="\\n"`**，于是 158 份样本文件在工作区是 CRLF。

后果不是「不好看」：`* text=auto eol=lf` 只保证**入库**时归一化，
**工作区里的文件照样是 CRLF** —— 于是 `git diff` 干净，而按字节校验行尾的脚本会报错。
**两边不一致时，先怀疑的一定是自己写的工具**，但这种不一致本身会浪费掉一次排查。

- 采集/对拍脚本的写出口**已经补上 `newline="\\n"`**（根因已修）；
- 本脚本只负责**存量**：逐字节把 `\\r\\n` 换成 `\\n`，然后**复查还有没有残留 CR**。

## 不做的事

**不动 `vendor/mibs/`**：厂商与标准组织的 MIB 原文按 `.gitattributes` 的
`vendor/mibs/** -text` 保留下载时的字节，`IANA-ADDRESS-FAMILY-NUMBERS-MIB` 本来就带 CRLF，
那是原文的一部分，改了 README 里「一个字都不改」的承诺就作废了。
**本脚本的范围只是这个目录自己生成的 JSON。**
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTS = {".json"}          # 只处理自己生成的产物；.py / .md 本就由 Edit 工具写成 LF


def main() -> int:
    fixed, still_cr, scanned = [], [], 0
    for path in sorted(HERE.rglob("*")):
        if not path.is_file() or path.suffix not in EXTS:
            continue
        scanned += 1
        data = path.read_bytes()
        if b"\r" not in data:
            continue
        new = data.replace(b"\r\n", b"\n")
        path.write_bytes(new)
        fixed.append((path.name, len(data) - len(new)))
        if b"\r" in new:                 # 裸 CR（不是 CRLF）：**不猜、报出来**
            still_cr.append(path.name)

    print(f"扫描 {scanned} 个文件，改写 {len(fixed)} 个：")
    for name, saved in fixed[:5]:
        print(f"  {name}  去掉 {saved} 个 CR")
    if len(fixed) > 5:
        print(f"  …… 其余 {len(fixed) - 5} 个")
    if still_cr:
        print(f"★ 有 {len(still_cr)} 个文件改完仍含裸 CR（不是 CRLF，**没有猜着改**）：")
        for name in still_cr:
            print(f"  {name}")
        return 1
    print("全部归一为 LF，无残留 CR。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
