# `.26` `trap-target` 三段闭环与入册（2026-11-29）

## 目的与边界

补齐 `V200R010C00SPC600` 在 `trap-target` 指令包上的「下发 → 读回 → 撤销/恢复」证据。
`.26` 此前已进入 `snmp-link-trap` 白名单，但 2026-11-07 的单变量实验把 `target-host`
当作固定前置，未验证它的正向与撤销；两个包的证据不互推。

设备：`switch_id=111`、sysname `241.26|4#3F_ICN`、S5720-52P-LI-AC、
固件 `V200R010C00SPC600`。全程只操作 `snmp-agent target-host`，**未 save、未重启、未碰端口**。

## 真机结果

| 阶段 | 结果 |
|---|---|
| 写前基线 | 唯一目标 `192.127.32.11 / u1 / v3 / privacy`；running config SHA-256 `d9543045106b3c98e5f80b3e93579fde164304084a16d75a7f88d3f25660a09c` |
| 下发 | `snmp-agent target-host trap address udp-domain 192.127.32.20 params securityname u1 v3 privacy` 被接受 |
| 独立读回 | 新 SSH 会话读到 `.20` 与原 `.11` 同时存在；新增目标 `Type=trap / Version=v3 / Level=Privacy` 三项一致 |
| 撤销 | `undo snmp-agent target-host trap address udp-domain 192.127.32.20 params securityname u1` 生效 |
| 恢复复核 | `.20` 消失、`.11` 保留，running config SHA-256 逐字节回到 `d9543045106b3c98e5f80b3e93579fde164304084a16d75a7f88d3f25660a09c` |

正向与撤销成功时回显均为空，因此不拿空回显判定成败；每一步读回都换新 SSH 会话，
避免长输出与连续下发造成会话缓冲区错位。脚本持有 per-host Redis 锁并由独立线程续租，
每次写命令前检查续租失败标记；`finally` 在发现测试目标残留时会执行救援撤销。

完整机器可读结果见 `result.json`，不含 SNMP 认证/加密凭据。

## 结论与回写

- `V200R010C00SPC600` 加入 `config_pack.TRAP_TESTED_FIRMWARES`；该清单现 3 条、覆盖 5 台。
- `firmware_profiles.json` 的 R010 档案补入本次闭环证据；`verified_writes` 已含
  `target_host` / `undo_target_host`。
- 已回写 V7 §15.9.3、§21.6.5、§30.3、§30.20、§30.28，并记入 `CHANGELOG.md`。
- 本轮只证明 **target-host 配置闭环**，不证明 `.26` 会发出链路 trap，也不改变
  `snmp-link-trap` 的独立前置、撤销与读回门禁。

## 复现

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-29-trap-target-26/probe.py
```
