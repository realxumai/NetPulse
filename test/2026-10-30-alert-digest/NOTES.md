# 告警外发（10 分钟摘要 + 通用 Webhook）验收 — 2026-10-30

**结论已回写**：V7 §二十七（新增）、§1.6（LibreNMS ⑦ / SolarWinds ⑧ / Zabbix ④）、`CHANGELOG.md`。
**本目录可清理**：脚本只是一次验收，判据与设计在 V7。

## 目的

C 阶段的落地验证：通道的增删改查、试发、密文不回显、签名、去重，以及摘要真的挂在
`status_maintenance` 上跑。**不连任何交换机**，`ENFORCE_MODE=off` 全程不变。

## 做了什么

`smoke_alert_channels.py` 打**真的服务进程**（`127.0.0.1:8080`），并在本机起一个
临时 HTTP 接收端（`127.0.0.1:0`，随机端口）收试发请求，21 项判据：

- 登录（注意：`/api/v1/session` 回**裸 `{"token": ...}`**，不带 `code`/`data` 信封）；
- 列表 / 建通道：响应与列表**都不含** URL token、口令、HMAC 密钥，`url_host` 只到 `scheme://host:port`；
- 试发：接收端**真收到**，`sample=true`，`events` 里没有任何真实设备名，签名字节级验过；
- 负例：改 url → `400 immutable_field`、`u:p@host` → `400 url_userinfo`、
  覆盖 `X-NetPulse-Signature` → `400 header_reserved`、不存在的 id → `404`、未登录 → `401`；
- 审计：建 / 改 / 试发各一条，`detail` 里没有口令与密钥；
- 收尾删掉本脚本建的行（共享开发库里不留指向本机端口的死通道）。

另外用 `celery call netpulse.status_maintenance` 真投了一次任务，`task_runs` 里出现
`alert_digest skipped {"reason": "no_channel", "events": 1}`——摘要确实跑在滚动之后，
且「没有通道」与「没有事件」在 `task_runs` 上是两个 reason。

## 踩到的坑（已回写 V7）

1. **头名大小写**：`urllib.Request` 把 `X-NetPulse-Signature` 发成 `X-netpulse-signature`。
   发送侧是对的，我第一版接收端硬比字符串 → 读成 `None`。见 V7 §27.5 最后一条。
2. **「敏感项」不能拿通道名去断言**：第一版把随机后缀同时用在名字与 URL token 上，
   而名字本来就该回显 → 两条假失败。判据里 URL token 与名字后缀必须分开。
3. **`SNMP_COLLECT_ENABLED=0` 时不发「采集停摆」**：加这道门之前，一期默认（采集关着）
   的形态会每小时发一条假故障。已加门 + 载荷带 `summary.collect_enabled`，见 §27.3 第 3 条。

## 复跑

```bash
sudo systemctl restart netpulse-api      # 改了后端代码才需要
NP_PW=admin backend/.venv/bin/python test/2026-10-30-alert-digest/smoke_alert_channels.py
```

凭据默认 `admin / admin`（本机开发库现状），用 `NP_USER` / `NP_PW` 覆盖。
**不要**把账号写进脚本默认值以外的任何地方。
