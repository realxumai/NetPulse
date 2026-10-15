"""把「探针 OID 写错」那一轮样本**就地标记为无效**，而不是删掉。

## 为什么是标记不是删

`20261015-112809` 那一轮采的是 **22 台 2011 设备**，但采集脚本当时把私有子树根
**硬编码成 56813**，所以这 22 份样本的**私有列全是 0 行**。

- **危险**：文件里 `group` 写的是 `"56813"`（当时脚本写死），文件名也带轮次戳，
  **将来有人只看「私有列 0 行」就会写成「22 台 56813 设备没有私有 FDB 表」**——
  而真实情况是「**我 OID 写错了**」。这是本仓库反复记的那类错误。
- **不能删**：这 22 份里的**标准表列仍然有效**（`dot1dTpFdbPort`、桥端口表与私有根无关），
  而且它们是「错误是怎么发生的」的唯一实物证据。**删掉等于把教训删掉。**

所以：改字段、留文件、并让审计脚本认这个标记（`valid: false` 就不算「会误导人」，
但仍会在输出里显示为「已标记无效」，**不装作没有**）。
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAMP = "20261015-112809"

REASON = ("这轮采的是 2011 设备，但采集脚本把私有子树根硬编码成 56813（11:31 已修）。"
          "**私有列的 0 行是探针 OID 写错，不是设备没有这张表。**"
          "同一样本里的标准表列（dot1dTpFdbPort / 桥端口表）与私有根无关，仍然有效。")


def patch(path: str) -> int:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if data.get("valid") is False:
        return 0
    # group 改成实际值；`claimed_group` 保留原来那个错值，作为「错在哪」的证据
    actual = "2011" if str(data.get("group")) == "56813" else data.get("group")
    data["claimed_group"] = data.get("group")
    data["group"] = actual
    data["valid"] = False
    data["invalid_reason"] = REASON
    data["private_root_used"] = "1.3.6.1.4.1.56813.5.25.42（错的：这批设备是 2011）"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    return 1


def main() -> int:
    total = 0
    for pattern in (str(HERE / "raw" / (STAMP + "-*.json")),
                    str(HERE / "compare" / (STAMP + "-*.json"))):
        files = sorted(glob.glob(pattern))
        changed = sum(patch(path) for path in files)
        total += changed
        print(f"  {Path(pattern).parent.name}/：{len(files)} 份，改了 {changed} 份")
    print(f"合计标记 {total} 份。**文件保留**（标准表列仍有效，且是教训的实物证据）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
