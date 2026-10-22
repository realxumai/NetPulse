# 2026-10-22-w3-1-role-review — 角色复核报表（准入面数据的第一步）

## 本目录是什么

W3-1 的产出：**一次性的角色复核底稿**。**纯导出，不改库、不连设备**。

| 文件 | 内容 |
|---|---|
| `NOTES.md` | 本文件 |
| `role_review_all.csv` | **全部 2469 口**，一行一口（UTF-8 BOM，Excel 直接打开） |
| `by_switch/switch_<id>.csv` | 按台切分，**77 个文件**（单台最多 97 行，便于人工逐台过） |
| `w3_1_role_review.py` | 生成脚本（**可重跑**，只读库） |

**CSV 含真机 IP、设备名、端口名。** 这是既有做法（`test/` 下已有 502 个文件含真机 IP，
仓库私有）；**但它属于「随时可清理的临时产物」，不要外传**。

## 为什么不用连设备

需要的三样东西库里都有：
① 接口与角色 → `switch_ports`；
② 端口上的 MAC 数 → `switch_ports.mac_count`（采集轮回写）+ `device_ledger`（现算对照）；
③ LLDP 邻居 → `lldp_neighbors`；
④ **voice VLAN 特征** → `config_backups.content`（`display current-configuration` 原文）——
**这一列只能从设备原文看**：`switch_ports.voice_vlan` 全库为空（没有解析器写它），
而「带 voice VLAN 的口不自动阻断」是 `shutdown` 的四道护栏之一（V7 §5.1）。
**不把它摆到人工面前，复核的人就看不到一个必须人工排除的口。**

## 报表的 21 列

`switch_id` / `switch_name` / `ip_address` / `firmware_version` / `port_ifindex` /
`port_name` / `role` / `link_type` / `access_vlan` / `native_vlan` / `allowed_vlans` /
`description` / `admin_status` / `oper_status` / `mac_count` / **`mac_count_now`** /
**`lldp_peer`** / **`voice_vlan_in_config`** / `suspect_cascade` / `enforce_suppressed` /
`last_poll_time`

`mac_count_now` 是从 `device_ledger` 现算的（`switch_ports.mac_count` 是上轮回写的，可能滞后）。

## 结论

### ① 角色与链路的分布（与 10-20 的基线一致，没有漂移）

| role | 口数 | | link_type | 口数 |
|---|---|---|---|---|
| **user** | **2054** | | access | 1374 |
| trusted | 254 | | **NULL** | **917** |
| unknown | 63 | | trunk | 178 |
| downlink | 47 | | | |
| uplink | 47 | | | |
| management | 4 | | | |

**`link_type` 为 NULL 的 917 个不是缺陷**——VRP 对默认 access 口**不打印** `port link-type`
（V7 §18 已记）。**但人工复核时要知道「NULL = 默认 access」，不能当成「未知」**。

### ② ★ 复核时最该盯的三类口

| 类别 | 口数 | 为什么 |
|---|---|---|
| **user 角色**（可能被阻断） | **2054** | 全部候选 |
| **其中口上有终端**（`mac_count_now > 0`） | **316** | **切了会切到人** |
| **其中有 LLDP 邻居** | **17** | **可能是互联口被误标成 user**——这类口被阻断会断掉互联 |
| **其中带 voice-vlan** | **0** | 见下 |
| **描述为空的 user 口** | **1851** | **人工判断缺依据**：没有注释，只能靠「接的是什么设备」推断 |

**端口数最多的台**（复核工作量排序）：818（97 口）、406（55）、819（55）、3172（53）、111（52）。

### ③ ★ voice VLAN：这批设备一台都没有

报表里 `voice_vlan_in_config` **全空**。**已独立核实不是解析漏了**：
全部 78 份配置原文里，**含 `voice-vlan` 的行 0 条、含 `voice` 任意子串的行也是 0 条**。

**结论与含义**：
- 那道护栏（`reason=voice_vlan_present`）**在这批设备上不会触发**；
- 所以「PC + 话机共口」这个阻断风险**在当前设备上不存在**（前提是配置没变）；
- **但护栏不能因此删掉**——设备换了、话机后加、或换到有话机的批次，这道闸就是唯一的拦阻。

### ④ 数据来源的缺口

- **缺配置原文的台：0**（77 台全有备份），所以 `voice_vlan` 判得了；
- `role` 的**判据仍然是人工的**——报表只把信息摆齐，**不替人决定哪个口是 user**；
- **161 个 10-20 被测试误标的 `unknown → user`**（见 V7 §18 与计划 §四 B 批备注）
  **混在这 2054 个里，报表分不出来**——它们和真正人工标过的口长得一样。
  **这批要单独清**（W3-2 的第一件事），清完 `user` 基数会降下来。

## 是否已回写 V7

| 内容 | 状态 |
|---|---|
| voice VLAN 在这批设备上**一台都没有**（独立核实） | **已回写** §5.1 的护栏说明（V7 §18 同处） |
| 角色复核报表的口径与 21 列 | **已回写** §4.3.9（W3-1 的产出位置） |
| 复核工作量排序（818 台 97 口）与「描述为空 1851 个 user 口」 | **已回写** §18（遗留与人工成本） |

## 清理条件

1. **W3-2（逐台确认角色）完成**——那时这份底稿的作用被正式的 `switch_ports.role` 取代；
2. 上面三条结论都在 V7 里（已满足）；
3. **这个目录含真机 IP，清理前不要外传**。
