# 2026-10-26 可靠性评估与「NetPulse 挂了」影响面 · NOTES

## 目的

接续上一轮 802.1X 评估（`../2026-10-26-8021x-evaluation/`），回答两个问题：
① 当前方案有多可靠；② NetPulse 挂了对全网设备有什么影响。
**纯代码与文档核对，未连设备、未下发任何命令。**

## 结论（四条）

1. `ENFORCE_MODE=off`（默认）下，NetPulse 整体消失对网络面影响 **恒为 0**。
2. 即使开到 `apply`，挂掉只会"停止阻断"，不会"误阻断"——**所有失败路径都往"少做"收敛**。
3. 唯一真实影响面：挂之前已 `shutdown` 且未解除的端口，解除入口不可用。
   恢复两条路：SSH `undo shutdown` / **重启交换机**（不保存配置，§15.4 已动态验证 reboot 精确回到基线）。
4. **最危险的失效是"陈旧"不是"宕机"**——而全库 grep `webhook`/`smtp`/`notify`/`notification` **零命中**，
   `collect_stale` 只往 `detection_events` 写一行，没人主动打开告警页就发现不了。

## 核对到的关键代码事实（后续别再猜）

- `checks.MAX_BLOCKS_PER_SWITCH_PER_ROUND = 5` —— **单台单轮最多 5 个阻断**，这是爆炸半径的硬上限。
- `false_positive.mark_false_positive`：连续 3 次（可被策略 `max_consecutive_false` 覆盖）自动把端口标
  `enforce_suppressed`。**只改端口，不改策略动作。**
- `collect_health.is_collect_stale`：超 `2 × P` 写 `collect_stale` 事件；前端文案「采集过期」。
- `enforce_service.ENFORCE_MODES = ("off","dry_run","apply")`，默认 `off`，不设环境变量就不连设备。
- `circuit`：CIRCUIT_FAILS=5，休息 `min(P×2^k, 15 分钟)`；丢弃不计数也不清零。
- 失败/丢弃/超时/熔断 ⇒ `miss_rounds` 不增不减、不刷新 `last_collect_time`。
- Redis 不可用 ⇒ 读可降级（进程内锁）、**写必须拒绝**。

## 三处引用的一手出处

- §15.4（V7 4469 行）：「不保存配置 → 设备重启后端口回到启动配置」**已动态验证**
  （shutdown → reboot → 约 120 秒后 SSH 恢复 → 端口精确回到基线）。这是整份可靠性评估的**最强兜底**。
- §5.2（V7 2106 行）：`shutdown` 不下发保存命令；会保存启动配置的只有 §二十一 读回成功的那一跳。
- §5.6 第 ⑥ 条：端口名必须是设备接口视图里的名字（407 要短名 `GE1/0/1`、2815 要全名）。
  ⇒ 缺口 1 的「离线解除卡片」必须带上这个端口名，否则手工恢复也发不出去。

## 三个缺口（已写进评估文档 §三）

1. **离线解除卡片**（最高性价比）：`block_records` 每行给出恢复命令原文 + 交换机 IP +
   设备视图端口名 + 「未保存配置，重启可复原」。只在展示层改动。
2. **静默失效要有主动出口**：至少页头横幅（任一设备超 `2 × P` 即显示），webhook 后续。
3. **投产前用 `dry_run` 复核** `enforce_suppressed` 与 8 条固件白名单在 `apply` 下真的生效。

## 是否已回写 V7

**已回写**（2026-10-26 16:0x）：V7 新增 **§二十三「可靠性与失效影响面」**（失效方向单向性、
组件挂掉矩阵、三个缺口）；`CHANGELOG.md` 未发布段一条（带秒级时间戳）。
