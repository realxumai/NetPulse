# 2026-10-21 3-5 固件白名单扩充 · 实测留档

**目的**：把 §5.6 第 2 条的 `isolate_vlan` 固件白名单从 1 条扩到多条。
**每种固件只解一台**（不按型号、不按族），每台在一个**没有终端的 access 口**上走
§15.9.2 ② 的 C3-1 ~ C3-10。**产物可随时删**，判据已进
`backend/tests/test_enforce_plan.py`（清单内容）与 `test_enforce_exec.py`（探针坑）。

## 怎么跑

```powershell
cd backend
# 全部（每台约 30~60 秒）
.\.venv\Scripts\python.exe ..\test\2026-10-21-firmware-whitelist\probe_pvid_change.py
# 只跑指定设备
.\.venv\Scripts\python.exe ..\test\2026-10-21-firmware-whitelist\probe_pvid_change.py 319 2820
# 只读：某台有哪些 VLAN 可用作测试目标
.\.venv\Scripts\python.exe ..\test\2026-10-21-firmware-whitelist\list_vlans.py 848
```

**全程不下发 `save`**：没保存的配置重启后自动失效，这是最后一道兜底。
任何一步判据不过就立刻改回原值，`finally` 再兜底查一次——**绝不把端口留在测试 VLAN 上**。

## 结果：8/8 通过

| 固件 | 设备 | 口（ifIndex） | 原 PVID → 测试 VLAN |
|---|---|---|---|
| `V100R006C05` | 319 `241.21` | `Ethernet0/0/1` (5) | 300 → 195 |
| `V200R010C00SPC600` | 111 `241.26` | `GigabitEthernet0/0/1` (5) | 321 → 195（回归） |
| `V200R019C10SPC500` | 848 `241.32` | `GigabitEthernet0/0/9` (14) | 300 → 189 |
| `V200R020C10SPC500` | 882 `241.40` | `GigabitEthernet0/0/8` (13) | 195 → 190 |
| `V200R021C00SPC100` | 2873 `241.173` | `GigabitEthernet0/0/38` (43) | 180 → 178 |
| `V200R021C01SPC200` | 2820 `241.68` | `GigabitEthernet0/0/22` (27) | 195 → 191 |
| `V200R021C10SPC600` | 2815 `241.63` | `GigabitEthernet0/0/18` (23) | 300 → 190 |
| `V200R022C00SPC500` | 2892 `241.194` | `GigabitEthernet0/0/10` (15) | 180 → 179 |

每台的命令原文与回显在 `evidence/c3_<id>_<port>.txt`，判据结果在 `results.json`。

**目标 VLAN 的两个前提**（逐台只读确认，缺一就不测）：**存在**（`display vlan <id>` 不报
`does not exist`）且**无三层网关**（`display ip interface brief` 里无 `^Vlanif<id>` 行）。

## 四种固件入不了册（是「测不了」，不是「没测」）

| 固件 | 原因 |
|---|---|
| `V200R008C00SPC500` | **全网只有 821 一台**，它 7 个 up 的 access 口**全都挂着真实终端** |
| `V200R011C10SPC600` | **全网只有 2876 一台**，2 个 up 的口各挂 1 个终端；异地，无法物理插线 |
| `V200R019C00SPC500` | 851 / 853 / 881 三台，up 的口**全都挂着真实终端** |
| `V600R023C00SPC500` | 407 是 **YunShan OS（CE 系列）不是 VRP**，且**一个 access 口都没有** |

**down 的口测不出「链路保持 up」**（它本来就 down，改完还是 down），
而 §5.6 第 2 条要求三段全过，**缺一段就不入册**。

**要补这三种，需要的是「一个 up 的、没有终端的 access 口」——插根线即可，
不用动任何有终端的口。**

## 选口口径的硬条件

`role='user'`、`link_type='access'`、无 voice VLAN、**`oper_status='up'`**、
**`mac_count=0`**。最后一条是硬条件：**口上有终端就等于真的踢人**。

`mac_count` 必须用**执行前当场重跑的采集**（`run_collect.py`，125 秒），
不能用库里 13 小时前的旧值——**重跑后 821 / 851 / 853 / 881 / 2876 的候选口全部变成
「有终端」**，可测范围因此完全变了（清单初稿就是按旧数据列的）。

## 本轮踩到的三处问题（都是先查探针、查环境，再改结论）

1. **`display interface brief | include <端口名>` 是子串匹配，判到了别的口。**
   `Ethernet0/0/1` 把 `Ethernet0/0/10`~`Ethernet0/0/18` 一起捞出来，
   下游取「最后一行」→ 319 上把 `Ethernet0/0/1` 判成 `*down`，
   而**同一时刻 SNMP 的 `ifOper` 明确是 1**。
   **这是产品代码的缺陷**（`NetmikoChannel.read_port_oper_line` 原来就写 `| include`），
   已改成读全量再按整列相等挑行，并补 2 项单测。
2. **环境**：`2798` / `2802` 的 **SSH 22 端口连不上**（SNMP 通、22 不通）→ 同固件换 `2815`。
3. **数据**：`848` 上 **VLAN 190 根本不存在**（库里 `access_vlan` 只反映
   「哪些 VLAN 有 access 口在用」，不是全部 VLAN）→ 目标改为 189。

## 回写情况

- **已回写 V7**：§5.6 第 2 条（清单 8 条 + 「入册 ≠ 隔离会被启用」+ 四种未入册的原因）、
  §15.9.2 ④（本节）。
- **已回写 `CHANGELOG.md`**（2026-10-21 08:40:08）。
- **仍未做**：上述四种固件的补测；**`shutdown` 的实测清单仍只有 2 种固件**
  （测 `shutdown` 会真的断链路，不在 3-5 范围内，需另行授权）。
