# vendor/mibs

厂商 MIB 原文。**这里只放原文，一个字都不改。** 依据是 V7 §1.6：

> netdisco-mibs：仓库供 Netdisco 以外使用；厂商 MIB 正文仍归厂商
> ——只带 PoC 证明需要的 MIB 文件，保留原文版权头

所以目录里的文件全部是华为 / IETF 的原文，**版权归原权利人**，本仓库只保留一份拷贝供解析用。

## 怎么用

本仓库的 SNMP 代码**走数字 OID，不依赖 MIB 加载**。MIB 在这里的作用只有一个：
**解索引布局**。没有它就只能靠猜索引段的位置，猜错就会把「MAC 表」读成别的表
（本次就踩过，见 `test/2026-10-12-device-verify/NOTES.md`）。

要真正加载进 PySNMP：

```python
from pysnmp.smi import view, builder
v = view.MibViewController()
builder.add_mibdir(v, "vendor/mibs/huawei")   # 相对仓库根；Windows 下写全路径也走过
builder.load_all_modules(v)      # 依赖闭包完整时不会抛 ImportError
```

## 来源

MIB 正文取自四个来源，按 §1.6 只借语义/取原文、保留原文版权头：

| 目录内文件 | 来源 | 取得方式 |
|---|---|---|
| `HUAWEI-*.MIB` | LibreNMS `mibs/huawei/`（Apache-2.0 项目内分发的华为原文） | 随项目下载 |
| `HUAWEI-ENTITY-EXTENT-MIB` | 同上（LibreNMS `mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB`，华为原文 **V3.84**，2022-11-24） | **2026-10-29 直连下载**，`raw.githubusercontent.com/librenms/librenms/master/mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB`，落盘 sha256 `ebadc333257701692bfc1b956bf3202c3e921065eb365278b7b5f166b9ef270e`（291,707 字节 / 8069 行）。**补它的理由**：交换机 CPU / 内存两个叶子（`hwEntityCpuUsage` / `hwEntityMemUsage`）原先在本仓库里没有可核来源（V7 §15.11.1） |
| `Q-BRIDGE-MIB`、`P-BRIDGE-MIB`、`BRIDGE-MIB`、`RMON-MIB` 等 | netdisco-mibs `rfc/` | 随项目下载 |
| `LLDP-MIB` | IEEE 802.1 MIB 模块页发布的 `LLDP-MIB-200505060000Z.mib`（= IEEE Std 802.1AB-2005 §12.1，2005-05-06 版） | **直连下载**，该页明写 *"Users may freely reproduce the MIB modules"* |
| `IF-MIB` | **RFC 2863**（rfc-editor.org）的 MIB 正文 | 从 RFC 正文抽取，**只剔除分页页眉页脚** |
| `ENTITY-MIB` | **RFC 4133**（rfc-editor.org）的 MIB 正文 | 从 RFC 正文抽取，**只剔除分页页眉页脚**（与 IF-MIB 同一条抽取路径，脚本 `test/2026-10-15-oid-closure/fetch_entity_mib.py`，剔除 59 行、30 种形态逐条打印） |
| `IANAifType-MIB`、`IANA-ADDRESS-FAMILY-NUMBERS-MIB` | **IANA 注册表**（`www.iana.org/assignments/…`） | 直连下载 |

> **为什么这四份不从 netdisco-mibs 取**：这台机器上整条 GitHub 通路不可用
> （`raw.githubusercontent.com` DNS 解析失败、`codeload.github.com` 超时），
> 而 **IEEE / IETF / IANA 是一手来源**，权威性高于任何转存。
> 拉取脚本 `test/2026-10-15-oid-closure/fetch_ietf_mibs.py` 里印着
> **每个文件的 URL 与 sha256**，谁都可以重跑核对。

华为原文的头部保留，例如：

```
-- Copyright (C) 2021 by  HUAWEI TECHNOLOGIES. All rights reserved.
-- Description:  HUAWEI Layer Two mac management MIB
-- Version: V2.52
```

### 「原文，一个字都不改」是怎么保证的

- **直连下载的三份**（`LLDP-MIB` / `IANAifType-MIB` / `IANA-ADDRESS-FAMILY-NUMBERS-MIB`）：
  按响应**字节原样写入**，不剥空白、不改行尾。IANA 的文件**带行尾空格与制表符**，
  `IANA-ADDRESS-FAMILY-NUMBERS-MIB` 上游就是 **CRLF** —— 那也是原文的一部分，照存
  （`.gitattributes` 里 `vendor/mibs/** -text`，不参与行尾规范化）。
  `LLDP-MIB` 曾先经一次「取回通路」落盘、当时只能声明「不声称字节级相同」；
  后来直连重下**比 sha256 完全一致**（`f6f6d1f00632bfcc…`），那条保留意见已撤销。
- **`IF-MIB`（从 RFC 2863 抽的）**：**只剔除 RFC 的分页页眉页脚两类行**
  （共 77 行，形态逐条打印在脚本输出里），其余逐行原样保留，**不做任何空白折叠**。
- **`ENTITY-MIB`（从 RFC 4133 抽的，2026-10-22）**：同一条抽取路径、同两条正则，
  剔除 59 行；落盘后与 IF-MIB 逐项同构（CR=0、FF=0、首行 `ENTITY-MIB DEFINITIONS ::= BEGIN`、
  末行 `END`）。**补它的理由**：`switches.serial_number` 的四个 OID
  （`entPhysicalDescr` / `ContainedIn` / `Class` / `SerialNum`）要有原文可核，
  而不是往 `KNOWN_UNDOCUMENTED` 里登记——**例外表是给 56813 那种真没有公开 MIB 的子树用的**。
- **一律不往 MIB 文件里加头部注释**：出处记在本表，文件本身保持原样。

## 完整性核对：`MANIFEST.sha256`（离线可核，CI 也盯着）

上面那句「文件本身保持原样」此前**没有任何可核对物** —— 承诺在文档里，
`.gitattributes` 的 `vendor/mibs/** -text` 只保证**git 不动这些字节**，
**不阻止有人（或某个脚本）在工作区里改掉它们**，改了 diff 也照常显示。
2026-10-15 把基准钉成 `vendor/mibs/MANIFEST.sha256`，格式与 `sha256sum` 输出一致
（`<sha256>  <仓库根相对路径>`，23 条，**路径一律 `/`**，Windows 写成反斜杠在 Git Bash 里就对不上）。

**离线核对，不需要联网也不需要 MIB 解析器**：

```powershell
# PowerShell（Windows）
& backend\.venv\Scripts\python.exe -X utf8 test\2026-10-15-oid-closure\make_mib_manifest.py
```

```bash
# Linux（2026-10-28 迁移后；在 backend/.venv 建好时同一条也能用）
backend/.venv/bin/python -X utf8 test/2026-10-15-oid-closure/make_mib_manifest.py
```

```bash
# Linux / Git Bash
sha256sum -c vendor/mibs/MANIFEST.sha256
```

**CI 侧**：`backend/tests/test_vendor_mib_bytes.py`（5 项）读同一份清单，三种情况**各报各的**：

| 红的情况 | 含义 | 处置 |
|---|---|---|
| 内容变了 | 多半是**误改**（格式化、行尾归一、编辑器修尾随空格） | 先查怎么改的；确属合法替换才走下述流程 |
| 新增未登记 | 新 MIB 还没记来源与 URL | **先记来源，再登记** |
| 登记了但文件不在 | 登记项与实际脱节 | 先确认没人引用，别直接删登记项 |

**改清单不是让测试变绿的按钮。** 合法改动三问答齐再写：
① 是合法替换（来源/版本变了）而不是误改吗？② 来源与 URL 记进本表了吗？③ CHANGELOG 记了吗？
**三问答不上来就别写** —— 测试红的用意正是让你停在这里（生成器 `--write` 的文档里有同样的话）。

清单与测试**共用同一处定义**（测试 import 生成器的 `originals()` / `MAINTAINED`），
避免「什么算原文」出现两份各写一遍、改一处漏一处的空档。
**测试也管行尾**：清单自己含 CR 就红 —— 这个目录是 `-text`，CRLF 会原样进仓库，
`sha256sum -c` 会把行尾算进路径，**在别人机器上直接核对失败**。

## 怎么用：**PySNMP 加载不了这些文件，用本仓库的解析器**

**这一段是被实测推翻后重写的**（2026-10-15）。原来这里写着一段
`view.MibViewController()` + `builder.add_mibdir(...)` + `load_all_modules()` 的示例，
**它在锁定的 `pysnmp==7.1.30` 上跑不通**，两处都不对：

1. `MibViewController()` 在这个版本**必须传 `mibBuilder`**，无参写法直接 `TypeError`；
2. `builder.add_mibdir` **在这个版本根本不存在**（那是 pysnmp 4/5 的 API）。

改用这个版本正确的写法也不行：

```python
from pysnmp.smi import view, builder
mb = builder.MibBuilder()
v  = view.MibViewController(mb)
mb.add_mib_sources(builder.DirMibSource("vendor/mibs/huawei"))
mb.load_modules()          # 不抛错——但这是**假成功**
```

**`load_modules()` 不抛错并不代表加载了本目录的文件**：实测它只加载了
PySNMP 自带的 **34 个模块**（`ASN1` / `SNMPv2-SMI` / `RFC1213-MIB` …），
`mibSymbols` 里**没有 `LLDP-MIB`、没有 `IF-MIB`、也没有 `HUAWEI-L2MAM-MIB`**。
逐个加载会撞上后缀要求：

```
mb.load_module('LLDP-MIB')
→ MibNotFoundError: MIB file "LLDP-MIB.py[co]" not found in search path
```

原因是这个版本的 `builder.SOURCE_SUFFIXES` **只有 Python 源码后缀**
（Windows 轮子实测 `['.py', '.pyw']`；Linux 的 manylinux 轮子是 `['.py']`，
因为 `importlib.machinery.SOURCE_SUFFIXES` 跟着操作系统/CPython 走）——
**凑起来是 PySNMP 7 只认 Python 写的 MIB 模块**，不认 `.mib` / `.txt`，
而本目录的文件是**无后缀的原文**（无后缀是本目录的既有约定，不改）。

**所以正确用法是本仓库自己的解析器**——它按纯文本处理，认得无后缀文件：

```python
import importlib.util
spec = importlib.util.spec_from_file_location(
    "resolve_oids", "test/2026-10-13-measure-plan/resolve_oids.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
defs = m.load()
m.resolve("lldpRemPortId", defs)     # → 1.0.8802.1.1.2.1.4.1.1.7
m.resolve("ifName", defs)            # → 1.3.6.1.2.1.31.1.1.1.1
```

这与 V7 §1.6 一致：**MIB 在本项目里的用途只有「解索引布局」**，
采集代码走数字 OID，**从不加载 MIB**。
`backend/tests/test_oid_sources.py::test_pysnmp_cannot_load_these_text_mibs_and_the_readme_says_so`
盯着这段结论，后缀要求哪天变了（或 README 忘了改）测试会红。

## 依赖闭包

`check_closure.py` 递归展开 `HUAWEI-L2MAM-MIB` 的 IMPORTS 并逐个核对：

```
backend/.venv/bin/python vendor/mibs/check_closure.py      # Linux
backend\.venv\Scripts\python.exe vendor\mibs\check_closure.py   # Windows
```

当前状态（2026-10-29 更新；目录内文件 **25** 个，2026-10-12 时是 19 个，
2026-10-15 新增 `LLDP-MIB` / `IF-MIB` / `IANAifType-MIB` / `IANA-ADDRESS-FAMILY-NUMBERS-MIB`，
2026-10-22 再补 `ENTITY-MIB`——序列号列的四个 OID 要对着原文核，
2026-10-29 补 `HUAWEI-ENTITY-EXTENT-MIB`——CPU / 内存两个 OID 要对着原文核）：

- 闭包 **31 个模块**，其中 18 个已落盘，13 个由 PySNMP 自带
  （`SNMPv2-SMI` / `SNMPv2-TC` / `SNMPv2-CONF` / `SNMPv2-MIB` 等）
- **`IF-MIB` / `ENTITY-MIB` 虽已落盘，`check_closure.py` 仍把它们标 external**
  ——EXTERNAL 集合的语义是「PySNMP 自带、闭包不要求」，落盘不改变这个事实；
  落盘的收益在另一处：`test_oid_sources` 的 **OID 原文闭包**从它们的正文逐字核对
- **所有非 external 的导入符号都能在来源模块里找到定义**
- 仍有 3 个缺失：`RFC-1212`、`RMON-MIB`、`TOKEN-RING-RMON-MIB`
  （2026-10-12 下载时 GitHub API 触发限流）。这三个是 **`RMON2-MIB` 自己的** 传递依赖，
  **不影响 `HUAWEI-L2MAM-MIB` 的任何对象**，也不会让 `resolve_oids.py` 解析失败
  （**本仓库的解析器不关心 IMPORTS**，只按 `::= { 父 子编号 }` 递归）。
  顺带更正一句旧话：这里原来写「让 `load_all_modules()` 会报一次缺模块」——
  **在 `pysnmp==7.1.30` 上 `load_all_modules` 这个函数根本不存在**，
  而且纯文本 MIB 压根加载不了（见上面「怎么用」一节），所以那句话已经不成立。

**`LLDP-MIB` 与 `IF-MIB` 的 IMPORTS 现在都齐了**：`SNMPv2-SMI` / `SNMPv2-TC` /
`SNMP-FRAMEWORK-MIB` / `SNMPv2-CONF` 由 PySNMP 自带，`RMON2-MIB` 早就在本目录里
（**这一点我一度记错成「没有」**，见 `test/2026-10-15-oid-closure/fetch_ietf_mibs.py`
的 docstring），`IANA-ADDRESS-FAMILY-NUMBERS-MIB` / `IANAifType-MIB` 是本次补的。

## GETBULK 表尾越界：取数实现必须按列过滤（2026-10-13 实测，两次修正）

**这段经历改过两次，两次都是把客户端的 bug 写成了设备的事。留着是为了防第三次。**

**第一次**：本文件记过「`hwdbDynFdbTable` 不是全量 MAC 表，在一个上联口上少报 17 条」。
那是探针的 walk 有 bug。修好后同刻对账 **CLI 205 / SNMP 205 / 交集 205，
VLAN 205/205、端口 205/205，30 个 (VLAN, 端口) 格子全部一致**——设备没有缺口。

**第二次**（本段原先的版本）：写成「**YunShan / V600R023C00SPC500（407）的 GETBULK
会把下一个列的条目混进同一个响应**，这更像是实现不完整」。**这个诊断也是错的。**

真实情况是：**GETBULK 的最后一个包越过表尾，是 RFC 3416 §4.2.3 规定的正常行为**
（它返回游标的 N 个后继，表尾之外的也照给）。所以**每一次成功 walk 都必然**
「有一个包混进了别的列」。`max_repetitions=64` 那次实测里，落在目标列
`hwDynFdbPort`（列 4）的最后一个包有 13 行、其余 51 行是列 8——那是表尾探测，不是中途混入。

把统计口径改成「**只算中途跨列**」（某包越了列、而后面的包里又出现本列的行）之后，
**全网 21 台 × 7 列 × 两种取数方式共 100 余次 walk，中途跨列一律为 0**。

**天真的写法仍会在表尾误判到头**，而且因为越界的 varbind 总排在响应最后，
**每次 walk 都会触发**：

```python
# 错误：拿整包最后一个 varbind 当游标，末个不在目标前缀就整个 break
last = str(varbinds[-1][0])
if not last.startswith(base + "."):
    break
```

同一包里那些仍在目标列上的行是好的，被一起丢掉。**205 行读成 192 行**，
看起来与「设备少报了 13 条 MAC」无法区分。

**正确算法**（`backend/netpulse/snmp_walk.py` 就是这份实现）：

1. 从响应里挑出**落在目标列**的 varbind（前缀用「目标列 + `.`」，不能只判 `startswith(base)`）；
2. 用其中**最后一个**的 OID 作下一包游标；
3. **只有整包一个目标列的 varbind 都没有**时，才判定到头。

**还要说出「走完没有」**：`report["completed"]` 只在
`stop_reason == "end_of_column"` 时为真。中途超时 / 设备报错 / 触到 `row_cap`
三种情况下 `rows` 都是**残表**，而残表和「表就这么小」在返回值上长得一模一样。
现场抓到过：407 上一次 GETNEXT 只取到 **47** 行而整表约 **205** 行，单包超时被静默 break 了。
**把残表当整表等于凭空造出一次「设备少报了 158 条 MAC」**，而且这次连跨列指标都不会非零。

**GETBULK 已是默认取数方式**（21 台 × 7 列实测都能走完，0 轮作废），
GETNEXT 只在 GETBULK `completed` 为假或读到 0 行时兜底。

**判设备缺陷之前先答三个问题**：同样的行为在**别的设备**上出现吗？
这是**规范允许**的吗？**计数口径本身对吗**？
上面这段两次都栽在第三条上——**「所有样本都出现了 X」不等于「X 是异常」，
要先问 X 是不是必然出现。**

## 关键对象：`hwdbDynFdbTable`

**这是本目录存在的理由。** 华为 S5720-52P-LI-AC / V200R010C00SPC600 的
Q-BRIDGE `dot1qTpFdbPort`：
~~在 agent 树里**不存在**~~——**这一半也是错的，2026-10-14 第二次更正。**
原写「按原文真身 `1.3.6.1.2.1.17.7.1.2.2.1.2` 复核，抽检 12 台全部响应且确为 0 行，
结论维持」，**但「0 行」不等于「不存在」**——这两个状态在 `walk_column` 的返回值上
长得一模一样，`completed=True`、`rows=0`、`stop_reason=end_of_column` 全部相同。
按真身做 **GETNEXT 判落点**、对全网 77 台复测：**可达 75 台全部落在 `…17.7` 内**
（形如 `1.3.6.1.2.1.17.7.1.4.1.0`），即**子树实装、表存在但空**，**0 台子树不存在**。
**所以本目录（乃至任何只做 walk 的探针）都区分不了这两者，能区分的只有 GETNEXT**，
判别方法与对照表见 V7 §4.3.3。连带影响取数阶梯：第①级在本批固件上**恒返回「成功的
空表」**，**必须按「行数 > 0」推进、不能按 `completed` 推进**，否则全网在线终端都会
被判成离线（V7 §4.3.1）。

~~与 `dot1dTpFdbPort` 在 agent 树里不存在~~——**这一半是错的，2026-10-14 更正**：
原测用的 `.4.3.1.1.2` **不存在**（`.4.3.1.1` 是 `not-accessible` 的
`dot1dTpFdbAddress`，没有子标识符），真身是 `1.3.6.1.2.1.17.4.3.1.2`，
实测**全网 59 台可读设备全部有行、0 台空列**，现已升级为标准兜底表
（V7 §4.3.1 取数阶梯第③级）。
但动态 MAC 地址表可以从这里读（同一次抓取对账：SNMP 416 条 / CLI 418 条，
交集 416，一致率 99.5%，VLAN 与端口 ifIndex 各 400/400 吻合）。

MIB 原文里的定义：

```
hwL2MAM          ::= { huaweiMgmt hwDatacomm hwL2Mgmt 3 ... }   -- 1.3.6.1.4.1.2011.5.25.42
hwdbDynFdbTable  ::= { hwL2MAMObjects 3 }        -- 1.3.6.1.4.1.2011.5.25.42.2.1.3
hwdbDynFdbEntry  ::= { hwdbDynFdbTable 1 }      -- 1.3.6.1.4.1.2011.5.25.42.2.1.3.1

HwdbDynFdbEntry ::= SEQUENCE {
    hwDynFdbMac     MacAddress,            -- 索引 1，MAX-ACCESS not-accessible
    hwDynFdbVlanId  VlanIndex,             -- 索引 2
    hwDynFdbVsiName OCTET STRING,          -- 索引 3
    hwDynFdbPort    InterfaceIndexOrZero,  -- 列 4，read-create，可读
    ... }
```

**索引布局（段数随 VSI 名长度变，不是固定段数）：**

```
[MAC 第 1 字节] … [MAC 第 6 字节] [VLAN] [VSI 名长度] [VSI 名各字节]
   idx[0] ..      idx[5]        idx[6]   idx[7]        idx[8..]
```

通用式是 `8 + VSI 名长度`。两种现场实测：

| 设备 | VSI 名 | 段数 | 实例 |
|---|---|---|---|
| S5720 / V200R010C00SPC600 | `'0'`（长度 1） | 9 | `0.13.129.13.25.180.192.1.48` = `00:0d:81:0d:19:b4` / VLAN 192 |
| YunShan / V600R023C00SPC500 | 空（长度 0） | **8** | `36.50.174.228.106.120.179.0` = `24:32:ae:e4:6a:78` / VLAN 179 |

```
1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4.0.13.129.13.25.180.192.1.48  = 56
                                └────┬────┘       └──┬──┘
                            MAC 00:0d:81:0d:19:b4  VLAN 192   端口 ifIndex 56
```

**三个必须知道的坑：**

1. **第 1 列 `hwDynFdbMac` 是 `not-accessible` 的索引对象，agent 不供它。**
   对 `...1.3.1.1` 做 walk 会得到 0 行，**这是正常的**，别据此认为表不存在。
   要拿索引得从可访问的列（如第 4 列 `hwDynFdbPort`）反推。
2. **MAC 不带长度前缀。** SMIv2 里变长 OCTET STRING 要写成「长度 + 各字节」，
   但这台设备的 agent 直接把 6 个字节当 6 个子标识符写。因此 `idx[0]` 就是
   MAC 的第一个字节，**不是长度**。按「长度前缀」去解会整体错一位。
3. **`hwDynFdbVsiName` 恒为 `1.48`**，即长度为 1、内容是 ASCII 48（字符 `'0'`，
   默认 VSI 名）。所以每行索引的第 8、9 段恒为 `1.48`。

## 同一张 MIB 里的另外几张表（别搞混）

`HUAWEI-L2MAM-MIB` 下还有几张名字相近的表，**都不提供动态 MAC 地址**：

| 对象 | `.1` 下的编号 | 说明 |
|---|---|---|
| `hwdbDynFdbTable` | **3** | **动态 MAC 地址表，本项目用这张** |
| `hwdbCfgFdbTable` | 19 | 静态 / blackhole MAC，配置用 |
| `hwDynMacAddrQueryTable` | 32 | 按条件查询，**需要先 SET 查询条件**才会返回行 |
| `hwCfgMacAddrQueryTable` | 31 | 同上，配置 MAC 的条件查询 |
| `hwMacInfoQueryTable` | 33 | MAC 库信息 |

> **编号随 MIB 版本变。** 本目录这版是 V2.52（2021），`hwdbDynFdbTable` = `.3`。
> Observium MIB 浏览器上显示的是另一版，它把 `hwdbDynFdbTable` 编成了 `.29`。
> **不要照着网上的编号写代码**，照着本目录这份的原文写。

## 同目录另一份

`HUAWEI-MIB`（370 KB）定义了 `huawei` / `huaweiMgmt` / `hwDatacomm` 等根节点，
是 `HUAWEI-L2MAM-MIB` 的上游，必须一起留。