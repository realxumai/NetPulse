# LLDP 列号与 IEEE 802.1AB-2005 的交叉印证

- 日期：2026-10-15
- 目的：`vendor/mibs` 里没有 LLDP-MIB，2026-10-14 的 A6 只能用「可证伪判据」反推列号
  （先读全批 sysName 集合，再看九列里哪一列的值与之有交集）。本文件把那次推断
  与标准原文逐条比对，**确认它是对的**，并把「列 7 有三行不可识别」这个新事实记下来。
- **是否已回写 V7：是**（§十二）。

---

## 一、A6 推的 vs 标准写的

`lldpRemEntry`（`.1.0.8802.1.1.2.1.4.1.1`）的列序：

| 列 | A6 的 `standard_guess`（可证伪判据推的） | IEEE 802.1AB-2005 LLDP-MIB | |
|---|---|---|---|
| 1 | `lldpRemTimeMark` | `lldpRemTimeMark`（RMON2 `TimeFilter`，**索引**） | ✅ |
| 2 | `lldpRemLocalPortNum` | `lldpRemLocalPortNum`（`LldpPortNumber`，**索引**） | ✅ |
| 3 | `lldpRemIndex` | `lldpRemIndex`（**索引**） | ✅ |
| 4 | `lldpRemChassisIdSubtype` | `lldpRemChassisIdSubtype`（枚举 1–7） | ✅ |
| 5 | `lldpRemChassisId` | `lldpRemChassisId` | ✅ |
| 6 | `lldpRemPortIdSubtype` | `lldpRemPortIdSubtype` | ✅ |
| **7** | **`lldpRemPortId`** | **`lldpRemPortId`** | ✅ |
| 8 | `lldpRemPortDesc` | `lldpRemPortDesc` | ✅ |
| **9** | **`lldpRemSysName`** | **`lldpRemSysName`** | ✅ |

**九条全对。** 其中两条最要紧：

- **PortId 是列 7，不是列 4。** §十二 原推导写「列序 … / **PortId=4**」，那是错的——
  按那个口径读会拿到 `lldpRemChassisIdSubtype` 的枚举值（1–7），**而 1–7 完全可以是一个合法的端口号，
  不报任何错**。A6 已更正，现在有标准背书。
- **列 1/2/3 是 `not-accessible` 的索引**，设备不供实例 —— 与真机实测 `rows=0` 一致。
  A6 说过「列 1/2/3 没有实例」，现在知道那是标准规定，不是这台设备的怪癖。

**这次印证同时给 A6 的方法背了书**：没有原文时用「判据必须可被证伪」的方式反推，
推对了；**而同一份文档里那句凭列序推的「PortId=4」推错了**。差别不在运气，在判据。

## 二、来源（四个独立渠道，内容一致）

| # | 来源 | 取到的关键内容 |
|---|---|---|
| 1 | **Observium MIB Browser**（渲染 IEEE 802.1AB-2005 LLDP-MIB 全文对象树） | `lldpMIB` = `1.0.8802.1.1.2`；`lldpRemTable` = `…1.4.1`；列 1–12 逐个名字与 OID；`lldpRemEntry` 的三个索引；`Copyright (C) IEEE (2005)`，标准 802.1AB-2005 §12.1 |
| 2 | **LibreNMS `mibs/LLDP-MIB`**（GitHub 页面文本） | `LldpRemEntry ::= SEQUENCE` 的字段顺序与 `INDEX { lldpRemTimeMark, lldpRemLocalPortNum, lldpRemIndex }` |
| 3 | **YangModels `LLDP-MIB.yang`** | 每个 leaf 的 `smiv2:oid`，与 1、2 一致 |
| 4 | **IEEE 802.1 MIB 模块列表** | `LLDP-MIB-200505060000Z.mib`（2005-05-06 发布）——**确认版本**：本节用的是 2005 版，与设备无关（LLDP 的列序没变过） |

**已取到原文文件本体（当天晚些时候）**：先试 `raw.githubusercontent.com` / `jsDelivr` 都不通，
但 **`www.ieee802.org` 可达**，从它的 MIB 模块清单页（`https://1.ieee802.org/mib-modules/`）
找到确切路径 `…/MIBs/LLDP-MIB-200505060000Z.mib`，取到全文 **77,317 字节 / 2,033 行 / LF**，
首行 `LLDP-MIB DEFINITIONS ::= BEGIN`、末行 `END`，已落盘为 `vendor/mibs/huawei/LLDP-MIB`。
该页还明写 *"Users may freely reproduce the MIB modules"*，转载无授权障碍。

**落盘后补做的三项核对**（不能只把文件放进去就算完）：

| 核对 | 结果 |
|---|---|
| 用项目自己的解析器 `resolve_oids.py` 解九列 | 全部等于 `1.0.8802.1.1.2.1.4.1.1.<列号>`，**列号是从原文解出来的** |
| 原文里列 1/2/3 是否真的写 `not-accessible` | 是 —— 「真机 `rows=0`」从设备怪癖升级为**标准规定** |
| 根 `1.0.8802.1.1.2` 从哪来 | **来自 `ROOTS` 常量表，不是原文**（解析器认不出 `名字(数字)` 写法）。两边已由单测钉在一起 |

**两条保留意见**（写在 `vendor/mibs/README.md` 与 `resolve_oids.py` 的注释里，这里也留一份）：

1. 文件是**经 Agent 取回通路落地**的，不声称与源文件字节级相同（行尾可能已归一）。
2. **根节点那一段不是从原文解出来的**；叶子列才是。说清这点，才不会把「可核」读成
   「每个数字都翻了 MIB 那一行」。

**「PySNMP 能加载这份 LLDP-MIB」是错的**（这一条也是当天实测才发现的）：
锁定的 `pysnmp==7.1.30` 里 `builder.SOURCE_SUFFIXES == ['.py', '.pyw']` ——
**它只认 Python 写的 MIB 模块**，而本目录是无后缀的纯文本原文。三步实测：

```
mb.add_mib_sources(builder.DirMibSource(r"...\vendor\mibs\huawei"))
mb.load_modules()            # 不抛错，但 mibSymbols 里只有 PySNMP 自带的 34 个模块
mb.load_module('LLDP-MIB')   # MibNotFoundError: MIB file "LLDP-MIB.py[co]" not found
```

**依赖侧其实是齐的**：`RMON2-MIB` **早就在本目录里**（这一条我一度记成「没有」，
错因与订正见 `fetch_ietf_mibs.py` 的 docstring），
`IANA-ADDRESS-FAMILY-NUMBERS-MIB` 已于当天补上。
**「IMPORTS 齐不齐」与「能不能加载」是两件事**——前者是闭包完整性，后者是文件后缀问题，
**混成一句「PySNMP 加载不了，因为缺 RMON2-MIB」就是把两件事都记错了**。
实际解析走本仓库的 `resolve_oids.py`，采集代码走数字 OID、从不加载 MIB，所以两条都不影响实现。

## 三、顺带查出一件新的事：列 7 有三行不可识别

真机取样 16 行里，**13 行是正常接口名**（`GigabitEthernet0/0/8`、`XGigabitEthernet0/0/…`），
**3 行不是**：

| 设备 | 值 |
|---|---|
| `.27`（3172） | `\x00+g\xcf$R`（同行另一条是 `GigabitEthernet0/0/8`） |
| `111` | `` `\xcf\x84\x83\x08j ``（同行另两条正常） |
| `362` | `4syj)g`（该列唯一一行） |

**我第一版猜这是「UTF-8 被按 latin-1 解读」—— 这个猜法被证伪了。**
`probe_lldp_encoding.py` 对六种编码逐条试：

```
utf-8      0/3   gbk        0/3   gb18030   0/3
big5       0/3   shift_jis  0/3   cp1252    0/3
```

**没有一种能解出中文**，所以**不是「接收端编码选错」能解释的**，靠重解码也救不回来。
同一台设备上另一行却是正常接口名，所以也不是「这台整体用了某种编码」。

> **对实现的含义**：列 7 的值**必须做形态校验**——只接受像接口名的值，
> 其余标「未识别」并计入「读得到但认不出」那一类。**否则台账里会出现
> `邻居端口 = "\x00+g\xcf$R"` 这种记录，而它既不报错也没法排查。**
> 判据只能是「形态不像」（`4syj)g` 是纯可打印 ASCII 也会被放过），不能是「含非 ASCII」。

A6 §十一.5 记的未纳管设备 sysName 乱码是**另一码事**（那批确实像编码往返问题），
两条**不要混成一条**写进实现。

## 四、这些结论被钉在哪

`backend/tests/test_lldp_columns.py` 10 项：

- **九列逐条从 `vendor/mibs/huawei/LLDP-MIB` 的原文解出 OID**，等于 `1.0.8802.1.1.2.1.4.1.1.<列号>`
- 原文里列 1/2/3 **确实写的是 `not-accessible`**（解释真机 `rows=0`）
- **根锚点**：文件里 `lldpMIB ::= { iso std(0) iso8802(8802) … }` 的原文文本一字不变，
  且与 `ROOTS` 常量 `1.0.8802.1.1.2` 一致 —— **把「根不来自原文」这件事钉住，而不是含糊过去**
- A6 的 `standard_guess` 与标准**逐条相等**（差一条就红）
- **错误的旧结论仍在证据里**（`v7_claimed_portid_col == 4`）——删掉它，下一个人会重推一遍、再错一遍
- 列 1/2/3 在真机上 `rows=0`（索引列 not-accessible）
- 列 4 的值落在 1..7（枚举，不是接口名）
- 列 7 多数行是接口名形态，**且确实存在解不通的行**
- 那三行**六种候选编码全部解不通**（将来定了策略就把这条改成「能被 X 解开」并同步改 §十二）
- 九个 OID 正好是标准列序拼出来的
- `lldpLocPortTable` 在**本批多数设备**上读不到 → `localPortNum` 只能从列 9 的 OID 索引解析，**别当 ifIndex 用**
  > **2026-10-17 订正**：原写「读不到」，实际是 **822（V100R006C05）有 9 行**
  > （`completed=true` / `end_of_column`）。所以这是**多数设备的形态，不是这张表的性质**。
  > 证据与错因见 `test/2026-10-16-p0-raw-varbinds/NOTES.md` §十。

`backend/tests/test_oid_sources.py` 另外守着两件事：

- LLDP 三列**现在必须能在原文里找到、且不在例外表里** ——原文被删或移位时会红
- 例外表**每条都要写清「补什么就能关掉」**：IF-MIB 那种「只要一个文件」的必须写办法，
  56813 那三条「没有公开 MIB」的**不许写一个做不到的补齐办法**

`test/2026-10-15-oid-closure/check_oid_sources.py` 退出码 0：LLDP 三条从「无原文已登记」
变成「原文可核（LLDP-MIB）」，剩下的例外只有 IF-MIB 一条 + 56813 三条。