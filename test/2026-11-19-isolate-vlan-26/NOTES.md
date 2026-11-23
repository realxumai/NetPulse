# `.26` 隔离 VLAN 最小验证（GE0/0/9 / VLAN 3500）

设备：`switches.id=111`、`192.127.241.26`、`241.26|4#3F_ICN`、S 系列、`V200R010C00SPC600`。
端口：`GigabitEthernet0/0/9`（ifIndex 13，access，原 VLAN 321，测试终端 MAC `24:97:ed:1b:d3:29`）。
隔离 VLAN：`3500`（.26 上原本不存在；无 SVI；不在任何 trunk/hybrid 放行集合里）。
时间：2026-11-19 11:15–11:21（本地，UTC 03:15–03:21）。**全程未 `save`。**

## 目的

阶段 2 的前提是「被阻断的端口仍能看见接入设备」。`shutdown` 是 admin down，插设备没有链路事件；
本验证检查隔离 VLAN 这条路线是否满足：链路保持 up、FDB 仍可见、拔插仍有 IFNET trap、配置可回退。

## 序列与判据

| 步 | 判据 | 结果 |
|---|---|---|
| 前置 | sysname 与库一致；端口 access、无 voice-vlan、未 shutdown；原 VLAN 321 | 通过 |
| 前置 | VLAN 3500 不存在；无 `Vlanif3500`；不被任何 trunk/hybrid 承载；无其他口在用 | 通过 |
| 前置 | SNMP `ifAdmin=1 / ifOper=1`；FDB 在 ifIndex 13 有 MAC（VLAN 321） | 通过 |
| 建 VLAN | `vlan batch 3500`，回显无 `Error` | 通过 |
| 移端口 | `interface GigabitEthernet0/0/9` → `port default vlan 3500`，读回 `access_vlan=3500` | 通过 |
| **链路** | 隔离后 SNMP **`ifAdmin=1 / ifOper=1`**（与 `shutdown` 的核心区别） | 通过 |
| **FDB** | 私有 L2MAM 在 **VLAN 3500** 看到原 MAC `24:97:ed:1b:d3:29`，ifIndex 13 | 通过 |
| **trap** | 物理拔插（间隔 >10 秒）：`trap_events` **215 `link_down` accepted**、**216 `link_up` accepted** | 通过 |
| 恢复 | `port default vlan 321` → `undo vlan 3500`；读回 321、VLAN 不存在 | 通过 |
| 回退 | running-config 哈希 `40b77b77…` → **`d7d0362155ab67ac`（与基线逐字节相等）**；链路 up | 通过 |

## 关键读数

- 基线哈希：`d7d0362155ab67ac`；隔离态：`40b77b7760cbb2df`；恢复后：`d7d0362155ab67ac`。
- trap：`id=215 link_down accepted`、`id=216 link_up accepted`，`source_ip=192.127.241.26`、`port_ifindex=13`。
- 隔离期间（拔插前）FDB 就已经把该 MAC 学进了 VLAN 3500；拔插后仍在 VLAN 3500。
- 端口从未 `shutdown`；隔离前后 `ifAdmin` 都是 1。

## 结论

1. **隔离 VLAN 满足「链路在、网不通」**：`port default vlan` 不产生 `linkDown`，端口保持 admin up。
2. **判定链路不断**：FDB 在隔离 VLAN 里仍能看到终端 MAC，所以白名单判定仍有输入。
3. **阶段 2 的“插入事件”前提成立**：隔离口是 admin up，物理拔插正常产生 `link_up/link_down` trap；
   这两条在本次被接收为 `accepted`，不是 `suppressed_debounce`。
4. **本机隔离的配置条件足够**：新建一个无 SVI、且不被 trunk/hybrid 承载的本地 VLAN 即可；
   .26 的两个 trunk 都是显式 allow-pass 列表，新 VLAN 不会自动上去。
5. **可回退**：全程未 `save`，恢复后 running-config 哈希逐字节回基线。

## 不改变的事

- `isolate_vlan` **在产品里仍然是退场状态**：策略接口仍 `400 isolate_vlan_disabled`、
  引擎仍按 `action_disabled` 跳过历史行、执行器没有 isolate 分支。
  本次只是一次设备侧行为验证，**不是恢复动作的许可**。
- 恢复动作仍按 V7 §5.2 的三条前置：① 白名单覆盖与留档（已达成）；
  ② 有人重新拍板「需要保留二层可达的温和阻断」；③ 用当年 8 条固件串，不抄 `shutdown` 的 9 条。
- 隔离 VLAN 内的多个被阻断端口仍然二层互通；本次只验证单口本机隔离，没有验证端口间隔离。
- `block_effect` 仍只读 `admin_status`；若将来恢复 isolate，必须改成比对当前 PVID，
  否则隔离口是 up，会被判「阻断已失效 → 漂移 → 重发」。

## 复现

```bash
cd backend
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py status
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py prepare
# 物理拔插 GE0/0/9（间隔 >10 秒）
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py verify --wait 180
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py restore
```

证据：`evidence/prepare-20261119-111526.log`、`verify-20261119-111632.log`、
`restore-20261119-111940.log`、两个 `status-*.log`。

## 回写

- V7 §5.6 的 `isolate_vlan` 段已补 2026-11-19 最小验证框（不改退场结论）。
- `CHANGELOG.md` 已记 2026-11-19 条目。

## 2026-11-19 P2 追加：SNMP 不能证明「VLAN 存在」

`isolate-vlan:check` 第一版走的是 `dot1qVlanStaticName.<vid>` 定点 GET，
用 `noSuchInstance` 判「不存在」。在 `.26`（`V200R010C00SPC600`）上当场核对
VLAN 3500 与 3999 都返回 `present`，而设备自身给出的是**不存在**。

只读探针（`probe_vlan_oid.py`，`evidence/vlan_oid_probe.json`）：

| VLAN | CLI `display vlan` | name | rowStatus | egress（前 7 字节） |
|---|---|---|---|---|
| 1 | 存在 | `''` | 1 | `0000ffbffffee0` |
| 300 | 存在 | `''` | 1 | `0100ffbffffef0` |
| 321 | 存在 | `''` | 1 | `ffb0ffbffffef0` |
| 3500 | **不存在** | `''` | **1** | `0000ffbffffee0`（= VLAN 1） |
| 3999 | **不存在** | `''` | **1** | `0000ffbffffee0`（= VLAN 1） |
| 5000 | 不存在 | `noSuchInstance` | `noSuchInstance` | `noSuchInstance` |

`dot1qVlanCurrentEgressPorts`（current 表）同样把索引 `0.1 … 0.N` 连续列出，
不按真实 VLAN 过滤。⇒ **这个固件的 Q-BRIDGE 静态/current 表对 1..4094 的任意索引
都返回行（不存在的索引返回 VLAN 1 的那份数据），只有越界（>4094、0）才 absent。**
这与 AGENTS 的「探针报的数字先查探针」正好相反：探针（`get_instance`）没问题，
是设备这两张表不能当存在性证据。CLI 回显是本例唯一能区分存在/不存在的口径。

**结论**：`isolate_check.check_vlan` 改为 SSH 只读 `display vlan <vid>`
（`does not exist` → absent；VID 表首列等于该 VLAN → present；其余 → `unrecognized`/unknown）。
原来的 `snmp_walk.get_instance` 失去唯一调用点，已删除。探针脚本保留作复现：
`probe_vlan_oid.py`（SNMP 侧）与 `probe_vlan_cli.py`（CLI 对照），两者全程只读。
