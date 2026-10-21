# 2026-10-19 配置只读与链路修正

- 目的：每台读一次 `display current-configuration`，存配置备份，并用同一份原文修正 `link_type` / `access_vlan` / `allowed_vlans`。
- 设备：在册华为，只读。不进 `system-view`，不 `save`，不改 `role`，不启 beat。
- 原文不落在这个目录。摘要在 `fleet.json`，不含配置正文。
- 是否已回写 V7：是。§5.1、§7.4 后与 §十八。

## 结果（2026-10-19）

- 77 台全部读完。摘要在 `fleet.json`，不含配置正文。
- 第一次 `319`、`820`、`822`（固件 `V100R006C05`）报 `no_sysname`。这三台的 `sysname` 和 `interface` 行前面有一个空格，V200 是顶格。放宽前导空格后 `retry_three.py` 补读成功。
- 备份 77 份。端口：`access` 1273、`trunk` 171、未写明 857。`id=111` 的 `GigabitEthernet0/0/8` 与 `GigabitEthernet0/0/52` 是 trunk，`access_vlan` 为空；`GigabitEthernet0/0/17` 未写明。
- `2612`、`2797`、`2877`、`2882`、`2885`、`2891` 没有端口行，只存了备份。`role` 没有改。

## 命令

在 `backend/` 下：

```
.\.venv\Scripts\python.exe -X utf8 ..\test\2026-10-19-config-backup\run_fleet.py
```
