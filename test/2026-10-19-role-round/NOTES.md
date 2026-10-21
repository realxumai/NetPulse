# 2026-10-19 角色标完后的一轮只读采集

- 目的：端口角色基本标完之后，跑一轮 SNMP 只读采集并结算。
- 不做：不注册 beat，不改 `COLLECT_REPLICAS`，不开 SSH，不写交换机配置，不改端口角色。
- 阻断判定只记 `enforce_held`，不下发。
- 摘要：`round.json` 是第一次，71 台因 `PortState` 缺 `port_name` 失败。`round-2.json` 是补上之后的重跑。都不含凭据。

## 结果

- 重跑：77 台里成功 76，失败 1（`2889`，`partial_walk`，残表不结算）。
- 已有端口的角色和链路类型计数没有变。`block_records` 仍是 0。
- 新告警里 `mac_flap` 631、`unauthorized` 237、`uplink_only` 15、`skipped_protected` 97。判定出的阻断没有下发。
- 命令：在 `backend/` 下执行 `.\\.venv\\Scripts\\python.exe -X utf8 ..\\test\\2026-10-19-role-round\\run_round.py`
