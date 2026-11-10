# 2026-11-10 · 设备实体故障（光模块告警）从「被忽略」到「进事件表」

对应 V7 **§30.24**，上游是 §30.23（`ignored_type` 按 OID 记明细）。

## 一句话

`ignored_type` 里藏着的两条里，一条是我们自己改配置的回声（该忽略），
另一条是**真实的光模块劣化告警**——`GigabitEthernet0/0/2` 收光 -25dBm、
阈值 -19dBm、每 10 分钟报一次、已经报了整整一天，系统里没有任何痕迹。

## 取证方式（零写入）

`ignored_type` 只给 OID，不给名字。项目里没有权威的华为通知 OID 表，按纪律**不猜**。
于是用设备自己的只读命令 `display trapbuffer`（按时间顺序记下它发出的每条通知，
带 OID 与全部 varbind）去对照。读前后各比一次 running 哈希：`unchanged: true`。

脚本：`../2026-11-10-trap-ignored-oid/read_trapbuffer.py`
留档：`../2026-11-10-trap-ignored-oid/trapbuffer.json`（**管理 IP 已脱敏**）

### 对照结果

| OID | 设备侧原文（`display trapbuffer`） | 频率 | 结论 |
|---|---|---|---|
| `1.3.6.1.4.1.2011.5.25.191.3.1` | `DS/4/DATASYNC_CFGCHANGE:OID … configurations have been changed` | 每次下发/撤销各 1 条 | 我们自己改配置的回声 ⇒ **继续忽略** |
| `1.3.6.1.4.1.2011.5.25.129.2.1.9` | `SRM/3/RXPOWER_EXCEEDMINOR:OID … Optical module exception, RX power too low`，`EntPhysicalName=GigabitEthernet0/0/2`，`The current Rx power is -25.04dBM; Set lower threshold is -19.01dBM` | **每 10 分钟一条**，08:08 → 10:27 连续 15 条 | 真实硬件告警 ⇒ **必须进事件表** |

原始片段（脱敏后）：

```
#Nov 10 2026 10:27:57+08:00 241.21|4#1F_LT SRM/3/RXPOWER_EXCEEDMINOR:OID 1.3.6.1.4.1.2011.5.25.129.2.1.9
  Optical module exception, RX power too low.(EntityPhysicalIndex=67110542, BaseTrapSeverity=4,
  BaseTrapProbableCause=67697, BaseTrapEventType=9, EntPhysicalContainedIn=0,
  EntPhysicalName=GigabitEthernet0/0/2, RelativeResource=Interface GigabitEthernet0/0/2 optical module Rx Power,
  ReasonDescription=Rx power is too low. ... The current Rx power is -25.04dBM; Set lower threshold is -19.01dBM)
```

## 两个认知（都写进代码注释了）

1. **同一个 OID 承载多种告警**。MIB 里 `129.2.1.9` 是通用的 `hwEntityInvalid`
   （`HUAWEI-BASE-TRAP-MIB` 的 `hwEntityTrap 9`），是光功率、温度还是电源，
   由 `hwBaseTrapReasonDescr` / `hwBaseTrapProbableCause` 决定。
   ⇒ 「OID → 中文名」的表**本身就是错的**；界面必须显示设备原文原因。
2. **设备自己的 trap 缓冲是最省事的取证口**：比抓包、比逐份翻 MIB 都快，而且零写入。

## 改动

| 文件 | 改了什么 |
|---|---|
| `backend/netpulse/trap_throttle.py` | 白名单加 `entity_fault` / `entity_resume`；`FAULT_DEDUPE_SEC = 1800`；`decide(fault_seen_at=…)`，故障类**排在自激之前**、不套用 uplink / 刚采过 / 10 秒去抖 |
| `backend/netpulse/trap_listener.py` | `Normalized` 加 `entity_name` / `reason_descr` / `probable_cause`；`normalize()` 多读三列；`_fault_seen` 去重表（键 = 来源+实体+OID） |
| `backend/netpulse/trap_events.py` | `event_type` 认两个新类型；`port_name` 优先级 `ifDescr`→`entPhysicalName`→台账；`reason` 存设备原文 + `probable_cause`；`should_persist()` 对「抑制 + 故障类」返回 False |
| `frontend/static/app.js` `index.html` | 标签「设备告警 / 告警恢复」（danger / success）、筛选两项、提示写明 30 分钟去重 |

**没有新增列、没有新增结局**：加列要跑达梦迁移，「迁移没跑 ⇒ 整批事件写不进去」
的风险远大于收益（与 §30.22 不做 `port_name_source` 同一个理由）。

## 去重：为什么是 30 分钟、为什么「计数留、行不留」

设备每 10 分钟重发同一条。若按「抑制也落行」写，一天一个实体 **144 行完全相同的记录**。
所以：`suppressed_debounce` 计数照记，**行不写**；「它还在报」由 30 分钟后的下一行
`accepted` 表达。这是 `ignored_type` 之外唯一一处不落行的例外，有反向用例守着
（链路事件的抑制照旧落行）。

## 回归与验收

- 后端全量 **1565 OK / 14 skip**（新增 22 条：判定层 9 / 事件层 6 / 监听器 7）
- jsdom `render.mjs` **13/13**（标签配色、不落进「其他」、原因列是设备原文、提示文案）
- 只读验收：`verify_entity_fault.py [--since-id N]`
  - 改前（旧进程）会看到 `129.2.1.9` 仍在「按 OID 忽略」里 ⇒ 说明新代码未生效；
  - 重启后应在事件表看到 `event_type='entity_fault'`、`port_name=GigabitEthernet0/0/2`、
    `reason` 含 `-25.0xdBm`。

## 重启后真机验收（14:29 重启 → 14:48 收口，全部通过）

宿主机 14:29:09 重启 `netpulse-trap-listener`（PID 1525266）。启动日志
`USM 注册：{'local': 2, 'device': 77}；跳过：{}；失败：0`、
`监听 UDP/4162` —— 77 台设备全注册上，没有因为新加的三列 varbind 出问题。
代码文件最后修改 14:03:56，早于进程启动 ⇒ 跑的是新代码。

**先确认告警源还在**（`check_rx.py 319 GigabitEthernet0/0/2 --save`，只读一条
`display transceiver … verbose`，前后 running 哈希 `79df24cd9c974dc7` 不变）：
`RX Power = -25.16 dBm`，`RX Power Low Warning Threshold = -19.01 dBm`
⇒ 仍低于阈值，设备应当继续每 10 分钟报一次。**这一步不能省**：如果收光已恢复，
「事件表没有新行」是正常现象，会被误读成功能没生效。

| 时刻 | 事件 | 结论 |
|---|---|---|
| 14:37:56 | `#67` `entity_fault` / `GigabitEthernet0/0/2` / `accepted` / `switch_id=319` | 设备自己发的第一条告警就落库了 |
| 14:47 前后 | 第二条重发：`packets_seen 1→2`、`suppressed_debounce 0→1`、**新行 +0** | 30 分钟去重生效，计数留、行不留 |

最终快照（14:48:25）：

```
packets_seen = 2  decoded_ok = 2  accepted = 1  ignored_type = 0  suppressed_debounce = 1
[按 OID] {}      ← 129.2.1.9 不再出现在「被忽略」里
#67 entity_fault  GigabitEthernet0/0/2  accepted
    reason: Rx power is too low. … The current Rx power is -25.29dBM;
            Set lower threshold is -19.01dBM; …（probable_cause=67697）
```

**改前 vs 改后的同一条报文**：改前 `ignored_type +1` 且 `ignored_by_oid` 里挂着
`129.2.1.9`，事件表零痕迹；改后 `accepted +1`、`ignored_type` 不涨、
`ignored_by_oid` 为空。这是这次改动唯一有力的证据形式——**同一个输入、不同的去处**。

`entity_resume` 仍未在真机观测到（这台设备光功率一直没恢复），证据等级维持
「只有 MIB 定义」，等第一次真机出现再升级。

## 新增的只读脚本

| 脚本 | 作用 | 判据 |
|---|---|---|
| `verify_entity_fault.py` | 总览：计数 + `ignored_by_oid` + 故障行 | 只读，不连设备 |
| `check_rx.py [sw] [端口] [--save]` | 确认告警源还在：读光模块 `RX Power` 与阈值 | `below_threshold` / `expect_more_traps` |
| `wait_entity_fault.py --since-id N` | 等设备自己发来的告警落库，超时给三种诊断 | 退 0 = 等到 |
| `watch_dedupe.py --since-id N` | 盯「只涨计数不落行」 | 退 0 = 去重生效，退 2 = 出现新行 |

四个都只读：不写库、不写 Redis；`check_rx` 是唯一连设备的，只发一条 `display`。

## 踩坑记录

`display trapbuffer` 这次只回 81 行、最新到 12:57，而库里 13:49 / 14:28 明明有事件
⇒ **trapbuffer 输出会分页截断**，不能拿「最新时间戳」判断「设备还发不发」。
判断告警源是否还在，要用 `check_rx.py` 直接读光功率（也是唯一能回答
「该不该等」的问题）；trapbuffer 只适合事后拿「OID → 设备原文名」。

> 本轮重读设备时覆盖了 `../2026-11-10-trap-ignored-oid/trapbuffer.json`，
> 上一版（08:08–10:27 那 15 条连续告警的原始快照）已另存为同目录
> `trapbuffer.1027.json`，NOTES 表格里的数据出自它。
