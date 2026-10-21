# 2026-10-19 旁路列一轮只读

- 目的：产品路径自己 walk 接口、ARP、LLDP、PVID，并用一轮真机只读核对落库。随后重探 4 台 `mac_source`，再对一台做 egress 定点 GET。
- 设备：在册华为，只读。不写配置，不 `save`，不启 beat，不改 `COLLECT_REPLICAS`。
- 排除写操作的设备：`switches.id=3172`。定点 GET 也不用 `id=111`。
- 是否已回写 V7：跑完再定。本文件先记下命令与边界。

## 结果（2026-10-19）

- A 已执行，约 10 分钟，`reason=dispatched`。77 台里成功 71、失败 6。成功台的 `last_collect_time` 已刷新，失败台仍为空。台账 837 行。告警 893 条：`mac_flap` 781、`unauthorized` 56、`skipped_protected` 55、`multi_port_same_switch` 1。当时库里没有端口角色，上联口也是非 uplink，同一 MAC 出现在两台交换机上就记成 `mac_flap`。新建端口 2301，角色全部是 `unknown`。`block_records` 仍是 0。旁路列没有跳过。
- 失败 6 台：`2612`、`2797` 当时失败，事后按原 `mac_source=snmp_l2mam` 重读分别得到 354 与 279 行，约 1.6–1.8 秒。本轮没有把这两台写入台账。`2877`、`2882`、`2885`、`2891` 的失败原因是 `bridge_port_unmapped`：库内 `mac_source=snmp`，Q-BRIDGE 空表之后走到标准桥表，桥端口 24 或 25 不在 `dot1dBasePortIfIndex` 里，整台按失败处理，没有当成空表。
- B 已执行。四台都改成 `snmp_l2mam`，固件仍是 `V200R021C01SPC200`。探测停在私有表，没有开 SSH。
- C 已执行。设备 `319`（`241.21|4#1F_LT`，`V100R006C05`），VLAN 1，OID `1.3.6.1.2.1.17.7.1.4.2.1.4.0.1`，hex `000060000000000000`。同台 PVID 与 `dot1dBasePortIfIndex` 都是 18 行且 `completed=true`。这一叶是 `dot1qVlanCurrentEgressPorts`。V7 §5.5 写的预检叶是 `dot1qVlanStaticEgressPorts`，所以这份样本不把跨交换机预检改成 `pass`。
- 是否已回写 V7：采集轮本身没有推翻既有条款。链路类型这一条已回写，见下节。

## 待修正：凭空写成的 access（2026-10-19）

界面「链路」是 `switch_ports.link_type`，对应华为 `port link-type`。本轮没有读这条命令。模型和建表语句把缺省值写成 `access`，新建的 2301 个端口全部落成 access，PVID 再写入 `access_vlan`。

`switches.id=111`（`192.127.241.26`，`241.26|4#3F_ICN`）的 `GigabitEthernet0/0/8`（ifIndex 12）与 `GigabitEthernet0/0/52`（ifIndex 56）在 `test/2026-10-17-port-ge09/dot26_running_config_1546.txt` 里是 `port link-type trunk`。库里这两口仍是 `link_type=access`、`access_vlan=1`、`native_vlan` 为空。

后续要单独修正这批行。本轮不改已有数据。从记下这一条起，新建端口的 `link_type` / `access_vlan` / `native_vlan` 保持空，不再用默认 access 或 PVID 填上。已有行在修正前保持原值，下一轮采集也不要用 PVID 覆盖或清空。

## 命令

在 `backend/` 下：

```
.\.venv\Scripts\python.exe -X utf8 ..\test\2026-10-19-side-round\run_a.py
.\.venv\Scripts\python.exe -X utf8 ..\test\2026-10-19-side-round\run_b.py
.\.venv\Scripts\python.exe -X utf8 ..\test\2026-10-19-side-round\run_c.py
```

A 会向全网发 SNMP GETBULK。B 对 `2877`、`2882`、`2885`、`2891` 做探测，SNMP 读不到时会开一次 SSH，只跑 `display mac-address`。C 只 GET 一个 VLAN 的 `dot1qVlanCurrentEgressPorts`，并 walk 同台的 PVID 与 `dot1dBasePortIfIndex`。
