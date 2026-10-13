"""把一段 CHANGELOG / NOTES 内容插到指定小节之前。

**为什么用这个脚本而不是 PowerShell 的 Add-Content**：Windows 上 .NET 的写文本方法
默认写 `\r\n`，而仓库里存的一律是 LF，整块改写会把整个文件污染——本轮已经踩了两次。
见 AGENTS.md「写作规范」。

用法：
    python insert_block.py <目标文件> <在含此正则的行之前插入> <块文件>

块文件读入后按 LF 拼接；目标文件末尾保留原有的换行风格不做转换（应为 LF）。
"""

import pathlib
import re
import sys


def main() -> int:
    target = pathlib.Path(sys.argv[1])
    anchor_re = re.compile(sys.argv[2])
    block_path = pathlib.Path(sys.argv[3])

    text = target.read_text(encoding="utf-8")
    block = block_path.read_text(encoding="utf-8").rstrip("\n")

    lines = text.split("\n")
    idx = next((i for i, line in enumerate(lines) if anchor_re.search(line)), -1)
    if idx < 0:
        print(f"[失败] 在 {target.name} 里找不到锚点：{anchor_re.pattern}")
        return 1

    out = lines[:idx] + block.split("\n") + lines[idx:]
    target.write_text("\n".join(out), encoding="utf-8", newline="\n")

    crlf = target.read_bytes().count(bytes([13, 10]))
    print(f"[ok] {target.name}：在第 {idx + 1} 行插入 {len(block.splitlines())} 行，"
          f"{len(lines)} -> {len(out)} 行；CRLF {crlf} 处")
    return 0 if crlf == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
