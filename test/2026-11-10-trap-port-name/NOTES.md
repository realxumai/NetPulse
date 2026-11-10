# 241.21 的 trap 事件 `port_name` 为 null：定位与修复（2026-11-10，V7 §30.22）

设备：`switch_id=319`、`241.21|4#1F_LT`、S2700-18TP-EI-AC、`V100R006C05`。

---

## 结论先行

| 项 | 事实 |
|---|---|
| 现象 | `trap_events` #59 `link_down` / #60 `link_up` 都 `accepted`，`port_ifindex=5`，但 `port_name=null` |
| 根因 | `port_name` 取自 varbind 的 `ifDescr`，**这代固件不发这个 varbind**（不是解析漏字段） |
| 修法 | 按 `(switch_id, port_ifindex)` 到 `switch_ports` 反查补空（设备给了就不盖） |
| 数据源核实 | 真库快照 **2485** 个端口全带名字；`(319, 5) → Ethernet0/0/1`（role=`user`） |
| 生效条件 | `Snapshot` 在 listener 进程内存里 ⇒ **必须重启 `netpulse-trap-listener`** |

## 为什么是「补空」而不是「改写」

- **设备优先**：设备发 `ifDescr` 就是事实，台账是每轮采集的快照。设备说了就听设备的。
- **补名不参与判定**：去抖 / 抑制 / 准入全看 `ifIndex`。设备重编号端口时台账会短暂过期，
  拿它做判据等于把过期数据变成结论。
- **历史 null 不回填**：`UPDATE trap_events SET port_name=…` 是伪造审计证据。
  修的是「以后写进去的行」；验收只认新 id（本目录脚本的 `--since-id`）。

## 代码位置

```
trap_listener.Snapshot.name_by_port          # 新增：{(switch_id, ifindex): name}
trap_listener.Snapshot.port_name(sid, ifx)   # 新增：查不到返回 None，不抛
trap_listener.load_snapshot()                # 与 role_by_port 同一趟读（不另开一次全表扫）
trap_listener.TrapListener._port_name()      # getattr+callable，最小快照也不会丢行
trap_events.build_row(port_name_fallback=…)  # if_descr 为空时用它；函数仍不碰库
```

## 回归

- 单测新增：`test_trap_events.PortNameTests`（5 条）、
  `test_trap_listener.LedgerPortNameTests`（4 条）、`SnapshotLoadTests`（2 条）。
- 后端全量：**1530 OK / 14 skip**。
- 不跑真机的部分已用「真库快照 + 只读核对」代替（见下）。

## 复现与验收

```bash
cd backend
# 只读：台账映射 + 最近事件的「有没有名字 / 与台账一致不一致」
.venv/bin/python ../test/2026-11-10-trap-port-name/verify_port_name.py 319

# 重启 listener 之后（**宿主机执行**，沙箱内 systemctl restart 两次 D-Bus 超时）
.venv/bin/python ../test/2026-11-10-trap-port-name/verify_port_name.py 319 --since-id 60
```

修复前基线（本目录脚本实跑，listener 仍是 11-07 的进程）：

```
summary: {"events": 2, "filled": 0, "matches_ledger": 0}
#59/#60: port_name=null, ledger_name=Ethernet0/0/1
```

重启后必须看到 `filled` 从 0 变成新事件的条数，且 `matches_ledger` 与之一致；
`port_name` 是 `Ethernet0/0/1` 而不是 `—`。

## 还没做的那一步

真机端到端（重启 listener → `Ethernet0/0/1` shutdown/undo → 看新事件带名字）
需要一次真实链路事件，属于对生产口的一次短断开，**等重启后按需再做**。
在没有这一步之前，能说的是：数据源与写库路径都对，进程里跑的还是旧代码。

---

## ✅ 已完成（2026-11-10 11:31，用户重启 listener 后）

用户在宿主机执行 `systemctl restart netpulse-trap-listener`（11:23:40 启动，
新 PID 1070621，日志「USM 注册：device 77；失败：0」「监听 UDP/4162」无异常）。

### 前置只读预检（`precheck_port.py`）

```
running_sha   = 79df24cd9c974dc7
uptime        = 0 week, 0 day, 3 hours, 20 minutes
oper_line     = Ethernet0/0/1   up   up ...
mgmt_on_interfaces = ["Vlanif241  192.127.241.21/24  up  up"]
mgmt_on_target_port = false
```

⇒ 口是 up（空口 shutdown 不产生 trap，必须 up）、管理 IP 在 Vlanif 不在该口（不会断自己）。

### 端到端（`trig_link_event.py`）

```
基线 trap_events max id = 61
before      : up   up     sha 79df24cd9c974dc7
shutdown    → 等 12s
after_down  : *down down  sha 53842d8860934f18
undo shutdown → 等 15s
after_up    : up   up     sha 79df24cd9c974dc7   ← 逐字节回基线
兜底        : 已 up，无需恢复
新事件      : #62 link_down ifindex=5 port_name='Ethernet0/0/1' accepted 192.127.241.21
              #63 link_up   ifindex=5 port_name='Ethernet0/0/1' accepted 192.127.241.21
```

`verify_port_name.py 319 --since-id 61`（只读）交叉核对：

```
summary: {"events": 2, "filled": 2, "matches_ledger": 2}   ← 修复前是 filled: 0
#62/#63: port_name=Ethernet0/0/1, ledger_name=Ethernet0/0/1, matches=true
```

listener 计数（`netpulse:trap:count:*`）：`packets_seen=5 decoded_ok=5 accepted=2
ignored_type=3 self_loop_dropped=0`——与 11-08 试点一致，两条伴生 `ignored_type`
是 `V100R006C05` 的 feature 级展开副产物，不是补名带来的。

### 结论

- 补名路径在**生产进程**里生效（此前只是库内核实，进程跑的还是 11-07 的旧代码）；
- 历史 #59/#60 仍为 `null`——**按纪律不回填**，前后对照正好证明「修的是新行」；
- 全程未 `save`，running/startup 均无 `shutdown` 残留。
