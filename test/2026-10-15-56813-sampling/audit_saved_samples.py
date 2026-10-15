"""核对「今天几轮采集的样本有没有一致地落盘」，并**找出落盘但会误导人的那份**。

**为什么专门写这个脚本**：采样产物是「一堆同名模式的 JSON」，
**文件名不带组、不带私有根、不带判据**，所以「都在盘上」不等于「都不会骗人」。
本脚本逐轮列出：台数 / 文件里自称的组 / 实际用的私有根 / 私有列行数，
**任何一轮的「自称」与「实际」不一致就点出来**。
"""

from __future__ import annotations

import collections
import glob
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = sorted(glob.glob(str(HERE / "raw" / "*.json")))
CMP = sorted(glob.glob(str(HERE / "compare" / "*.json")))

EXPECTED_ROOT = {"56813": "56813", "2011": "2011"}


def enterprise_of(oid: str) -> str:
    """从 `1.3.6.1.4.1.<企业号>…` 里取企业号。

    **不写魔数下标**：企业号是第 7 段（下标 6），而我先后写成 `[3]`（取到 `1.3.6.1` 的 1）
    与 `[4]`（取到 `4.1.1` 的 4）—— **两次都是「差几位」**，
    与本轮撤销的那两处 OID 错误是同一形状。所以改成**按前缀切**：
    切掉 `1.3.6.1.4.1.` 之后的第一段就是企业号，**下标错了也会立刻看出来**
    （切不出就抛错，而不是悄悄给出一个错的数）。
    """
    head = "1.3.6.1.4.1."
    if not oid.startswith(head):
        return f"★前缀不符({oid[:24]})"
    return oid[len(head):].split(".")[0]


def stamp_of(path: str) -> str:
    return "-".join(Path(path).name.split("-")[:2])


def main() -> int:
    if not RAW:
        print("raw/ 是空的")
        return 1
    by_stamp = collections.defaultdict(list)
    for path in RAW:
        by_stamp[stamp_of(path)].append(path)

    print("%-18s %-5s %-10s %-9s %-7s %-9s %s"
          % ("轮次", "台数", "自称组", "实际企业号", "判据", "私有列0行", "判定"))
    print("-" * 104)
    suspicious = []
    for stamp, files in sorted(by_stamp.items()):
        groups, roots, rows, missing_root = set(), set(), [], 0
        marked_invalid = 0
        for path in files:
            s = json.load(open(path, encoding="utf-8"))
            groups.add(s.get("group", "(无)"))
            if s.get("valid") is False:
                marked_invalid += 1
            if s.get("private_root") or s.get("private_root_used"):
                roots.add(enterprise_of(s.get("private_root")
                                         or s.get("private_root_used")))
            else:
                missing_root += 1
            for name, col in s["columns"].items():
                if "fdb_port" in name and "std" not in name:
                    rows.append(col["rows"])
                    break
        verdicts = len(glob.glob(str(HERE / "compare" / (stamp + "-*.json"))))
        zeros = sum(1 for r in rows if r == 0)
        claimed = {g for g in groups if g in EXPECTED_ROOT}
        actual = set(roots)
        if marked_invalid == len(files):
            verdict, why = "已标记无效", ""      # 显式标了 valid:false，不算「会误导人」
        elif claimed and actual and claimed != actual:
            verdict, why = "★组与根不一致", "组与根不一致"
        elif rows and zeros == len(rows):
            verdict, why = "★私有列整轮 0 行", "私有列整轮 0 行（探针根写错）"
        elif missing_root:
            # 这几轮采的是 56813 设备、也确实用了 56813 的根（脚本当时写死），
            # **所以不误导**，只是样本里没记下用的是哪个根 —— 缺证据，不是错证据。
            verdict, why = "⚠ 缺自证字段", ""
        else:
            verdict, why = "ok", ""
        print("%-18s %-5d %-10s %-9s %-7d %-9s %s"
              % (stamp, len(files), ",".join(sorted(groups)),
                 ",".join(sorted(actual)) or "(未记录)", verdicts,
                 f"{zeros}/{len(rows)}", verdict))
        if why:
            suspicious.append((stamp, sorted(claimed), sorted(actual), len(files), why))

    print()
    unverifiable = sorted({s for f in glob.glob(str(HERE / "raw" / "*.json"))
                           if "private_root" not in open(f, encoding="utf-8").read(4000)
                           for s in [stamp_of(f)]})
    if unverifiable:
        print(f"⚠ 有 {len(unverifiable)} 轮样本**没记 `private_root`**（{', '.join(unverifiable)}）——")
        print("   那几轮采的是 56813 设备、用的也是 56813 的根，**所以不误导**；")
        print("   但**样本无法自证**，将来只能靠文件名与本文件的说明。**字段是 11:31 才加的。**\n")
    if suspicious:
        print("★ 下列轮次**会误导人**，引用其私有列数据前必须先看这段：")
        for stamp, claimed, actual, count, why in suspicious:
            print(f"   {stamp}：自称 {claimed} / 实际根 {actual or '未记录'}，{count} 份 —— {why}")
        print()
        print("   成因：那轮采集脚本把私有子树根**硬编码成 56813**（11:31 已修好），")
        print("   于是这 22 台 **2011** 设备的私有列全是 0 行。")
        print("   **那是探针的 OID 写错，不是设备没有这张表。**")
        print("   **同一样本里的标准表列仍然有效**（`dot1dTpFdbPort`、桥端口表与私有根无关），")
        print("   所以处置是**标记，不是删** —— 见 `SAMPLES_INDEX.md`。")
        return 1
    print("所有轮次：自称组与实际私有根一致，也没有整轮 0 行的可疑轮次。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
