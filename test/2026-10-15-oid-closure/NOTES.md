# OID 原文可核性核对：把「哪些数字查不到出处」变成显式清单

- 日期：2026-10-15
- 目的：把上一轮评估里的第 ④ 项落地——`vendor/mibs` 缺 IF-MIB / IP-MIB / LLDP-MIB，
  **但到底缺哪些、影响哪条链，需要对着原文逐条查，而不是凭印象列一张清单**。
- 产物：`check_oid_sources.py`（检查器）+ `backend/tests/test_oid_sources.py`（10 项单测）
  + `lldp_columns_crosscheck.md` + `probe_lldp_encoding.py` + `backend/tests/test_lldp_columns.py`（10 项）
  + **落盘的原文 `vendor/mibs/huawei/LLDP-MIB`**
- **是否已回写 V7：是。** V7 §十二 改了（列号与标准对齐、列 7 的形态校验约束、
  原文落盘与两条保留意见）。其余不改——本目录不产出新的规格结论。
- **当天补做**：先按「只能交叉印证、原文取不到」记了一版，**用户告知环境有网**，
  于是从 `www.ieee802.org` 取到 802.1AB-2005 原文并落盘，LLDP 三条**从例外表移到原文可核**。

---

## 零、LLDP 原文已落盘（本目录当天最重要的变化）

见 `lldp_columns_crosscheck.md` 第二节与 `vendor/mibs/README.md`。三句话：

1. `raw.githubusercontent.com` 与 `jsDelivr` 都不通，**但 `www.ieee802.org` 通**——
   从它的 MIB 模块清单页找到确切路径，取到 77,317 字节 / 2,033 行的原文，
   已落盘 `vendor/mibs/huawei/LLDP-MIB`。**该页明写允许自由转载**，转载无授权障碍。
2. **落盘不等于完事**：补做了三项核对（解析器逐列解出九列 OID、原文确认列 1/2/3 是
   `not-accessible`、根 `1.0.8802.1.1.2` 实际来自 `ROOTS` 常量而非原文）。**第三项是查出来的，
   不是一开始就知道的**——把「根来自常量」当「根来自原文」写进文档，就是把推断当证据。
3. **「PySNMP 能加载 `vendor/mibs`」是错的**（当天实测才发现）：`pysnmp==7.1.30` 的
   `SOURCE_SUFFIXES` 只有 `.py`/`.pyw`，**只认 Python 写的 MIB 模块**，
   而本目录是无后缀的纯文本原文；`load_modules()` 不抛错，
   但**只加载它自带的 34 个模块**，我们目录里的一个都没进。
   而 `RMON2-MIB` **其实早就在目录里**——我一度记成「没有」并为此白找了一轮外部源；
   真正缺的只有 `IANA-ADDRESS-FAMILY-NUMBERS-MIB`（当天补上）。
   **「IMPORTS 齐不齐」与「能不能加载」是两件事，混成一句就两头都错。**
   实际解析走 `resolve_oids.py`，采集走数字 OID、从不加载 MIB，**对实现零影响**。
4. **本轮最要紧的收获不是补到了文件，是查出一条错常量**：
   `resolve_oids.py` 的 `ROOTS` 里 `ifMIB` 的值填成了 `1.3.6.1.2.1.2`（那是 `interfaces`），
   把整棵 ifX 子树挪到 ifTable 底下，`ifName` 被解成 `1.3.6.1.2.1.2.1.1.1.1`——
   **读得出一个错的，比读不到更坏**。而它上面的注释写着「已对着原文核过」，**当时是假的**。
   详见 `fetch_ietf_mibs.py` 的 docstring 与 `resolve_oids.py` 里的注释。

---

## 四之二、LLDP 列号与 IEEE 802.1AB-2005 的交叉印证（先交叉印证，后落盘原文）

见 `lldp_columns_crosscheck.md`（完整比对表与四个交叉来源）、`probe_lldp_encoding.py`（编码取证）、
`backend/tests/test_lldp_columns.py`。三句话版：

1. **A6 推的九列编号全部正确**，包括最要紧的 `PortId = 7`、`sysName = 9`，
   以及「列 1/2/3 无实例」——后者原来是实测现象，现在有原文才知道**标准就规定它们是
   `not-accessible` 的索引**，不是设备怪癖。**这一节的「原文取不到」后来已被第零节推翻。**
2. **新发现：`lldpRemPortId` 有三行返回不可识别的值**，且**不是编码问题**（六种编码 0/3 解通），
   所以实现必须做**形态校验**而不是「按某种编码重解」。判据是「形态不像」，不是「含非 ASCII」。
3. **两条乱码不要混**：sysName 那批（未纳管设备）像编码往返；PortId 这三行不是。
   混成一条写进实现，就会把其中一边做错。

---

## 一、结论（对 20 个 OID 逐条查完；**LLDP 与 IF-MIB 落盘后已更新**）

| 状态 | 条数 | 内容 |
|---|---|---|
| **原文可核** | **17** | 阶梯四级里除 56813 外全部、`dot1qPvid`、`dot1dTpPort`、两个私有映射/PVID 列、`sysDescr.0` / `sysObjectID.0` / `sysName.0`、`ifOperStatus`、ARP 的 `ipNetToMediaPhysAddress`、**LLDP 三列**（`LLDP-MIB` 落盘）、**`ifName`**（`IF-MIB` 落盘） |
| **常量依据** | 1 | `1.3.6.1.4.1.2011`（华为企业号根）——**原文里没有这个条目**，依据是 `resolve_oids.py` 的 `ROOTS` 常量表。**LLDP 根 `1.0.8802.1.1.2` 也是常量依据**，叶子列才是原文（见第零节） |
| **无原文，已登记例外** | **3** | **全部是 56813**（企业号根 + FDB 端口列 + 端口映射列） |
| **无原文且未登记** | **0** | —— |

> **自己算错过两次，都记下来**：
> ① 本节原先写「原文可核 14 / 例外 6」，加起来 21，而检查器扫的是 **20 条**——
>    正确拆分是 12 / 1 / 7。**14/6 是数错的**，表格是照抄印象写的，没回头看检查器输出。
> ② 补齐后又差点写成 15 / 1 / 4（把 `ifName` 留在例外里）——
>    **补了 `IF-MIB` 却没重跑检查器就改表**。现在三个数字都由 `check_oid_sources.py`
>    的末行汇总直接对上：**17 / 3 / 0**。
> **教训**：这类汇总数字**不要手写**，照抄一次就错一次。

**真正缺原文的只剩一处**（原三处，前两处已补齐）：

1. ~~**LLDP-MIB 整份没落盘**（3 列受影响）~~ → **2026-10-15 已补齐**，见第零节。
   这条当初最要紧（§十二 的列号全靠实测反推，A6 把列 4 当成 `lldpRemPortId`，
   而**按错口径读不报任何错**——拿到的是 1–7 的枚举值，看起来像一个合法的端口号）。
2. ~~**`ifName`（`1.3.6.1.2.1.31.1.1.1.1`）**~~ → **已补齐 `IF-MIB`（RFC 2863）**，
   `ifName` 现在原文可核；`ifOperStatus` / `ifIndex` 的依据也从 1990 年代的 `RFC1213-MIB`
   升到 2000 年的 `IF-MIB`。
   **但这件事的真正收获不是文件，是查出一条错常量**——见第零节第 4 条与 `fetch_ietf_mibs.py`。
   **顺带记住一次打脸**：我在例外表里写「补一个 IF-MIB 就能关」，
   **落盘后才发现光补文件不够**（`ROOTS` 里的错 `ifMIB` 在挡着）。
   **「补什么就能关」必须是实测过的结论，不能是推断。**
3. **企业号 56813 没有公开 MIB**（FutureMatrix 华为智选）。全网 **50/76 台**走这棵，
   而且**第②级 FDB 与端口映射两条链都压在这个推断上**。**这一条才是剩下最要紧的缺口**，
   而它**没有补齐办法**，只能靠更多真机样本提高推断的可信度。

## 二、我上一轮的判断哪里错了

上一轮我说缺 `IF-MIB` / `IP-MIB` / `SNMPv2-MIB` 三个 —— **不准确**。
目录里有一份 `RFC1213-MIB`（1990 年代的 MIB），它逐字定义了 `ifOperStatus`、
`ipNetToMediaPhysAddress`、`sysName`、`sysDescr`、`sysObjectID`，所以这几个**能查到出处**。

**但「能查到」不等于「设备这么实现」**，所以检查器把老 MIB 单独标出来：

```
1.3.6.1.2.1.2.2.1.8  原文可核  ifOperStatus (RFC1213-MIB:358)
                     ⚠ 老 MIB（RFC 1213）。它给出的是 1990 年代的定义，
                       **不等于设备现在的实现**——接口表与 ARP 这两块尤其要靠实测。
```

**这一步是这个检查真正的价值**：如果没有它，「可核」会被读成「已验证」，
而接口表与 ARP 这两块恰恰是实测出来与教科书有出入的地方（VLAN>255 被丢、
6 字节 MAC 的原始字节值等）。

## 三、这个检查怎么变成护栏

`backend/tests/test_oid_sources.py` 7 项，其中三项是真正的闸：

| 断言 | 挡住什么 |
|---|---|
| `test_no_oid_is_unaccounted_for` | 新加一个 OID，既没原文也没登记理由 → **测试失败** |
| `test_every_exception_carries_a_reason_not_just_a_name` | 例外表里只写「56813 的 FDB 端口列」这种**名字**而不写**为什么没有原文** → 失败 |
| `test_each_remaining_exception_says_how_to_close_it` | 给「补一个文件就能关」的（IF-MIB）不写补齐办法；给**永远关不掉**的（56813）写一个做不到的补齐办法 → 两条都失败 |
| `test_the_lldp_columns_are_now_resolvable_against_the_bundled_original` | LLDP 原文被删/移位后，代码继续拿反推的列号去读设备 → 失败 |
| `test_an_enterprise_number_is_never_treated_as_an_instance` | 有人图省事剥掉末段，把企业号 56813 变成 `enterprises` 而被误判成「原文可核」 |

第三项是我在写的过程中真踩的：第一版 `strip_instance` 剥「末尾任意数字段」，
于是 `1.3.6.1.4.1.56813` 被剥成 `enterprises`、判成可核 —— **凭空给一个没有 MIB 的企业号发了通行证**。
**企业号是注册编号，不是实例下标。** 现在只允许剥 `.0`。

第四项是补做 LLDP 之后回头加的：**例外表不能只当「记一笔」的清单**，
它同时是「哪些缺口还能补」的登记表——写清补齐办法，下一个人才知道该不该花时间去补。

## 四、怎么用 / 边界

```powershell
backend\.venv\Scripts\python.exe test\2026-10-15-oid-closure\check_oid_sources.py
```

- 退出码 0 = 全部可核或已登记；1 = 有未登记的 OID（CI 里可直接当闸）。
- 纯本地文本处理，**不连设备、不发网络请求**。
- 解析器复用 `test/2026-10-13-measure-plan/resolve_oids.py`，**不复写**：那套排版适配
  （三种 `::=` 写法、回溯语句头、排除 `SYNTAX`/`SEQUENCE` 等子句名）是踩着坑调出来的，
  抄第二份迟早与第一份走散。

**它证明不了什么**：

- 「原文可核」只说明**目录里那份 MIB 这么定义**，不说明设备实现如此（见 §二）；
- `RFC1213-MIB` 是老 MIB，接口表与 ARP 的实际行为仍以实测为准；
- 56813 的布局一致性是**实测 5 条样本 + 与 2011 逐段同构**的推断，**不是原文**；
- **LLDP 的根 `1.0.8802.1.1.2` 来自 `ROOTS` 常量表，不是从原文解出来的**
  （解析器认不出 `名字(数字)` 写法，见 `resolve_oids.py` 里的缺口注释）；叶子列才是原文；
- **PySNMP 加载不了本目录的任何 MIB**（`SOURCE_SUFFIXES` 只有 `.py`/`.pyw`，
  而本目录是无后缀的纯文本原文），**依赖侧反倒是齐的**（`RMON2-MIB` 早就在，
  `IANA-ADDRESS-FAMILY-NUMBERS-MIB` 已补）。采集走数字 OID、不加载 MIB，
  所以**这不影响实现**——但别把「目录里有原文」读成「PySNMP 能加载」。
- **`ifMIB` 那条错常量是本轮抓出来的**：`ROOTS` 里它的值填成了 `interfaces` 的 OID，
  **读得出错的比读不到更坏**。现在删掉该常量（改由原文解析），
  并由 `test_oid_sources.py::test_the_roots_constants_agree_with_the_bundled_originals`
  逐条比对「常量 vs 原文」，比不了的必须写出具体理由。
