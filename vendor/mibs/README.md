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
builder.add_mibdir(v, r"D:\test\NetPulse\vendor\mibs\huawei")
builder.load_all_modules(v)      # 依赖闭包完整时不会抛 ImportError
```

## 来源

MIB 正文取自两个开源项目，都在本仓库的离线安装范围之外，按 §1.6 只借语义/取原文：

| 目录内文件 | 来源 |
|---|---|
| `HUAWEI-*.MIB` | LibreNMS `mibs/huawei/`（Apache-2.0 项目内分发的华为原文） |
| `Q-BRIDGE-MIB`、`P-BRIDGE-MIB`、`BRIDGE-MIB`、`RMON-MIB` 等 | netdisco-mibs `rfc/` |

华为原文的头部保留，例如：

```
-- Copyright (C) 2021 by  HUAWEI TECHNOLOGIES. All rights reserved.
-- Description:  HUAWEI Layer Two mac management MIB
-- Version: V2.52
```

## 依赖闭包

`check_closure.py` 递归展开 `HUAWEI-L2MAM-MIB` 的 IMPORTS 并逐个核对：

```
python backend/.venv/Scripts/python.exe vendor/mibs/check_closure.py
```

当前状态（2026-10-12）：

- 闭包 **31 个模块**，其中 18 个已落盘，13 个由 PySNMP 自带
  （`SNMPv2-SMI` / `SNMPv2-TC` / `SNMPv2-CONF` / `IF-MIB` / `ENTITY-MIB` 等）
- **所有非 external 的导入符号都能在来源模块里找到定义**
- 仍有 3 个缺失：`RFC-1212`、`RMON-MIB`、`TOKEN-RING-RMON-MIB`
  （下载时 GitHub API 触发限流）。这三个是 **`RMON2-MIB` 自己的** 传递依赖，
  **不影响 `HUAWEI-L2MAM-MIB` 的任何对象**，只是让 `load_all_modules()` 会报一次
  缺模块。真要用 `HUAWEI-L2MAM-MIB` 里的表，删掉 `RMON2-MIB` 即可，
  或者补上这三个文件（netdisco-mibs `rfc/` 里都有）。

## 关键对象：`hwdbDynFdbTable`

**这是本目录存在的理由。** 华为 S5720-52P-LI-AC / V200R010C00SPC600 的
Q-BRIDGE `dot1qTpFdbPort` 与 `dot1dTpFdbPort` 在 agent 树里**不存在**，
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

**索引布局（实测恒为 9 段，别再猜）：**

```
[MAC 第 1 字节] … [MAC 第 6 字节] [VLAN] [VSI 名长度] [VSI 名各字节]
   idx[0] ..      idx[5]        idx[6]   idx[7]        idx[8..]
```

实例：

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