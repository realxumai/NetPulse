# 2797 `GE0/0/23`：不是废弃口，是「配置留在 24 口、线挪到了 23 口」

2026-10-26

上一轮（`test/2026-10-26-location-aggregate/`）留下的 329 条 `mac_flap`，全部指向
`2797 241.51|17-2#_BZJ3` 的 `GigabitEthernet0/0/23`。当时的判断是「一个没标角色的上联口」，
建议人工标 `role`。本次按「端口没配置参数」这个线索往下查，**结论要改**：

> **这不是误插网线，也不是弃用后拔了配置。是上联的线换到 23 口了，trunk 配置还留在 24 口。**
> **23 口是这台交换机现在唯一的出口——不能 `shutdown`。**

---

## 一、证据

### 1. 2797 的 24 口有完整 trunk 配置，但物理断链

| ifIndex | 端口 | role | link_type | allowed_vlans | MAC | admin/oper |
|---|---|---|---|---|---|---|
| 28 | `GigabitEthernet0/0/23` | `unknown` | **NULL** | **NULL** | **345** | **up / up** |
| 29 | `GigabitEthernet0/0/24` | `uplink` | `trunk` | `189 to 191 241 300 to 301` | **0** | **up / down** |

剩下 26 个口全是 `access`（VLAN 190 / 191，各 1 个 MAC）或空口。

### 2. 对端 853 的那个口，放行列表与 2797 的 24 口逐字相同

LLDP 给出的对端：`2797 if28 (GE0/0/23)` ↔ `853 241.37|17-2#_ZL` 的 `GigabitEthernet0/0/1`。

| 交换机 | 端口 | role | link_type | allowed_vlans | MAC | admin/oper |
|---|---|---|---|---|---|---|
| 853 | `GE0/0/1` (if7) | `downlink` | `trunk` | `189 to 191 241 300 to 301` | 12 | up / up |
| 853 | `GE0/0/24` (if30) | `uplink` | `trunk` | `189 to 191 195 241 300 to 301` | 253 | up / up |

**两张 `allowed_vlans` 完全一致**（`189 to 191 241 300 to 301`）——这两个口原本是配好的一对 trunk，
853 那侧也一直把 `GE0/0/1` 当作朝下游的口（`role=downlink`）。现在线插在 2797 的 23 口上，
23 口是**出厂默认 hybrid（PVID=1）、一个参数都没有**。

### 3. 拓扑

```
                                   核心
                                    │
                        853 241.37|17-2#_ZL
                          GE0/0/24 (uplink, 253 MAC)
                                    │
                       ┌────────────┴───────────┐
                       │  GE0/0/1  (downlink)   │  allowed: 189-191 241 300-301
                       └────────────┬───────────┘
                                    │  一根网线
                       ┌────────────┴───────────┐
                       │  GE0/0/23  (无配置)    │  ← 345 个 MAC 从这里进来
                       │  2797 241.51|17-2#_BZJ3│
                       │  GE0/0/24  (uplink)    │  ← 配置在这一口，oper=down
                       └────────────────────────┘
                           GE0/0/1~10 → VLAN 190  各 1 个 MAC
                           GE0/0/21    → VLAN 191  各 1 个 MAC
```

2797 **没有第二个活着的上行口**（24 口断链，其余都是 access 或空口）。所以「它是废弃口，
关掉没关系」这个前提是不成立的。

---

## 二、为什么不能直接 `shutdown GE0/0/23`

1. **它是 2797 唯一的出口。** 关掉等于把整台交换机从网上摘下来。
2. **管理面很可能也在上面。** 采集能通（`last_poll` 每轮都刷新）说明 `192.127.241.51`
   走的是 VLAN 1 的 untagged，而 VLAN 1 正好是 23 口默认 PVID——关掉管理面一起断，
   只能到现场接 console。
3. **业务面现在很可能已经是断的。** 23 口是默认 hybrid，只有 PVID 1 的 untagged 能过；
   那 10 个 VLAN 190 / 191 的 access 口的 tagged 帧到了 23 口会被丢。
   也就是说这不是「白名单定位不准」这一个问题，**是一台接入交换机上 VLAN 190/191 的
   终端出不去**（345 个 MAC 全是 VLAN 1 的，正好印证：能进来的只有 VLAN 1）。

---

## 三、处理办法（按现场条件二选一）

### 方案 A：把线从 23 口拔到 24 口（推荐）

24 口的配置现成、和 853 那侧逐字匹配，插上就是原来那条 trunk。改配置的窗口和回滚成本都最小。

```text
现场：把 GigabitEthernet0/0/23 上的网线拔下来，插到 GigabitEthernet0/0/24
```

插上后补一条防呆，避免下次又被插错：

```text
system-view
interface GigabitEthernet0/0/23
 description DISABLED-20261026-cable-moved-to-GE0/0/24
 shutdown
 quit
```

> ⚠ **顺序**：先让 24 口起来、确认业务恢复，**再**关 23 口。
> 反过来做就是自己把出口关掉。

### 方案 B：不能去现场时，把配置搬到 23 口

```text
system-view
interface GigabitEthernet0/0/23
 description 241.37|17-2#_ZL uplink
 port link-type trunk
 port trunk allow-pass vlan 189 to 191 241 300 to 301
 quit
```

放行列表**照抄 24 口**（`189 to 191 241 300 to 301`），不要凭印象写：少一个 VLAN 就是
一片终端不通，多一个 VLAN 是把自己没打算放开的网段放开了。

搬完再把 24 口关掉，避免哪天有人顺手把线插回去形成环路：

```text
interface GigabitEthernet0/0/24
 description DISABLED-20261026-config-moved-to-GE0/0/23
 shutdown
 quit
```

> ⚠ 改 `port link-type trunk` 的瞬间这个口会闪断几秒，管理面也在上面——
> **一定要留 SSH 重连的准备，或者安排窗口**。做完 `save` 之前，重启可回到基线。

### 两个方案都不做的话

至少把 `port link-type trunk` + `allow-pass` 补上（方案 B 的前两行）。现状是
「VLAN 1 通、190/191 不通」，先补配置比什么都不做要好。

---

## 四、做完了在系统里收尾

1. **端口角色页把 `GE0/0/23` 标成 `uplink`**（改完配置后它确实是上联）。
   标完之后 345 个 MAC 不再参与终端定位，上一轮剩下的 **329 条 `mac_flap` 预期清零**。
2. 24 口已经是 `uplink`，不用动。
3. 判断依据就是这次新加的「状态」列：**一个 `uplink`/`trunk` 的口显示「无链路」，
   旁边一个「未确认」的口显示 `up` 且 MAC 数是几百**——这一对并列出现，就是「线换了口、
   配置没跟过去」的样子。以前这两条信息在页面上一条都看不到。

---

## 五、本次为此做的代码改动

### 1. 端口角色页新增「状态」列

`admin_status` / `oper_status` 一直在库里（`admin_status` 还是 `block_effect` 的判据，
见 V7 §5.2 第 5 条），但 `list_ports` 从来没往外给过。现在是：

| 显示 | 含义 | 颜色 |
|---|---|---|
| `shutdown` | 管理态 down，人在配置里关的 | 橙（warning） |
| `up` | 管理态 up + 运行态 up，**没配置也可能活着** | 绿（success） |
| `无链路` | 管理态 up 但物理不通（线没插 / 对端断电） | 灰（info） |
| `未采集` | `last_poll_time` 为空，两个值都是默认值不是设备事实 | 灰（info） |

**一格给两个状态，不给两列**：`shutdown` 单独一列看不出「线还插着、口也没关、只是没人配过」
这一类，而它恰恰是最需要人看一眼的那一类（就是 2797 这个口）。

`last_poll_time` 必须一起给：`set_port_role` 可以在采集之前建行，那种行的 `admin_status`
取的是模型默认值 `up`。不区分的话「没采过」会被画成「up」，运维照着假结论去关口。

### 2. 建议列对这类口不再空白

`suggest_role` 原来的三条分支都要求 `link_type` 有值（`trunk` / `hybrid`），所以一个
**没配置但活着**的口在建议列上完全隐形——角色列只写「未确认」、链路列只写「未写明」，
两条都不刺眼。新增第四条：

```python
if not link_type and (suspect or mac_count > 5):
    return {"role": None, "reason": "noconfig", "peer": ...}
```

**只给提示，不选边**（`role=None`）：朝上朝下要看拓扑，这里给不出结论。
前端文案：「没配链路却学到 345 个 MAC（对端 241.37|17-2#_ZL）：这根线该不该在」。

这类口同时不进「标为用户」候选——不是因为它会被阻断（下一轮 `suspect_cascade` 会挡住），
而是「一键标用户」把它卷进来只会把级联疑点刷成噪音。

### 3. 没动的地方

- **没有替用户改设备配置，也没改这台交换机的 `role`。** 换线还是搬配置是现场决定，
  而且改错方向是「把唯一出口关掉」。
- `enforce_plan.is_access_port()` 没加新判据：`suspect_cascade` 已经挡在
  `guard.chosen_action` 里，`role != "user"` 的口本来也不可阻断。再加一道是重复。

---

## 六、顺带发现的缺口（未做）

**「一对 trunk 两端的放行列表一致、但一端 `oper=down` 另一端 `oper=up`」这个模式，
系统里没有任何提示。** 本次是靠人肉对比 `allowed_vlans` 看出来的：2797 的 24 口和 853 的
`GE0/0/1` 逐字相同，而 2797 的 24 口断链、23 口无配置却吃进 345 个 MAC。

可以做的检测（都不需要连设备，库里有全部输入）：

- 同一台交换机上，`link_type=trunk` 且 `oper=down` 的口，与 `link_type IS NULL` 且
  `oper=up` 且 `mac_count > 阈值` 的口同时存在 ⇒ 报「疑似上联换口，配置未跟随」；
- 两侧 `allowed_vlans` 完全相同的 trunk 口，一端 down 一端 up ⇒ 同上。

放在端口角色页顶部做一条提示条即可，不用改判定。**没有做**，因为它需要先确认这个模式在
现网有多普遍（本次只核了一台）。

## 2026-11-04：路径写死 Windows，脚本一直是 ENOENT

`APP` / `HTML` / `services.py` 三处都写死 `D:/test/NetPulse/...`，迁到 Linux 后
一跑就 `ENOENT`。**报的错看起来像「端口状态列没了」，实际是脚本自己找不到文件**。
改成按脚本位置反推仓库根后 13/13 通过。

反向验证：把 `portStatus` 里 `admin === "down"` 改成不可能成立的条件，
`管理态 down → shutdown` 立刻变红——文案错一个字，运维就会把「线还插着、口也没关」
看成「已经关了」，这条断言必须真会红。
