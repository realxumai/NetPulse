# 2026-10-17 搬到可连交换机之后的采集计划

- 日期：2026-10-17。状态：**未执行**。本机当时连不上交换机，也连不上达梦（`CODE:-70028`）。
- 目的：只补还缺的实测。已落盘的读侧不再采。
- 设备：全网华为只读；写动作禁止 `switches.id=3172`（`.27` / sysname `test` / V200R022C00SPC500）。
- 是否已回写 V7：否。执行出结论后再回写。

## 不要做

- 不再采 Q-BRIDGE 是否有行、私有 FDB、BRIDGE 兜底、11 个过门槛固件的 `display mac-address`、全网 ARP / ifName / LLDP 远端。
- 并发保持 3。不要调到 12。10-16 实测 3→12 墙钟只快 1.58 倍，逐台 P95 会被抬高。
- 不打开 `SNMP_COLLECT_ENABLED`，不写 `netpulse:COLLECT_REPLICAS`。第三批 `Load` 单独不算建议副本数。
- 不在 3172 上写配置，也不再拔它的线等 INFORM。2026-10-16 物理插拔 6 次、PHY 已确认变化，`Inform-PDU sent` 仍为 0。
- 不改 SNMP 用户去试 AES-192/256。不用 `port-isolate enable` 代替 `isolate_vlan`。不在 V600 上 trunk apply。不 walk `dot1qVlanCurrentEgressPorts`。
- 不保存。写动作前后比 running-config 的 sha256。连上先对 sysname。用 `switches.id` 定位，不用 `ssh_profile_id`。
- 社区和口令不写进本目录。MAC 不脱敏。

## 第一档：只读

1. **第三批 Load，约 45–75 分钟。** 复用 `test/2026-10-14-a-class-test-plan/a4_fleet_p95.py`，不要改它的列和超时。
   - `NETPULSE_A4_REPEATS=20`
   - `NETPULSE_A4_CONCURRENCY=3`
   - `NETPULSE_A4_IFLASTCHANGE=1`
   - GETBULK，`snmp_timeout=8`，`snmp_retries=1`
   - 先做可达性探针。不可达的不要算进 P95。
   - P95 用 nearest-rank `ceil(0.95·n)`。慢台 = 该台 P95 > 2 × 本批全网 P95 中位数。`completed=false` 的轮作废。
   - 记下 `Load=ΣP95/60`、`W_rec=max(1, ceil(Load/0.7))`、慢台台数、作废轮数，并与 19.020、10.034 并排。三批齐了才取中位数。当天不改向导。

2. **`ifLastChange` 的 tick，一轮。** 上一支脚本只落秒数。另存整数，格式与 `collect_raw_varbinds` 的 lossless 相同：
   - `1.3.6.1.2.1.2.2.1.9`
   - `sysUpTime.0` = `1.3.6.1.2.1.1.3.0`
   - `0` 是合法值，表示该口自 NMS 子系统上次初始化后没变过。

3. **出端口位图，一台、一次 GET。** 不要选 111。对一个已知存在的 VLAN 定点 GET `dot1qVlanCurrentEgressPorts`，保存 PortList 的 `hex`。禁止 walk 整列。

4. **PVID 与 `dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）放进同一份原文。** 不要把桥端口号当 ifIndex。

## 第二档：写

只在新的干净设备上。`id` 不是 3172，sysname 与库一致，实验口管理 up、物理 down、下面没有终端。固件不是 `V200R022C00SPC500` 就不要发，草稿里 `sendable=false`。

命令只用 `backend/netpulse/enforce_draft.py`：

1. `interface <port>` + `shutdown`。有 `Error:` 即失败。`already been shutdown` 不是首次成功。
2. 配置里出现独立一行 ` shutdown`，`display interface brief` 的 PHY 为 `*down`。
3. 再发一次，期望幂等回显。
4. 接口视图里 `undo shutdown`。读回与基线一致，哈希回到起点。
5. 不 `save`。误入 reboot 提问时，第一问答 `N`。

哈希清不掉就停止后续所有写动作。本档不做隔离命令试探、trunk、Trap destination、SNMP SET。

## 第三档：第二台可写设备才做

1. 先看默认路由的出接口。实验口不能是这条出接口。
2. `snmp-agent target-host inform`，`params securityname <user> v3 privacy`。不保存。
3. 接收端不传 `securityEngineId`。
4. 拔线前后都读 PHY。同时看 `display snmp-agent inform` 的 sent、本机抓包、接收记录。sent 仍是 0 就停。
5. `undo` 截断到用户名，读回为空，哈希回到基线。

## 数据回来之后才改产品

- 三批 `Load` 的中位数，以及 min / 中位 / max，再改向导。测量当天不改副本数。
- 用 tick 把 `if_change.py` 接进采集。`0` 不是失败。
- 没有 PortList 样本之前，跨交换机预检保持 `unknown`。
- 有成对的 PVID 和桥端口映射之后，trunk 写 `native_vlan`，其余写 `access_vlan`。
- 新回显和草稿不一致时，先改草稿和测试。
