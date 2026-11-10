# §30.11 能力自检「配置证据时刻」修正（2026-11-09）

## 用户报的现象

「配置备份」页一键备份结束提示 **2 个更新、其他没变动**，但「设备能力自检」页把这些
配置没变的台判成 **「超龄，能力读数不可当真」**。

## 真库复现（只读，未连设备）

| 项 | 数 |
| --- | --- |
| 在册 / 备份行 | 77 / 85（本次一键备份新增 2 行，与「2 个更新」吻合） |
| 最新备份行 > 7 天 | 74 台（多数 21.1 天，10-19 那批） |
| 近 1 天成功核对过 | 75 台（0.01 天前，就是刚跑的一键备份） |
| **旧版本行很旧、但刚核对过** | **72 台** ← 投诉对象 |

两条链各自都对：

- `services.store_config_backup()` 按 checksum 判重，**内容没变不插新行** ⇒
  `config_backups.created_at` 是「这份文本第一次入库」的**版本时间**；
- `services.backup_switch_config()` 成功读到设备配置后**无条件**写
  `switches.last_backup_time`（`stored=False` 也写）⇒ 这是**核实时刻**，
  那一刻证明旧文本与设备此刻逐字一致。

能力端点此前只读 `backup.created_at` 判 `BACKUP_STALE_DAYS`，
把「版本行老」错当成「读数不可信」。**不是阈值不对，是量错了对象。**

## 采用的方案

判据 `switch_capability.config_evidence()`：**证据时刻 = max(版本时间, 核实时刻)**。

- 核实时刻不早于版本时间才作数（更早的核实证明不了后来的备份行）；
- 无备份行 ⇒ `evidence_at = None`，整行 `no_backup`，不拿核实时刻冒充文本；
- 读失败 / 一键备份跳过的台事务回滚、核实时刻不动 ⇒ 证据自然变旧，超时照常红显；
- 核实时刻若是未来时间，判定前 clamp 到 `now`，返回原值。

明确**不做**：不改 `backup_at`（伪造版本）、不给「未变」补新备份行（把版本库灌成
访问日志、污染 lost/never 历史归因）、不新建表或列（`switches.last_backup_time`
本来就是核实时刻，只是读的时候没用上）。

逐行新增 `verified_at / evidence_at / evidence_age_days / unchanged_verified`；
`backup_stale` 语义由「备份行超龄」改为「配置证据超龄」（沿用 key 名）。

## 验收结果

**真库只读**（`real_db_check.py`，生产同款 app + 真达梦库 + 临时会话，GET 一次端点）：

| 口径 | 超龄/缺失 |
| --- | --- |
| 旧（只看版本时间） | 74 |
| 新（配置证据时刻） | **2** |

73 台「版本旧但刚核对过」，72 台被纠正；剩下 2 台确实 12.1 / 21.1 天没核对过
（版本时间与核实时刻相同且都旧），**仍照常红显**——没被洗白。抽查行
`backup_at=2026-10-19T02:33:22Z`、`verified_at=evidence_at=2026-11-09T03:29:41Z`，
版本时间没有被改写。8 条断言全过。

**前端真挂载**（`render.mjs`，jsdom + 仓库自带 Vue/Element Plus，15 条全过）：
能力页无渲染期异常；汇总条「证据超龄/缺失」；「不可当真」不再出现；
列头「配置版本 / 核实」；刚核对过的台显示绿字「内容未变 · … 已核对」；
仍超龄的台显示「距上次核对 21.1 天，读数带时效」；抽屉首段说清
「已与设备核对一致，版本时间因此不变」。

**全量回归**：`scripts/run-regression.sh be` → 1409 OK / 0 FAIL
（14 条因周期采集同库批量写按惯例 skip）。过程中 `test_frontend_b4.py` 的
`fmtTime(scope.row.` 计数 ratchet 由 9 更新到 10（新增的核实时刻列），
并补了「必须走 fmtTime」的显式断言。

## 重启窗口的兼容

前端静态文件是服务**直接读磁盘**（F5 即生效），后端端点要重启 API 才生效。
重启前的旧响应不带 `evidence_age_days`，模板对天数用 `v-if != null` 包了一层，
并留了 `&nbsp;` 占位（Vue 会 trim 普通前导空格），避免印出 `undefined 天`
或「核对21.1 天」这种连字。

**本次 `systemctl restart netpulse-api` 连试两次均 `Connection timed out`**
（沙箱已知限制，进程仍是 11:03:00 那个），需要**在宿主机执行**：

```
systemctl restart netpulse-api
```

重启后再打开「设备能力自检」，超龄/缺失应从 74 降到 2。前端改动无需重启。

## 文件

- `real_db_check.py` — 真库只读验收（不连设备、不写库）
- `render.mjs` — jsdom + 真 Vue 挂载，合成两行数据验文案与抽屉
- 判据与回归钉子见 `backend/netpulse/switch_capability.py`、
  `backend/netpulse/httpapi_protected.py`、`backend/tests/test_switch_capability.py`、
  `backend/tests/test_backup_batch.py`；设计见 V7 §30.11。
