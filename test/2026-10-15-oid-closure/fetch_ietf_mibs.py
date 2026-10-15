"""把 IF-MIB 与 LLDP-MIB 的依赖闭包补进 `vendor/mibs/huawei`，**逐字节**从权威源取。

## 为什么走 IETF / IANA 而不是 netdisco-mibs

`vendor/mibs/README.md` 里现有的 `Q-BRIDGE-MIB` / `BRIDGE-MIB` 等取自 netdisco-mibs `rfc/`，
**本该沿用同一出处**，但这台机器上整条 GitHub 通路都不可用：
`raw.githubusercontent.com` **DNS 解析失败**，`codeload.github.com` **超时无响应**。
换 IETF / IANA 有个额外好处：**那是规范定义的源头**，
比「某个项目转存的一份」权威性更高，所以出处只会变强，不会变弱。

| 文件 | 权威源 | 说明 |
|---|---|---|
| `IANAifType-MIB` | IANA 注册表 | `IF-MIB` 必需的 TC；由 IANA 周期性更新 |
| `IANA-ADDRESS-FAMILY-NUMBERS-MIB` | IANA 注册表 | `LLDP-MIB` 必需的 TC |
| `IF-MIB` | **RFC 2863**（rfc-editor.org） | MIB 正文在 RFC 正文里是**纯文本**（不是 base64），脚本抽取并剔除分页页眉页脚 |
| `RMON-MIB` | ~~**RFC 1757**~~ **取过又删了** | 这次来回本身就是结论，见下一节 |
| ~~`RMON2-MIB`~~ | **没取到，见下一节** | `IF-MIB` / `LLDP-MIB` 的 `IMPORTS` 写的是这个模块名 |

## ★ 本脚本自己踩的三个坑（都记在这儿，因为它们都不是「查错」那么简单）

### 一、`RMON2-MIB` 我去外部找了一轮，**而它早就在仓库里**

我先查了 `pysnmp/smi/mibs`（没有）、`check_closure.py` 的缺失列表（列的是
`RMON-MIB`、**不是** `RMON2-MIB`），就断定「`RMON2-MIB` 没落盘」，
于是去 rfc-editor / IANA / Observium 找了一轮，**全部落空**。
真正的原因是**我从来没列过 `vendor/mibs/huawei` 的目录**——
`git ls-tree HEAD vendor/mibs/huawei/` 一条命令就能看到它在那儿。
**这与本仓库记过五次的那类错误同形**：拿推断当事实，而**验证成本只有一条命令**。

顺带把那轮查过的地址留在 `RMON2_PROBED` 里——**查过也是留痕**，
只是结论从「取不到」改成「本来就用不着去取」。

### 二、为了它去取了 RFC 1757 的 `RMON-MIB`，**取完就删了**

当时的推断是「`IF-MIB` 的 `ifXTable` 锚在 `rmon` 上」。**那个推断是错的**：
我只看了 `IF-MIB` 的一小段（`::= { interfaces 1 }` / `::= { interfaces 2 }`）就下了结论，
**没把 `ifMIB` 那几行读完**。原文是：

```
ifMIB         … ::= { mib-2 31 }        -- 第 51 行
ifMIBObjects  … ::= { ifMIB 1 }         -- 第 54 行
ifXTable      … ::= { ifMIBObjects 1 }   -- 第 616 行
ifXEntry      … ::= { ifXTable 1 }       -- 第 626 行
ifName        … ::= { ifXEntry 1 }       -- 第 679 行
```

**整条 ifX 链不需要 `rmon`**，需要的是 `ifMIB`，而它就在同一份文件里。
那份 1995 年的旧模块（**已被 RFC 2819 取代**）**已删除**——
留着它有两个坏处：里面是 1995 年的 RMON 语义，照着读会拿到过期定义；
它自己的 `IMPORTS`（`Counter` / `mib-2`）在本目录里也没有来源。
**正确做法是删掉，而不是留着「说不定以后用得上」。**

### 三、真正抓到的 bug 不在文件清单里，在 `resolve_oids.py` 的常量表

`ROOTS` 里有 `"ifMIB": "1.3.6.1.2.1.2"`——**那是 `interfaces` 的值**；
`IF-MIB` 原文写的是 `ifMIB … ::= { mib-2 31 }`，即 `1.3.6.1.2.1.31`。

后果不是「某条 OID 查不到」，而是 **`ifName` 被解成 `1.3.6.1.2.1.2.1.1.1.1`**
（`ifTable` 的第 12 列），而产品真正用的是 `1.3.6.1.2.1.31.1.1.1.1`（`ifXTable` 的第 1 列）。
**两者都不是「读不到」，而是读得出一个错的**——**比查不到更坏**，
因为「查不到」会进例外表被人看见，「读得出错的」会一路用到设备上。

**为什么一直没被发现**：`IF-MIB` 当时根本没落盘，没有任何对象要从 `ifMIB` 这条链解析，
错值永远走不到。而 `ROOTS` 上面那句注释「已对着原文核过」**当时是假的**——
**没有原文可核，那句话就不该写。** 处理：删掉这条常量（改由原文解析），
并新增 `test_the_roots_constants_agree_with_the_bundled_originals` 逐条比「常量 vs 原文」。

**教训不是「以后小心点」，而是「没核过的事不要写成核过了」**——
那句注释本身就是一个未被验证的断言，而且它挡住的是别人去查。

## 真正缺的是什么（补齐后的状态）

| 依赖 | 状态 |
|---|---|
| `RMON2-MIB`（`LLDP-MIB` 要 `TimeFilter`） | **本来就在仓库里**（见坑一） |
| `IANA-ADDRESS-FAMILY-NUMBERS-MIB`（`LLDP-MIB` 要 `AddressFamilyNumbers`） | **本次补上**（IANA 注册表） |
| `IANAifType-MIB`（`IF-MIB` 要 `IANAifType`） | **本次补上**（IANA 注册表） |
| `IF-MIB` | **本次补上**（RFC 2863） |

**所以 IMPORTS 层面现在是齐的**——而「PySNMP 能不能加载」是另一回事
（`SOURCE_SUFFIXES` 只有 `.py`/`.pyw`，本目录是无后缀的纯文本原文，详见 `vendor/mibs/README.md`）。
**把这两件事混成一句「PySNMP 加载不了，因为缺 RMON2-MIB」，就是两头都错。**

## 「原文，一个字都不改」怎么保证

- 三个直接下载的文件（`LLDP-MIB` / `IANAifType-MIB` / `IANA-ADDRESS-FAMILY-NUMBERS-MIB`）：
  **按响应字节原样写入**，不剥空白、不改行尾。IANA 的文件**带行尾空格与制表符**，
  其中 `IANA-ADDRESS-FAMILY-NUMBERS-MIB` 上游就是 **CRLF**，那也是原文的一部分，照存
  （`.gitattributes` 里 `vendor/mibs/** -text`，不参与行尾规范化）。
- `IF-MIB` / `RMON-MIB`：**只剔除 RFC 的分页页眉页脚两类行**（形态由正则泛化，
  命中情况逐条打印），其余逐行原样保留；**除此之外不做任何空白折叠**。
  剔除行数与命中形态都打印出来，**不静默删东西**；
  RFC 全文的字节数与 sha256 也一并记下，**任何人重跑都能得到同一份文件**。
- **不往文件里加任何头部注释**：出处记在 `README.md` 的来源表里，文件本身保持原样。

## 落盘后立刻查出一件更严重的事：`resolve_oids.py` 的常量表里有一条**错的** OID

`ROOTS` 里有 `"ifMIB": "1.3.6.1.2.1.2"`——**那是 `interfaces` 的值**。
`IF-MIB` 原文写的是 `ifMIB … ::= { mib-2 31 }`，即 `1.3.6.1.2.1.31`。

后果不是「某条 OID 查不到」，而是 **`ifName` 被解成 `1.3.6.1.2.1.2.1.1.1.1`**
（`ifTable` 的第 12 列），而产品真正用的是 `1.3.6.1.2.1.31.1.1.1.1`（`ifXTable` 的第 1 列）。
**两者都不是「读不到」，而是读得出一个错的**——**比查不到更坏**，
因为「查不到」会进例外表被人看见，「读得出错的」会一路用到设备上。

**为什么一直没被发现**：`IF-MIB` 当时根本没落盘，没有任何对象要从 `ifMIB` 这条链解析，
那个错值就永远没被走到。而 `ROOTS` 上面那句注释「已对着原文核过」当时是**假的**——
**没有原文可核，那句话就不该写。**

处理：删掉这条常量（让它从原文解析），并新增
`test_the_roots_constants_agree_with_the_bundled_originals` 逐条比「常量 vs 原文」。
**教训不是「多看两行原文」，而是「没核过的事不要写成核过了」**——
那句注释本身就是一个没被验证的断言，而且它挡住的是别人去查。

## 为什么顺带重下 LLDP-MIB

上一轮那份是**经取回通路**落盘的，只能声明「不声称字节级相同」。
这次直连重下并**比 SHA256**：相同就说明取回通路没动过内容，
那条保留意见可以删掉，换成「与源文件字节级一致（sha256 已核）」。
"""

from __future__ import annotations

import base64
import hashlib
import io
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIB_DIR = ROOT / "vendor" / "mibs" / "huawei"
UA = {"User-Agent": "NetPulse-oid-closure/1.0 (offline vendoring of IETF/IANA MIB originals)"}

IANA_SOURCES = {
    "IANAifType-MIB":
        "https://www.iana.org/assignments/ianaiftype-mib/ianaiftype-mib",
    "IANA-ADDRESS-FAMILY-NUMBERS-MIB":
        "https://www.iana.org/assignments/ianaaddressfamilynumbers-mib/ianaaddressfamilynumbers-mib",
}
RFC_SOURCES = {
    # RFC 2863 的 MIB 正文在 RFC 里是**纯文本**（不是 base64），
    # 但每页带一行页眉 + 一行页脚，必须剔除——形态由 `strip_page_furniture` 泛化识别。
    #
    # **这里只留 IF-MIB**：RMON-MIB 取过又删了，理由见 docstring——
    # 那次「以为 ifX 链锚在 rmon」的推断是错的，回到原文才发现 IF-MIB 自己就够。
    "IF-MIB": ("https://www.rfc-editor.org/rfc/rfc2863.txt", 2863),
}
# RMON2-MIB 查过但取不到，理由见模块 docstring 的表格。**不列进取数清单**，
# 免得脚本哪天「顺手」从第三方镜像抓一份进来。
RMON2_PROBED = (
    "https://www.rfc-editor.org/rfc/rfc2819.txt        # 通，但正文不含 MIB 模块",
    "https://www.rfc-editor.org/in-notes/tar/RMON2-MIB.txt   # 404",
    "https://www.rfc-editor.org/in-notes/tar/RFC2819.tar.gz   # 404",
    "https://www.ietf.org/in-notes/iana-assignments/mib/RMON2-MIB.txt  # 404",
    "https://www.iana.org/assignments/rmon2-mib/rmon2-mib  # 404",
    "https://mibs.observium.org/mib/RMON2-MIB/   # 只有对象页 HTML，无模块文件",
)
LLDP_URL = ("https://www.ieee802.org/1/files/public/MIBs/"
            "LLDP-MIB-200505060000Z.mib")

# RFC 排版产物：页脚「作者 [Page NN]」、页眉「RFC nnn 标题 日期」。
# **两条形态都用正则泛化**（作者名/标题/日期随 RFC 变），
# 但**必须逐条打印剔除结果**——泛化的规则比具体字符串更容易误删内容。
PAGE_FOOTER = re.compile(r"\[Page \d+\]\s*$")
PAGE_HEADER = re.compile(r"^RFC \d+\s{2,}\S.*(?:\d{4}|Z)\s*$")


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as resp:
        return resp.read()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strip_page_furniture(segment: list[str]) -> tuple[list[str], list[str]]:
    """剔掉 RFC 的分页页眉页脚，**其余逐行原样保留**（不折叠空白、不重排）。

    返回 `(保留行, 被剔除行的形态样例)`。**剔除行必须报出来**——
    泛化后的正则万一误删了内容，报告里能看出来。
    """
    kept, dropped = [], []
    for line in segment:
        if PAGE_FOOTER.search(line) or PAGE_HEADER.match(line):
            dropped.append(line)
        else:
            kept.append(line)
    return kept, sorted(set(dropped))


def check_shape(name: str, data: bytes) -> str:
    """形状不对就当场失败，别落盘。"""
    text = data.decode("utf-8", errors="replace")
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    last = [ln.strip() for ln in text.splitlines() if ln.strip()][-1]
    if not first.startswith(f"{name} DEFINITIONS ::= BEGIN"):
        raise SystemExit(f"{name} 首行不对：{first!r}")
    if last != "END":
        raise SystemExit(f"{name} 末行不对：{last!r}")
    return first


def main() -> int:
    MIB_DIR.mkdir(parents=True, exist_ok=True)
    report: list[tuple[str, int, str, str]] = []

    print("=== 1. 直连重下 LLDP-MIB，与上一轮经取回通路落盘的那份比哈希 ===")
    fresh = fetch(LLDP_URL)
    target = MIB_DIR / "LLDP-MIB"
    old = target.read_bytes() if target.exists() else b""
    if old and sha256(old) == sha256(fresh):
        print(f"  一致（{len(old)} 字节，sha256 {sha256(old)[:16]}…）——保留原文件，"
              f"「不声称字节级相同」那条保留意见可以删掉")
        report.append(("LLDP-MIB", len(old), sha256(old), LLDP_URL))
    else:
        target.write_bytes(fresh)
        print(f"  **不一致或本地无文件**：已用直连版本覆盖（旧 {len(old)} 字节 "
              f"sha256 {sha256(old)[:16] if old else '—'}… / 新 {len(fresh)} 字节 "
              f"sha256 {sha256(fresh)[:16]}…）")
        report.append(("LLDP-MIB", len(fresh), sha256(fresh), LLDP_URL))

    print("\n=== 2. IANA 注册表上的两个 TC（直接下载，按字节原样存）===")
    for name, url in IANA_SOURCES.items():
        data = fetch(url)
        check_shape(name, data)
        (MIB_DIR / name).write_bytes(data)
        cr = data.count(b"\r")
        print(f"  {name:<36} {len(data):>6} 字节  sha256 {sha256(data)[:16]}…  CR={cr}")
        report.append((name, len(data), sha256(data), url))

    print("\n=== 3. 从 RFC 正文抽出 IF-MIB（只剔除分页页眉页脚）===")
    for name, (url, rfc) in RFC_SOURCES.items():
        data = fetch(url)
        lines = data.decode("utf-8", errors="replace").splitlines()
        start = next((i for i, ln in enumerate(lines)
                      if ln.strip().startswith(f"{name} DEFINITIONS")), None)
        if start is None:
            raise SystemExit(f"RFC {rfc} 里找不到 {name} 的模块首行")
        end = next((i for i in range(start, len(lines)) if lines[i].strip() == "END"), None)
        if end is None:
            raise SystemExit(f"{name} 在 RFC {rfc} 里没有闭合的 END")
        kept, dropped_shapes = strip_page_furniture(lines[start:end + 1])
        module = ("\n".join(kept) + "\n").encode("utf-8")
        check_shape(name, module)
        (MIB_DIR / name).write_bytes(module)
        print(f"  {name:<36} {len(module):>6} 字节  sha256 {sha256(module)[:16]}…")
        print(f"      源：RFC {rfc}（{len(data)} 字节 / sha256 {sha256(data)[:16]}…）"
              f"　剔除 {end + 1 - start + 1 - len(kept)} 行分页产物，"
              f"命中 {len(dropped_shapes)} 种形态（样例见下）")
        for shape in dropped_shapes[:2] + (["…"] if len(dropped_shapes) > 2 else []):
            print(f"      · {shape.strip()!r}")
        report.append((name, len(module), sha256(module),
                       f"RFC {rfc} 正文纯文本，剔除分页行 {end + 1 - start + 1 - len(kept)} 行"))

    print("\n=== 4. RMON2-MIB：查过，但结论是「本来就用不着去取」 ===")
    for line in RMON2_PROBED:
        print(f"  · {line}")
    print("  **它早就在仓库里**（`git ls-tree HEAD vendor/mibs/huawei/` 能看到）——")
    print("  我先前是从 PySNMP 的 mibs 目录与 check_closure 的缺失列表推断「没落盘」的，")
    print("  **推断的验证成本只有一条 ls，而我没跑**。")
    print("  另：为此一度取过 RFC 1757 的 RMON-MIB（1995 年、已被 RFC 2819 取代），")
    print("  **取完就删了**——那基于一个「ifX 链锚在 rmon 上」的错误推断，")
    print("  原文里 ifX 链用的是 ifMIB，同一份文件就够。")

    print("\n=== 4. RMON2-MIB：查过，取不到权威源，**不放进来** ===")
    for line in RMON2_PROBED:
        print(f"  · {line}")
    print("  **缺着就写清楚缺着**：放一个说不清出处的转存件进来，")
    print("  等于把「可核」降级成「大概可核」。影响仅限 PySNMP 能否完整加载 LLDP-MIB，")
    print("  而采集走数字 OID、不加载 MIB，对实现零影响。")

    print("\n=== 汇总（可复算：URL + sha256 都记在这里）===")
    for name, size, digest, url in report:
        print(f"  {name:<36} {size:>6}  {digest}  {url}")
    print("\n**出处与「只做了哪些变换」写在 `vendor/mibs/README.md`；"
          "本脚本只负责取与校验，不往 MIB 文件里加任何头部。**")
    return 0


if __name__ == "__main__":
    sys.exit(main())
