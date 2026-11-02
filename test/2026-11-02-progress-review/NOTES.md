# 2026-11-02 进度评估（NOTES）

## 目的

对 `test/2026-10-30-progress-review/` 之后的三天（10-30 15:30 ～ 11-02 09:00）做一次对账：
代码有没有动、24h 观察窗口成不成立、人工侧的账有没有往前走。**不是规格，也不是承诺。**

## 触发这件事的原始问题

用户重启电脑后要求「把采样都启动一下」。拉起过程中发现每一轮 77 台全失败（`Errno 24`），
顺带查出**这次故障从 10-30 21:51 一直静默到 11-02 08:39**——于是把「启动采样」升级成了一次全库对账。

## 方法（只读为主）

- `git log` 与 `git status`：确认 10-30 15:13（`664ab17`）之后**零提交**；
- 只读 SQL（纯 SELECT，达梦 `NETPULSE` 账号）：`switches` / `switch_ports` / `device_ledger` /
  `whitelists` / `audit_logs` / `detection_events` / `task_runs` / `switch_status(_history)` /
  `block_policies` / `block_records` / `config_backups` / `alert_channels` / `api_clients` /
  `topology_node_layout`；
- 运维面：`systemctl is-active`、`ss -tanp`/`-uanp`、`/proc/<pid>/fd` 逐 10 秒采样、`/etc/netpulse.env`；
- 读 V7 与上一版评估，逐项对齐口径。

**没有做的事**：没跑全量单测（只跑 `test_host_lock.ClientReuseTests` 1 条 + `test_collect_beat` 14 条），
没连任何设备，没下发任何命令，`ENFORCE_MODE` 全程 `off`，业务库**一行都没写**。

## 结论（正文见同目录评估文件）

1. **代码三天零产出**，完成度基本持平；唯一变化是本轮修掉一个 fd 泄漏（改 `host_lock.redis_client()` + 三个 unit 加 `LimitNOFILE`）。
2. **撤销上轮给二期的 +5**：其理由「常驻采集补齐了稳定轮次」被实测推翻——10-30 之后 1528 轮里 **1405 轮 77 台全失败**，只有 58 轮做到 77/77。
3. **§4.5 的判据第一次在真实长故障下成立**（正面）：58.8 小时零成功结算，`offline` 只造出 1 条（还在起点），台账量级不变。
4. **§27 是「有判据、没出口」**（负面）：`alert_digest` 近 400 次里 356 次 `no_channel` 且 `events=1`，那条就是 `collect_stalled`；`alert_channels` 0 行。**建一条真实通道是现在收益最小成本的动作。**
5. **人工侧完全停滞**：10-30 15:30 之后 `audit_logs` **0 条**，最近一次角色改动停在 10-28；`topology_node_layout` 0 行说明 §24.7 的人工校准闭环从未真走过一次。

## 三个坑（后来人必读）

1. **日期减法会骗人，统计量不会。** 第一版把故障时长算成 34.75 小时，是 1405 轮 × 150 秒 = 58.5 小时（与 59 个整点 `collect_stale` 桶互印）把它纠正过来的。**任何跨天时长都要用「轮数 × P」再核一遍。**
2. **`collect_stale` 每小时 77 条不等于去重坏了**：59 个桶 × 77 = 4543 条是窗口内的正确值；实测 `max(count group by switch_id, hour) = 1`。**先把桶数算出来再判断有没有重复写。**
3. **达梦保留字**：`rows` 不能当列别名（`[CODE:-2007]`），`counts_json` / `backup_at` / `reason` 这几列在本库不存在（实际是 `message` / `created_at` / 无）。**查库前先读 `models.py` 的列名，别凭印象。**

## 回写位置

- V7 §4.5 末尾新增「长时间全量采集故障下的实测留痕」框（判据成立的实测背书）；
- V7 §27.8 表格下新增「上表第一行是真发生过的」一段（有判据没出口的留痕）；
- V7 §11.1 新增 fd 上限与 Redis 客户端复用条（本轮修复的部署约束）；
- `CHANGELOG.md`：`2026-11-02 08:51:52`（修复）与 `2026-11-02 09:3x`（本轮评估）两条。

## 清理

本目录可随时删除：判据以 V7 与 `CHANGELOG.md` 为准。评估里的完成度百分比是判断，**不要当基线引用**。
