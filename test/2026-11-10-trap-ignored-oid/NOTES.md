# `ignored_type` 按 OID 记明细（2026-11-10，V7 §30.23）

## 要解决的问题

`ignored_type` 以前只有总数，后来补了「按源 IP 分桶」——知道**谁**在发，
仍不知道**发的是什么**。241.21（`V100R006C05`）每次链路实验都稳定产生
**2 条 `ignored_type` 伴生**：

```
11-08 试点：# 2 条伴生 ignored_type
11-10 验收：#62 link_down / #63 link_up 旁边，同样 2 条（accepted=2 / ignored_type=3）
```

「是 MSTP 的 `hwMstpiPortStateForwarding`（该考虑进白名单）」
还是「VTY 登录通知（该继续忽略）」，处置完全相反，而这类事件
**按设计不落 `trap_events`、不进 `recent`**，不在这里记就永久丢了。

## 改了什么

| 位置 | 改动 |
|---|---|
| `trap_stats.IGNORED_BY_OID_KEY` | 新 Redis 键 `netpulse:trap:ignored_by_oid`（单独一个键） |
| `TrapCounters._ignored_by_oid` | `{oid: {"count": n, "sources": {ip: n}}}` |
| `TrapCounters.record(..., trap_oid=…)` | **只对 `ignored_type` 生效** |
| `TrapCounters.snapshot()` | 深拷贝输出（读者改返回值不许改计数器） |
| `read_ignored_by_oid()` | 三态：`None` / `{}` / 明细；单项坏跳那一项 |
| `trap_listener.handle_varbinds` | 产出 `ignored_type` 的那一处带 `normalized.trap_oid` |
| 前端 `index.html` + `app.js` + `app.css` | 「非链路已忽略 N」→ 悬停看明细 |

## 三条判据（都有单测）

1. **上限 64 个 OID**，超限并入 `__other__`，**计数一条不丢**，溢出桶也记来源。
   OID 空间是开放的（可以被刷），无上限分桶 = 内存与 Redis 值无限长。
2. **缺 `snmpTrapOID.0` 是独立一类**（"缺少 snmpTrapOID.0"），不并进溢出桶——
   它意味着「设备发了非标准通知」，处置与「已知但被忽略的 OID」不同。
3. **三态不许同形**：`null`（旧进程没上报）/ `{}`（上报了但没忽略）/ 有明细，
   界面上三句话分开，旧进程那句点明「需重启 netpulse-trap-listener」。

## 明确不做

**不写死 OID → 中文名映射**。项目里没有权威的华为通知 OID 表（`trap_throttle`
只认两个标准链路 OID），编一个名字比显示 OID 更糟。界面直接给 OID，并说明
「要查名字去该台设备 `display snmp-agent trap all` 对照 Trap-Name 列」。

## 验收

```
后端全量：1543 OK / 14 skip   （新增 13 条 IgnoredByOidTests）
jsdom    ：16 项全过           （node render.mjs）
```

`render.mjs` 三个场景（真 Vue + Element Plus 挂载，不连设备不连库）：

| 场景 | 断言 |
|---|---|
| ① 有明细（2 个 OID） | tag 在、悬停后两个 OID 都在、条数「2 条/1 条」、来源「IP×N」、`Trap-Name` 提示 |
| ② 旧进程（`null`） | 说「没有上报 OID 明细」+ 提示重启 listener，**不**说「没有任何被忽略的事件」 |
| ③ 上报了但为空（`{}`） | 说「上报过，但没有任何被忽略的事件」，**不**说「没上报」 |

## 还没做的那一步

`TrapCounters` 在 listener 进程内存里 ⇒ **必须重启 `netpulse-trap-listener`**
才真正开始记录 OID（沙箱内 `systemctl restart` 仍 `Connection timed out`，
需宿主机执行）。重启后对 319 的 `Ethernet0/0/1` 再做一次 shutdown/undo，
`read_published()["ignored_by_oid"]` 里就能看到那 2 条伴生的**真实 OID**——
那时才谈得上「要不要把它加进白名单」。
