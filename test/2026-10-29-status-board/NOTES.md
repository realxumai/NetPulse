# 2026-10-29 设备状态看板 P0：负载 OID 与 ICMP 通道

对应 V7 §15.11.1 / §15.11.2 / §26.9 阶段 P0。**本轮只做 P0**（OID 可核 + ICMP 自检 + 门控/负载两个模块 + 单测），
P1 之后的表、门控接线、接口与页面不在本目录。

## 验证目的

1. `hwEntityCpuUsage` / `hwEntityMemUsage` 两个叶子**能不能从 `vendor/mibs` 的原文解出来**；
2. 解出来的数字在真机上**读得到、读得对**（与 `display cpu-usage` / `display memory-usage` 同量级）；
3. 本机 ICMP 自检四项**能不能过**（只走 `/usr/bin/ping`，不改 sysctl、不 `setcap`）。

## 结论

### 1. 原文与 OID（已完成）

- `vendor/mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB`（华为原文 V3.84，2022-11-24，291,707 字节 / 8069 行，
  sha256 `ebadc333257701692bfc1b956bf3202c3e921065eb365278b7b5f166b9ef270e`）。
- `hwEntityCpuUsage` = `1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5`（原文第 904 行）；
  `hwEntityMemUsage` = `…1.1.7`（第 924 行）；两者 `Integer32 (0..100)`、`read-only`。
- `hwEntityStateEntry` 的 INDEX 是 `entPhysicalIndex`（**单段**）。
- **解析器自身的缺陷已修**：该文件的 `MODULE-IDENTITY`（第 35 行）与 `::= { hwDatacomm 31 }`（第 522 行）
  相隔 487 行，超出 `resolve_oids.py` 原先 400 行的回溯窗口，导致 `hwEntity*` 一个都解不出。
  改为 `LOOKBACK_LINES = 4000`；实测只多解出 2 个定义、既有解析结果一条没变。

### 2. 真机对拍（已完成，三台三种固件）

| `switches.id` | 设备 | 固件 | 树 | SNMP CPU/内存 | CLI |
|---|---|---|---|---|---|
| 3172 | S5735S-S48T4X-A（FutureMatrix） | V200R024C00SPC500 | 56813 | 7 / 13 | `7%` / `13%` |
| 2612 | S5735S-L24P4S-A2（FutureMatrix） | V200R021C10SPC600 | 56813 | 6 / 49 | `6%` / `50%` |
| 111 | S5720-52P-LI-AC（华为） | V200R010C00SPC600 | 2011 | 14 / 21 | `14%` / `21%` |

CLI 侧纪律：只对 `switches.id` 精确指定的设备，连上先比 `base_prompt` 与 `sysname`，
只跑两条 `display`，用完断开，**全程不 save**。

### 3. 真机推翻的三个预设（都已落进代码与 V7）

- **负载不在 chassis 行**：`entPhysicalClass=3` 的 chassis 行回 `0/0`，真正有读数的是
  `entPhysicalClass=9` 的板卡行（S5735S 上是 `MPU Board 0`，实体号 `67108873`）。
  照 chassis 取会得到「满负载的交换机显示 0%」。
- **0 的含义是「这一行不适用」**（MIB 原文只说「该实体的 CPU 使用率」，电源/风扇/端口没有 CPU）。
  所以 `pick_entity_row` 把「CPU 与内存全 0」的行排除在候选之外。
- **框式机没有「整机」这一行**：S12700E-4（`id=818`）上 LPU 1/2、MPU 5/6、SFU 7/8 六块板各回各的负载，
  返回 `None`（界面显示「未采到」），不挑其中一块冒充整机。
- **54/77 台不在 2011 树下**：全网 77 台逐台按两棵树各探一次 → **23 台 2011 / 54 台 56813 / 0 台两棵都没有**。
  56813 是 FutureMatrix（华为智选）自有企业号，没有公开 MIB，两条叶子登记进
  `check_oid_sources.KNOWN_UNDOCUMENTED`，依据是实测（上表 + 全网扫描），与 FDB 那两列同一处理。

### 4. ICMP 自检四项（本机，普通用户）

| 项 | 结果 |
|---|---|
| ① `/usr/bin/ping` 存在可执行 | `ok` |
| ② `getcap` 看到 `cap_net_raw` | `cap_net_raw`（未 setuid） |
| ③ 回环 ping | `ok` |
| ④ **对在册交换机 ping** | `ok (192.127.241.50)` |

→ `enabled=True`。

**踩到一个 locale 坑**：本机 `LANG=zh_CN.utf8`，iputils 的 ping 把回显本地化成
`时间=1.47 毫秒`，`time=…ms` 正则一条也匹配不上——**退出码照样是 0**，结果就是
「ping 通但 rtt 永远为空」，与「设备不回 rtt」分不开。修法是子进程环境固定
`LC_ALL=C` / `LANG=C`，**不是**把正则改成兼容多语言。

## 复现

```bash
cd /opt/test/NetPulse
SNMP_PROBE_ENABLED=0 backend/.venv/bin/python -X utf8 test/2026-10-29-status-board/p0_verify.py
SNMP_PROBE_ENABLED=0 backend/.venv/bin/python -X utf8 test/2026-10-29-status-board/cli_load_check.py 3172 2612 111
cd backend && SNMP_PROBE_ENABLED=0 .venv/bin/python -X utf8 -m unittest tests.test_status_probe tests.test_oid_sources
```

## 是否已回写 V7

已回写：§15.11.1（三步结果 + 五条实测更正）、§15.11.2（自检四项结果 + locale 坑）。
`CHANGELOG.md` 同日条目已记。

## 未做 / 待办

- `LOAD_POLL_ENABLED` 仍默认 **0**：本节证明的是「这两个数字能用」，**接采集在 P4**。
- `read_load` 的 `chassis_index` 参数目前没有调用方传值（ENTITY-MIB 侧的 chassis 判定在 P4 接）。
- 生产 :8080 跑的还是旧代码，P6 统一重启。

## P1 追加（2026-10-29 下午）

`apply_016.py` 把 `sql/dm8/016_switch_status.sql` 在开发库 dm8-NetPulse 上执行通过
（`user_tables` 2 张、`switches` 新列 3 个）。**两个执行器层面的坑，都留在脚本里**：

1. **方言要先 import**：`netpulse.dm_dialect` 不 import，`create_engine` 直接
   `NoSuchModuleError: sqlalchemy.dialects:dm.dmPython`。
2. **`text()` 会把注释里的 `:00`（「5m 对齐到 :00/:05/:10」）当绑定参数**，报
   `A value is required for bind parameter '00'`。DDL 执行一律走
   `conn.exec_driver_sql()`，不要走 `text()`。

幂等性：脚本重跑安全——已存在的对象按「已存在」跳过继续。**但残留的测试交换机
不在 `test_dm._wipe` 的 IP_RANGE 里时会卡住后续清理**（DELETE credential_profiles
撞 RESTRICT），本次手工删过一台 `10.255.77.201`；教训是 DM 往返测试的设备 IP
必须落在夹具的清理范围内。
