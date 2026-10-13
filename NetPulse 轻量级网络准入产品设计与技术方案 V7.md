# NetPulse 轻量级网络准入产品设计与技术方案 V7

> 本文档在冻结的 V6 上改采集与下发的实现来源。V6 已闭合的护栏、结算、容量公式和数据模型继续有效。V7 改两件事：一是交换机 CLI、标准 MIB、任务队列若已有可引用的成熟实现，就引用该实现，不自写协议栈；二是把交换机凭证从「登记时逐台填」改成「档案预设 + 按设备引用」（§7.6），实现来源与取舍见 §1.6。

编号说明：`P0-1~P0-4`/`P1-1~P1-7`（V3 审计）、`V4-P0-x`/`V4-P1-x`/`V4-P2-x`（V4 审计）含义不变且均已闭合。V5 审计使用 `V5-P0-x`/`V5-P1-x`/`V5-P2-x`。V6 使用 `V6-P0-x`/`V6-P1-x`/`V6-P2-x`。已分配到 `V6-P0-4`、`V6-P1-12`、`V6-P2-6`，不要复用，也不要另起一套。V7 不新开审计编号。

---

## 一、 V5 → V6 修订摘要

### 1.1 阻断级问题（V5-P0）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P0-1 | §7.5 对已存在的列 `ADD COLUMN`，DDL 直接执行失败 | 外键先 `DROP CONSTRAINT` 再重建。`is_active` 只在 §7.4 添加一次，§7.5 不得再 `ADD COLUMN`（V6-P0-3） |
| V5-P0-2 | §7.2 标题 20 张实际 21 张且漏 `role_permissions`（实为 22 张）；§1.2 称"补齐全部 DDL"但仅给了 10 张 | 现行 **25** 张，空库只执行 §7.4 的全量 `CREATE`。不再用「未给出 DDL 则沿用 V5」建库 |
| V5-P0-3 | 并发度表只预算 MAC 表轮询，漏掉 V5 自己新增的通道三（每台每轮一次 SSH/SNMP） | K 按 §2.2 分项相加。禁止未推导的常数 `1.2`，也禁止把 CLI 回退写成 `K=2.2`（V6-P0-1） |
| V5-P0-4 | `miss_rounds` 未规定"采集失败不递增"，熔断/超时/队列丢弃同样误判离线 | 仅成功采集后结算，且只动 `current_switch_id` 为本机的行；阈值大于 MAC 老化时间（V6-P0-2） |

### 1.2 高风险问题（V5-P1）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P1-1 | 通道三"天然覆盖所有纳管网段"过度声明 | §4.4 明确纯 L2 接入交换机无 SVI、ARP 表为空，IP 需从有 SVI 的 L3 设备反查 |
| V5-P1-2 | 幂等键按 token 维度唯一，Token 轮换会导致重复写入 | 改为 `(client_id, idem_key)`。`client_id` 取自 Token 所属 `api_clients`，不取自请求体（V6-P1-2） |
| V5-P1-3 | §15.2"按全网规模测"在 PoC 阶段不可执行 | 新增**负载仿真验证**独立项（模拟设备 + 延迟注入），与真机解析验证分离 |
| V5-P1-4 | `isolate_vlan_id` 一列三义 | 拆为 `isolate_vlan_id` + `precheck_status` + `precheck_time` |
| V5-P1-5 | `switches.is_active` 未进 ORM，模型与 DDL 再次漂移 | §7.3 补出完整 `SwitchModel`，并声明"§7.3 为权威模型，§7.4/7.5 DDL 与之一致" |
| V5-P1-6 | 达梦按字节计长，中文字段静默截断 | 现行方案是实例参数 `LENGTH_IN_CHAR=1`（按字符），不是把模型长度乘 3。超长不得假设为静默截断（V6-P1-6） |
| V5-P1-7 | `binding_violation` 事件类型未定义 | §7.3 补出 `detection_events.event_type` 完整枚举 |

### 1.3 中等问题（V5-P2）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P2-1 | 阈值覆盖示例无意义（话机/AP 口本就永不阻断） | 明确 `suspect_cascade` 作用域**仅 `role=user`**；示例改为办公区用户口 |
| V5-P2-2 | "阻断下发 5–15s"未计 per-host 锁 | 阻断等待锁释放。不取消正在运行的 SSH。对外不承诺固定 5–15s（V6-P1-1） |
| V5-P2-3 | 未定义并发写入同一幂等键的竞态 | 只有插入成功的一方执行。冲突且响应未回填时返回 `409`，不把空 body 当作首次结果（V6-P1-2） |
| V5-P2-4 | DM8 分页建议属未落地建议 | 改为 ORM 层限制 offset 深度，深翻页改 keyset 分页 |
| V5-P2-5 | P0 验证 1–2 周跑 6 项偏乐观 | 明确 go/no-go 门槛**仅 §15.1 与 §15.2**，其余可延后 |

### 1.4 初稿审计修订（V6-P0 / V6-P1 / V6-P2）

§1.1–§1.3 是相对 V5 的修订意图。按该初稿再审计后，下列条款改为正文中的写法。冲突时以正文为准。

| 编号 | 问题 | 现行条款 |
|---|---|---|
| V6-P0-1 | `K=1.2` 与分项加总不符；「合并为一次 SSH」与 `K=2.2` 并存；「退回 SNMP」仍沿用 `T=4s` | §2.2、§2.3、§10.2 |
| V6-P0-2 | 每台交换机成功采集都给「表里没有的 MAC」加 `miss_rounds`，多交换机一轮就会把在线终端判离线；该列没有 DDL | §4.5、§7.3、§7.4 |
| V6-P0-3 | §7.4 与 §7.5 各 `ADD COLUMN is_active` 一次，脚本不能整段执行；未给 DDL 的表被写成沿用 V4，从而丢掉 V5 的 `miss_rounds` | §7.2、§7.4、§7.5 |
| V6-P1-1 | 5–15s 建立在 Celery 抢占 Netmiko 之上，运行时做不到；锁没有租约 | §2.4、§10.1 |
| V6-P1-2 | `client_name` 可被同名系统串单，也未规定取自 Token；`in_progress` 会被当成空的首次响应 | §7.3、§8.1、§8.2 |
| V6-P1-3 | 预检拆列时丢掉了「VLAN 存在、上行 trunk 已放行」；过期阈值和策略优先级都没有 | §5.2、§5.5 |
| V6-P1-4 | trunk 改 access 后快照无法还原；解除阻断不要求存在未释放记录；`suspect_cascade` 只置位不清 | §5.4、§5.6、§8.6、§九 |
| V6-P1-5 | 多台 L3 命中同一 MAC、IP-MAC 冲突、SNMP VLAN context 都没有规则 | §4.4、§15.7 |
| V6-P1-6 | 3 倍放大没有进入权威模型；达梦是否按字节计长取决于 `LENGTH_IN_CHAR`；软删除没有进入调度 | §7.5、§10.1、§17.2 |
| V6-P1-7 | 固定 3 轮短于常见 300s MAC 老化，静默终端会抖动 | §4.5 |
| V6-P1-8 | 每小时 12 万次 upsert 被写成 12 万行 | §十四 |
| V6-P2-1 | 超过 200 台「另行评估」，容量表却给出 500 台建议值；20 台与 50 台同 P 同 S，延迟承诺却不同 | §2.3、§10.2 |
| V6-P2-2 | 发现延迟把 `P` 与 `S` 相加 | §2.1 |
| V6-P2-3 | 示例时间戳 `1789012345` 不是文中写的 `2026-09-10T13:12:25Z` | §8.5 |
| V6-P2-4 | `users.role` 与 RBAC 两套权限并存 | §8.1 |
| V6-P2-5 | 幂等记录 7 天后可重放；时间窗内没有 nonce | §8.1、§8.2 |
| V6-P2-6 | 时序图在策略判断前投递阻断，并把 ARP 同时画进 SSH 与 SNMP | §6.1 |

### 1.5 复审修订

§1.4 落盘后再审，下面几条仍会在开启阻断后误动作，或写了规则却没有可执行的数据。

| 编号 | 问题 | 现行条款 |
|---|---|---|
| V6-P0-4 | 单台采集一返回就投递阻断，本轮另一台交换机上的同一 MAC 来不及合并；时序图仍把 `miss_rounds` 画在单台成功分支里 | §4.5、§6.1、§6.2 |
| V6-P1-9 | 锁租约 30 秒，会话仍在跑时锁会过期，第二路 SSH 可以进来；按 IP 哈希到固定队列后，热分片使 `S = N×T×K/W` 不再成立 | §2.4、§3.1、§10.1 |
| V6-P1-10 | 「同一范围只一条启用策略」靠应用层检查，数据库里多个 NULL 互不冲突；把 global 策略「对该端口降级」没有落点 | §5.2、§5.7、§7.3 |
| V6-P1-11 | Trap 的 60 秒最小间隔会把周期轮询推迟，`P=60s` 的承诺不成立；Trap 成功若也对缺席 MAC 加一轮，离线会快于老化时间 | §3.3、§4.5 |
| V6-P1-12 | 「接入 VLAN 的网关」和「上联 trunk」没有可查询的定义；`ip_mac_conflict` 未声明不阻断；CLI 失败仍可能留下未释放的阻断记录 | §4.4、§5.5、§5.6、§6.2、§6.3 |

### 1.6 开源实现复用（V7）

功能点若在下列项目里已有可运行的模块，实现时引用该模块，或按其公开的 MIB 叶名与 CLI 序列改写成 Python。不从零写 SNMP 编解码、SSH 驱动或任务代理。

| 项目 | 许可与现状 | 直接依赖 | 只借用语义，不拷贝源码 |
|---|---|---|---|
| PySNMP（lextudio） | 库，锁定版本后依赖 | SNMP GET/WALK、Trap 接收 | — |
| Netmiko | 库，锁定版本后依赖 | `ConnectHandler`、`device_type`、分页与配置视图 | 不调用 `save_config()` |
| Celery + Redis | 库，锁定版本后依赖 | `collect` / `enforce` 队列、beat | 不用 `revoke` 去拆正在跑的 SSH |
| Netdisco 与 `SNMP::Info` | Netdisco 为 BSD-3-Clause；`SNMP::Info` 为可商用的 BSD 风格许可 | 不把 Perl 进程嵌进运行时 | MAC、ARP、LLDP、ifIndex 的叶名与方法语义 |
| netdisco-mibs | 仓库供 Netdisco 以外使用；厂商 MIB 正文仍归厂商 | 只带 PoC 证明需要的 MIB 文件，保留原文版权头 | 不把整库打进镜像。**`huawei/huawei-l2mam-mib.mib` 就是解华为 FDB 索引布局的依据，见 §4.3.1** |
| PacketFence | GPL-2.0。拷贝 `lib/pf/Switch/*.pm` 会使衍生代码承担 GPL 义务 | 不作为 Python 进程的依赖，不把 `.pm` 放进本仓库 | `_getMacAtIfIndex`、`parseTrap`、`_setVlan` 的行为，用 Python 重写 |
| FreeNAC | 2009 年起维护模式，面向思科 VMPS | 不依赖、不拷贝 | 不采用。发现与 VLAN 改写已由 Netdisco / PacketFence 覆盖 |
| ntc-templates（TextFSM） | Apache-2.0，锁定版本后依赖 | 只解析华为 VRP 的 CLI 回退文本 | 不用于华为以外的设备，也不用于海康摄像头 |
| Oxidized | Apache-2.0，Ruby 进程 | 不嵌进运行时。§2.5 已引用它的工时算法 | 凭证预设的**分层优先级**：全局 `vars:` → model/group `vars` → 每节点 `vars_map`，后者由 source 的一列映射而来；source 文件可用 GPG 加密（`gpg: true`）。见 §7.6 |
| NetBox | Apache-2.0，Django 应用 | 不作依赖，本方案不用它的 ORM 或插件体系 | **反面参照**：核心不存设备凭证，`netbox.netbox.netbox_device` 模块没有任何用户名/口令参数，凭证要靠 `netbox-plugin-ansible` 之类的插件或外部 inventory。因此不能照它做成「设备上不带凭证」 |
| ntopng | GPL-3.0。**不作依赖、不拷贝源码**，与 PacketFence 同样处理 | — | 每台设备各自保存一份 SNMP 读/写 community 与 v3 九字段，另有 Preferences 里的默认 community 用于预填；CSV/JSON 按固定列序批量导入。批量登记的列序可参照；「逐台各存一份」不采用，见 §7.6 |
| LibreNMS | GPL-3.0。**不作依赖、不拷贝源码**，与 PacketFence 同样处理 | — | `devices.features` 一列存设备已启用的软件特性，由 OS discovery **一次性写入**，不是每轮重算；discovery YAML 用 `sysObjectID` / `sysDescr` 匹配到 OS 模板后写入 `features`、`version`、`hardware`、`serial`。「能力探测结论落库、采集路径按该列分叉」这个做法**采用**，见 §4.3.1 的 `mac_source`（`unknown` / `snmp` / `snmp_l2mam` / `cli` 四级，探测一次写 `devices.features` 式的单列，K_i 只看派生位 `mac_via_snmp`）。不采用它的轮询框架与告警体系 |

自写范围只留这些项目没有、或与本方案冲突的部分：`miss_rounds` 结算、端口角色护栏、`suspect_cascade`、`scope_key`、阻断前快照、误判抑制、对外幂等，**凭证档案的引用与解析语义**（§7.6），**MAC 采集路径的按型号分叉与能力探测**（§4.3），以及 §二十一 的上联 trunk 追加。Netdisco 只发现链路，不改配置；没有可整段搬进来的「沿上联给每个 trunk 追加一个 VLAN」模块。这些不从 PacketFence 的 RADIUS、802.1X 或 captive portal 搬过来。

依赖按锁定版本落盘，不把第三方源码拆进仓库，也不放虚拟环境。直接依赖写在 `backend/requirements.txt`：`fastapi==0.143.0`、`uvicorn==0.54.0`、`sqlalchemy==2.1.4`、`pysnmp==7.1.30`、`netmiko==4.8.0`、**`paramiko==3.5.1`**、`ntc-templates==9.3.0`、`celery[redis]==5.6.3`、`redis==6.4.0`、`cryptography==50.0.2`、`dmPython==2.5.38`。

**`paramiko` 锁 3.5.1 而非最新版的理由（V7 实测后回写）**：现场 S5720-52P-LI-AC（VRP V200R010C00SPC600）的 SSH 服务端只提供 `diffie-hellman-group-exchange-sha1` 与 `diffie-hellman-group14-sha1`。paramiko 4.x / 5.x 的 KEX 表里没有这两个，与设备**交集为空**，调算法列表无效，CLI 回退、配置备份、`isolate_vlan`、§二十一 全部不可用。3.5.1 保留了这两项，且 netmiko 4.8.0 的依赖声明是 `paramiko>=3.5.1`（`>=4.0` 只挂在 `par4` extra 上），降级合法。已实测：`netmiko 4.8.0 + paramiko 3.5.1` 连上该真机，`display version` 正常返回，会话协商为 `aes128-ctr` / `hmac-sha2-256`。安全交代见 §十六。

`redis` 停在 6.4.0，是因为 Celery 5.6.3 带上的 kombu 5.6 要求 `redis>=4.5.2,<6.5`。PyPI 包名是 `pysnmp`，不是 `pysnmp-lextudio`，也不是 `pysnmplib`。传递依赖的 wheel 在 `vendor/wheels`，当前是 Windows 上的 CPython 3.14。离线安装：`python -m pip install --no-index --find-links=vendor/wheels -r backend/requirements.txt`。`ntc-templates==9.3.0` 里的模板文件是 `huawei_vrp_display_mac-address.textfsm`。PyPI 没有 `sqlalchemy-dm`，连接用 `dmPython`，建表用 `sql/dm8/001_schema.sql`，不靠 ORM 建表。前端只锁定 Vue 3，包是 `vendor/npm/vue-3.5.43.tgz`，不提交 `node_modules`。PacketFence 与 FreeNAC 的源码仍然不进仓库。

---

## 二、 产品定位与 SLA 口径

NetPulse 是面向中小企业及分支机构的**轻量级、无 Agent、交换机侧驱动的网络准入控制**系统。旁路可以做少量按需运维，第一项是沿上联 trunk 追加一个 VLAN（§二十一）。它不参与准入判定，也不把本产品变成第二套网管。

**第一版只适配华为 VRP。** 思科、H3C、锐捷、中兴只在 §九 留 TODO，不写驱动，不采集，不阻断，也不进入 trunk 路径。后期再单独立项。

### 2.1 延迟构成（V6-P0-1 / V6-P2-2）

工人按周期循环。某一台的再次访问间隔是 `max(P, S)`，不是 `P+S`。

```
S = Σ(T_round,i) / W
发现延迟（最坏）= max(P, S)
```

- `P`：轮询周期。`S`：一轮全网净空。`W`：采集 worker 数。
- `T_round,i`：设备 i 在一个周期里占用工人的秒数。周期采集只算一次墙钟时间：SNMP walk 用 `T_snmp`，这一轮改走 CLI 就改用该次合并会话的实测秒数。配置备份按 `T_backup × P/3600` 摊进同一个 `T_round`。`K_i` 不乘这几项。
- 判定耗时相对 `P` 可忽略，不单独进承诺。
- **SLA 成立的前提是 `S ≤ P`。** 此时最坏发现延迟就是 `P`。`S > P` 表示一轮收不完，该档承诺无效，必须加大 `W` 或加长 `P` 后重算。
- 设备之间 `T_round,i` 可以不同。全网同构、且每台每轮只有一份工时 `T` 时，退化为 `S = N × T / W`。全网 CLI 回退包络里，这份工时写成 `T × K(P)`，见 §2.3。禁止再写 `S = Σ(T_i × K_i) / W` 并把 `K_i` 取成 `K_ssh = P/3600`。
- 工人副本数按 §2.5。`K_i` 只数 SSH，用来对照交换机 VTY，不进入 `S`。

> V5 只算了 MAC 表一次会话。通道三若再占一次 SSH，并发会被低估。K 必须留下，用来管 VTY。留下 K 不等于把它乘进 SNMP 的工人时间。

### 2.2 采集会话数 K（V6-P0-1，V7 改基线）

`K_i` 只数 **SSH 会话**。PySNMP 的 walk 不占 VTY，计入 `+0`。这个 `K` 用来管 VTY，不用来乘 `T_snmp` 算副本。副本数见 §2.5。禁止未分项的常数。

V7 基线（标准 MIB 能读到 MAC 的设备）：

| 采集项 | 周期 | 计入 `K_i` | 实现 |
|---|---|---|---|
| MAC 表，SNMP | 等于 `P` | `+0` | PySNMP，叶名见 §4.3 |
| ARP，SNMP | 与 MAC 同轮 | `+0` | 同 V6 |
| LLDP，SNMP | 30 分钟 | `+0` | `LLDP-MIB`，见 §十二 |
| 配置备份，SSH | 1 小时 | `+ P/3600` | Netmiko，不保存 |
| MAC 表改走 CLI 的那一台 | 该轮 | `+1` | 只加这一台 |

因此 SNMP 主路径：

```
K_ssh(P) = P/3600
```

`P = 60/90/120` 时，`K_ssh` 分别是 `0.0167 / 0.025 / 0.033`。这个数很小，是因为默认不再为 MAC 或 LLDP 建 SSH。它不是新的魔法系数。

**撤销 V6「每台每轮 MAC SSH 记 +1、LLDP 记 P/1800」作为默认基线。** 理由：`SNMP::Info` 与 Netdisco 的 macsuck / discover 已经用标准 MIB 做完这两件事，再为它们占 VTY 是自写路径。CLI 回退只保留 MAC，以及合并不了的 ARP。MAC 的标准表为空或 walk 失败时，该台当轮 `K_i += 1`（只计 VTY）。`T_round` 用这次合并会话的实测秒数，不再乘 `K_i`。LLDP 第一版不走 CLI：walk 成功且是 0 行，记成功的空表；walk 失败记失败，不加 `K_i`。

**ARP 或 MAC 退回 CLI 时：**

1. 同一台需要 CLI 的命令合并进同一次 Netmiko 会话。已经因为 MAC 回退加过 `+1` 的，不再为 ARP 加第二次。`T_i` 改为合并会话的实测值 `T_merge`。
2. 只有必须第二条连接时，该设备再 `K_i += 1`。禁止把全网写成 `K=2.2`。

SNMP walk 的耗时记为 `T_snmp`，由 §15.1 真机实测、§15.2 模拟复算。**口径已定（2026-10-13）**：

```
一轮采集 = MAC + ARP + 接口名 + 接口状态 + 端口 PVID + LLDP + 端口→ifIndex 映射（7 列）
T_snmp   = 这一轮所有列 walk 的墙钟秒数之和
取数方式  = 默认 GETBULK；只有 GETBULK 走不完（report.completed 为假）或读到 0 行
           而 GETNEXT 能走到时，才退回 GETNEXT
```

**全网 21 台在册设备实测：1.01 – 17.42 秒，中位 2.79 秒**（每台 3 轮，0 轮作废）。
**样本 `n = 3`，这不是 §2.5 要求的 P95**（那条要每台 20 个成功样本）——
下面的容量表用它时必须标注「中位数，非 P95」。**不再引用 7.4 秒**：
那是 111 上 FDB 单表的链式 GETNEXT 值，既不是最小也不是最大，更不是一轮的合计。

**FDB 行数解释不了 `T_snmp`，不得按表大小外推。** 实测 821（S5700S，MAC 393 行）一轮
17.42 秒，852（S5720S，MAC 410 行）一轮 2.79 秒——**行数更少反而慢 6.2 倍**；
406 与 819 同为 S6730，MAC 470 行与 39 行，耗时只差 1.5 倍。
耗时由 agent 的每包响应决定，不由表的大小决定。**§15.1 要求测的「>5000 条 FDB 的设备」，
其耗时不能从现有样本按比例外推**，只能等真的遇到那台设备再测。

**`T_onboard = 15` 秒的位置要说清**：它是向导占位，不是 `T_snmp`。
实测中位数 2.79 秒，15 秒约为其 5.4 倍，属「多数设备的宽上界」；
但**实测最慢的那台（821，17.42 秒）已经超过它**，所以 15 秒不是全网的上界。
按实测最慢一台算，200 台 / `P` = 60 需要 **88** 份，比向导初值的 72 还多——
**「初值偏宽」只对中位数成立，对尾部不成立。** 向导用 15 秒预填初值，
按 §2.3 各档默认 `P` 下是 8 / 18 / 48。这三个数不是建议值，见 §2.5。
worker 仍要跑完这些 walk，只是它们不占 SSH 的 `K`。

### 2.3 分档 SLA

发现延迟的定义仍是 §2.1：`S ≤ P` 时最坏就是 `P`。SNMP 主路径在 §2.5 的样本够用之前，没有建议 `W`，也没有可对外的发现延迟承诺。向导按 15 秒占位预填，20 / 50 / 200 台在本表默认 `P` 下是 8 / 18 / 48。这三档是初值，不计入这里。

下面这张表保留 V6 已经核算过的数字，名称改为 **CLI 回退包络**：每台每轮仍要一次 MAC SSH、`T = 4s`、`K(P) = 1 + P/1800 + P/3600`。它只在「全网都退回 CLI」时使用。此时每台 `T_round = T × K(P)`，与 §2.1 是同一式。建议 `W` 取 `ceil(N × T × K(P) / P / 0.7)`。

| 纳管规模 | 端口数 | `P` | `K` | 理论 `W` | **建议 `W`** | `S` | **发现延迟（最坏）** |
|---|---|---|---|---|---|---|---|
| ≤ 20 台 | ≤ 500 | 60s | 1.050 | 1.40 | **2** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 50 台 | ≤ 1500 | 60s | 1.050 | 3.50 | **5** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 200 台 | ≤ 5000 | 90s | 1.075 | 9.56 | **14** | 61s | **≤ 2 分钟**（上界 = `P` = 90s） |
| > 200 台 | — | — | — | — | 不给建议值 | — | 先按公式核算，再做 §15.2，通过前没有承诺 |

20 台与 50 台的 `P` 相同且 `S < P`，发现延迟上界相同。超过 200 台不在本表给出 `W`，避免两套数字里有一套被当成已经承诺的配置。

阻断下发不放进这张表。口径只在 §2.4，不写固定的 5–15 秒。

**并发度是 SLA 的前提，不是运维可选项。** 全网 CLI 回退时，worker 数不得低于本表建议值。SNMP 主路径不适用这张表。`T` 或 `K` 实测变大后必须重算，重算前原承诺失效。

### 2.4 阻断下发与锁等待（V6-P1-1）

- 阻断任务走独立的 `enforce` 队列，不跟采集任务排同一条队列。
- 采集队列有容量上限。超限时丢弃低优先级设备的本轮采集，并计数告警。丢弃的设备不更新 `miss_rounds`（§4.5）。「低优先级」定义为：`last_collect_time` 更新的设备先被丢弃，从未采集成功的设备最后丢弃。
- **不抢占正在运行的采集会话。** Celery 取消不了已经阻塞在 Netmiko 里的 SSH；强行断开会把 VTY 留在配置视图。抢占不进入本方案。
- 同一交换机同时只有一个会话，靠 Redis per-host 锁。锁的值是持有者标识，释放时核对标识，避免误删别人的锁。
- 锁租约 `LOCK_TTL = COLLECT_TIMEOUT_SEC + 15`。`COLLECT_TIMEOUT_SEC` 默认 **30**（单次采集超时，§15.2 按长尾回填，不许用平均 `T=4s` 代替）。续租放在独立定时任务上，每 10 秒一次，直到会话结束。执行 Netmiko 或 SNMP 的线程不负责续租。只有进程不再续租（崩溃）时，锁才在一个 `LOCK_TTL` 后过期。续租失败就停止写设备。超时必须先关掉 SSH 套接字，再由同一持有者释放锁。不允许会话还活着、锁已经过期（V6-P1-9）。per-host 锁和 §二十一 的票据锁都按这一条续租。
- 阻断到达时若锁被占用，则等待到持有者释放，再加上下发本身的时间。不等待「租约刚好到期」来抢同一台还在采集的设备。

对外口径：**空闲设备上，下发时间就是 CLI 往返；设备正在采集时，还要加上剩余的采集时间，最坏是一次 `COLLECT_TIMEOUT_SEC`。** 不承诺「一律 5–15 秒」。

### 2.5 采集副本数：初值、建议、人工确认

`worker-collect` 的份数可以人工配置，配置项是 `COLLECT_REPLICAS`。它是常驻副本数：进程随部署启动后一直在，队列空着就等待，单次任务结束不注销容器。`beat` 仍然只能是 1 个。`worker-enforce` 不使用这个数。

应用保存目标值，并写 `audit_logs`。不挂载 Docker socket，不自己创建或停止容器。界面用 Celery 心跳看到的在跑份数对照目标值；不一致就显示尚未生效。增减常驻副本是部署动作，按已经确认的目标值执行。

**向导初值。** 初始配置时填写计划纳管台数 `N` 和周期 `P`。页面预填，提交前可以改：

```
T_onboard = 15
W_init = max(1, ceil(N × T_onboard / P / 0.7))
```

`T_onboard` 只表示向导先按单次采集 15 秒占位。15 秒约为单次超时 30 秒的一半，用来让第一天的副本偏宽。它不是 `T_snmp`，不能写入 §2.3 的建议配置，也不能当成发现延迟承诺。按 §2.3 各档的默认 `P` 预填时，20 台为 **8**，50 台为 **18**，200 台为 **48**。`N` 或 `P` 不同就重算，不把这三个数当成第二张容量表。提交后写入 `COLLECT_REPLICAS`。操作者取自登录身份，不取自表单里的名字。

**积压当天可见。** 不等 24 小时样本。某一轮自投递起超过 `P` 仍有设备没有进入终态（成功、失败、丢弃、超时、熔断），或者 `collect` 队列长度持续大于 0，界面就显示本轮赶不上。这只提示，不改 `COLLECT_REPLICAS`。

**运行后的建议。** 建议值每次按日志现算，不新增表。耗时用已有的 `task_runs.started_at` 与 `finished_at`。`task_name` 区分 `collect_snmp`、`collect_cli` 和 `config_backup`。

默认观察窗口 `REPLICA_ADVICE_WINDOW = 24h`，每台 `is_active = true` 的交换机至少 `REPLICA_ADVICE_MIN_SAMPLES = 20` 次成功的周期采集。两个数可以改。样本不够就只提示不足，不给出建议数。失败记录不用来把耗时算短。单台耗时取成功样本的 P95。窗口内没有备份样本时，备份项先不加，并在建议里说明。

工人负载按工时相加。每台只取一个周期采集 P95：`collect_snmp` 与 `collect_cli` 的成功样本放在一起，实际跑了哪条路径就用那次的秒数，不再乘 `K_cli` 或 `K_ssh`。**`collect_snmp` 含 `snmp` 与 `snmp_l2mam` 两级**——两者都不占 VTY，工时口径相同，只是读哪张 MIB 不同。

**K_i 只看派生位 `mac_via_snmp`**，不看 `mac_source` 的具体取值：`snmp` 与 `snmp_l2mam` 都是 `+0`，`cli` 才是 `+1`。现场实测三台里两台走 `snmp_l2mam`（S5720 / V200R010、S2700 / V100R006），一台走 `cli`（S5735S / V200R021）——**按设备数加权，不能按「SNMP 主路径为主」的乐观假设算 SSH 占用**（§4.3.2、§15.1）。

**在册 21 台的实测 `Load`（2026-10-13，两台 `cli` 设备的 `T_round,i` 取 SSH 会话实测中位 18.4 秒）**：

```
P=60   ΣT=123.7s  Load=2.061  W_rec=3  S=41.23s  占用率=69%
P=90   ΣT=123.7s  Load=1.374  W_rec=2  S=61.84s  占用率=69%
```

**`T_snmp` 不含 VLAN 表的耗时**，因为 §4.3 的采集路径不读 `dot1qVlanTable`，§5.5 的预检是按 VLAN 定点 GET（< 1 秒，现场整表 walk 要 65–79 秒）。哪台走了 CLI，就用 `collect_cli` 那次的实测秒数；`switches.mac_source` 决定 `task_name` 归到哪一类，但**它本身不进入 `Load`**，只是一条路由说明。`mac_source = 'unknown'` 的设备不产出样本，采集按失败记，不进 `Load`。

```
Load = Σ(T_p95,i / P) + Σ(T_backup,i / 3600)
W_rec = max(1, ceil(Load / 0.7))
S = Load × P / W
```

`K_ssh = P/3600` 继续只说明备份占多少 VTY，不进入 `Load`。备份样本按上式第二项摊进每秒工时；窗口内没有备份样本时，这一项先不加，并在建议里说明。

建议同时展示 `N`、`P`、各台 P95、`Load`，以及用 `W_rec` 算出的 `S`。目标是 `S ≤ P` 且占用率不超过 70%。这是该目标下的最小整数。发现延迟的上界仍然是 `P`，不是比 `P` 更小的数。某一台的 P95 已经大于 `P` 时，建议里标出这一台；继续加副本覆盖不了这一台。

**确认。** 采用建议值要再确认一次。确认前不改 `COLLECT_REPLICAS`。确认后写审计：旧值、新值、当时的 `Load`。操作者取自登录身份。也可以不采用建议，直接改成别的正整数。全网都退回 CLI 时，已经在用的副本数不得低于 §2.3 的包络；向导初值可以低于该包络，因为初值还不是承诺。

---

## 三、 核心架构与技术栈

* **后端**：Python 3.10+ / FastAPI
* **协议交互**：PySNMP（锁定版本）做全部 SNMP；Netmiko（锁定版本）做全部 SSH。不自写 SNMP 编解码，不自写 Paramiko 会话层。
* **异步与调度**：Celery + Redis。队列为 `collect`（采集）、`enforce`（阻断）、`ops`（§二十一）。同一 `worker-enforce` 镜像里起两个进程，一个只消费 `enforce`，一个只消费 `ops`。不另起镜像，不另写代理。
* **数据库**：SQLAlchemy + 达梦 DM8。模型只用标准类型。建表语句见 §7.4。以后换库只改 SQL，不改模型。
* **前端**：Vue 3 + Element Plus + Vis-network（大规模拓扑外接 dagre/elkjs）
* **部署**：Docker Compose（api / worker-collect / worker-enforce / beat / trap-listener / nginx）

### 3.1 采集调度
所有 `worker-collect` 消费**同一个** `collect` 队列，不按 `switch_ip` 哈希到固定队列。哈希分片会把热设备压在一个 worker 上，§2.1 的 `S = Σ(T_round,i)/W` 就不再是上界（V6-P1-9）。阻断走 `enforce` 队列。同一台设备的串行只靠 §2.4 的 per-host 锁。全局速率限制、超时熔断与指数退避仍然保留。

**会话内合并**只用于 CLI 回退（§2.2）：该设备需要的 MAC 与 ARP 命令在同一次 Netmiko 会话里连续下发，发完退出到用户视图。基线路径的 MAC、ARP、LLDP 都走 PySNMP，不进这次 SSH。采集与阻断都禁止调用 `save_config()`，也禁止下发 `write memory` / `save`。唯一可以保存启动配置的路径是 §二十一，而且仍然禁止 `save_config()`。

**并发度是架构参数**：目标副本数是 `COLLECT_REPLICAS`，算法在 §2.5。向导初值不是建议 `W`。建议值未经确认不得改目标。全网都退回 CLI 时，已经在用的副本数不得低于 §2.3 的包络。调度只拉取 `is_active = true` 且 `vendor = huawei` 的设备。其他品牌不入库为可调度交换机。

一轮的收口是 beat 按 `P` 投递的 barrier 任务。它不在时钟到达时把还在执行的交换机当成失败。分母是本轮 `is_active = true` 且 `vendor = huawei` 的设备。终态有五种：成功、失败、丢弃、超时、熔断。超时就是 `COLLECT_TIMEOUT_SEC`。熔断设备在投递前就记为「熔断」，barrier 不再等它的任务。barrier 等到这些设备都进入终态，再读缓冲并做 §4.5。还在跑的不结算。超时、失败、丢弃、熔断一样：`miss_rounds` 不增不减，也不刷新 `last_collect_time`。上一轮 barrier 还没结束时，不投递下一轮采集，也不投递下一轮 barrier。不用 Celery `chord` 当结算器：默认 `chord` 在子任务失败时不调用回调，一台交换机失败会让整轮停在那里，缺席 MAC 无法结算。

### 3.2 Trap Listener
UDP 162，由锁定版本的 PySNMP 接收并解码。不自写 BER 解析。容器需 `NET_BIND_SERVICE` 或 host network。部分交换机 Trap 目的端口不可改，需在设计期确认（已列入 §十五 PoC）。

### 3.3 Trap 洪峰抑制
linkUp/linkDown 在 STP 收敛、核心上联口震荡时会成片产生，若每个 Trap 都触发一次全表采集将形成任务风暴。抑制策略：

1. **按端口去抖**：同一 `(switch_id, port_ifindex)` 在 10s 窗口内的多个 Trap 合并为一次采集；
2. **Trap 不再叠一次采集**：同一设备距最近一次 MAC 表采集不足 60 秒时，Trap 触发直接丢掉，**不推迟**已经排好的周期轮询。周期点到了就按 `P` 采集（V6-P1-11）；
3. **上行口丢弃**：`role` 为 `uplink` 的端口产生的 Trap 不触发采集；
4. **队列有界**：采集队列设容量上限，超限丢弃低优先级设备本轮采集并计数告警。

### 3.4 移植边界

| 能力 | 做法 |
|---|---|
| SNMP walk / set | PySNMP。叶名用标准 MIB 的文字名 |
| SSH 显示与配置 | Netmiko `ConnectHandler`。`device_type` 见 §九 |
| 队列 | Celery。`collect` 与 `enforce` 分开。`enforce` 与 `ops` 分属同一镜像里的两个进程。采集 worker 仍共用一个 `collect` |
| MAC / ARP / LLDP / ifIndex | MAC 对照 `SNMP::Info::Bridge` 的 `qb_fw_port()`（`dot1qTpFdbPort`）。ARP 对照 `at_paddr`、`at_netaddr`。LLDP 对照 `LLDP-MIB`。`fw_mac` / `fw_port` 不用于采 MAC |
| 厂商私有叶 | 端口映射用 `hwL2IfPortIfIndex`（`1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`），Q-BRIDGE 有行时也用。没有该叶才用 `dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）。**`mac_source = 'snmp_l2mam'` 的设备每轮不读映射列**——那条路径的 MAC 表已给出 ifIndex，选择规则见 §4.3.4。MIB 文件从 netdisco-mibs 取用，保留版权头 |
| 改 VLAN、关端口的命令顺序 | 阅读 PacketFence 的 `pf::Switch` 后用 Python 重写。不提交其 Perl 源码 |
| 策略、结算、快照、幂等 | 本方案自写，见 §1.6 |

---

## 四、 检测模型：三通道冗余

### 4.1 为什么不能只靠 SNMP Trap
1. 标准 MIB-II **无"新 MAC 出现"事件**；要拿到需先开 port-security，而其违约动作是 err-disable（等于交换机自己 `shutdown`），与本产品策略引擎竞争。
2. Trap 走 UDP，**不可靠、会丢包**；Listener 重启窗口内事件永久丢失。

### 4.2 通道一：linkUp/linkDown Trap（近实时弱信号）
- 依赖 `snmp-server enable traps linkupdown`。Trap 是 IF-MIB 的 `linkUp` / `linkDown`，变量绑定里取 `ifIndex`。
- 解码后的语义与 PacketFence `parseTrap` 相同：只要 `up` 或 `down` 加上 `ifIndex`。这个语义在 Python 里实现。
- 端口 up ⇒ "可能有设备接入"，触发一次该设备的 MAC 表采集，**而非直接判定违规**。
- 受 §3.3 洪峰抑制约束。

### 4.3 通道二：MAC 地址表轮询对账（确定性主通道）
- 周期仍按规模选择 `P`（20/50 台 60 秒，200 台 90 秒）。这是轮询间隔，不是 CLI 包络里的 worker 数。
- **主路径是 PySNMP**，只走华为 VRP 的 `Q-BRIDGE-MIB`：
  - 在基础 community 上 walk `dot1qTpFdbPort`。索引是 `dot1qFdbId` 与 MAC，VLAN 取 FDB 索引，对照 `SNMP::Info::Bridge` 的 `qb_fw_port()`。
  - 桥端口号优先用 `SNMP::Info::Layer3::Huawei` 写明的 `hwL2IfPortIfIndex`（`1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`）。Q-BRIDGE 有行时也用这一叶。没有该叶时才用 `dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）做端口号映射。`dot1dTpFdbPort` 不用来采 MAC。**注意：`hwdbDynFdbTable` 的 `hwDynFdbPort` 返回的就是 ifIndex，L2MAM 路径不需要任何映射**，见 §4.3.4。
  - `community@vlan` 在华为上为空，不能单独当作这张表为空。基础 community 的 `dot1qTpFdbPort` 有行，就停在 SNMP。
  - 接口名用 `IF-MIB` 的 `ifName`。

#### 4.3.1 采集路径按型号分叉（V7 实测后新增）

**实测反例**：现场 S5720-52P-LI-AC / VRP V200R010C00SPC600 的 `dot1qTpFdbPort` 与 `dot1dTpFdbPort` **恒为 0 行，但设备 FDB 明确非空**（`dot1qTpFdbPort` 在 21 台上全 0 行）**——`display mac-address` 有 **416 条**（全部 dynamic，跨 9 个 VLAN：`190` 227 条、`191` 66、`300` 47、`193` 22、`192` 19、`241` 16、`195` 12、`189` 4、`321` 3；端口 `GE0/0/52` 409 条、`GE0/0/48` 5、`GE0/0/6` 与 `GE0/0/12` 各 1）。用真实条目定点 GET 两张表，抽样 8 条全部取不到值；对整棵 `1.3.6.1.2.1.17` 枚举可见 `GETNEXT(1.3.6.1.2.1.17.5.1.4)` 直接跳到 `1.3.6.1.2.1.17.6.1.1.2.0`，即该子树在 agent 的树里**根本不存在**（同子树的 `dot1dBasePortTable` 45 行、`dot1qVlanTable` 4094 行均正常）。

**~~私有 MIB 也不是出路。~~（本条已作废，见下方说明与 §4.3.2）** ~~`HUAWEI-L2MAM-MIB`（根对象 `1.3.6.1.4.1.2011.5.25.42.2`；官方文档 EDOC1100129255 用其中的 `hwDynMacAddrQueryTable` 按条件查动态 MAC）**在这台设备上存在且可以走**——实测整棵子树 11,338 个 varbind、14 张表。但拿 CLI 已知的 MAC 去搜索引，**一条都没命中**。所以这张 MIB 存在，但里面没有这些条目：**不是开不开的问题，是这个固件没把动态 MAC 表放进 SNMP**。~~

> **本条为什么作废**：结论对、方法错。「一条都没命中」是**比对方法的产物，不是设备的事实**——① 拿的是两次相隔 40 多分钟的抓取，而 MAC 老化只有 300 秒；② 两侧 MAC 归一化规则不一致（CLI 输出 `000d:810d:19b4` 省略前导零）；③ 探针自己把索引当「长度+字节」切分，MAC 整体错位。**同一时刻**重抓并统一归一化后，`hwdbDynFdbTable` 与 CLI 的一致率是 **99.5%**（§4.3.2）。**留着这条不是为了记错，是为了防止后人拿「探针报 0」当定论——那个探针已经知道是坏的。**

> 教训：此前一度报「私有子树 0 个节点」，那是探针脚本的 bug——它只统计深度 ≤2 的节点，而该子树实际深度到 12，于是全被筛掉。**设备明明有 11,338 个 varbind，却被我筛成 0。** 探针的「0 行」在归因到设备之前，先查探针本身。

**这不是 VACM 限制，不要往视图上排查。** 设备侧 `snmp-agent group v3 nms01 privacy read-view HWview` 配的是 `snmp-agent mib-view included HWview internet`，`display snmp-agent mib-view` 显示掩码 `F0`。

**决定性证据不是掩码怎么解释，而是同一子树里有的表能读、有的不能：**

| `1.3.6.1.2.1.17` 下的表 | 视图放行 | 实测 |
|---|---|---|
| `dot1dBasePortTable`（`.1.4`，含 `dot1dBasePortIfIndex` `.1.4.1.2`） | 是 | **52 行** |
| `dot1qVlanStaticName`（`.7.1.4.3.1.1`） | 是 | **4094 行** |
| `dot1dStpPortTable`（`.4.1.1`） | 是 | 子树可走，但**要的那一列 0 行** |
| `dot1dTpFdbTable`（`.4.3`） | 是 | 子树可走，但 `dot1dTpFdbPort`（`.4.3.1.1.2`）**全 6 台 0 行** |
| `dot1qTpFdbTable`（`.7.1.2.2`） | 是 | 子树可走，但 `dot1qTpFdbPort`（`.7.1.2.2.1.2`）**全 21 台 0 行** |

五张表在**同一个视图、同一个子树**下，有的列能读有的不能。**视图挡的话该整棵 `.17` 都读不到，不会「挑着挡」。** 所以那套 `snmp-agent` 配置是正确的，放行视图不会让 FDB 出现——是固件没实现这几张表**要用的那几列**。

> **本段的三处 OID 与一处结论已更正（2026-10-13）**：
> ① `dot1dBasePortTable` 原写 `.1.4.1.1`，原文是 `dot1dBasePortTable ::= {dot1dBase 4}`
>    = `.1.4`；`.1.4.1.1` 是 `dot1dBasePort`（索引列）。**「52 行」这个数是对的，对象名写错了。**
> ② `dot1dTpFdbTable` 原写 `.2.5.1.4`，原文是 `dot1dTpFdbTable ::= {dot1dTp 3}`
>    = `.4.3`。**并且「整棵子树被跳过」也不对——子树可走，只是 `dot1dTpFdbPort` 这一列 0 行。**
> ③ 原先说「`.17` 下五张表里两张能读三张不能」是在**混用表级与列级 OID** 的情况下得出的，
>    三张「不能读」的表其实子树都在，只是要的那一列没有行。
> ④ 「`dot1dBasePortTable` 全 0 行、所以端口映射的兜底接不住」这个结论**已作废**：
>    按列 `dot1dBasePortIfIndex`（`.1.4.1.2`）实测**六台全有行**，
>    且**对同时缺私有列 `hwL2IfPortIfIndex` 的 320 / 362 正好有效**（28 / 52 行）。
>    端口映射的选择规则见 §4.3.4。

**关于掩码 `F0` 的位语义，本方案不下结论。** 按 RFC 3415，`F0` = `1111 0000` 对应 `internet(1.3.6.1)` 之下的第 1..4 号子标识符（`directory` / `mgmt` / `experimental` / `private`）。实测 `1.3.6.1.2`（mgmt）与 `1.3.6.1.4`（private）**可达**，`1.3.6.1.2.1` 之下 6 个子树（`system` / `interfaces` / `ip` / `bridge` / `ifXTable` / `snmpV2`）**全部可达**；而 `1.3.6.1.1`（directory）与 `1.3.6.1.3`（experimental）取不到。但这两个在 MIB-II 里本来就是空的 MIB 组，agent 树里根本没有节点，**「取不到」是没内容还是被视图挡住，仅凭 GETNEXT 分不开**。

所以本方案的原则是：**只采信「可达 / 不可达」的实测结果，不用掩码语义去倒推结论。** 前一版就是倒推出来的，而且推错了（写成覆盖 `mib-2` / `transmission`，与实测的「mgmt 与 private 可达、其余不可达」对不上）。

#### 4.3.2 华为私有 MIB 的动态 MAC 地址表（V7 实测后新增）

**Q-BRIDGE 的标准表没有，不是「只能退回 CLI」。** 华为把动态 MAC 地址表放在私有 MIB `HUAWEI-L2MAM-MIB` 里，实测可用：

```
hwL2MAM         ::= { huaweiMgmt hwDatacomm hwL2Mgmt 3 }   -- 1.3.6.1.4.1.2011.5.25.42
hwdbDynFdbTable ::= { hwL2MAMObjects 3 }                      -- …42.2.1.3
hwdbDynFdbEntry ::= { hwdbDynFdbTable 1 }                    -- …42.2.1.3.1

HwdbDynFdbEntry ::= SEQUENCE {
    hwDynFdbMac     MacAddress,            -- 索引 1，MAX-ACCESS not-accessible
    hwDynFdbVlanId  VlanIndex,             -- 索引 2
    hwDynFdbVsiName OCTET STRING,          -- 索引 3
    hwDynFdbPort    InterfaceIndexOrZero,  -- 列 4，可读
    … }
```

**索引布局（段数随 VSI 名长度变，**不是**固定 9 段）：**

```
[MAC 第 1 字节] … [MAC 第 6 字节] [VLAN] [VSI 名长度] [VSI 名各字节]
   idx[0] ..      idx[5]        idx[6]   idx[7]        idx[8..]
```

通用式是 `8 + VSI 名长度`。两种现场实测：

| 设备 | VSI 名 | 段数 | 实例 |
|---|---|---|---|
| 111 S5720 / V200R010 | `'0'`（长度 1） | **9** | `0.13.129.13.25.180.192.1.48` = `00:0d:81:0d:19:b4` / VLAN 192 / ifIndex 56 |
| 407 YunShan / V600R023 | 空（长度 0） | **8** | `36.50.174.228.106.120.179.0` = `24:32:ae:e4:6a:78` / VLAN 179 / ifIndex 25 |

**把段数写死成 9 的后果很隐蔽**：表明明有 192 行，解码后却一条不剩，
于是「有数据」被误判成「空表」——而 §4.3 的空表语义会把空表当成「这台交换机没有 MAC」，
按 §4.5 把在线终端打成离线。**采集实现必须按 `8 + 长度` 判，并在长度段之后
确认字节数够，不够就当索引被截断拒绝。**

> 本条原先写的是「实测恒为 9 段」，那是从一台设备推出来的过度概括。
> **一台设备的实测不等于恒等式**——写死段数的 bug 就是这么来的（2026-10-13 修正）。

**同一时刻两侧抓取对账（S5720-52P-LI-AC / V200R010C00SPC600）：**

| | SNMP（`hwdbDynFdbTable`） | CLI（`display mac-address`） |
|---|---|---|
| 条数 | 416 | 418（相隔 8.9 秒，MAC 老化 300 秒） |
| 交集 | **416** | 一致率 **99.5%** |
| VLAN 一致 | | **400/400** |
| 端口 ifIndex 一致 | | **400/400** |

**三个必须知道的坑**（都是踩出来的，写死在这里）：

1. **第 1 列 `hwDynFdbMac` 是 `not-accessible` 的索引对象，agent 不供。** 对 `…1.3.1.1` 做 walk 得到 0 行是**正常**的，不能据此认为表不存在。索引要从可访问的列（列 4 `hwDynFdbPort`）反推。
2. **MAC 不带长度前缀。** SMIv2 里变长 OCTET STRING 要写成「长度 + 各字节」，这台设备的 agent 直接把 6 个字节当 6 个子标识符。按长度前缀去解会整体错一位。
3. **`hwDynFdbVsiName` 的长度随设备而变**：V200 上恒为 `1.48`（长度 1、内容 ASCII 48，即字符 `'0'`，默认 VSI 名）；**V600 上是 `0`（长度 0，VSI 名为空）**，CLI 侧对应的显示是 `179/-/-`。**所以不能假定它总有一个 `'0'`。**

**编号随 MIB 版本变。** 本仓库 `vendor/mibs/huawei/HUAWEI-L2MAM-MIB` 是 V2.52，`hwdbDynFdbTable` 为 `.3`；Observium MIB 浏览器上的另一版把它编成 `.29`。**照本仓库这份原文写，不要照网上的编号。** 原文与依赖闭包的说明见 `vendor/mibs/README.md`，闭包完整性用 `python vendor/mibs/check_closure.py` 核对。

**同一张 MIB 里还有几张名字相近的表，都不提供动态 MAC 地址**：`hwdbCfgFdbTable`（静态 / blackhole）、`hwDynMacAddrQueryTable`（条件查询，**需要先 SET 查询条件**才会返回行）、`hwCfgMacAddrQueryTable`、`hwMacInfoQueryTable`。**条件查询表一律不用**——它要先 SET 才出数据，与「只读」冲突。

**这不是「所有设备都有私有表」。** 逐台实测下来 `cli` 只出现在 S5735S / S5735-L48T4S-A1 这两个
型号上（V200R021 代际），`snmp_l2mam` 覆盖 V200R010、V200R023 与 S2700/S5720/S5735/S6730 多个代际。
**固件差异只能实测，不能按版本号推断**——同属 S5735 系列的 851/853/881 走 `snmp_l2mam`，
320 走 `cli`，说明**分界线不在产品线名称上**。一期不做按型号预置规则表，全部靠探测结论落库。

> 教训：这一节一度被写成「私有 MIB 也不是出路，28 个已知 MAC 一条都没命中」。**那是探针的错**——① 拿两次相隔 40 多分钟的抓取做比对，而 MAC 老化只有 300 秒；② 两侧 MAC 归一化不一致，CLI 输出省略前导零（`000d:810d:19b4` vs `00:0d:81:0d:19:b4`）。两条叠在一起，把一张可用的表判成了不可用。**比对两个来源之前，先确认它们是同一时刻取的、且归一化规则一致。**

因此 MAC 采集路径**按型号分叉**，结论一次性探测后落库，不在每轮重判：

| 列 | 含义 |
|---|---|
| `switches.mac_source` | `unknown`（默认，未探测）/ `snmp` / `snmp_l2mam` / `cli` |
| `switches.mac_source_checked_at` | 探测完成时间 |

`mac_via_snmp` 是**派生位，不存列**：`mac_source ∈ {snmp, snmp_l2mam}` 时为真。§2.2 的 `K_i` 只看这个位，不看具体用哪张 MIB——两个 SNMP 路径都不占 SSH 会话。

**为什么落库而不是每轮判断**（AGENTS.md 的口径）：采集 worker 是多副本常驻的，内存缓存会让每个副本各探一次；进程重启后又回到未探测。落库则所有副本读同一行、跨重启存活、结论可追溯。参照 LibreNMS 的 `devices.features`（§1.6）。

**默认必须是 `unknown`，不能默认 `snmp`。** 一台没探测过的设备若按 SNMP 采 FDB，在 V200R010 这类固件上会拿到一次「成功但 0 行」的结果，按 §4.3 既有的空表语义会被当成「这台交换机确实没有 MAC」，从而把台账里所有指向它的行按 §4.5 推进 `miss_rounds`，静默把在线终端打成离线。默认 `unknown` 就是为了不让这种情况发生。

**探测时机**：两种入口，共用同一个 `probe_mac_source` 实现。

1. **人工触发**（一期唯一实际使用的入口）：台账页每行的「重新探测」按钮，走 `POST /switches/{id}/probe-mac-source`。人在界面上点一下，跑完就结束，**不结算、不驱动任何自动流程**。
2. 周期任务：在下一轮采集投递之前跑完；**不在采集回调里做**。同一轮内前半段走 SNMP、后半段切 CLI 是禁止的——那样采集结果不是同一来源的对账物，结算无意义。

**两个开关必须分开**（2026-10-13 实测后修订）：

| 开关 | 默认 | 管什么 |
|---|---|---|
| `SNMP_COLLECT_ENABLED` | **关** | 周期采集。一期保持关闭，`MacSource.walk` 仍拒绝 |
| `SNMP_PROBE_ENABLED` | **开** | 人工触发的主动探测 |

**为什么不能共用一个**：共用的话，打开探测会连带让 celery beat 注册 60 秒一次的 `collect_tick`（`beat_schedule()` 判的是 `snmp_enabled()`），一期那纯属空转。探测是「人点一下、跑一次只读查询、结束」，周期采集是「按 P 自动跑、驱动台账结算」，触发方式与失败后果都不一样。

**探测是真连设备的，这一点与「一期不采集」不矛盾**：§15.1 的对账已达成（`hwdbDynFdbTable` 与 CLI 一致率 99.5%），探测只读不改、不结算、不碰 `miss_rounds`，最坏结果是「没结论」。

**探测必须放线程池。** CLI 那一级要开一次 SSH 会话且 VRP 会分页翻页，整趟实测 0.3–19 秒（见下）。跑在 uvicorn 事件循环上会把整个服务卡住；且探测内部用 `asyncio.run` 驱动 PySNMP，在事件循环里调用直接抛 `RuntimeError`。接口里用 `run_in_threadpool` 包住整个 `probe_mac_source`。

**探测顺带补全型号。** 同一趟 SNMP 里 GET `sysDescr`（`1.3.6.1.2.1.1.1.0`），**型号由采集回写，不由人工填**（§7.3）。走标准 MIB 的系统组，不占 SSH。

- **型号取 `sysDescr` 的第一行**，不是靠正则去全文搜型号串。现场三台实测第一行就是完整型号：`S5720-52P-LI-AC` / `S2700-18TP-EI-AC` / `S5735S-S24T4X-XA`。型号串在不同产品线上形态差异大（带连字符、长度不一），正则很容易在某一款上漏掉或多吃；第一行是设备自报的身份，当前证据里最稳。
- 固件版本按 `V<三位>R<三位>` 的形状在全文里找（如 `V200R010C00SPC600`），**认不出就是 `None`，不猜**。正则要求数字开头，所以 `Version 5.170` 里的 `Version` 不会被误当成版本号。
- **认不出型号时保持 `switches.model` 原值不动**，不用 `None` 覆盖——覆盖之后，界面上再也分不清是「这次没读到」还是「设备真没型号」，人工填的型号也会被一次空探测悄悄抹掉。
- **FDB 三条路都不通时型号照样有效**。「这台是什么型号」和「MAC 走哪条路」是两件独立的事，不能因为 FDB 一条都读不到就把型号一起丢掉。
- **`sysDescr` 原文不回传、不落列**，只回抽出来的型号与版本号。原文可能带内部版本标识、补丁号甚至工单号，回传给前端等于把设备管理信息挂在一个可读的口上。固件版本记在审计 `detail` 里备查。
- 型号列不记「探测来的还是人工填的」。要区分就得加一列，一期不值得；真要加的触发场景是「固件升级后自动重探」，见 §十八。

**在册设备实测（2026-10-13，21 台全探过一遍）**：

| `mac_source` | 台数 | 占比 | 用时 | 型号来源 |
|---|---|---|---|---|
| `snmp_l2mam` | **19** | 90.5% | 0.3–0.6 秒 | sysDescr |
| `cli` | **2** | 9.5% | 17.8–18.9 秒 | sysDescr（SSH 那一步只用来判 CLI 表） |
| `snmp`（Q-BRIDGE 标准表） | **0** | — | — | 这批设备没有一台实现它 |

**`cli` 那一级每台要占一次 SSH 会话。** 这与 §2.3 的容量估算直接相关：`K_i` 必须按设备数加权，
不能按「SNMP 主路径为主」的乐观假设算。**但不能反过来拿这 9.5% 当设计输入**——
第 2 台 `cli` 设备是在把 8 台扩到 21 台的过程中才出现的（320 与 362），
出现的位置看起来是**型号代际**（V200R021 那台 S5735S 两条 SNMP 路径都没有），
不是随机分布。**样本从 8 增到 21 时这个比例从 37.5% 掉到 9.5%**，说明它对设备代际高度敏感，
容量表要按「最坏代际全部走 CLI」做压力场景，而不是用当前比例当期望值。

**一条 `sysDescr` 首行规则覆盖不到的形态**：818 是 `S12700E-4 assembly chassis`——
**框式设备的 sysDescr 首行报的是整机框信息，不是单块板卡的型号**。首行规则在单框设备上取到的是
型号号，在框式设备上取到的是机箱串。这不是解析错误，`switches.model` 存这个值也不影响
`mac_source` 判定（两件事独立，见上面的「FDB 三条路都不通时型号照样有效」）。
**但它意味着 `switches.model` 对框式设备不能当「板卡型号」用**，后续若按型号做驱动分派
（§十八 的固件升级后自动重探、多厂商扩展）必须先能区分这两者。**一期不为此加列**——
真要加的触发场景是「按型号选 CLI 模板」，届时框式设备的模板也不一样，
正好一起处理。

> 本条原先写的是「三台在册设备：两台走 `snmp_l2mam`，一台只能走 `cli`」，
> 随后又写「八台：5 台 / 3 台」。两者都已被 21 台的实测覆盖（2026-10-13 修正）。
> **留在文档里的比例数字必须与当前在册台数一起看**——只写比例不写分母，
> 下一个人无从判断这个比例还能不能用。

**一个必须留意的边界**：407 号设备 `sysDescr` 首行是 `Huawei YunShan OS`，固件 `V600R023C00SPC500`——**这是 AGENTS.md 一直记着的 V600 设备**，云化产品线，报的不是 `S####` 型号串。首行规则在它身上取到的是平台名而不是型号号。**这不是解析错误，是这类设备本来就不按 S 系列报身份**。V600 的 CLI 模板样本仍未取，§15.1 的 CLI 侧只覆盖了 V200。

**探测判据（顺序固定，先标准后私有、最后才占 SSH）**：
1. 先试读基础 community 上的 `dot1qTpFdbPort`（**要求有行**，0 行不算通过；`community@vlan` 为空不参与判据）。有行 → `mac_source = 'snmp'`。
2. 无行或 walk 失败 → 试华为私有的 `hwdbDynFdbTable`（**同样要求有行**，索引解码见 §4.3.2）。有行 → `mac_source = 'snmp_l2mam'`，**仍然不占 SSH**。
3. 两条 SNMP 路径都不通 → 试一次 `display mac-address`，能连通并取到输出 → `mac_source = 'cli'`。
4. 三条都不通 → 保持 `unknown`，本轮采集按失败记，不更新 `last_collect_time`，也不刷 `mac_source_checked_at`。

**重探触发**（三者任一）：`mac_source = 'unknown'`；人工触发（登记页/台账页的「重新探测」按钮，走 `POST /switches/{id}/probe-mac-source`，要求 `credential:read`）；SSH 档案重新 resolve 后（`credential_resolved_at` 变化）——换过口令的设备可能原本因认证失败被误判成 `unknown`。**固件升级后自动重探暂不做**，缺一个持久化的 `sysDescr` 快照；先靠人工按钮，列入 §十八。

- `mac_source = 'cli'` 时，该设备当轮 `K_i += 1`，且 `T_round,i` 用这次合并会话的实测秒数，不用 SNMP 的值。`mac_source` 为 `snmp` 或 `snmp_l2mam` 时**不占 SSH，不计入 `K_i`**——判据是派生位 `mac_via_snmp`，不是具体哪个取值。
- 与 §4.4 的 ARP 回退**合并进同一次 SSH**（§2.2），合并不了才再 `K_i += 1`。`switches.arp_via_cli` 保持原义（仅 ARP 走 CLI），不因为 MAC 走 CLI 就置真。
- **CLI 文本只用 ntc-templates。** 模板是 `huawei_vrp_display_mac-address`。同一回退会话里若还要读 ARP，用实机输出能匹配的 `huawei_vrp_display_arp_brief` 或 `huawei_vrp_display_arp_all`。库版本锁定。VRP V200 与 V600 分开取现场样本，样本未通过前该型号不得进入 CLI 回退。解析失败，或条目没有端口，本轮记失败，不用残表结算。这套模板不用于华为以外的设备。海康摄像头不采集。
- **V200 样本与模板均已通过。** 现场 S5720-52P-LI-AC / V200R010C00SPC600 的 `display mac-address` 原始输出已落盘 `test/2026-10-12-device-verify/fdb_raw_display.txt`（33,630 字符 / 422 行），用**锁定版 ntc-templates** 的 `huawei_vrp_display_mac-address` 解析出 **416 条**，`destination_address` / `destination_port` / `vlan_id` / `type` 四列齐全，**缺端口 0 条、缺 VLAN 0 条**，与人工核对一致。V600 样本仍未取。
- **抓夹具必须走 netmiko，不能用裸 paramiko。** 裸 `exec_command` 不发 `screen-length 0 temporary`，VRP 按终端宽度分页，28 行就打出 `---- More ----`，模板直接抛 `TextFSMError`。这正是 §九 写「分页用该驱动的 `screen-length 0 temporary`，不自写分页状态机」的实测依据。**生产代码回退路径同样必须走 netmiko。**
- **喂模板前要去掉 VTY 提示头。** VRP 每次登录都会先打三行：`Info: The max number of VTY users is 10, and the number` / `of current VTY users on line is N.` / `The current login time is ...`。第一行**行首没有空格**，不去掉模板会抛 `TextFSMError: State Error raised`。这三条属于登录横幅，不是命令回显，**不能依赖驱动自动剥离**。
- CLI 文本解析只服务这条回退。SNMP 与 CLI 同时成功时以 SNMP 为准。`vendor` 不是 `huawei` 的设备不进入本通道，见 §九。
- 产出新增 / 迁移 / 消失三类变更。**仅在变更时写 `device_location_history`**。语义对齐 Netdisco 的位置变化（出现、迁移、消失），不搬它的表结构。每轮只 update 台账。

#### 4.3.3 按列 walk：GETBULK 的最后一个包会越过表尾（2026-10-13 实测后新增）

**先更正本节自身的一版错误诊断。** 本节最初写的是「**407 这台设备的 GETBULK 会把下一个列的
条目混进同一个响应，更像是实现不完整**」。**那个诊断是错的**：把统计口径改成
「只算**中途**跨列」之后，全网 21 台 × 7 列 × 两种取数方式共 100 余次 walk，
**中途跨列一律为 0**。

真实情况是：**GETBULK 的最后一个包越过表尾，是 RFC 3416 §4.2.3 规定的正常行为**
（它返回游标的 N 个后继，表尾之外的也照给）。所以**每一次成功 walk 都必然**
「有一个包混进了别的列」。把这个必然当成异常，才顺着「异常 = 设备缺陷」
一路走到了错误结论。**§4.3.3 要防的不是设备有毛病，是客户端撞上了规范行为。**

**天真的写法会在表尾误判到头**——这是实测踩出来的：

```python
# 错误：拿整包最后一个 varbind 当游标，末个不在目标前缀就整个 break
last = str(varbinds[-1][0])
if not last.startswith(base + "."):
    break
```

由于越界的 varbind **总排在响应的最后**，这个判断**每次 walk 都会触发**。
而同一包里那些**仍在目标列上的行是好的**，被一起丢掉了。
407 上 `hwdbDynFdbTable` 因此被读成 192 行而实际 205 行，少掉的行集中在同一格，
**看起来与「设备在一个上联口上少报了 MAC」无法区分**。

**正确算法（唯一实现见 `backend/netpulse/snmp_walk.py`）：**

1. 从响应里挑出**落在目标列**的 varbind（用 `目标列 + "."` 做前缀，**不是**只判 `startswith(base)`，
   否则 `…1.4.5.1.1` 会把 `…1.4.5.1.10` 一起收进来）；
2. 用其中**最后一个**的 OID 作下一包游标；
3. **只有整包一个目标列的 varbind 都没有**时，才判定到头。

**为什么这条要写进规格而不是留在 NOTES**：产品现有的取数走 GETNEXT，一次一个 varbind，
**结构上不可能跳行**，所以现有代码是对的——这也是这个 bug 一直存在而没被发现的原因。
但周期采集将来要切 GETBULK（`T_snmp` 的实测结论见 §15.1），天真的写法会在**每台设备上**
静默少读数据。**危险之处在于它不报错、不超时、不跨列告警，返回的又是一张「看起来正常的表」。**

**跨列指标只算「中途」。** `walk_column()` 的 `report["crossed_mid_walk"]`
只统计「某个包越了列、而后面的包里又出现了本列的行」这种情况，**正常应当是 0**。
如果把表尾那次也算进去（上一版就是这么写的），**这个指标恒 ≥1，携带不了任何信息**——
现场 21 台的实测值正是如此。**「所有样本都出现了 X」不等于「X 是异常」，
要先问 X 是不是必然出现。** 非 0 时应当在采集结果里带着这个信号上报，而不是静默吞掉。

**走完没有，必须说出来。** 第 3 步只回答「设备说没有了」，但 walk 还有别的死法：
中途超时、设备报错、触到防御上限。这三种情况下 `rows` 都是**残表**，
而残表和「表就这么小」在返回值上长得一模一样。现场抓到过：407 上一次 GETNEXT
只取到 **47** 行而整表约 **205** 行，单包超时被静默 `break` 掉了。
**把残表当整表等于凭空造出一次「设备少报了 158 条 MAC」**，而且这次连跨列指标都不会非零。

所以 `report["completed"]` **只在 `stop_reason == "end_of_column"` 时为真**，
**下游必须先看它再用 `rows`**：`completed` 为假时本轮按**采集失败**记，
不更新 `last_collect_time`，不拿残表推进 `miss_rounds`（§4.5）。
这不是新规则，是 §4.5 既有纪律在取数层的落实。

**由此得到两条普适约束**：

1. **SNMP walk 的实现只有一份**（`netpulse/snmp_walk.py`），逐表逐设备的差异用
   `method` 参数表达（`"bulk"` / `"next"`），不靠复制粘贴改。历史上已被各写一份坑过三次：
   同一 `asyncio.run` 里连走多张表后续几张全 0、CLI 侧 MAC 未归一化
   （`2432-aee4-6a78` = `24:32:ae:e4:6a:78`，每组 4 位 = 2 字节）、以及这次的表尾误判。
2. **判设备缺陷之前先答三个问题**：同样的行为在别的设备上出现吗？
   这是规范允许的吗？计数口径本身对吗？**这三条各漏一条，就会把客户端的 bug
   写成设备的缺陷，并被后人当成事实继承下去。**

> 留一条教训，因为比结论更值得记：诊断出「跨列」之后，我没有问「所有样本是不是都这样」，
> 而是直接去找「是谁跨的列」。**本仓库已经四次把探针的错当成设备的事**
> （§4.3.1 的「私有 MIB 也不行」、「私有子树 0 个节点」、
> §1.6.8 的「少报 17 条是稳定的覆盖缺口」、以及本节的「设备 GETBULK 实现不完整」）。
> 四次的共同点是**都先查了设备、没先查探针**——因为查设备比查自己容易。
> 见 AGENTS.md 的 must「探针报的数字在归因到设备之前，先查探针」。
#### 4.3.4 端口映射：`mac_source` 决定要不要读，以及读哪一列（2026-10-13 实测后新增）

**这一节回答两件以前混在一起的事**：端口→ifIndex 映射表**要不要每轮读**，以及**读哪一列**。
以前只写了「优先 `hwL2IfPortIfIndex`，没有该叶才用 `dot1dBasePortIfIndex`」，
既没说清什么时候需要映射，也没给选择规则。

**第一件事：L2MAM 路径每轮不读映射表。**

`hwdbDynFdbTable` 的 `hwDynFdbPort` 这一列**返回的就是 ifIndex**，不是桥端口号——
407 上用它对过账：把 `ifName` 按 ifIndex 查出来，与 CLI 的端口名 **205/205 吻合**
（`test/2026-10-13-measure-plan/NOTES.md` §1.8.4）。所以这条路径**不需要任何映射**。

规格里三处用到映射表，只有一处真的在周期采集里需要它：

| 消费方 | L2MAM 路径需要吗 |
|---|---|
| Q-BRIDGE 的桥端口号→ifIndex 映射 | **不需要**（返回的已经是 ifIndex） |
| §5.5 trunk 预检的端口号 | 不在本轮里，且是**按路径上那几个端口定点 GET**，不是 walk |
| `mac_source = 'snmp'`（Q-BRIDGE）路径 | **需要**。但现场 21 台**没有一台走这条路径** |

**定论：`mac_source = 'snmp_l2mam'` 的设备，周期采集不读端口映射列；
`mac_source = 'snmp'` 的读。**

**理由要写成「这条路径的 MAC 表已经给出 ifIndex」，不是「为了省时间」。**
实测那张映射表只要 0.10–0.35 秒、占一轮的 7%–15%——**省它不值得做缓存决策**。
把理由写成性能，后人就会当成性能优化又加回来；写成模型事实，就改不动。
（上一轮记的「这张表在 111 上占 4.90 秒、是单表最贵的一张」是 **OID 用错**，
量的不是这张表——`hwL2IfPortIfIndex` 的真身是 `1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`，
不是 `…5.25.41.1.1.1.1`。）

**第二件事：读哪一列——私有列优先，兜底列接得住。**

两列的 OID 以 `vendor/mibs` 原文为准：

```
hwL2IfPortIfIndex      ::= { hwL2IfEntry  2 }   ->  1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2
dot1dBasePortIfIndex   ::= { dot1dBasePortEntry 2 } -> 1.3.6.1.2.1.17.1.4.1.2
```

**编号必须对着原文核，不靠记忆也不照网上的编号。**
`test/2026-10-13-measure-plan/resolve_oids.py` 直接解析 `vendor/mibs/huawei` 的原文得出编号，
跑一次即可复核。同一张 MIB 在 Observium 浏览器上就把 `hwdbDynFdbTable` 编成 `.29`。

六台实测（有行数）：

| | 111 | 319 | 320 | 362 | 406 | 407 |
|---|---|---|---|---|---|---|
| `hwL2IfPortIfIndex`（私有） | 52 | 18 | **0** | **0** | 58 | 28 |
| `dot1dBasePortIfIndex`（兜底） | **52** | **18** | **28** | **52** | 51 | **28** |

**两台同时缺私有列的设备（320、362）正是没有 `hwL2IfPortIfIndex` 的那两台，
兜底对它们正好有效。** 所以「没有该叶才用 `dot1dBasePortIfIndex`」这条兜底**接得住**，
不需要第三条路。

**选择规则（写死，不看别的）**：

1. `mac_source = 'snmp_l2mam'`：**不读**任何映射列——MAC 表已给 ifIndex。
2. `mac_source = 'snmp'`（Q-BRIDGE）：先读私有列，**有行**就用它；
   0 行或走不完才读兜底列。**两列都没有行时，本设备的端口映射记为缺失**，
   按 §4.5 该轮按失败记，**不拿 `ifIndex = 0` 的 MAC 条目去结算**——
   定位不到端口的条目进了台账也无法处置。
3. `mac_source = 'cli'`：MAC 从 SSH 的 `display mac-address` 文本解析，输出里**自带端口名**，
   同样不需要映射列。

**两列给出的 ifIndex 值是否一致，还没验**——现场只比了行数（私有 52 / 兜底 52、58 / 51 等，
数量相同但没逐值比对）。**在逐值比对通过前，本节只承认「兜底有行」，不承认「兜底等价」。**
这是 §15.1 剩下的缺口，不是可以先写代码后补的细节。

### 4.4 通道三：跨网段 IP 采集与对账（V5-P1-1 修订）


**数据源的真实约束（V6 修正过度声明）**：

**纯 L2 接入交换机通常没有 VLAN SVI，其 ARP 表为空**。V5 表述的"从各纳管交换机采集 ARP 表，天然覆盖所有纳管网段"是过度声明——接入交换机上根本没有可采集的 ARP 条目。

**V6 修正后的采集层次**：

| 交换机类型 | ARP 表内容 | 采集方式 |
|---|---|---|
| 纯 L2 接入（无 SVI） | **空** | 不采集；该设备下终端的 IP 从**其上联 L3 设备**的 ARP 表反查（按 MAC 匹配） |
| 接入层但**兼做本 VLAN 网关**（有 SVI） | 该 VLAN 全部活跃终端 | 同下一行。**现场实测存在此类，不能按「接入层必然无 SVI」筛掉** |
| 汇聚 / 核心 / 网关（有 SVI） | 该 VLAN 全部活跃终端 | **优先 SNMP** `ipNetToMediaPhysAddress`；CLI `display arp` 作回退 |

**「纯 L2 接入通常没有 SVI」是对多数情形的概括，不是判据。** 现场这台 S5720-52P-LI-AC 装在「4#厂房3楼配线间」，接口上是 52 个 GE 接入口，**但同时有 `Vlanif241` 与 `Vlanif300` 两个 SVI 做本 VLAN 网关**，`ipNetToMediaPhysAddress` 实测 42 条，其中 VLAN 241 有 31 条、VLAN 300 有 11 条。判据只能用**实际读到的 SVI**（`switch_svis`），不能用设备在拓扑里的角色或命名。

同一台设备提供了第二个反例：FDB 里有 9 个 VLAN 的 416 条 MAC，其中 `189`、`190`、`191`、`192`、`193`、`195`、`321` 在本机**没有 SVI**（本机只有 `Vlanif241` 与 `Vlanif300`）。即「FDB 里有、ARP 里没有」是正常状态，`l3_reverse` 匹配失败是允许的，不能当成采集异常。

**采集优先级**（同一 MAC 只留一条当前 IP）：

1. **SNMP 优先**：有 SVI 的华为设备用 PySNMP 读 `IP-MIB` 的 `ipNetToMediaPhysAddress`（`SNMP::Info` 的 `at_paddr` / `at_netaddr`）。新设备若只实现 `ipNetToPhysicalPhysAddress`，用同一张表的新叶，不另写扫描器。不占 SSH，不计入 K。
2. **CLI 回退**：仅当该设备 SNMP 不可用。命令 `display arp`，经 Netmiko 下发。与 MAC 的 CLI 回退合并为一次 SSH（§2.2）；合并不了才给该设备再 `K_i += 1`。
3. **本地 ARP 扫描**：只填 NetPulse 主机所在网段、且上面两级都没有的条目。

**网关是哪一台**（V6-P1-12）：采集 L3 设备时把 SVI 写入 `switch_svis(switch_id, vlan_id)`。按交换机在同一个事务里替换，提交前其他会话仍看见旧行。接入端口 `access_vlan = V` 时，网关是 `switch_svis.vlan_id = V` 的那些 L3。先只保留这些设备上的 ARP；仍有多条时，取本轮内存观察里时间最新的一条。没有匹配 SVI 时，退化为本轮全部观察里时间最新的一条。比较不依赖一张不存在的 ARP 历史表。写入台账时同时写 `ip_observed_at`。`switch_svis` 只表示三层网关，不证明二层 VLAN 已经建好。

**`ip_mac_conflict` 的定义**：同一次采集窗口、同一 VLAN 内，同一个 IP 对应两个不同 MAC。同一 MAC 换成新 IP 只更新台账，不算冲突。这个事件**只告警，不投递 `enforce`**。端口阻断只看未授权 MAC 和 §5 的策略。

**来源标记**：结果写入 `device_ledger.ip_address`、`ip_source`（`snmp` / `cli` / `scan` / `l3_reverse`）和 `ip_observed_at`。L2 端口上的终端用 `l3_reverse`。事件表上的 `ip_source` 只是当次事件的副本。

### 4.5 在线/离线判定（V6-P0-2 / V6-P1-7）

`miss_rounds` 在 `device_ledger` 上，一行 MAC 一个计数。结算必须等本轮成功结果收齐，**禁止**每台交换机返回时就把「本表没有的 MAC」加一。那样做，其他交换机的成功采集会把仍在线的终端打成离线。

一次全网调度使用一个 `round_id`。本轮结束后，只根据**本轮采集成功的交换机**结算：

1. MAC 只出现在一台交换机的非上行口：`miss_rounds = 0`，`status = online`，更新 `current_switch_id` 与端口。位置变化时写 `device_location_history`（`appear` / `move`）。
2. 同一轮出现在两台及以上交换机的非上行口：记 `mac_flap`，`miss_rounds = 0`，**不改** `current_port_*`，**不投递** `enforce`。
3. 本轮所有成功表里都没有，且 `current_switch_id` 属于本轮成功采集的交换机：`miss_rounds += 1`（同一 `round_id` 只加一次）。
4. `current_switch_id` 指向的交换机本轮没有成功结果（失败、丢弃、超时或熔断）：该 MAC 的 `miss_rounds` **不增不减**。这些交换机不更新 `last_collect_time`。终态的定义在 §3.1。

Trap 或其它非周期触发的成功采集可以更新 `last_collect_time`，MAC 出现时也可以归零并更新位置，但**不得**因为这次采集给缺席 MAC 加 `miss_rounds`。加一只属于周期结算。本轮周期采集成功时，结算只用这份周期表。周期点之前 60 秒内的另一份成功表，只在本轮周期没有成功时顶上，并且不把这台交换机当成失败。

**投递 `enforce` 必须在本轮结算完成之后**（V6-P0-4）。单台交换机的采集回调只把 MAC 表放进本轮缓冲。先合并、判 `mac_flap`、重算 `suspect_cascade`，再决定告警或阻断。白名单放行先于级联口判断：已授权 MAC 即使在 `suspect_cascade` 口上也不告警、不阻断。

离线阈值对齐交换机 MAC 老化，不用固定的 3 轮。`MAC_AGING_SEC` 默认 **300**，按型号在 PoC 回填。

```
offline_miss_rounds = ceil(MAC_AGING_SEC / P) + 1
miss_rounds >= offline_miss_rounds  →  status = offline，history 记 disappear
```

`P = 60/90/120` 时，阈值分别是 **6 / 5 / 4**。静默终端要先度过老化时间，才允许被标离线。

离线不产生 `unauthorized` 告警。台账行还在时，再次出现按上线或迁移处理，不当成新设备。

**采集健康度是另一路信号：**

```
now - last_collect_time > 2 × P  →  switches.status = stale，事件类型 stale_collection
```

终端 `offline` 与交换机 `stale` 不得互相推导。

---

## 五、 阻断模型

### 5.1 端口角色与白名单式护栏

`switch_ports.role` 取值：`uplink / trusted / user / phone / ap / unknown`。

**白名单式（deny-by-default）**：

| role | 可否执行 `shutdown` / `isolate_vlan` |
|---|---|
| `user` | ✅ 可（且需策略显式放开） |
| `uplink` / `trusted` | ❌ 永不 |
| `phone` / `ap` | ❌ 永不（承载 PoE 与话机，关断影响面大） |
| `unknown` | ❌ 永不，**降级为 `alert`** |

**只有显式标注为 `user` 的端口才可能被阻断**。不确定时不阻断。新纳管端口在人工确认前一律 `unknown`，这是安全默认。

### 5.2 动作分级与策略选择（V6-P1-3）

1. `alert`：仅告警（**上线默认，也是无策略命中时的动作**）
2. `isolate_vlan`：切隔离 VLAN（需预检通过，见 5.5）
3. `shutdown`：关闭端口（最激进）

`shutdown` 与 `isolate_vlan` **都不下发保存命令**（不 `write memory` / 不 `save`）。设备重启后端口回到重启前的启动配置。会保存启动配置的只有 §二十一 里读回成功的那一跳，阻断任务不能复用。

**选择规则**（只看 `enabled = true`）：

1. 候选范围：`port`（`switch_id` + `port_ifindex` 都命中）优先于 `switch`（只命中交换机），再优先于 `global`。
2. 同一范围只允许一条启用中的策略。启用时写入 `scope_key`：`global`、`switch:{switch_id}` 或 `port:{switch_id}:{port_ifindex}`。禁用时把 `scope_key` 置为 NULL。该列唯一。达梦的 UNIQUE 必须允许多个 NULL，多条禁用策略才能共存；这一点由 §15.6 确认。两条启用中的同一范围在数据库层冲突并返回 `409`。不能只靠先 SELECT 再 INSERT（V6-P1-10）。
3. 没有候选：动作就是 `alert`，不投递 `enforce` 任务。
4. 只有动作不是 `alert`、且端口没有 `suspect_cascade` / `enforce_suppressed`、且本轮没有 `mac_flap` 时才入阻断队列。告警只写 `detection_events`。`skipped_protected`、`skipped_cascade`、`binding_violation` 也只写 `detection_events`，不写 `block_records`。
5. 同一 `switch_id` 与 `port_ifindex` 已有 `block_records.result = success` 且 `released = false`，并且采集仍看到阻断效果时，不再投递 `enforce`。`shutdown` 看 `admin_status` 仍是 down；`isolate_vlan` 看 `access_vlan` 仍是这条记录对应的策略 VLAN。解除成功并把 `released` 写成 true 之后，下一轮才允许再次下发。采集看到端口已经回到启动配置时，记录保持 `released = false`。从一致变成不一致的那一轮写 `detection_events`，`event_type = block_drift`。之后的轮次在再次下发成功前不重复写。下一轮允许再入队。下发前另写一份 `port_config_snapshots`。设备确认成功后，把这条记录的 `snapshot_id` 改到新快照，旧快照行保留。同一端口不另插第二条未释放成功记录。再下发仍然不保存。要停掉自动阻断，走解除接口或 `enforce_suppressed`。

白名单 `valid_to` 已过或 `status != active` 时，该 MAC 视为未授权，再走上面的策略。判定以当时联查白名单为准，不以 `device_ledger.is_authorized` 缓存为准。

### 5.3 白名单绑定语义

| 白名单类型 | MAC 出现在绑定端口 | MAC 出现在其他端口 |
|---|---|---|
| `bind_type=global` | 放行 | 放行 |
| `bind_type=port` | 放行 | **放行但记 `binding_violation` 事件并告警，不阻断** |

设计取舍：绑定外**不阻断**。理由是便携设备跨工位接入是常态，绑定更多是资产管理诉求而非安全诉求；若绑定外即阻断，误伤率会高到无法运营。若后续确需强制绑定，应作为独立策略项并默认关闭。

### 5.4 单端口多 MAC 保护（V5-P2-1 修订）

**作用域仅限 `role='user'` 的端口**。`uplink`/`trusted`/`phone`/`ap`/`unknown` 端口本就永不阻断，对其计算 `suspect_cascade` 无意义——V5 的示例（"话机端口设为 3"）是错的，因为话机端口早已不可阻断。

**V6 规则**：
1. 每轮结算时重算 `role='user'` 端口的 MAC 数。大于阈值（端口 `mac_count_threshold` 优先于全局 `PORT_MAC_THRESHOLD`，默认 5）则 `suspect_cascade = true`；**小于或等于阈值则清除为 false**。标记不是粘住的。
2. `suspect_cascade` 端口上的未授权 MAC **只告警、禁止自动阻断**，需人工确认；
3. 阈值覆盖示例：**办公区用户口设为 3**（允许话机+PC 共口），**服务器区用户口设为 1**。

### 5.5 隔离 VLAN 预检（V5-P1-4 修订）

**V5 的缺陷**：把"预检结论"塞进 `switch_ports.isolate_vlan_id`，一列三义——既可能是"预检通过且 VLAN=X"，也可能是"预检失败"，还可能是"从未预检"。无法区分状态，也无法判断结果是否过期。

**V6 拆为三列**：

| 列 | 含义 |
|---|---|
| `isolate_vlan_id` | **预检通过的 VLAN 号**（仅在 status='pass' 时有效） |
| `precheck_status` | `pass` / `fail` / `unknown`（默认） |
| `precheck_time` | 预检完成时间 |

**怎样才是 `pass`**（两条都要满足。第 2 条尚未读完，或出口叶样本未通过时，保持 `unknown`，不记 `fail`）：

1. 当场只读能在这台华为上看到策略指定的 VLAN。用 Q-BRIDGE-MIB 的 `dot1qVlanStaticName`，**但只对本次要判的那一个 VLAN 做定点 GET**（`dot1qVlanStaticName.<vid>`），**禁止 walk 整张 VLAN 表**。理由见下方「为什么不能 walk」。看不到就 `fail`，并说明要先在设备上建好该 VLAN。第一版不下发创建 VLAN 的命令。`switch_svis` 不能代替这次读取。

   > **为什么不能 walk 整张 VLAN 表（现场实测）**：S5720-52P-LI-AC 预建了 VLAN 1–4094，`dot1qVlanStaticName` 走一遍 **78.71 秒**，`dot1qVlanStaticEgressPort` **65–67 秒**，且 4094 行的 `dot1qVlanStaticName` **全部为空**。按 `PRECHECK_TTL = 1 小时` × 200 台算，per-host 锁的占用是 **200 × 70s ≈ 3.9 小时/小时**，不可接受。定点 GET 只读 1 个实例，**成本 < 1 秒**。
   >
   > 附带一个结论：**不能靠 `dot1qVlanStaticName` 是否为空来判断 VLAN 是否存在**——这台设备上「名字为空」和「VLAN 不存在」是同一种表现。判断依据只能是定点 GET 是否报 `noSuchInstance`。
2. 需要跨交换机到达时，最短上联都放行了这个 VLAN。远端终点是其他已纳管华为上、本次预检已经读到 `dot1qVlanStaticName` 且含该 VLAN 的交换机，不用 `switch_svis`。还有华为这次还没读完时，本条保持 `unknown`，不把未读当成没有。全部读完且没有任何远端含该 VLAN：上联集合为空，本条记 `pass`，只在本机隔离。空集合禁止猜一条 trunk，也禁止改 trunk（V6-P1-12）。存在远端终点时，只检查通往它的最短上联；等长的两条都要放行，更长的旁路不查。回到已经离开的交换机的边不延伸。没有简单路径，或跳数大于 `TRUNK_VLAN_MAX_HOPS = 8`，则 `fail`。这些边上的 `collected_at` 须在 60 分钟内，否则该边不能用。本机隔离不看邻居时间。
   「是否放行」与第 1 条同一次 SNMP 只读，不读 `switch_ports.allowed_vlans`，也不调用 §二十一。候选叶是 Q-BRIDGE-MIB 的 `dot1qVlanStaticEgressPorts`，同样**只对路径上那一个 VLAN 做定点 GET**（`dot1qVlanStaticEgressPorts.<vid>`），不 walk 整表。端口号优先用 `hwL2IfPortIfIndex`，没有该叶再用 `dot1dBasePortIfIndex`。§15.1 的华为样本确认该叶对得上放行集合之前，存在远端终点时本条不能判 `pass`。本机隔离不读这一叶。

   **采集路径不碰 VLAN 表，写成硬约束。** §4.3 的周期采集**不读** `dot1qVlanTable` 的任何叶——VLAN 信息由接口侧（`dot1qPvid`、`dot1dBasePortIfIndex`）与 `switch_svis` 得出。这条不是为了省时间，是为了防止以后有人为了「补 VLAN 名称」把 4094 行的 walk 加回采集路径，从而把 `T_round` 拉高几十倍。§2.5 的 `T_p95` 与 §2.1 的 `T_round` 都**不含** VLAN 表耗时；`T_snmp` 因此也不含。

`PRECHECK_TTL = 1 小时`。`now - precheck_time > PRECHECK_TTL`，或 VLAN / 上联 allowed VLAN 刚被改过，都视为过期，必须重跑。过期期间 `precheck_status` 可以留着旧值，执行端认时间，不认过期的 `pass`。

**执行规则**：`isolate_vlan` 之前必须同时满足：`precheck_status = pass`、未过期、端口 `link_type = access`、`voice_vlan` 为空、预检 VLAN 与策略 VLAN 一致。任一不满足就拒绝并降级 `alert`。下发时再查一次第 2 条用过的邻居。已超过 60 分钟，则这次降级 `alert`，并把该端口 `precheck_status` 置为 `unknown`、清空 `precheck_time`。本机隔离不看邻居时间。不把 trunk / hybrid 口改成 access 来凑隔离。预检只读：上联没放行时不得顺手改 trunk。要追加 VLAN 只能走 §二十一，阻断路径不能调用它。

### 5.6 配置快照与回滚（V6-P1-4）

1. `shutdown` 或 `isolate_vlan` 下发**前**，把该端口写入 `port_config_snapshots`：`link_type`、`access_vlan`、`native_vlan`、`allowed_vlans`（文本，不用数组）、`voice_vlan`、`admin_status`、`port_role`。
2. 下发通道按动作分开，两条都不写启动配置：
   - `shutdown`：写凭证是 `snmp_write_community_encrypted`，或 SNMPv3 的 `snmp_v3_user` 加上已加密的 auth/priv。这些列有值时，用 PySNMP 把 `IF-MIB` 的 `ifAdminStatus` 设为 `down(2)`。这只改运行态。写凭证为空，或 SET 被拒绝，再经 Netmiko 下发 `shutdown`。禁止用 `snmp_community_encrypted` 做 SET。
   - `isolate_vlan`：经 Netmiko 下发 §九 的命令。效果对照 PacketFence 的 `_setVlan`（把 access VLAN 改成策略 VLAN），命令在本方案里重写。不使用它的 RADIUS CoA。
   - 解除阻断走原通道：SNMP 把 `ifAdminStatus` 设回 `up(1)`，或按快照把 access VLAN 设回 `original_vlan`。
3. 设备确认成功后才插入 `block_records`，`result = success`，`released = false`，并带上 `snapshot_id` 与 `original_vlan`。该端口已有未释放成功记录时，不另插一行，按 §5.2 第 5 条把 `snapshot_id` 改到新快照。设备返回失败时也留一行审计，但 `result = failed` 且 `released = true`，不能被解除接口当成未释放阻断。纯告警、`skipped_*` 和 `block_drift` 不写 `block_records`。
4. **单一真相原则**：下发给设备的变更**不回写** `switch_ports` 的配置列，一律由采集轮询回写。
5. 解除阻断必须指向一条 `result = success` 且 `released = false` 的 `block_records`。按它当前的 `snapshot_id` 恢复。没有这条记录就拒绝，返回 `409`。运行态已经等于该快照时，把记录标 `released = true`，不再下发恢复命令。运行态不同则按快照恢复，设备确认成功后才标 `released`。恢复失败则保持 `released = false`，在 `audit_logs.detail` 记下失败原因。这条记录仍可再次解除。

### 5.7 误判保护

人工把 `block_records.is_false_positive` 标为真之后，按 `(policy_id, switch_id, port_ifindex)` 统计**连续**误判次数。中间若有一条 `result = success` 且未被标误判的记录，计数清零。达到 `max_consecutive_false`（默认 3）时，把该端口的 `enforce_suppressed` 置为 true 并告警，**不修改**策略行的 `action`。global 策略没有「只对一个端口改动作」的列，改原策略会波及所有端口（V6-P1-10）。该口此后只告警，直到人工清除 `enforce_suppressed`。已经下发的阻断仍按 §5.6 从对应快照回滚。

---

## 六、 核心时序图

### 6.1 检测链路（三通道 + 采集健康度分离）

```mermaid
sequenceDiagram
    autonumber
    participant SW as 交换机
    participant TL as Trap Listener
    participant MQ as Redis 队列
    participant SCH as SSH 调度器
    participant ENG as 检测引擎
    participant DB as 数据库

    Note over SW,TL: 通道一：Trap 不结算 miss_rounds，也不推迟周期轮询
    SW->>TL: UDP linkUp(ifIndex)
    TL->>TL: 10s 去抖。距上次 MAC 采集不足 60s 则丢弃。uplink 丢弃
    TL->>MQ: 仅在需要时投递 collect_task

    Note over MQ,ENG: 通道二：所有采集 worker 共用一个队列
    MQ->>SCH: 周期采集（per-host 锁，持有者续租）
    SCH->>SW: 仅华为。基础 community 上走 Q-BRIDGE。标准表为空或 walk 失败才 Netmiko
    alt 采集成功
        SW-->>SCH: MAC 列表
        SCH-->>ENG: 放入本轮缓冲。此处不加 miss_rounds
        ENG->>DB: update switch.last_collect_time
    else 失败、丢弃、超时或熔断
        SCH-->>DB: 不改 miss_rounds，不更新 last_collect_time
    end

    Note over ENG,DB: 本轮收口之后才结算，才允许阻断
    ENG->>ENG: 合并成功 MAC 表。多口冲突记 mac_flap
    ENG->>DB: 按 4.5 结算 miss_rounds，重算 suspect_cascade
    ENG->>ENG: 白名单放行优先，再匹配策略
    alt 需要阻断
        ENG->>DB: insert detection_events
        ENG->>MQ: 投递 enforce_task
    else 仅告警或放行
        ENG->>DB: 需要时 insert detection_events
    end

    Note over SCH,DB: 通道三：有 SVI 的 L3。冲突只告警
    SCH->>SW: SNMP ARP，带 VLAN context，并写 switch_svis
    SW-->>ENG: mac 到 ip
    ENG->>DB: 回填 ip_address、ip_source、ip_observed_at
```

### 6.2 阻断链路（白名单式护栏 + 预检）

```mermaid
sequenceDiagram
    autonumber
    participant ENG as 检测引擎
    participant POL as 策略引擎
    participant SNAP as 配置快照
    participant SCH as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库

    ENG->>POL: 本轮结算后的 MAC@switch@port
    POL->>DB: 读 role、白名单、suspect_cascade、enforce_suppressed、策略

    alt role 非 user
        POL->>DB: detection_events skipped_protected
    else 白名单有效且绑定允许
        POL-->>ENG: allow
    else bind_type=port 且端口不在绑定内
        POL->>DB: detection_events binding_violation
        POL-->>ENG: allow
    else suspect_cascade 或 enforce_suppressed
        POL->>DB: detection_events，只告警
    else 本轮 mac_flap
        POL->>DB: detection_events mac_flap，不阻断
    else 该端口已有未释放的成功阻断
        POL-->>ENG: 不投递 enforce
    else 动作是 alert 或无策略
        POL->>DB: detection_events
    else 动作不是 alert
        alt isolate_vlan 但预检或端口类型不通过
            POL->>DB: detection_events，只告警，不改端口
        else shutdown，或 isolate_vlan 且预检通过
            POL->>SNAP: 下发前快照
            POL->>SCH: enforce，等待锁，持有者续租
            SCH->>DEV: shutdown 优先 SNMP set。isolate_vlan 走 CLI。都不保存
            alt 设备返回成功
                POL->>DB: block_records result=success，released=false
            else 设备返回失败
                POL->>DB: block_records result=failed，released=true
            end
            Note over POL,DB: 不回写 switch_ports
        end
    end
```

### 6.3 手动解除阻断 / 外部接口联动

```mermaid
sequenceDiagram
    autonumber
    participant ITSM as ITSM/OA
    participant API as FastAPI /external
    participant AUTH as 鉴权(幂等+签名)
    participant SNAP as 配置快照
    participant SCH as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库

    ITSM->>API: POST /external/ports/unblock（Bearer + HMAC + Nonce）
    API->>AUTH: 验签、nonce、身份与 client_id 均取自 Token
    API->>DB: insert api_idempotency(client_id, idem_key, 响应为空)
    alt 唯一约束冲突
        API->>DB: 回查既有行
        alt 响应已回填
            API-->>ITSM: 返回首次响应，不再执行
        else 仍在执行
            API-->>ITSM: 409，请稍后重试
        end
    else 插入成功，只有这一方继续
        API->>DB: 查找 result=success 且 released=false 的记录
        alt 没有可解除的记录
            API->>DB: 回填 409
            API-->>ITSM: 409
        else 有记录
            API->>SNAP: 按 snapshot_id 读取
            API->>SCH: enqueue enforce（等待锁，不抢占）
            SCH->>DEV: 按快照恢复端口
            alt 设备确认恢复成功
                API->>DB: 标记 released，写 audit_logs，回填幂等响应
                API-->>ITSM: 回执
            else 恢复失败
                API->>DB: 保持 released=false，在 audit_logs.detail 记下原因，回填失败
                API-->>ITSM: 失败。该记录仍可再次解除
            end
        end
    end
```

---

## 七、 数据模型

### 7.1 设计约束

- **MAC 归一化**：所有入口统一转为小写冒号分隔 `aa:bb:cc:dd:ee:ff`，入库前正则校验。连字符 `AA-BB-CC-DD-EE-FF` 和思科点分 `aabb.ccdd.eeff` 都要先转成这一格式。
- **端口标识**：`port_ifindex`（定位用）+ `port_name`（展示用），阻断与绑定以 ifIndex 为准。
- **时间**：达梦列类型是 `TIMESTAMP`。应用层写入 UTC。`updated_at` 由 SQLAlchemy `onupdate` 维护，不建数据库触发器。
- **数据库**：开发库就是达梦 DM8。ORM 只用标准 SQLAlchemy 类型，见 §17.1。空库只执行 §7.4 的 26 张 `CREATE`。§7.5 只处理已经建过、外键仍是 `ON DELETE CASCADE` 的旧库。以后换库只改这两处 SQL，不改 §7.3 的模型。
- **审计留存**：审计与历史类表**禁止** `ON DELETE CASCADE`，设备删除走软删除。
- **写入时机**：`device_location_history` **仅在新增/迁移/消失时写入**。
- **模型与 DDL 一致**：`backend/netpulse/models.py` 已按 §7.3 补上 `CredentialProfile` 与 `switches` 的 5 个新列，两个外键均带 `ondelete="RESTRICT"`，两条 `CHECK` 与 §7.4 一致。`switch_ports` 顺带补齐了 `Index('ix_port_role')` 与 `ondelete='CASCADE'`。空库与 `dm8-NetPulse` 上的实际表结构已核对相符。
- **凭证只有一个真相**：`credential_profiles` 是 SNMP / SSH 凭证的真相来源，`switches` 只存引用。`switches` 上原有的 `*_encrypted` 列降级为**解析快照**，由服务端在登记、改绑或显式 resolve 时写入，不接受请求体直填。优先级语义见 §7.6。
- **软删除**：不提供 `DELETE FROM switches`。`is_active = false` 后，采集、Trap 触发、阻断都跳过该设备。凭证档案同理，只停用不删除。

### 7.2 表清单（26 张）

**凭证与核心资产**：`credential_profiles`、`switches`、`switch_ports`、`switch_svis`、`port_config_snapshots`
**白名单与台账**：`whitelists`、`whitelist_bindings`、`device_ledger`、`device_location_history`
**检测与阻断**：`detection_events`、`block_policies`、`block_records`
**拓扑**：`lldp_neighbors`
**权限与鉴权**：`users`、`roles`、`permissions`、`user_roles`、`role_permissions`、`api_clients`、`api_tokens`、`api_idempotency`
**运维与审计**：`audit_logs`、`config_backups`、`alert_channels`、`task_runs`、`switches_deleted_log`

> 初稿写 23 张，并把未给 DDL 的表退回 V4，会丢掉 V5 才有的 `miss_rounds`。该做法已撤销。空库只执行 §7.4，26 张表都在那里 `CREATE`。`api_clients` 用来给幂等键一个稳定主体。`switch_svis` 用来定义「这个 VLAN 的网关是哪台 L3」（V6-P1-12）。`credential_profiles` 是 SNMP / SSH 凭证预设的真相来源（§7.6），`switches` 只引用它。
>
> **本节的「不再增加第 26 张表」已随凭证档案撤销。** 该约束原本只针对 `COLLECT_REPLICAS`（写在 Redis 键，不建表）与 §二十一 的 `op_state`（挂在 `api_idempotency` 的列上），两者仍然成立、仍然不建表。撤销的是「表总数止于 25」这个整体封顶，理由见 §7.6：`switches` 上逐台填 community 与 SSH 口令，导致一次全网改密要改 N 行，且任何一次导出都可能把 N 份口令一起带走。

### 7.3 关键模型定义

```python
# ---------- 凭证档案：SNMP / SSH 预设。真相来源（V7 §7.6） ----------
class CredentialProfileModel(Base):
    __tablename__ = 'credential_profiles'
    __table_args__ = (
        UniqueConstraint('name', name='uq_credential_profile_name'),
        CheckConstraint("kind IN ('snmp', 'ssh')", name='ck_credential_profile_kind'),
        # USM 规定 priv 必须与 auth 同时存在。安全级别由这两列推导，不另存列，见 §7.6.9.2
        CheckConstraint(
            "snmp_priv_protocol IS NULL OR snmp_auth_protocol IS NOT NULL",
            name='ck_credential_profile_snmp'),
        Index('ix_credential_profile_kind', 'kind', 'enabled'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    kind = Column(String(10), nullable=False)   # snmp / ssh
    vendor = Column(String(50), nullable=False)  # 一期只接受 huawei
    description = Column(String(765))
    # SNMP 字段，仅 kind='snmp' 使用。枚举与必填规则见 §7.6.9
    snmp_version = Column(String(10), default='v2c')   # v1 / v2c / v3
    snmp_community_encrypted = Column(String(255))      # v3 下必须为空
    snmp_write_community_encrypted = Column(String(255))  # v3 下必须为空。空则 shutdown 走 Netmiko
    snmp_v3_user = Column(String(64))
    snmp_auth_protocol = Column(String(20))             # MD5 / SHA。PySNMP 的 SHA-2 不开放，华为不支持
    snmp_auth_key_encrypted = Column(String(255))       # 至少 8 字符
    snmp_priv_protocol = Column(String(20))             # DES / 3DES / AES-128 / AES-192 / AES-256
    snmp_priv_key_encrypted = Column(String(255))       # 至少 8 字符
    # SSH 字段，仅 kind='ssh' 使用
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(150))
    ssh_password_encrypted = Column(String(255))
    enabled = Column(Boolean, default=True)   # 软删除。仍被引用时不允许停用
    revision = Column(Integer, default=1)     # 每次内容变更 +1，不因停用而变
    created_by = Column(String(150))          # 取自会话用户，不取自请求体
    updated_by = Column(String(150))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------- 交换机：补 is_active（V5-P1-5） + 凭证档案引用（V7 §7.6） ----------
class SwitchModel(Base):
    __tablename__ = 'switches'
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    ip_address = Column(String(50), nullable=False, unique=True)
    vendor = Column(String(50))          # 第一版只接受 huawei。其他品牌见 §九 TODO
    # 型号由 sysDescr 采集回写，**不由人工填**。人工填的值会被一次探测覆盖——
    # 这是有意的：设备自报的身份比人抄的准。认不出型号时保持原值不动，见 §4.3.1。
    model = Column("model", String(100), quote=True)  # 达梦 MODEL 是保留字，必须加引号
    # 引用的是档案，不是真相。以下 *_encrypted 是解析快照，不接受请求体直填。
    snmp_profile_id = Column(Integer, ForeignKey('credential_profiles.id', ondelete='RESTRICT'))
    ssh_profile_id = Column(Integer, ForeignKey('credential_profiles.id', ondelete='RESTRICT'))
    snmp_version = Column(String(10), default='v2c')
    snmp_community_encrypted = Column(String(255))       # 解析快照。禁止用于 SET
    snmp_write_community_encrypted = Column(String(255)) # 解析快照。空则 shutdown 走 Netmiko
    snmp_v3_user = Column(String(64))
    snmp_auth_protocol = Column(String(20))              # 如 SHA
    snmp_auth_key_encrypted = Column(String(255))
    snmp_priv_protocol = Column(String(20))              # 如 AES
    snmp_priv_key_encrypted = Column(String(255))
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(150))
    ssh_password_encrypted = Column(String(255))
    # 解析时记下的档案版本。低于档案当前 revision 即「待生效」，见 §7.6
    snmp_profile_revision = Column(Integer)
    ssh_profile_revision = Column(Integer)
    credential_resolved_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(20), default='online')
    is_active = Column(Boolean, default=True)    # 软删除。false 时不再采集、不再阻断
    arp_via_cli = Column(Boolean, default=False) # 仅 ARP 走 CLI 时 K_i += 1。已因 MAC 回退加过 1 的，合并进同一次 SSH，不再加第二次。K 不乘 T_round
    # MAC 采集路径，一次探测后落库，不由请求体直填。见 §4.3.1
    # 默认 unknown 而不是 snmp：未探测就按 SNMP 采，在不提供 FDB 的固件上会拿到「成功的空表」，
    # 按 §4.3 的空表语义被当成「这台交换机没有 MAC」，进而按 §4.5 把在线终端打成离线。
    # snmp / snmp_l2mam 都不占 SSH，§2.2 的 K_i 只看派生位 mac_via_snmp，不看具体哪张 MIB
    mac_source = Column(String(10), default='unknown')  # unknown / snmp / snmp_l2mam / cli
    mac_source_checked_at = Column(DateTime(timezone=True), nullable=True)
    last_collect_time = Column(DateTime(timezone=True), nullable=True)
    last_backup_time = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------- 端口：预检三列拆分（V5-P1-4）+ 级联标记 ----------
class SwitchPortModel(Base):
    __tablename__ = 'switch_ports'
    __table_args__ = (
        UniqueConstraint('switch_id', 'port_ifindex', name='uq_port_ifindex'),
        Index('ix_port_role', 'role'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192), nullable=False)
    description = Column(String(765))
    role = Column(String(20), default='unknown')   # 仅 'user' 可被阻断
    admin_status = Column(String(10), default='up')
    oper_status = Column(String(10), default='down')
    link_type = Column(String(20), default='access')  # access/trunk/hybrid，采集回写
    access_vlan = Column(Integer)                  # 由采集回写，下发不回写
    native_vlan = Column(Integer)                  # 由采集回写，下发不回写
    allowed_vlans = Column(Text)                   # 文本，不用数组。由采集回写，下发不回写
    voice_vlan = Column(Integer)                   # 非空则禁止 isolate_vlan
    poe_enabled = Column(Boolean, default=False)
    mac_count = Column(Integer, default=0)
    suspect_cascade = Column(Boolean, default=False)   # 每轮重算。大于阈值置位，小于或等于阈值清除
    enforce_suppressed = Column(Boolean, default=False)  # 误判达阈值后只告警，不改策略 action
    mac_count_threshold = Column(Integer, default=5)
    isolate_vlan_id = Column(Integer)              # 仅 precheck_status='pass' 时有效
    precheck_status = Column(String(10), default='unknown')   # pass/fail/unknown（V6 拆分）
    precheck_time = Column(DateTime(timezone=True), nullable=True)   # 过期需重跑
    last_poll_time = Column(DateTime(timezone=True), nullable=True)


class SwitchSviModel(Base):
    """L3 设备上的 SVI。按交换机在同一事务里替换，用来判断接入 VLAN 的网关。"""
    __tablename__ = 'switch_svis'
    __table_args__ = (UniqueConstraint('switch_id', 'vlan_id', name='uq_switch_svi'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    vlan_id = Column(Integer, nullable=False)
    collected_at = Column(DateTime(timezone=True), default=utcnow)


class PortConfigSnapshotModel(Base):
    __tablename__ = 'port_config_snapshots'
    __table_args__ = (Index('ix_snapshot_port_time', 'switch_id', 'port_ifindex', 'created_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='RESTRICT'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192))
    link_type = Column(String(20))
    access_vlan = Column(Integer)
    native_vlan = Column(Integer)
    allowed_vlans = Column(Text)           # 不用 ARRAY
    voice_vlan = Column(Integer)
    admin_status = Column(String(10))
    port_role = Column(String(20))
    reason = Column(String(64))
    consumed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 检测事件：补完整枚举（V5-P1-7） ----------
class DetectionEventModel(Base):
    __tablename__ = 'detection_events'
    __table_args__ = (
        Index('ix_event_time_type', 'created_at', 'event_type'),
        Index('ix_event_mac', 'mac_address'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(30), nullable=False)
    # 枚举：unknown_device / unauthorized / binding_violation / ip_mac_conflict /
    #       mac_flap / mac_move / port_down / stale_collection /
    #       skipped_protected / skipped_cascade / block_drift
    mac_address = Column(String(17))
    ip_address = Column(String(50))
    ip_source = Column(String(20))     # V6 新增：snmp/cli/scan/l3_reverse
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(192))
    port_role = Column(String(20))
    source_channel = Column(String(20))     # trap/poll/scan
    severity = Column(String(10), default='info')
    handled = Column(Boolean, default=False)
    detail = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 台账：补齐 V5 已有列与 V6 新列（V6-P0-2） ----------
# 其余列沿用 V5 DeviceLedgerModel，不要退回 V4。
class DeviceLedgerModel(Base):
    __tablename__ = 'device_ledger'
    __table_args__ = (Index('ix_device_last_seen', 'last_seen'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    ip_address = Column(String(50), index=True)
    ip_source = Column(String(20))          # snmp/cli/scan/l3_reverse
    ip_observed_at = Column(DateTime(timezone=True))  # 本轮选中的那条 ARP 的时间
    hostname = Column(String(300))
    vendor_oui = Column(String(300))
    device_type = Column(String(150))
    fingerprint = Column(String(100))
    department = Column(String(150))
    owner = Column(String(150))
    current_switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    current_port_ifindex = Column(Integer)
    current_port_name = Column(String(192))
    status = Column(String(20), default='online')   # online/offline
    miss_rounds = Column(Integer, default=0)        # 见 §4.5，禁止每台交换机各自加一
    is_authorized = Column(Boolean, default=False)  # 缓存。判定以联查白名单为准
    first_seen = Column(DateTime(timezone=True), default=utcnow)
    last_seen = Column(DateTime(timezone=True), default=utcnow)


# ---------- 策略：补 CHECK 约束（V4-P2-22） ----------
class BlockPolicyModel(Base):
    __tablename__ = 'block_policies'
    __table_args__ = (
        CheckConstraint(
            "(scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'port' AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)",
            name='ck_policy_scope'),
        UniqueConstraint('scope_key', name='uq_policy_scope_key'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    scope_type = Column(String(20), default='global')
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'))
    port_ifindex = Column(Integer)
    action = Column(String(20), default='alert')
    isolate_vlan_id = Column(Integer)      # 策略指定的隔离 VLAN（与预检结论比对）
    enabled = Column(Boolean, default=True)
    scope_key = Column(String(80))         # 仅 enabled 时非空，UNIQUE；禁用置 NULL
    max_consecutive_false = Column(Integer, default=3)
    created_at = Column(DateTime(timezone=True), default=utcnow)
```

```python
# ---------- 调用方主体：幂等键挂在这里，不挂在 Token 上（V6-P1-2） ----------
class ApiClientModel(Base):
    __tablename__ = 'api_clients'
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_name = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# 本类取代 V4 的 ApiTokenModel。V4 的 client_name 列不再作为身份。
class ApiTokenModel(Base):
    __tablename__ = 'api_tokens'
    id = Column(Integer, primary_key=True, autoincrement=True)
    token_hash = Column(String(128), nullable=False, unique=True)
    client_id = Column(Integer, ForeignKey('api_clients.id'), nullable=False)
    scopes = Column(String(255))
    hmac_secret_encrypted = Column(String(255))
    expires_at = Column(DateTime(timezone=True))
    last_used_at = Column(DateTime(timezone=True))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 幂等：按 client_id 唯一。响应为空表示仍在执行 ----------
class ApiIdempotencyModel(Base):
    __tablename__ = 'api_idempotency'
    __table_args__ = (UniqueConstraint('client_id', 'idem_key', name='uq_idem'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_id = Column(Integer, ForeignKey('api_clients.id'), nullable=False)
    idem_key = Column(String(64), nullable=False)      # approval_ticket_id / ticket_id
    request_fingerprint = Column(String(64))           # SHA-256 十六进制。不一致则 409
    op_state = Column(String(20))                      # 仅 §二十一：planned/applying/applied/failed/refused
    response_status = Column(Integer)                  # 空 = in_progress
    response_body = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True))
```

> Token 轮换时多个 Token 指向同一个 `api_clients` 行，幂等键不变。`client_name` 在 `api_clients` 上唯一，两个系统不能共用一个名字。请求体里的名字一律忽略。
>
> 并发时只有插入成功的请求可以执行副作用。冲突后若 `response_body` 仍为空，返回 `409`，调用方稍后用同一键重试。用 `INSERT` 捕获达梦的唯一约束错误，再按同一规则回查。不写 `ON CONFLICT`。`op_state` 只给 §二十一 使用。白名单和解除阻断保持 NULL，仍按响应体是否为空判断进行中。

> §7.3 的 `CheckConstraint` 需补充导入：`from sqlalchemy import CheckConstraint`。

### 7.4 达梦建表语句

可执行脚本是 `sql/dm8/001_schema.sql`，在业务用户 `NETPULSE` 下执行。`sql/dm8/002_legacy_fk.sql` 只给旧库，空库不执行。脚本文件保存为 UTF-8。这台镜像里的 disql 读脚本时按 GBK 预扫描，UTF-8 的 `。` `，` `（）` `「」` 会把换行吃进注释，随后把 `BIGINT` 报成 `-2007`。交给 disql 之前先转成 GBK。转码只为通过预扫描，实例 `GLOBAL_CHARSET` 仍是 UTF-8。达梦把 `MODEL` 当作保留字，不加引号就建不了表，查询也写不成。交换机型号列因此写成 `"model"`，ORM 使用 `quote=True`。

```sql
-- 达梦 DM8。空库只执行本段。不要再执行 §7.5，也不要再 ADD COLUMN。
-- 自增 BIGINT IDENTITY，布尔 TINYINT，大字段 CLOB，时间 TIMESTAMP。主键和外键都是 BIGINT。
-- 水平分区表的主键必须包含分区键。四张分区表因此使用 (id, 时间列)。能出现汉字的 VARCHAR 已按 UTF-8 乘 3，见 §17.2。
-- api_idempotency 的业务唯一索引不含时间列，写成 GLOBAL。
-- §15.6 若达梦拒绝这个 GLOBAL 唯一索引，则这张表不分区，按 expires_at 删除过期行。
-- 初始分区上界是 2026-11-01。早于该时刻的行进第一分区，之后由 INTERVAL 按月自动增加。

-- 1. 凭证档案。SNMP / SSH 预设的真相来源，见 §7.6。
-- switches 有外键引用本表，所以它必须排在 switches 之前。
-- 加密列与 switches 上同名列口径一致；凭证明文与密文都不进列表与详情响应。
-- 版本、auth/priv 算法枚举与必填规则见 §7.6.9。算法名不建 CHECK，只建下面两条跨列与开关约束。
CREATE TABLE credential_profiles (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    kind                            VARCHAR(10)  NOT NULL,   -- snmp / ssh。决定另外半张表哪些列会被读
    vendor                          VARCHAR(50)  NOT NULL,   -- 一期只接受 huawei
    description                     VARCHAR(765),
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',   -- v1 / v2c / v3
    snmp_community_encrypted        VARCHAR(255),               -- v3 下必须为空
    snmp_write_community_encrypted  VARCHAR(255),               -- v3 下必须为空。空则 shutdown 走 Netmiko
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),                -- MD5 / SHA。不开放 PySNMP 的 SHA-2，华为不支持
    snmp_auth_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    snmp_priv_protocol              VARCHAR(20),                -- DES / 3DES / AES-128 / AES-192 / AES-256
    snmp_priv_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    enabled                         TINYINT DEFAULT 1,       -- 软删除。仍被引用时拒绝停用
    revision                        INTEGER DEFAULT 1,       -- 内容变更 +1
    created_by                      VARCHAR(150),
    updated_by                      VARCHAR(150),
    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_credential_profile_name UNIQUE (name),
    CONSTRAINT ck_credential_profile_kind CHECK (kind IN ('snmp', 'ssh')),
    -- 安全级别由 auth / priv 两列推导，不另存列。USM 规定 priv 必须与 auth 同时存在，见 §7.6.9.2
    CONSTRAINT ck_credential_profile_snmp CHECK (
        snmp_priv_protocol IS NULL OR snmp_auth_protocol IS NOT NULL
    )
);
CREATE INDEX ix_credential_profile_kind ON credential_profiles(kind, enabled);

-- 2. 交换机。snmp_profile_id / ssh_profile_id 引用凭证档案。
-- 档案不可物理删除，故用 RESTRICT；即使有人绕过应用层 DROP 档案，也不会留下悬空引用。
CREATE TABLE switches (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    ip_address                      VARCHAR(50)  NOT NULL UNIQUE,
    vendor                          VARCHAR(50),
    "model"                         VARCHAR(100),
    snmp_profile_id                 BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT,
    ssh_profile_id                  BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT,
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',
    snmp_community_encrypted        VARCHAR(255),     -- 解析快照，不是真相，见 §7.6
    snmp_write_community_encrypted  VARCHAR(255),
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),
    snmp_auth_key_encrypted         VARCHAR(255),
    snmp_priv_protocol              VARCHAR(20),
    snmp_priv_key_encrypted         VARCHAR(255),
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    snmp_profile_revision           INTEGER,          -- 低于档案 revision 即待生效
    ssh_profile_revision            INTEGER,
    credential_resolved_at          TIMESTAMP,
    status                          VARCHAR(20) DEFAULT 'online',
    is_active                       TINYINT DEFAULT 1,
    arp_via_cli                     TINYINT DEFAULT 0,
    -- MAC 采集路径，一次探测后落库，不由请求体直填。见 §4.3.1
    -- 默认 unknown 而非 snmp：未探测就按 SNMP 采，在不提供 FDB 的固件上会拿到「成功的空表」
    -- snmp / snmp_l2mam 都不占 SSH，K_i 只看派生位 mac_via_snmp
    mac_source                      VARCHAR(10) DEFAULT 'unknown',
    mac_source_checked_at           TIMESTAMP,
    last_collect_time               TIMESTAMP,
    last_backup_time                TIMESTAMP,
    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_switches_mac_source CHECK (mac_source IN ('unknown', 'snmp', 'snmp_l2mam', 'cli'))
);

-- 3. 用户。role 列保留，但不再参与鉴权。
CREATE TABLE users (
    id             BIGINT IDENTITY(1,1) PRIMARY KEY,
    username       VARCHAR(150) NOT NULL UNIQUE,
    password_hash  VARCHAR(255) NOT NULL,
    role           VARCHAR(20) DEFAULT 'viewer',
    is_active      TINYINT DEFAULT 1,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 4. 端口。native_vlan 与 allowed_vlans 只由采集回写。
CREATE TABLE switch_ports (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id             BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex          INTEGER NOT NULL,
    port_name             VARCHAR(192) NOT NULL,
    description           VARCHAR(765),
    role                  VARCHAR(20) DEFAULT 'unknown',   -- 仅 'user' 可被阻断
    admin_status          VARCHAR(10) DEFAULT 'up',
    oper_status           VARCHAR(10) DEFAULT 'down',
    link_type             VARCHAR(20) DEFAULT 'access',    -- access/trunk/hybrid
    access_vlan           INTEGER,                        -- 由采集回写
    native_vlan           INTEGER,                        -- 由采集回写
    allowed_vlans         CLOB,                           -- 文本，禁止用数组。由采集回写
    voice_vlan            INTEGER,                        -- 非空则禁止 isolate_vlan
    poe_enabled           TINYINT DEFAULT 0,
    mac_count             INTEGER DEFAULT 0,
    suspect_cascade       TINYINT DEFAULT 0,
    enforce_suppressed    TINYINT DEFAULT 0,
    mac_count_threshold   INTEGER DEFAULT 5,
    isolate_vlan_id       INTEGER,          -- 仅 precheck_status='pass' 且未过期时有效
    precheck_status       VARCHAR(10) DEFAULT 'unknown',   -- pass/fail/unknown
    precheck_time         TIMESTAMP,
    last_poll_time        TIMESTAMP,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

-- 5. 某台 L3 上有哪些 SVI。网关判断和 §二十一 的终点只用这张表。
CREATE TABLE switch_svis (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id    BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    vlan_id      INTEGER NOT NULL,
    collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_switch_svi UNIQUE (switch_id, vlan_id)
);

-- 6. 端口配置快照。RESTRICT：误执行 DELETE 时不能把回滚数据级联掉。
CREATE TABLE port_config_snapshots (
    id             BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id      BIGINT NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    port_ifindex   INTEGER NOT NULL,
    port_name      VARCHAR(192),
    link_type      VARCHAR(20),
    access_vlan    INTEGER,
    native_vlan    INTEGER,
    allowed_vlans  CLOB,             -- 文本，禁止用数组类型
    voice_vlan     INTEGER,
    admin_status   VARCHAR(10),
    port_role      VARCHAR(20),
    reason         VARCHAR(64),
    consumed       TINYINT DEFAULT 0,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_snapshot_port_time
    ON port_config_snapshots(switch_id, port_ifindex, created_at);

-- 7. 白名单
CREATE TABLE whitelists (
    id                 BIGINT IDENTITY(1,1) PRIMARY KEY,
    mac_address        VARCHAR(17) NOT NULL UNIQUE,
    device_name        VARCHAR(300),
    device_type        VARCHAR(150),
    department         VARCHAR(150),
    owner              VARCHAR(150),
    bind_type          VARCHAR(20) DEFAULT 'global',
    status             VARCHAR(20) DEFAULT 'active',
    valid_from         TIMESTAMP,
    valid_to           TIMESTAMP,
    approval_ticket_id VARCHAR(64),
    source             VARCHAR(20) DEFAULT 'manual',
    created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_wl_ticket ON whitelists(approval_ticket_id);

-- 8. 白名单端口绑定
CREATE TABLE whitelist_bindings (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    whitelist_id  BIGINT NOT NULL REFERENCES whitelists(id) ON DELETE CASCADE,
    switch_id     BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex  INTEGER NOT NULL,
    port_name     VARCHAR(192),
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_wl_binding UNIQUE (whitelist_id, switch_id, port_ifindex)
);

-- 9. 终端台账
CREATE TABLE device_ledger (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    mac_address           VARCHAR(17) NOT NULL UNIQUE,
    ip_address            VARCHAR(50),
    ip_source             VARCHAR(20),
    ip_observed_at        TIMESTAMP,
    hostname              VARCHAR(300),
    vendor_oui            VARCHAR(300),
    device_type           VARCHAR(150),
    fingerprint           VARCHAR(100),
    department            VARCHAR(150),
    owner                 VARCHAR(150),
    current_switch_id     BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    current_port_ifindex  INTEGER,
    current_port_name     VARCHAR(192),
    status                VARCHAR(20) DEFAULT 'online',
    miss_rounds           INTEGER DEFAULT 0,
    is_authorized         TINYINT DEFAULT 0,
    first_seen            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_seen             TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_device_ip   ON device_ledger(ip_address);
CREATE INDEX ix_device_seen ON device_ledger(last_seen);

-- 10. 位置历史。主键含 changed_at，满足分区键必须进入主键。
CREATE TABLE device_location_history (
    id            BIGINT IDENTITY(1,1) NOT NULL,
    mac_address   VARCHAR(17) NOT NULL,
    switch_id     BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex  INTEGER,
    port_name     VARCHAR(192),
    ip_address    VARCHAR(50),
    change_type   VARCHAR(20),
    changed_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, changed_at)
)
PARTITION BY RANGE (changed_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_dlh_mac_time ON device_location_history(mac_address, changed_at);

-- 11. 检测事件。主键含 created_at。
CREATE TABLE detection_events (
    id              BIGINT IDENTITY(1,1) NOT NULL,
    event_type      VARCHAR(30) NOT NULL,
    mac_address     VARCHAR(17),
    ip_address      VARCHAR(50),
    ip_source       VARCHAR(20),
    switch_id       BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex    INTEGER,
    port_name       VARCHAR(192),
    port_role       VARCHAR(20),
    source_channel  VARCHAR(20),
    severity        VARCHAR(10) DEFAULT 'info',
    handled         TINYINT DEFAULT 0,
    detail          CLOB,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_event_time_type ON detection_events(created_at, event_type);
CREATE INDEX ix_event_mac ON detection_events(mac_address) GLOBAL;

-- 12. 策略。禁用时 scope_key 必须为 NULL。达梦 UNIQUE 要允许多个 NULL。
CREATE TABLE block_policies (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                    VARCHAR(300) NOT NULL,
    scope_type              VARCHAR(20) DEFAULT 'global',
    switch_id               BIGINT REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex            INTEGER,
    action                  VARCHAR(20) DEFAULT 'alert',
    isolate_vlan_id         INTEGER,
    enabled                 TINYINT DEFAULT 1,
    scope_key               VARCHAR(80),
    max_consecutive_false   INTEGER DEFAULT 3,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_policy_scope_key UNIQUE (scope_key),
    CONSTRAINT ck_policy_scope CHECK (
        (scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR
        (scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR
        (scope_type = 'port'   AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)
    )
);

-- 13. 阻断记录
CREATE TABLE block_records (
    id                BIGINT IDENTITY(1,1) PRIMARY KEY,
    policy_id         BIGINT REFERENCES block_policies(id) ON DELETE SET NULL,
    mac_address       VARCHAR(17),
    switch_id         BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex      INTEGER,
    port_name         VARCHAR(192),
    action_taken      VARCHAR(20),
    cmd_sent          CLOB,
    original_vlan     INTEGER,
    snapshot_id       BIGINT REFERENCES port_config_snapshots(id) ON DELETE SET NULL,
    result            VARCHAR(20),
    is_false_positive TINYINT DEFAULT 0,
    operator          VARCHAR(150),
    ticket_id         VARCHAR(64),
    released          TINYINT DEFAULT 0,
    released_by       VARCHAR(150),
    released_at       TIMESTAMP,
    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_block_time ON block_records(created_at);
CREATE INDEX ix_block_port ON block_records(switch_id, port_ifindex);

-- 14. LLDP 邻居。按 switch_id 在同一事务里替换。
CREATE TABLE lldp_neighbors (
    id                  BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id           BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    local_port_ifindex  INTEGER,
    remote_sys_name     VARCHAR(300),
    remote_chassis_id   VARCHAR(100),
    remote_port_desc    VARCHAR(300),
    matched_switch_id   BIGINT,
    collected_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_lldp_neighbor UNIQUE (switch_id, local_port_ifindex, remote_chassis_id)
);
CREATE INDEX ix_lldp_switch_time ON lldp_neighbors(switch_id, collected_at);

-- 15–18. RBAC
CREATE TABLE roles (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    code        VARCHAR(32) NOT NULL UNIQUE,
    name        VARCHAR(192) NOT NULL,
    description VARCHAR(765)
);
CREATE TABLE permissions (
    id    BIGINT IDENTITY(1,1) PRIMARY KEY,
    code  VARCHAR(64) NOT NULL UNIQUE,
    name  VARCHAR(192) NOT NULL
);
CREATE TABLE user_roles (
    id       BIGINT IDENTITY(1,1) PRIMARY KEY,
    user_id  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id  BIGINT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    CONSTRAINT uq_user_role UNIQUE (user_id, role_id)
);
CREATE TABLE role_permissions (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    role_id       BIGINT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id BIGINT NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    CONSTRAINT uq_role_perm UNIQUE (role_id, permission_id)
);

-- 19. 调用方主体。client_name 唯一，Token 只引用它。
CREATE TABLE api_clients (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    client_name  VARCHAR(64) NOT NULL UNIQUE,
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 20. Token。身份是 client_id，没有 client_name 列。
CREATE TABLE api_tokens (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    token_hash              VARCHAR(128) NOT NULL UNIQUE,
    client_id               BIGINT NOT NULL REFERENCES api_clients(id),
    scopes                  VARCHAR(255),
    hmac_secret_encrypted   VARCHAR(255),
    expires_at              TIMESTAMP,
    last_used_at            TIMESTAMP,
    is_active               TINYINT DEFAULT 1,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 21. 幂等。op_state 只给 §二十一。
-- 主键含 created_at。业务唯一仍是 (client_id, idem_key)，不把 created_at 加进该索引。
CREATE TABLE api_idempotency (
    id                    BIGINT IDENTITY(1,1) NOT NULL,
    client_id             BIGINT NOT NULL REFERENCES api_clients(id),
    idem_key              VARCHAR(64) NOT NULL,
    request_fingerprint   VARCHAR(64),
    op_state              VARCHAR(20),
    response_status       INTEGER,
    response_body         CLOB,
    created_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    expires_at            TIMESTAMP,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE UNIQUE INDEX uq_idem ON api_idempotency(client_id, idem_key) GLOBAL;

-- 22. 审计。主键含 created_at。
CREATE TABLE audit_logs (
    id           BIGINT IDENTITY(1,1) NOT NULL,
    username     VARCHAR(150),
    action       VARCHAR(64) NOT NULL,
    target_type  VARCHAR(32),
    target_id    VARCHAR(64),
    detail       CLOB,
    ip_source    VARCHAR(64),
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_audit_time ON audit_logs(created_at);
CREATE INDEX ix_audit_user ON audit_logs(username) GLOBAL;

-- 23. 配置备份。RESTRICT，避免误删交换机时级联掉备份。
CREATE TABLE config_backups (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    content     CLOB NOT NULL,
    size_bytes  INTEGER,
    checksum    VARCHAR(64),
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_backup_time ON config_backups(created_at);

-- 24. 告警通道
CREATE TABLE alert_channels (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    name          VARCHAR(192) NOT NULL,
    channel_type  VARCHAR(20) NOT NULL,
    config_json   CLOB,
    enabled       TINYINT DEFAULT 1,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 25. 任务运行。RESTRICT。
CREATE TABLE task_runs (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    task_name   VARCHAR(100) NOT NULL,
    switch_id   BIGINT REFERENCES switches(id) ON DELETE RESTRICT,
    status      VARCHAR(20) DEFAULT 'running',
    message     CLOB,
    started_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP
);
CREATE INDEX ix_task_name_time ON task_runs(task_name, started_at);

-- 26. 软删除留痕。不引用 switches，避免和「禁止 DELETE」互相卡住。
CREATE TABLE switches_deleted_log (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT,
    switch_name VARCHAR(300),
    operator    VARCHAR(150),
    reason      VARCHAR(765),
    deleted_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 界面默认账号。登录用户名 admin，口令原文 admin。库存 pbkdf2，不存明文。
-- users.role 仍不参与鉴权，这里保持列默认 viewer。已有同名用户时不覆盖口令。
INSERT INTO users (username, password_hash, is_active)
SELECT 'admin', 'pbkdf2_sha256$200000$674d03171415ece0$cbcdafcbc720c417ed9b9e881f880282beb391a8e53e86e09eeea2ea1220ec78', 1
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM users WHERE username = 'admin');
```

### 7.5 旧库外键修正（V5-P0-1 修订）

空库不要执行本节。`switches_deleted_log`、`is_active` 和全部 26 张表的 `CREATE` 只在 §7.4。

**凭证档案的增量脚本另走一个文件。** 已按旧版建过 25 张表的库，执行 `sql/dm8/003_credentials.sql`：它建 `credential_profiles`，并给 `switches` 加 5 个新列（`snmp_profile_id`、`ssh_profile_id`、`snmp_profile_revision`、`ssh_profile_revision`、`credential_resolved_at`）。空库不执行它——空库的 §7.4 已经带这些列。已建过的库里 `switches` 上的 `*_encrypted` 列**不删、不清空**，留作未绑定档案时的直填凭证（§7.6），因此不需要数据迁移，`switches` 也不会因为加列而失去可用凭证。

本节只用于已经按旧脚本建过、`config_backups.switch_id` 或 `task_runs.switch_id` 仍是 `ON DELETE CASCADE` 的库。要改的是级联行为，不是再加一列。列不全的旧库按空库重建，不在这里逐列 `ADD`。

旧库若 `api_tokens` 仍有 `client_name`、没有 `client_id`：按 `client_name` 去重插入 `api_clients`，回填 `client_id`。之后鉴权只读 `client_id`。新库的 `api_tokens` 在 §7.4 里直接带 `client_id`。

```sql
-- 先查出外键名再删除，然后按下面的名字重建。不写 DROP CONSTRAINT IF EXISTS。
-- SELECT constraint_name FROM user_constraints
--  WHERE table_name = 'CONFIG_BACKUPS' AND constraint_type = 'R';
-- ALTER TABLE config_backups DROP CONSTRAINT <constraint_name>;
ALTER TABLE config_backups ADD CONSTRAINT config_backups_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;

-- task_runs 同样先查后删，再执行：
ALTER TABLE task_runs ADD CONSTRAINT task_runs_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;
```

> 删除一台交换机的唯一路径：`UPDATE switches SET is_active = false`，并插入 `switches_deleted_log`。不执行 `DELETE FROM switches`。`port_config_snapshots`、`config_backups`、`task_runs` 使用 `ON DELETE RESTRICT`，避免有人误删时把回滚数据和审计级联掉。`switches` 的两个档案外键同样是 `RESTRICT`，理由见 §7.6。

### 7.6 凭证档案：预设、引用与解析

**要解决的问题。** 原设计把 SNMP community 和 SSH 口令直接放在 `switches` 上，登记一台填一次。200 台就是 200 份 community、200 份口令散在 200 行里。后果有三个：一次全网改密要改 200 行；任何人导出交换机清单就会带走 200 份口令；新同事登记设备时不知道该填哪个口令，只能去问人或翻文档。

**做法（V7）。** 引入 `credential_profiles` 作为凭证的**唯一真相**，交换机只存引用。登记交换机时用户填名称、IP，再从下拉里各选一个 SNMP 档案与 SSH 档案即可。

#### 7.6.1 为什么是"档案 + 引用"而不是别的

| 备选 | 问题 |
|---|---|
| 保持逐台直填 | 就是上面三个后果。一期已经这样了，靠约束改不掉 |
| 只在 `users` 上存账号，靠人 | 设备账号与登录账号是两回事；换人接手后不知道原来用的是哪个设备账号 |
| 存进外部密钥库（Vault） | 一期没有引入新中间件的预算，且达梦单库部署下多一个故障点。预留 `description` 与 `vendor` 字段，将来加 `external_ref` 列即可对接，不改引用模型 |

分层优先级的思路来自 Oxidized：它的 `vars:` 是全局预设，model / group 可以覆盖，每节点由 source 的一列映射进来，解析顺序是 node → group/model → 全局。我们取这个思路，但**只保留两级**（档案、设备），不引入 group 和 model——一期没有分组，也没有第二种设备形态，加了没人用。

`ntopng` 是本条的反面教材：它每台设备各存一份 SNMP 读/写 community 与 v3 九字段，另有一个 Preferences 默认值用于预填，新建设备时填一遍模板即可。默认值预填值得学，"逐台各存一份"不学。

#### 7.6.2 档案的种类

**用一张表，不拆两张表。** 表里用 `kind` 区分 SNMP 与 SSH，交换机侧对应 `snmp_profile_id` 和 `ssh_profile_id` 两个外键：

- `kind = 'snmp'`：只使用 SNMP 列。版本、安全级别与 auth/priv 算法的完整规则见 **§7.6.9**，不要在这里简化描述。
- `kind = 'ssh'`：只使用 SSH 列。`ssh_username` 与 `ssh_password_encrypted` 必填，`ssh_port` 默认 22。

拆成两张表会让同一个概念分居两处，列表、审计、停用逻辑全都要写两遍；合成一张则只需一个 `kind`，两类档案的增删改查与审计完全共用。

**写两个 `CHECK`，但不为算法名建 `CHECK`。** `ck_credential_profile_kind` 兜住 `kind` 本身——它是决定另外半张表哪些列会被读的开关，值错了读路径会静默返回空。`ck_credential_profile_snmp` 兜住「USM 规定 priv 必须与 auth 同时存在」这一条跨列不变式，与 §7.3 的 `ck_policy_scope` 同类。算法名**不**建 `CHECK`，理由是与 §七 的 `event_type` 同一口径：值写错不会静默，PySNMP 在建 USM 用户时会直接抛异常，而 `kind` 写错不会。

**一台交换机绑两份档案（各一个），不是一份档案同时管 SNMP 和 SSH。** 两者的认证方式、轮换周期和责任人通常都不同（community 由网络组管，SSH 账号由设备管理员管），合成一份会导致改 community 时被迫连带改 SSH 口令，或者反过来。组合爆炸也是理由：3 份 SNMP × 3 份 SSH 若合成就是 9 份档案，分开只有 6 份。

#### 7.6.3 引用与解析

`switches` 有两个外键。`switches` 上原有的 `*_encrypted` 列**不删**，但降级为**解析快照**：

> **resolve 语义**：服务端把档案里的值解密后重新加密，写进 `switches` 对应列，同时写 `snmp_profile_revision` / `ssh_profile_revision` = 档案当前的 `revision`，以及 `credential_resolved_at`。登记时自动 resolve 一次。改绑档案时 resolve 一次。改档案本身**不**触发 resolve。

之所以保留快照而不是让采集路径每次去 JOIN 档案：§4.3、§4.4、§5.6、§九、§10.1、§二十一 全都在读 `switches` 上那几列。改成 JOIN 会让六处已闭合的读路径同时改动，而它们各自都已经通过审计。保留快照，读路径一行都不用动。

代价是两处可能不一致：`revision` 就是那个对账用的版本戳。

- `switches.snmp_profile_revision == 档案.revision` → **已生效**
- `snmp_profile_revision < 档案.revision` → **待生效**。交换机仍用快照里的旧凭证继续采集（旧口令没被设备改掉前这是对的），列表页显示「待生效」
- `snmp_profile_id IS NULL` → **未绑定**，用的是本行直填的凭证（§7.6.6）。这类行没有 `revision` 可对账
- `snmp_profile_id IS NOT NULL` 但快照列全空 → **档案已绑定却无凭证**，这是档案本身建得不全（见 §7.6.6 第 2 条），调度时应跳过而不是记成采集失败
- 档案 `enabled = false` 的交换机一律不进调度（§10.1）

**对账只看 `kind` 对应的那一半列。** SNMP 档案不参与 `ssh_port` 的比对：该列在 §7.4 带 `DEFAULT 22`，达梦会把默认值填进去，于是 SNMP 档案读回来也是 22，拿它判断「这个字段被改过吗」必然误判。SSH 档案同理不参与 SNMP 列。

#### 7.6.4 改档案不会自动改设备

这是刻意的，不是遗漏。

**一次编辑档案，不可能在同一瞬间让 200 台交换机换掉密码。** 设备侧的口令要人一台台改，NetPulse 这一侧只能把"待生效"这件事显式暴露出来，等人改完设备再点 resolve 收口。若做成"改档案即全网生效"，结果是 NetPulse 认为凭证已换、设备却还在用旧口令，表现为全部采集失败，而根因在设备侧——这类故障极难定位。

因此：

1. `PUT /api/v1/credential-profiles/{id}` 只改档案，**不触碰任何 `switches` 行**。
   - **只有凭证字段变了才 `revision + 1`。** 只改名称或说明文字不算内容变更。原因：否则一次「补个备注」会把所有引用该档案的交换机标成「待生效」，界面上冒出一片假的红色，而实际凭证一个字节都没动。
   - 判断「变没变」必须**比明文，不能比密文**。Fernet 每次加密都换随机 IV，同一段口令重加密后密文必然不同；按密文比对会把任何一次保存都判成轮换。
   - 请求体是**部分更新**：只传要改的键。没传的键保持原值，不传等同于「清空」。HTTP 层必须只把 body 里真实存在的键交给服务层——若把缺失的键一律传成 `None`，服务层会读成「把这个字段清空」，一次「只改说明」就能把已有的 community 抹掉。
2. `POST /api/v1/credential-profiles/{id}/resolve` 显式把档案解析到所有引用它的交换机，返回受影响的 `switch_id` 清单与受影响的列数。重复执行是幂等的（结果就是当前档案值）。
3. **resolve 不连接设备**，只改本地加密快照列，不写设备配置，不涉及 §2.4 的 per-host 锁与 §二十一 的 `ops` 队列。它不计入 `K_ssh`。
4. 一期不做凭证连通性校验（设备还没到，且 §15.1 尚未通过）。真机阶段的连通性验证挂在 §15.1。

**轮换顺序固定为：先在设备上换口令 → 再改档案 → 再 resolve。** 反过来做会让 NetPulse 在设备改完的瞬间失联。

#### 7.6.5 停用与删除

档案**只停用不删除**，与 `switches` 同一口径。

- **仍被 `switches` 引用的档案拒绝停用**，返回 `409` 并附引用该档案的 `switch_id` 清单。理由：停用会让这些交换机立刻失去凭证，表现为一批设备同时采集失败，而操作者只想"归档一个不再用的档案"。
- 已停用的档案不出现在登记页的下拉里；已绑定的交换机仍按快照继续工作，直到有人改绑到启用中的档案。
- 外键是 `RESTRICT`：`credential_profiles` 没有 `switches_deleted_log` 那样的留痕表，因为它不存在物理删除路径。

#### 7.6.6 未绑定档案的老设备

`snmp_profile_id` 与 `ssh_profile_id` 都允许为 NULL，用于两种情况：

1. **存量设备**（本条之前登记的）。它们 `*_encrypted` 列里有值，但引用列为 NULL。不做数据迁移，不要求管理员先建档案。列表页显示「直填凭证」。
2. **设备先建台账、后接档案**。允许先绑一个 community 为空的 SNMP 档案（"待接入"档案），设备到场后再改档案并 resolve。

**新增交换机必须绑定 SNMP 档案**，为空返回 `400`。SNMP 是一期唯一的采集主路径（§4.3），不绑定就等于登记了一台注定采集失败的设备。**SSH 档案可以留空**：CLI 回退、配置备份、`isolate_vlan` 和 §二十一 都需要 SSH，留空只意味着这台设备不参与这几条路径，仍正常参与 SNMP 采集。

#### 7.6.7 凭证的可见性

| 位置 | 能看到什么 |
|---|---|
| 档案列表 | `name` / `kind` / `vendor` / 启用状态 / `revision` / 更新时间 / 引用交换机数 / `has_read_community` / `has_write_community` / `has_auth_key` / `has_priv_key` / `has_password` 布尔 |
| 档案详情 | 同上。**不返回任何明文或密文**，与 `users.password_hash`、§8.7 交换机列表同一口径 |
| 交换机列表 | 档案名 + 「已生效 / 待生效 / 未绑定（直填凭证）」标签。**不返回凭证内容** |
| `audit_logs` | `credential_profile.create` / `update` / `deactivate` / `resolve`，`detail` 只记改了哪些**字段名**，不记值 |
| 界面输入框 | 口令、community、auth key、priv key 一律 `type=password` 且可切换显示，写入后不可回填 |

`created_by` / `updated_by` 取自会话用户，不取自请求体（与 §8.1 一致）。

#### 7.6.8 与高危操作的关系

§8.1 已列出 `credential:write` 这个 scope，本次给它具体含义：**凭证档案的建、改、停用、resolve，以及交换机的绑定与改绑。** 一期这些接口只在界面暴露（§8.7），不进入 §8.3 的对外清单，因此一期不校验 scope——界面走会话 Token，`users.role` 又不参与鉴权。这是已知限制，记在 §十八。二期把档案管理放进对外接口时，必须同时接上 scope 与二次确认。

#### 7.6.9 SNMP 版本与算法选择

本节只对 `kind = 'snmp'` 的档案生效。参照对象是 Netdisco 的 `SNMP::Info`（V7 §1.6 已列入）、LibreNMS 的设备表单、ntopng 的 SNMP 设备配置，以及华为 VRP 自己的 `snmp-agent usm-user` 命令参考。

##### 7.6.9.1 版本

`snmp_version` 取三个值：`v1` / `v2c` / `v3`，默认 `v2c`。三者在 PySNMP 里都是同一套 API，只换 `CommunityData` 的 `mpModel`，因此不需要额外的分支代码。

一期现场以华为 VRP 为主，`v1` 保留是因为命令里本来就有、不给就是人为设障，但它不作为默认值也不进向导初值。

##### 7.6.9.2 安全级别由字段推导，不单独存列

LibreNMS 存 `authlevel` 列，ntopng 的 CSV 导入模板里也有 `LEVEL` 字段，`SNMP::Info` 的参数是 `SecLevel => 'authPriv' | 'authNoPriv' | 'noAuthNoPriv'`。**本方案不跟，改为从已填字段推导**，且不新增列：

| `snmp_auth_protocol` | `snmp_priv_protocol` | 推导出的安全级别 |
|---|---|---|
| 空 | 空 | `noAuthNoPriv` |
| 非空 | 空 | `authNoPriv` |
| 非空 | 非空 | `authPriv` |
| 空 | 非空 | **非法**，`400`。USM 规定 priv 必须与 auth 同时存在 |

理由：这三个值完全由另外两列决定，单独存一列就多出一个可能自相矛盾的状态（「`authPriv` 但没填 priv key」），而这个状态在设备侧根本不存在。华为的 CLI 也是这个形状——`authentication-mode` 与 `privacy-mode` 是两个独立的可选关键字，用户填了哪个就是哪一级。`ck_credential_profile_snmp` 把第四行钉在数据库层。

##### 7.6.9.3 auth 算法

华为 VRP 的 `snmp-agent usm-user v3 ... authentication-mode` 官方命令参考只给 **两个值：`md5` 和 `sha`**（SHA-1）。PySNMP 7.1.30 另外实现了 RFC 7630/7860 的 SHA-2 系列，但**华为不支持，本方案不开放**——界面上给了也只会连不上。

`snmp_auth_protocol` 取值：`MD5` / `SHA`。

> **PySNMP 支持的算法集合是华为支持集合的超集，这里取交集。** 不能因为库里能选就把选项摆给用户——SNMPv3 连不上时 PySNMP 抛的是认证失败，排查时很容易先怀疑口令而不怀疑算法。

##### 7.6.9.4 priv 算法

华为 VRP 的 `privacy-mode` 取值为 **`des56` / `3des168` / `aes128` / `aes192` / `aes256`**。注意 `des56` 与 `3des168` 这两个关键字是华为写法，不是 RFC 里的 `DES` 与 `3DES`。档案里存通用名，映射关系在 §7.6.9.5。

`snmp_priv_protocol` 取值：`DES` / `3DES` / `AES-128` / `AES-192` / `AES-256`。

`DES` 保留但不推荐：56 位密钥早已不满足任何合规要求（§十六 的等保 2.0 访问控制项）。之所以还留着，是因为相当一批老华为只支持 `des56`，不给这个选项那批设备就纳管不了。界面在选项后标注「不推荐」。

##### 7.6.9.5 名称到 PySNMP 常量的映射

**库里存人类可读名，OID 与 PySNMP 常量的映射写在代码里，不入库。** OID 是实现细节不是业务事实：PySNMP 升级、厂商各自采用不同草案时，改代码里的映射表即可，入库就成了第二真相，也没法在不查文档的情况下看出某个档案到底连的是什么。

下面三列对应 PySNMP **7.1.30**（`vendor/wheels` 锁定版本）的实际取值，已在该版本的 `pysnmp.hlapi.v3arch.asyncio` 上核对过：

| 档案取值 | 华为 VRP 关键字 | PySNMP 常量 | OID |
|---|---|---|---|
| auth `MD5` | `md5` | `usmHMACMD5AuthProtocol` | `1.3.6.1.6.3.10.1.1.2` |
| auth `SHA` | `sha` | `usmHMACSHAAuthProtocol` | `1.3.6.1.6.3.10.1.1.3` |
| priv `DES` | `des56` | `usmDESPrivProtocol` | `1.3.6.1.6.3.10.1.2.2` |
| priv `3DES` | `3des168` | `usm3DESEDEPrivProtocol` | `1.3.6.1.6.3.10.1.2.3` |
| priv `AES-128` | `aes128` | `usmAesCfb128Protocol` | `1.3.6.1.6.3.10.1.2.4` |
| priv `AES-192` | `aes192` | `usmAesCfb192Protocol` **或** `usmAesBlumenthalCfb192Protocol` | 见下方说明 |
| priv `AES-256` | `aes256` | `usmAesCfb256Protocol` **或** `usmAesBlumenthalCfb256Protocol` | 见下方说明 |

**AES-192 / AES-256 没有标准 OID 归属，这里不拍板，也不能拍板。** 这一格**不要写任何标准 OID**，理由如下（V7 更正前一版把 RFC 7860 写成定义了 `.2.5` / `.2.6`，那是错的）：

- `snmpPrivProtocols`（`1.3.6.1.6.3.10.1.2`）在 IANA 注册下**只有 4 个子节点**：`.1` `usmNoPrivProtocol`、`.2` `usmDESPrivProtocol`、`.3` `usm3DESEDEPrivProtocol`、`.4` `usmAesCfb128Protocol`。**没有 `.5`，也没有 `.6`。**
- **RFC 7860 与 priv 无关。** 它的标题是 *HMAC-SHA-2 Authentication Protocols in USM for SNMPv3*，定义的是 **auth** 一侧（挂在 `snmpAuthProtocols` `1.3.6.1.6.3.10.1.1` 下，该注册点有 7 个子节点）。它是 auth 的扩展，不是 AES-192/256 priv 的定义处。
- AES-128 有标准 OID（`.2.4`，RFC 3826），是因为 RFC 3826 专门为它申请了注册点。**AES-192 / AES-256 从未进过标准注册点。**
- 因此这两档只能落在**企业号**那一族：早期 Cisco/Blumenthal 草案，PySNMP 里分别是 `1.3.6.1.4.1.9.12.6.1.101` / `.102` 与 `1.3.6.1.4.1.9.12.6.1.1` / `.2`。

华为 VRP 实际用哪一族**要现场实测**，挂到 §15.1 的 `T_snmp` 同一轮里做。该结论出来前，这两个取值不得写成确定值，界面上也不得标「推荐」。

处理办法不是先猜一个，而是：**映射表对这两个取值都留着候选**，实现时先试 RFC 7860 那族、失败再试另一族，把实测结论回写到本表。PySNMP 7.1.30 四个常量都在，切换不需要改依赖。在 §15.1 实测出结论前，`AES-192` / `AES-256` 不得写成某一个确定值。

##### 7.6.9.6 各版本下的字段必填

| 版本 | 必填 | 必须为空 |
|---|---|---|
| `v1` | `snmp_community_encrypted` | v3 六个字段全空 |
| `v2c` | `snmp_community_encrypted` | v3 六个字段全空 |
| `v3` | `snmp_v3_user`，以及按 §7.6.9.2 推出的 auth / priv 组合 | `snmp_community_encrypted`、`snmp_write_community_encrypted` |

**`v3` 下 `snmp_write_community_encrypted` 必须为空。** SNMPv3 没有写 community 这回事，读写由 VACM 视图控制。§5.6 的 `shutdown` 优先写 `ifAdminStatus` 时，v3 走的是 `snmp_v3_user` 加 auth/priv 三元组，不是写 community；两处必须一致，否则 v3 设备会因「写凭证为空」而每次都回退到 Netmiko，白占一次 SSH。

##### 7.6.9.7 密钥与 engineID

- **auth key 与 priv key 至少 8 个字符。** USM 要求口令型密钥不短于 8 字符（Net-SNMP 也以 `-a` 创建用户时报同样的下限）。这是应用层校验，超长与过短都返回 `400`，并遵守 §17.2 的按字符计长。
- **不存 engineID。** SNMPv3 的密钥本地化由 PySNMP 在发现 `snmpEngineID` 后自动完成，NetPulse 侧不参与，也不该把 engineID 当成档案的一部分——它属于设备，设备重建后就是新值。
- 密钥可以是口令，也可以是十六进制串，两种都由 PySNMP 处理，档案不区分。界面输入框不校验字符集，避免把合法的十六进制串拒掉。
- §十六 的密码复杂度由设备侧的 SNMP 配置负责；NetPulse 只校验长度下限，不自创复杂度规则。

---

## 八、 对外集成接口规范

### 8.1 鉴权

- `Authorization: Bearer <token>`，token 存哈希，支持过期与 scope 限制。外部接口只认 `api_tokens.scopes`。人机界面只认 `roles` / `permissions` / `user_roles` / `role_permissions`。`users.role` 不再参与鉴权（V6-P2-4）。
- **身份不可自报**：`operator` 取自 Token 主体。`client_id` 取自该 Token 的 `api_tokens.client_id`。请求体里的操作者、`client_name` 一律忽略。
- **防重放**：`X-Timestamp`（Unix 秒，UTC）+ `X-Nonce` + `X-Signature`（HMAC-SHA256，覆盖 method、path、body、timestamp、nonce），时间窗 ±5 分钟。同一 `client_id` 的 nonce 在 Redis 里保留 10 分钟，重复 nonce 直接拒绝。
- **HMAC 字节**：方法大写、路径、十进制时间戳、nonce 这四段用换行 `\n` 连成一段，编码为 UTF-8，然后再接上原始 body 的字节。body 为空时，第四段后面仍保留那个换行，后面是零字节。签名是这些字节的 HMAC-SHA256，十六进制小写。无时区的时间按 UTC 解释。
- **高危操作**：`policy:write`、`credential:write`、`ops:trunk-vlan` 需 scope 授权并二次确认。`credential:write` 具体指凭证档案的建、改、停用、resolve，以及交换机对档案的绑定与改绑，见 §7.6.8。`ops:trunk-vlan` 的 dry-run 只读设备，apply 才改配置，见 §二十一。

### 8.2 幂等

1. **幂等键只取 body 字段**（`approval_ticket_id` / `ticket_id`）。请求头 `Idempotency-Key` 仅作兼容，与 body 不一致时返回 `400`。
2. 归属是 `client_id`，不是 `token_id`，也不是请求里的名字。Token 轮换不影响幂等；两个系统不能共用一个 `client_name`。
3. 插入成功的一方才执行。`response_body` 为空表示还在执行。
4. 冲突后：指纹不同返回 `409`；响应已回填则原样返回首次的 status 与 body，不重复执行；响应仍为空也返回 `409`，不得把空 body 当成成功。白名单和解除阻断的 `request_fingerprint` 存规范化字符串的 SHA-256，十六进制小写，64 字符。原文不入库。顺序固定：方法大写、请求路径、MAC 先归一化为小写冒号、PUT 的 `status` 小写。各段之间用一个换行 `\n` 连接后再哈希。开通没有 `status`，只有三段。同一 `approval_ticket_id` 先开通再停用，哈希不同，返回 `409`。停用使用新的票据号。开通的重放仍返回第一次的响应。解除阻断按本条。§二十一 不把已经回填的 dry-run 响应当成 apply 已经完成，见第 7 条。
5. 用 `INSERT` 捕获达梦的唯一约束错误，然后按同一规则回查。不写 `ON CONFLICT`。
6. `expires_at` 默认 7 天。清理前若 `whitelists.approval_ticket_id` 或 `block_records.ticket_id` 已经有对应业务行，幂等行可以删；之后同一键重放时先查业务表，查到就返回既有结果，不再插入。查不到则拒绝，要求新的票据号，避免静默再执行一次。
7. 例外仅 §二十一，而且只靠 `op_state` 的条件更新，不靠第二条 `INSERT`。指纹仍只含起点 `switch_id`、`port_ifindex` 和 `vlan_id`，不含 `confirm` 与 `dry_run_digest`。同一 `ticket_id` 只有一行。dry-run 把该行写成 `planned` 并填上 `response_body`。apply 执行 `UPDATE ... SET op_state = 'applying' WHERE op_state = 'planned'`，并且指纹与 `dry_run_digest` 都匹配；影响行数是 1 的一方才写设备。写入方同时持有 Redis 锁，键是 `client_id` 与 `ticket_id`。续租按 §2.4，放在独立定时任务上，每 10 秒一次，TTL 用 `LOCK_TTL`。续租失败就停止写设备。锁还在时，另一支 apply 返回 `409`，响应里带当前 `op_state`，不写设备，也不把 dry-run 正文当成成功。「已经写入」指 `response_body` 里已经有该跳的提交结果。只拿到锁，或只把 `op_state` 改成 `applying`，都不算写入。锁过期且还没有任何跳写入：条件更新回 `planned`。已经有跳写入：条件更新为 `failed`，返回已记录的部分结果，不自动撤回。`applied`、`failed`、`refused` 的重放只返回已记录的结果。抢到 `applying` 之后要重走路径；现场摘要不一致且尚未写入任何跳时，把 `op_state` 改回 `planned`。白名单和解除阻断不使用这条例外。

### 8.3 接口清单

| 方法 | 路径 | 幂等键 | 端口定位方式 |
|---|---|---|---|
| POST | `/api/v1/external/whitelists` | `approval_ticket_id` | — |
| PUT | `/api/v1/external/whitelists/{mac}/status` | `approval_ticket_id` | — |
| GET | `/api/v1/external/devices/{mac}` | — | — |
| POST | `/api/v1/external/ports/unblock` | `ticket_id` | **`port_ifindex`** |
| POST | `/api/v1/external/ops/trunk-vlan:dry-run` | `ticket_id` | 起点 **`port_ifindex`** |
| POST | `/api/v1/external/ops/trunk-vlan:apply` | `ticket_id` | 起点 **`port_ifindex`**，body 另带 `dry_run_digest` |

### 8.4 端口定位：ifIndex 为准

- 接口主参数为 `port_ifindex`（整数）。
- 保留 `port_name` 作兼容，但**服务端必须解析为 ifIndex 并校验存在性**，解析不到返回 `404`，**严禁猜测或模糊匹配**。
- 响应回显 `port_ifindex` + `port_name`，便于调用方核对。

### 8.5 示例：OA 审批通过同步白名单

```http
POST /api/v1/external/whitelists HTTP/1.1
Authorization: Bearer <token>
X-Timestamp: 1789045945
X-Nonce: 7f3c1a0e
X-Signature: <hmac-sha256>
Content-Type: application/json

{
  "mac_address": "AA-BB-CC-DD-EE-FF",
  "device_name": "研发部-张三的笔记本",
  "device_type": "Windows Laptop",
  "department": "研发部",
  "owner": "张三",
  "bind_type": "global",
  "approval_ticket_id": "OA-2026-100801",
  "bindings": []
}
```

> `X-Timestamp: 1789045945` 对应 `2026-09-10T13:12:25Z`，响应 `created_at` 是 1 秒后的 `2026-09-10T13:12:26Z`。MAC 入库前归一化为 `aa:bb:cc:dd:ee:ff`。思科点分格式 `aabb.ccdd.eeff` 同样要在入库前转成这一格式。一期只接受 `bind_type = global` 且 `bindings` 为空。`status` 只接受 `active` 和 `disabled`，停用写 `disabled`。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "id": 1024,
    "mac_address": "aa:bb:cc:dd:ee:ff",
    "status": "active",
    "effective": true,
    "created_at": "2026-09-10T13:12:26Z"
  }
}
```

### 8.6 示例：解除端口阻断

```json
POST /api/v1/external/ports/unblock
{
  "switch_ip": "192.168.1.254",
  "port_ifindex": 5,
  "port_name": "GigabitEthernet0/5",
  "ticket_id": "IT-2026-8831"
}
```

没有 `result = success` 且 `released = false` 的 `block_records` 时返回 `409`，不改端口。`result = failed` 的行不能用来恢复。运行态已经等于该记录当前快照时，把记录标 `released = true`，不再下发恢复命令。`operator` 由 Token 主体回填。`restored` 回显该记录 `snapshot_id` 指向的快照，不回显端口当前值。

### 8.7 人机界面（一期）

一期页面用会话 Token，不用外部 HMAC。任一启用用户可以登录。登录后从右上角用户名打开「修改密码」或「退出登录」。修改密码要填写当前口令、新口令和确认口令，审计不记录口令原文。空库执行 `sql/dm8/001_schema.sql` 时写入默认界面用户 `admin`，口令是 `admin`，库中只存 `pbkdf2` 哈希；已有同名用户时不覆盖。`users.role` 仍不参与鉴权，角色表还没有灌入。页面不提供阻断、隔离 VLAN、解除阻断、trunk 追加或拓扑。

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/session` | 登录，返回会话 Token |
| PUT | `/api/v1/session/password` | 已登录用户修改自己的口令。必须提交当前口令。当前口令错误返回 `400`，不使会话失效 |
| GET、POST | `/api/v1/credential-profiles` | 凭证档案列表与新建。`kind` 必填，只接受 `huawei`。响应不含任何凭证明文或密文 |
| GET、PUT | `/api/v1/credential-profiles/{id}` | 档案详情与修改。修改不自动改已绑定的交换机（§7.6.4）。**PUT 是部分更新**：只传要改的键；`credential_resolved_at` 不接受请求体写入 |
| POST | `/api/v1/credential-profiles/{id}/deactivate` | 停用。仍被交换机引用时返回 `409` 与引用清单。不删除行。body 可省略 |
| POST | `/api/v1/credential-profiles/{id}/resolve` | 把档案解析到所有引用它的交换机。不连设备，只改本地快照，返回受影响清单 |
| GET、POST | `/api/v1/switches` | 列表与登记。登记只接受 `vendor=huawei`，且 `snmp_profile_id` 必填。响应不含 community 或 SSH 口令 |
| PUT | `/api/v1/switches/{id}/credentials` | 改绑档案。body 带 `snmp_profile_id` / `ssh_profile_id`，写入后立即 resolve。`name`、`ip_address`、`vendor` 不受影响 |
| POST | `/api/v1/switches/{id}/deactivate` | 停用并写 `switches_deleted_log`，不删除行 |
| GET、POST | `/api/v1/switches/{id}/ports` | 列端口、手工写角色 |
| GET、POST | `/api/v1/whitelists` | 界面上的全局白名单。`source=manual`，不走外部幂等键 |
| PUT | `/api/v1/whitelists/{mac}/status` | 界面上启用或停用 |
| GET | `/api/v1/devices` | 台账列表。没有采集时为空 |
| GET | `/api/v1/events` | 告警列表。只读 |
| GET | `/api/v1/audit-logs` | 审计列表 |
| GET | `/api/v1/wizard/replicas` | 预览 `W_init`，不写 `COLLECT_REPLICAS` |
| GET | `/api/v1/wizard/replicas/current` | 读当前已保存的副本数 |
| POST | `/api/v1/wizard/replicas` | `confirm=true` 才写入 |

列表最多返回 200 行。静态页面在 `frontend/static`，Vue 3.5.43 与 Element Plus 2.14.7 用各自锁定包里的浏览器构建。Vis-network 不在这一期。

**「资产 → 凭证档案」页**新增在「交换机」之前，分 SNMP 与 SSH 两个分组。SNMP 分组的表单是名称、说明、版本、读 community、写 community；选 `v3` 时读 community 与写 community 两项禁用并置空（§7.6.9.6），改为展开 v3 用户、auth 协议、auth 密钥、priv 协议、priv 密钥。auth 协议只给 `MD5` / `SHA`，priv 协议给 `DES`（标注不推荐）/ `3DES` / `AES-128` / `AES-192` / `AES-256`。**安全级别不单独做输入框**，由已填的 auth/priv 组合推导后在表单下方显示当前级别（`noAuthNoPriv` / `authNoPriv` / `authPriv`），让操作者看见结论而不给出一个能填错的输入项（§7.6.9.2）。SSH 分组的表单是名称、说明、端口、用户名、口令。列表显示引用交换机数与 `revision`，并提供「停用」和「解析到设备」两个动作。「解析到设备」要二次确认，确认框里写明受影响的交换机数量。

**交换机登记表单随之收缩**：名称、IP、型号、SNMP 档案下拉、SSH 档案下拉，共五项。community、SSH 用户、SSH 口令三个输入框移除。SNMP 档案为必选；SSH 档案下拉带一个「暂不绑定」选项，并在选项说明里写清留空的后果是这台设备不参与 CLI 回退、配置备份、隔离 VLAN 与 §二十一。交换机列表新增两列，显示档案名与状态标签。

---

## 九、 厂商适配

第一版只实现华为 VRP。纳管只接受 `vendor = huawei`。其他品牌的请求返回 `400`，不入库。Netmiko 的 `device_type = huawei` 由代码按 `vendor` 选定，不作为请求字段，也不另加列。凭证档案的 `vendor` 同样只接受 `huawei`，且只能被 `vendor=huawei` 的交换机引用——不为其他品牌预留档案行，以免档案列表里出现当前用不上的凭证。

| 厂商 | Netmiko `device_type` | MAC 主路径 | MAC 的 CLI 回退 | 验证 |
|---|---|---|---|---|
| 华为 VRP | `huawei` | **两级 SNMP**：① 基础 community 上的 `dot1qTpFdbPort`（索引 `dot1qFdbId` + MAC）；② 华为私有 `hwdbDynFdbTable`（`1.3.6.1.4.1.2011.5.25.42.2.1.3`，列 4，索引 = MAC6+VLAN+VSI 名，见 §4.3.2）。端口映射优先 `hwL2IfPortIfIndex`，否则 `dot1dBasePortIfIndex`。`community@vlan` 为空不单独触发 CLI。**按 `switches.mac_source` 在这两级与 CLI 之间分叉，见 §4.3.1**。⚠ 现场 S5720 / V200R010 与 S2700 / V100R006 走的都是第 ② 级，第 ① 级的标准表在 agent 树里不存在 | `display mac-address`，由 ntc-templates 的 `huawei_vrp_display_mac-address` 解析 | V200：**样本已取 + 模板已复核**（416 条，四列齐全，缺端口 0 / 缺 VLAN 0）；V600：未取 |

**SSH 算法前置条件（V7 实测后新增，必须写进纳管检查）。** CLI 回退、配置备份、`isolate_vlan`、§二十一 全部依赖 SSH，而 SSH 的第一步是 KEX 协商——**协商不上，下面全部不可用，而且报错发生在登录之前，不会提示「口令错了」**。设备侧只提供的算法必须与 paramiko 3.5.1 的 KEX 表（§1.6）有交集，交集为空就要在纳管前发现，而不是等到采集时才发现。

| 设备实测 | 提供的 KEX | 能否用 |
|---|---|---|
| S5720-52P-LI-AC / V200R010C00SPC600 | 仅 `diffie-hellman-group-exchange-sha1`、`diffie-hellman-group14-sha1` | **paramiko 5.x 交集为空，不可用**；paramiko 3.5.1 可用（实测连接成功） |

**纳管时就要做 SSH KEX 预检**（只建连、不断连，不执行任何命令），并把它作为该设备 `mac_source` 探测的前置：SSH 连不上时 `mac_source` 不可能探测成 `cli`，此时按 `unknown` 处理并直接报「SSH 不通」，不要再浪费一轮去试 SNMP 回退。预检结果与 §4.3.1 的 `mac_source` 一起呈现，不另建一张表。

**`ssh server key-exchange` 不作为解法。** 华为确实有这条命令可以配置服务端 KEX 算法列表，但公开的命令参考覆盖的是 **V200R024 及以后**的机型（S7700 V200R024C00 等）。**V200R010 是否支持未经验证**，且现场禁止改动设备配置，因此本方案不依赖它。

> CLI 列是回退，不是主路径。分页用该驱动的 `screen-length 0 temporary`，不自写分页状态机。验证责任在 §15.1。`pf::Switch::Huawei` 的 RADIUS / CoA 不采用。

**隔离 VLAN**：`port access vlan N`。只对 `link_type = access` 且没有 voice VLAN 的端口下发。trunk / hybrid 口拒绝，不先改成 access。`shutdown` 优先是 `ifAdminStatus = down(2)`，不是 CLI。

**ARP 的 CLI 回退**：`display arp`。

**TODO（后期，本版不实现）**：思科 IOS/IOS-XE、思科 NX-OS、H3C Comware、锐捷 RGOS、中兴交换机。这里不写它们的 `device_type`、MIB 上下文或命令。海康摄像头不是交换机，不登录，后期也不作为交换机适配。

**共识要点**：阻断下发**不保存配置**，设备重启后端口自动恢复。任何会话都不得调用 `save_config()`。唯一会保存启动配置的是 §二十一，而且只保存读回已经成功的那一跳。

---

## 十、 SSH 调度器与容量规划

### 10.1 调度规则

- 所有采集 worker 共用一个 `collect` 队列。不按 IP 哈希分队列。
- **per-host 锁**（Redis，带持有者标识、续租和 `LOCK_TTL`）：同一交换机同时只有一个会话。续租在独立定时任务上，不在被 Netmiko 或 SNMP 堵住的线程上。续租失败则停止写设备。阻断和 §二十一 都等待锁，不取消正在运行的采集。超时先关 SSH 再解锁。运维任务一次只锁当前这一跳，写完或失败后释放，再处理下一台。
- **队列**：采集走 `collect`，阻断走 `enforce`，上联 VLAN 追加走 `ops`。同一 `worker-enforce` 镜像里两个进程，一个只消费 `enforce`，一个只消费 `ops`。不新增镜像，不自动改副本数。不把 `ops` 算进 `K_ssh`，也不因此改 §2.2、§2.3。
- 只调度 `is_active = true` 且 `vendor = huawei` 的交换机。
- **超时与熔断**：`CIRCUIT_FAILS = 5`。同一台连续 5 次失败或超时，投递前记为终态「熔断」。丢弃不计数，也不清零。一次成功就清零。熔断后的休息时间是 `min(P × 2^k, 15 分钟)`，k 从 0 开始。试探成功后关闭熔断。熔断期间不改 `miss_rounds`，也不刷新 `last_collect_time`。超过 `2 × P` 记 `stale_collection`。
- **Netmiko 为同步阻塞库**：只在 Celery worker 里用，且只用于 CLI 回退、配置备份、`isolate_vlan` 和 §二十一 的逐跳追加。正因为阻塞，所以不做会话抢占。SNMP walk 超时只结束这一次请求；有 SSH 套接字时才先关套接字再解锁。

### 10.2 并发度容量表（V6-P0-1）

```
W ≥ Σ(T_round,i) / P
```

`T_round,i` 的定义在 §2.1。下表是 **CLI 回退包络**，不是 SNMP 主路径的建议配置。数字沿用 V6 已核算的结果：每台每轮一次 MAC SSH，`T = 4s`，`K(P) = 1 + P/1800 + P/3600`，包络内 `T_round = T × K(P)`，占用率不超过 70%。SNMP 主路径的副本数按 §2.5 的工时相加，不把 `T_snmp` 乘上 `K_ssh`。样本不够前，向导初值 8 / 18 / 48 不是这张表的替代，也不是建议 `W`。

| 规模 N | P | K | 理论下限 W | **建议配置** | S | 占用率 |
|---|---|---|---|---|---|---|
| 20 | 60s | 1.050 | 1.40 | **2** | 42s | 70% |
| 50 | 60s | 1.050 | 3.50 | **5** | 42s | 70% |
| 200 | 90s | 1.075 | 9.56 | **14** | 61s | 68% |

超过 200 台不给建议配置。全网 CLI 回退时，把 N、实测会话秒数和实际 `K(P)` 代入包络，确认 `S ≤ P` 之后再做 §15.2。通过之前没有可对外的 W。SNMP 主路径超过 200 台同样不给建议值，按 §2.5 的 `T_p95` 核算。

ARP 改走 CLI 时，先按 §2.2 合并进同一次 SSH，用实测 `T_merge` 重算，不要把全网 K 写成 2.2。只有合并不了的设备才 `K_i += 1`。SNMP 仍然是控制 SSH 会话数的主要手段。

LLDP（30 分钟）与配置备份（1 小时）已经在 `P/1800` 与 `P/3600` 里。周期一改，K 跟着改，上表作废。

**VLAN 表不在任何一张容量表里。** `dot1qVlanTable` 走一遍在这台现场设备上要 65–79 秒（4094 行，见 §5.5），放进任何一张表都会把结论彻底带偏。§5.5 已改为按 VLAN 定点 GET（< 1 秒），且 §4.3 的采集路径**不读**这张表。`T_round`、`T_snmp`、`Load`、`W_rec` 都不含它。`mac_source = 'cli'` 的设备额外计入的只是那一次 SSH 会话，**不含** VLAN 表的读表时间。

---

## 十一、 部署形态

| 容器 | 职责 | 备注 |
|---|---|---|
| nginx | 静态资源 + 反向代理 | |
| api | FastAPI | 多副本 |
| worker-collect | 采集/对账 | 常驻。份数是 `COLLECT_REPLICAS`（§2.5）。任务结束不注销。全网 CLI 回退时，已生效的份数不得低于 §10.2 包络 |
| worker-enforce | 同一镜像两个进程：一个只消费 `enforce`，一个只消费 `ops` | 不新增镜像。trunk 的 SSH 不占住阻断进程。两者都等待 per-host 锁，不抢占正在运行的会话 |
| beat | 定时调度 | **单实例**（否则任务重复） |
| trap-listener | UDP 162 | 需 `NET_BIND_SERVICE` 或 host network |

**主密钥管理**：`APP_MASTER_KEY` 经环境变量/Docker Secret 注入，用于 Fernet 加密 SNMP community、SSH 口令与 HMAC 签名密钥；支持双密钥并存轮换。

---

## 十二、 拓扑采集说明

LLDP 用 PySNMP 读 `LLDP-MIB` 的 `lldpRemTable`（`lldpRemChassisId`、`lldpRemPortId`、`lldpRemSysName`），方法语义对照 `SNMP::Info::LLDP`。不为此再开一次 SSH。拓扑为**尽力而为**，不保证 100% 还原：
- 需对端开启 LLDP 并回应；下行终端不回邻居，拓扑只覆盖设备间链路。第一版只有 SNMP。walk 成功且是 0 行，记成功的空表。walk 失败记失败，不占 SSH，不加 `K_i`，不编造命令。以后要做 CLI，先在 §15.5 锁定 ntc 模板，样本通过前不启用。
- 多级匹配：`sysName` → SNMP 反查 → IP，未匹配的标记**孤儿链路**（虚线 + 低置信度）。
- 节点标注"采集时间"，避免展示过期数据。
- Vis-network 自带布局在大规模下不足，建议外接 `dagre`/`elkjs` 预计算坐标。
- 采集策略：按 `switch_id` 在同一个事务里替换，配合唯一约束防止重复膨胀。提交前其他会话仍看见旧行。
- 这条拓扑也是 §二十一 的路径来源。链路不完整、是孤儿或置信度低时，只把已知跳写进预览，拒绝下发。读到 0 行时的处理见 §21.3。

---

## 十三、 分期路线与工作量

| 阶段 | 周期(2–3人) | 交付内容 |
|---|---|---|
| **P0 验证** | 1–2 周 | §十五 **go/no-go 门槛项**（15.1 / 15.2），其余项可延后 |
| **一期 MVP** | 6–8 周 | 按 §7.4 在达梦建库、**建凭证档案并按档案登记交换机（§7.6）**、只纳管华为、用 IF-MIB 发现端口并标注角色、PySNMP 轮询 MAC、台账、白名单、告警（**仅 alert**）、日志审计、对外只读接口、向导填写 `COLLECT_REPLICAS` 初值（§2.5）。不写 SNMP/SSH 协议栈。其他品牌不在本期 |
| **二期阻断** | 5–7 周 | 策略引擎、配置快照与回滚、`ifAdminStatus` / 隔离 VLAN、解除阻断、Netmiko 回退、Celery 的 `collect` 与 `enforce`、预检、误判保护。按 §2.2 用 SNMP 采 LLDP，只入库，供 §5.5 使用，不出拓扑图 |
| **三期增强** | 4–6 周 | 终端指纹（先用公开 OUI，不捆绑 Fingerbank）、MAC 轨迹、IP-MAC 对账、LLDP 拓扑展示、上联 trunk 追加一个 VLAN（先 dry-run，§二十一）、SPAN 探针 |

> **P0 验证的 go/no-go 门槛（V5-P2-5 修订）**：仅 §15.1（MAC 表解析）与 §15.2（并发实测）是立项门槛。§15.3~15.5 可与一期并行推进，不阻塞立项——原计划要求 1–2 周内跑完全部 PoC，在真实环境下不现实。数据库不再单列阶段：一期就用达梦。§15.6 是建库前提，不通过就不能执行 §7.4。以后换数据库，只改 §7.4 与 §7.5 的建表语句。

---

## 十四、 容量与归档

以 200 交换机 / 5000 端口 / 3000 终端估算：
- 采集并发：SNMP 主路径不把 14 个 worker 当建议值。14 只属于全网 CLI 回退、200 台、`P=90s` 的包络（§10.2，`K=1.075`）。
- MAC 表轮询 90s 一轮：`device_ledger` 每轮约 3000 次 upsert，每小时约 12 万**次写**。表仍约 3000 行，upsert 不新增行。
- **`device_location_history` 仅在变更时写入**：稳态下每小时约数百至数千行，不随轮次线性增长。
- `detection_events`、`audit_logs`、`device_location_history`、`api_idempotency` 按月做达梦范围分区，再定期归档。分区写在 §7.4 的 `CREATE` 里。四张表的主键都包含时间列。`api_idempotency` 的业务唯一索引仍是 `(client_id, idem_key)`，写成 `GLOBAL`，不含 `created_at`。
- `switches_deleted_log` 为审计留存，**永不归档**（体积小）。
- 阻断下发为事件驱动低频操作，非瓶颈。

---

## 十五、 开工前 PoC 清单

### 15.1 MAC 表输出解析 【go/no-go 门槛】

**检测链路的地基，优先级高于 CLI 下发。** 主路径是 MIB，不是文本解析。

**V7 实测后的状态（2026-10-12，S5720-52P-LI-AC / V200R010C00SPC600）：CLI 侧全部通过；SNMP 侧主路径标准表不通过，但私有表通过，对账已达成。**

| 子项 | 结论 | 依据 |
|---|---|---|
| **SNMP 主路径 Q-BRIDGE `dot1qTpFdbPort`** | **不通过（针对该固件）** | 该列在 21 台上全 0 行。同一子树里 `dot1dBasePortIfIndex` 52 行、`dot1qVlanStaticName` 4094 行正常（OID 见 §4.3.4） |
| 是不是要开 SNMP 开关 | **不是** | 视图掩码 `F0` 已放行 `mgmt` 与 `private`；`1.3.6.1.2.1` 下 6 个子树全部可达。**配置正确，固件没实现这两张表** |
| **SNMP 私有表 `hwdbDynFdbTable`** | **通过** | 同一次抓取：SNMP 416 条 vs CLI 418 条（相隔 8.9 秒），交集 **416**、一致率 **99.5%**，VLAN **400/400**、端口 ifIndex **400/400** 吻合。索引布局见 §4.3.2 |
| **SNMP ↔ CLI 对账** | **通过** | 就是上面那一行。这是 §15.1 要的那个对账，已达成 |
| `T_snmp`（一轮采集的 SNMP 部分） | **口径已定，值已取得** | 全网 21 台实测 **1.01–17.42 秒、中位 2.79 秒**（§2.5）。默认 GETBULK。**`n = 3`，不是 P95**；§2.5 要的是每台 20 个成功样本 |
| CLI 样本（V200） | **已取得** | `fdb_raw_display.txt`，33,630 字符 / 422 行，416 条 dynamic，跨 9 个 VLAN |
| CLI 模板（ntc-templates）解析 | **通过** | 锁定版 `huawei_vrp_display_mac-address` 解析出 416 条，四列齐全，缺端口 0 / 缺 VLAN 0 |
| 抓夹具的连接方式 | **必须 netmiko** | 裸 paramiko 会分页打 `---- More ----`，模板抛 `TextFSMError` |
| `dot1qVlanStaticName` / `dot1qVlanStaticEgressPorts` | 叶存在，但**整表 walk 不可用** | 分别 78.71 秒 / 65–67 秒，4094 行且名称全空。已改为定点 GET（§5.5） |
| CLI 样本（V600） | **未取得** | 按决定后遇到再处理，不阻塞当前阶段 |
| SNMPv3 凭证连通 | **通过** | `SHA` + `AES-128` 与 `SHA` + `DES` 两种组合在真机上均连通 |
| `AES-192` / `AES-256` | **未测** | 见 §7.6.9.5，这两档无标准 OID；不得写成确定值 |

**`T_snmp` 的口径已定，但样本量还不够（2026-10-03）。** 口径见 §2.5：一轮 7 列求和、
默认 GETBULK；21 台实测中位 2.79 秒、范围 1.01–17.42 秒。**剩下的缺口是样本量**：
本轮每台只跑了 3 轮，而 §2.5 的运行后建议要每台 20 个成功样本才给建议数。
**这 3 轮是中位数，不是 P95**，容量表引用时必须标注。

**另有两条不得外推的硬约束**（2026-10-13 实测）：

- **不得按 FDB 行数外推耗时。** 821（393 行）17.42 秒 vs 852（410 行）2.79 秒，
  行数更少反而慢 6.2 倍；406 与 819 同型号，470 行与 39 行只差 1.5 倍。
  耗时由 agent 的每包响应决定。**§15.1 明写要测的「>5000 条 FDB 的设备」，
  其耗时不能从现有样本按比例推出来**，只能等真的遇到那台设备再测。
- **Q-BRIDGE 标准表在这批设备上没有可用样本**——21 台没有一台实现 `dot1qTpFdbPort`。
  **不要拿私有表的耗时冒充标准表的耗时。**
- **端口映射两列的 ifIndex 值是否一致还没验**（§4.3.4）。现场只比了行数。
  逐值比对通过前只承认「兜底有行」，不承认「兜底等价」。

**在册三台设备的实际分布**（2026-10-12 实测）：`snmp_l2mam` 两台（S5720 / V200R010、S2700 / V100R006），`cli` 一台（S5735S / V200R021）。**固件越老反而越可能走私有表**——S2700 是 V100R006，比 S5720 还老一代，却有私有表；V200R021 那台两条 SNMP 路径都没有。所以 §2.3 的容量估算必须按「三台里两台不占 SSH」的比例算，不能按「SNMP 主路径为主」的乐观假设。

**因此 §15.1 的对账门槛已达成，`T_snmp` 的口径已定（§2.5）。** 剩下的缺口按性质分三类，
不要混在一起：**样本量不够**（每台 3 轮，§2.5 要 20 个成功样本的 P95）、
**零样本的路径**（Q-BRIDGE 标准表，21 台无一实现）、**还没验证的等价性**
（端口映射两列的 ifIndex 值，§4.3.4）。容量表里必须注明这三条，
**不要拿私有表的耗时冒充标准表的耗时，也不要拿中位数冒充 P95**。

以下为原始验收项，逐条继续：

- 取华为 VRP，用 PySNMP 走 §4.3 的 `dot1qTpFdbPort`，与同一时刻的 `display mac-address` 对账。MAC 集合和 `ifIndex` 一致，主路径才算通过。
- 基础 community 上的标准表为空，或 walk 失败，才记录退回 CLI，并确认该设备的 `K_i` 按 §2.2 加 1。`community@vlan` 为空不作为回退条件。没有确认过的私有 OID 不要写进基线。
- CLI 回退用锁定版本的 ntc-templates，模板 `huawei_vrp_display_mac-address`。用现场 V200、V600 各一份原始输出做夹具：MAC 与端口都齐，才允许回退。缺端口或解析失败则本轮失败。
- 通用项：空表、超过 5000 条时的 walk 时长、非法 MAC 跳过。CLI 侧还要看分页是否被 Netmiko 驱动处理完。
- 预检第 1 条先确认 `dot1qVlanStaticName` 能列出这台华为上的 VLAN。样本未通过前，这一条不能判 `pass`。
- 预检第 2 条在存在远端 VLAN 时，确认 `dot1qVlanStaticEgressPorts` 对得上该华为 trunk 的放行集合，并且端口号能经 `hwL2IfPortIfIndex`（没有该叶则 `dot1dBasePortIfIndex`）映射到 ifIndex。样本未通过前，这一条不能判 `pass`。本机以外都没有该 VLAN 时不依赖这一叶。
- 其他品牌不在本项。不拿它们做通过门槛。
- **SNMPv3 凭证要用真机过一遍。** 建一份 `v3` 档案，至少覆盖 `SHA` + `AES-128` 这一组默认组合，与 `v2c` 档案各取一次 `dot1qTpFdbPort`，MAC 集合一致才算 §7.6.9 的算法路径可用。`AES-192` / `AES-256` 要单独测：**这两档没有标准 OID**（`snmpPrivProtocols` 只分配到 `.2.4`，RFC 7860 定义的只是 auth 一侧，见 §7.6.9.5），所以**只试企业号那一族**：PySNMP 的 `1.3.6.1.4.1.9.12.6.1.101` / `.102` 与 `1.3.6.1.4.1.9.12.6.1.1` / `.2`，哪一族可用就回写到 §7.6.9.5。该结论出来前，这两个取值不得写成确定值。`MD5` 与 `DES` 只确认能被设备接受即可，不作为推荐组合。

### 15.2 检测延迟与并发度实测 【go/no-go 门槛】

**必须用负载仿真，不能只测单台，也不能只靠几台真机**（V5-P1-3）：

1. ~~**用 GETBULK 重测 `T_snmp`**~~ **已完成（2026-10-13）**：口径见 §2.5，全网 21 台实测中位 2.79 秒、范围 1.01–17.42 秒。**下一步是补样本量到每台 20 个成功样本**，才能给 P95。CLI 回退设备另测 `T`，不得用 4 秒回填 SNMP；
2. **模拟 N 台设备**并注入延迟。SNMP 主路径按 §2.5 的 `Load` 核算 `S = Load × P / W`，再看 `S ≤ P`。walk 每轮算一次工时，不乘 `K_ssh`。向导的 15 秒不能回填成 `T_snmp`。只有模拟「全网 CLI 回退」时才比对 §10.2 的 2 / 5 / 14；
3. 测量 per-host 锁等待的尾延迟，回填 `COLLECT_TIMEOUT_SEC`。不验证「取消正在运行的 SSH」——该手段不在方案内。

> V4/V5 的 SLA 错误都源于"用单台测时延推算全网"。本项的核心是**验证规模化后的调度行为**，不是验证单台时延。

### 15.3 CLI 下发验证

在华为 VRP 上验证两条通道：`ifAdminStatus` 的 down/up，以及 Netmiko 的 `shutdown`、恢复管理状态、`port access vlan`。确认会话里没有 `save`，也没有 `save_config()`。其他品牌不在本项。

### 15.4 阻断回滚验证

对 access 口下发 `isolate_vlan` 后，按 `snapshot_id` 恢复 `access_vlan`。另取一个 trunk 口，确认动作被拒绝且模式未被改成 access。验证不保存配置时，设备重启后端口回到启动配置。

### 15.5 拓扑还原度

开启 LLDP 统计链路还原率，覆盖 sysName 不匹配场景。第一版只验证 SNMP 的 `lldpRemTable`。walk 成功且 0 行记成功空表。walk 失败记失败，不因此做 CLI，也不增加 `K_i`。以后的 CLI 要先在这里锁定 ntc 模板。

### 15.6 达梦建库 【一期前提，非立项门槛】

空库只用达梦方言执行 §7.4，跑通 CRUD、外键级联和分页。§7.5 只在旧库仍有 `ON DELETE CASCADE` 时执行，并确认先从 `user_constraints` 查出约束名再删除。`TIMESTAMP` 读写的是 UTC。本开发实例 `LENGTH_IN_CHAR` 改不成 1，中文往返按 §17.2 的加宽列验证：100 个汉字写入 `VARCHAR(300)` 必须成功，101 个必须失败而不是被截短。确认 UNIQUE 列上多个 NULL 可以共存（`block_policies.scope_key` 依赖这一点）。确认四张分区表的主键都包含时间列，并且 `INTERVAL` 按月自动建分区。确认 `IDENTITY` 在分区表上全表唯一。若达梦按分区各发一套 `IDENTITY`，或根本不允许 `IDENTITY` 出现在复合主键里，改为序列生成 `id`，主键仍是 `(id, 时间列)`。确认 `api_idempotency` 的 `GLOBAL` 唯一索引 `(client_id, idem_key)` 能拒绝同一票据在另一个月再插一行。达梦若拒绝这个不含分区列的唯一索引，则这张表不分区，改为按 `expires_at` 删除；不要把 `created_at` 加进该唯一索引。方言执行不了这些语句时，先改方言或只改 DDL，不把 §7.3 改成达梦专用类型。**凭证档案另需确认四条**：`credential_profiles` 的 `ck_credential_profile_kind CHECK (kind IN ('snmp','ssh'))` 能拒绝第三种取值；`uq_credential_profile_name` 能拒绝同名档案（停用后同名仍算重名，因为不物理删除）；`switches` 的两个档案外键 `RESTRICT` 能挡住对仍在被引用档案的 `DELETE`；resolve 前后 `switches` 上的密文确实变了，而 `snmp_profile_revision` 与档案 `revision` 相等。旧库还要确认 `003_credentials.sql` 的 5 个 `ADD COLUMN` 在已有 25 张表的库上能一次跑完，且加列后存量 `switches` 行的凭证列未被清空。2026-10-11 在 `dm8-NetPulse` 上已通过：25 张表建齐；`switches.name` 写入 100 个「测」后 `LENGTH` 为 100、`LENGTHB` 为 300，101 个报 `-6169` 而不是截短；两条 `scope_key` 为 NULL 的策略可以共存；`audit_logs` 跨月两行的 `id` 是 1 和 2，并自动出现新分区；同一 `(client_id, idem_key)` 跨月第二行报 `-6602`。这台库因此不改用序列，也不取消 `api_idempotency` 的分区。删除交换机后，`ON DELETE CASCADE` 的端口行一并消失。`ORDER BY id LIMIT 1 OFFSET 1` 返回了第二行。**2026-10-12 凭证档案的四条在同一实例上通过**：`credential_profiles` 与 `switches` 用 `DROP ... CASCADE` 清空后重跑 `001_schema.sql` 的 44 条语句，建齐 26 张且顺序正确（档案必须排在 `switches` 前）；`kind='snmpv4'` 被 `ck_credential_profile_kind` 拒绝；档案停用后同名仍被 `uq_credential_profile_name` 拒绝；`snmp_priv_protocol` 非空而 `snmp_auth_protocol` 为空被 `ck_credential_profile_snmp` 拒绝，`SHA` + `AES-128` 可写入；对被 `switches` 引用的档案执行 `DELETE` 被两个 `RESTRICT` 外键挡住，把 `switches.snmp_profile_id` 置空后可删；改档案时 `switches.snmp_profile_revision` 不自动联动。**`003_credentials.sql` 仍未执行**——本次走的是重建空库，`ALTER TABLE ... ADD COLUMN ... REFERENCES` 在达梦上的语法尚未验证。验证脚本在 `test/2026-10-12-credential-rebuild/`，它绕开 disql，直接用 dmPython 逐句执行脚本，因此不受本节记的 GBK 预扫描问题影响。

### 15.7 ARP 的 VLAN context 与 IP 归属 【非门槛】

在华为设备上读取 ARP，并造两台 L3 同时拥有同一 MAC 的样本，确认按 §4.4 选中接入 VLAN 的网关，而不是后写覆盖。第一版不实现其他品牌的 VLAN context。

测试床是华为 VRP 真机。其他品牌不作为本项门槛。

### 15.8 上联 trunk 追加一个 VLAN 【非门槛，三期】

在华为 VRP 上按固件分开取样本（至少 V200 与 V600 各一份）。对同一 trunk 先读出现行放行集合，再确认厂商命令是「追加一个 VLAN」还是「用本次提交的列表替换整表」。替换语义下，写入集合必须等于当前集合并上这一个 VLAN。样本未通过的固件不得 apply。同时记录该固件的保存命令和确认提示；记录完成前不得发送 `save`。

路径上出现非华为交换机时 apply 拒绝。不为这些品牌编写命令。海康摄像头不进入本项。

本项不阻塞立项，但阻塞 §二十一 的 apply。dry-run 可以先按 LLDP 出路径。

---

## 十六、 安全与合规

- **凭证**：SSH 口令、SNMP 读 community、SNMP 写 community、SNMPv3 的 auth/priv、HMAC 签名密钥一律加密存储；严禁明文落库。读 community 不得用于 SET。
- **日志脱敏**：口令与密钥字段强制脱敏。
- **个人信息合规**：终端台账含员工姓名、IP、MAC、轨迹，属个人信息，需最小化采集、访问控制与保留期限说明（《个人信息保护法》）。等保 2.0 访问控制项可作卖点。
- **端口描述原样落盘，不脱敏**（V7 现场实测后明确）。现场 S5720-52P-LI-AC 的 `ifAlias` 有 **10 条非空描述，内容是员工姓名拼音**（大小写混写，部分带箭头与部门前缀），其中 7 条在 up 口上。采集 `ifDescr` / `ifAlias` 会把这些收进 `switch_ports.description`，**按原值保留**：该字段的用途就是让运维查到「这个口是谁的」，姓名本身就是有效信息，脱敏会让这份数据失去意义。
- **但端口描述不能作为端口归属的判据。** 描述是**人工填的**，既有姓名也有「use-for-test」这类备注，还有 `---->` 这样的对齐字符。判断端口接的是什么、归不归本机房，只认人工标注的 `role`（§5.1）；`description` 只用于展示与检索，不参与护栏、预检与阻断判定。
- 需要单独提示运维的一点：`description` 不受控于 NetPulse，写错、过期、照抄都可能出现，**不要把它当台账依据**。台账身份以 §5.3 的白名单绑定为准。
- **越权防护**：高危权限需 RBAC 授权 + 二次确认 + 全量审计。
- **审计不可删**：设备删除走软删除并留痕（§7.5）。
- **代码许可**：运行时只依赖 PySNMP、Netmiko、Celery。PacketFence 与 FreeNAC 的源码不进入仓库。从 netdisco-mibs 取用的文件保留上游版权头。`SNMP::Info` 只提供叶名和方法语义，不把 Perl 模块嵌进进程。
- **SSH 库版本的安全交代（V7 实测后回写）**：`paramiko` 锁 **3.5.1** 而非最新版，理由是现场 VRP V200R010 只提供 SHA-1 系列的 KEX，paramiko 4.x / 5.x 与其交集为空（§1.6、§九）。已知项两条，都已核实：
  - **CVE-2023-48795（Terrapin）影响 3.4.0 之前的版本**，3.5.1 已含修复，**不受影响**。
  - **CVE-2026-44405**（`rsakey.py` 允许 SHA-1）影响 5.0.0 之前的版本，**CVSS 3.1 评分 2.3（Low）**，5.0.0 修复。该项针对 RSA 主机密钥的签名运算，**本方案用口令认证，不走这条路径**；且需要攻击者已在同一网段、具备较强条件。接受这一项，换取 CLI 回退、配置备份、`isolate_vlan` 与 §二十一 可用。
- **连接时收紧算法面**：锁 3.5.1 不等于把它的旧算法全放开。SSH 档案上的 KEX 白名单按**强算法在前**排列（`diffie-hellman-group14-sha256` → `diffie-hellman-group-exchange-sha256` → `ecdh-sha2-nistp256` → 才轮到 `group14-sha1` / `group-exchange-sha1`），新设备自然落到强算法，老设备才退到 SHA-1 那两个。同时**显式禁用 `ssh-dss` 与 `diffie-hellman-group1-sha1`**——paramiko 3.5.1 仍然实现 `ssh-dss`（1024 位 DSA 主机密钥）与 `group1-sha1`（1024 位），这两项不因设备需要而放开。

---

## 十七、 达梦 DM8 类型约定（V5-P1-6 修订）

开发库是达梦。ORM 与 DDL 的对应关系如下。模型保持标准 SQLAlchemy 类型；只有建表语句使用达梦类型。

### 17.1 ORM 与建表语句

| ORM（§7.3） | 达梦 DDL（§7.4） | 说明 |
|---|---|---|
| `Integer` 主键，`autoincrement` | `BIGINT IDENTITY(1,1)` | 自增列。分区表的 ORM 仍以 `id` 为逻辑主键；DDL 主键是 `(id, 时间列)` |
| `Integer` 外键 | `BIGINT` | 与主键同宽。空库不再写 `INTEGER` 外键 |
| `Boolean` | `TINYINT` | 0 与 1。达梦建表不用布尔字面量 |
| `Text` | `CLOB` | 大字段 |
| `DateTime(timezone=True)` | `TIMESTAMP` | 达梦无带时区类型。应用层写 UTC，不建触发器 |
| `String(n)` | `VARCHAR(n)` | 长度语义见 §17.2 |
| `ForeignKey(..., ondelete=...)` | `ON DELETE RESTRICT` / `CASCADE` / `SET NULL` | 级联行为由 §15.6 实测 |

### 17.2 中文字段长度（V6-P1-6）

DM8 的 `VARCHAR(n)` 按字节还是按字符，由实例参数 `LENGTH_IN_CHAR` 决定：`0` 为字节（UTF-8 下一个汉字占 3 字节，GB18030 下是 2 字节），`1` 为字符。超长是报错还是截断也取决于实例，不能写成「必然静默截断」。

**现行方案：**

开发实例 `dm8-NetPulse` 上，`LENGTH_IN_CHAR` 是只读参数，值为 0，`SP_SET_PARA_VALUE` 返回 `-836`，写入 `dm.ini` 后 `FILE_VALUE` 仍是 0。`GLOBAL_CHARSET = 1`（UTF-8）。因此不能按字符计长。能出现汉字的 `VARCHAR` 按原字符容量乘 3，写在 §7.3、§7.4 和 `sql/dm8/001_schema.sql`。MAC、IP、哈希、枚举、票据号仍是原宽度。`device_name` 的字符容量仍是 100，列宽是 300。

1. 若实例能把 `LENGTH_IN_CHAR` 设为 1，`VARCHAR(n)` 按字符计长，列宽改回字符容量，不乘 3。当前这台实例做不到。
2. 应用层按字符数校验。超长直接拒绝，不依赖数据库截断。
3. 模型里的 `Text`（`detail`、`cmd_sent`、`content`、`response_body`、`message`）在 §7.4 写成 `CLOB`。
4. §15.6 用中文姓名、部门名做往返：写进去的字符数必须原样读出；再写一条超过列长的值，确认请求失败而不是被截短。
5. 实例若不能打开 `LENGTH_IN_CHAR`，同时改 §7.3 与 §7.4 的列宽并记入变更日志。只在 DAO 里乘 3、模型仍写 `String(100)`，不算修复。当前开发实例已经按这一条加宽。没有单独的换库阶段。以后换数据库，只替换建表语句。

---

## 十八、 已知限制与遗留问题

- **已连过真机，但范围有限。** 凭证档案的建库约束、服务层与界面在 `dm8-NetPulse` 上用无头浏览器与真实接口验证过（§15.6、`test/2026-10-12-credential-rebuild/`）。2026-10-12 又对一台真实华为交换机（S5720-52P-LI-AC / V200R010C00SPC600）做了只读验证，报告在 `test/2026-10-12-device-verify/NOTES.md`：SNMPv3 `SHA`+`AES-128` 连通、SSH 打通（paramiko 3.5.1）、MAC / ARP / 接口 / VLAN / LLDP 各表取数成功。**仍未验证的是写入类动作**——`shutdown`、`isolate_vlan`、trunk 追加、配置备份。§15.1 的 SNMP↔CLI 对账**已达成**（`hwdbDynFdbTable` 416 条 vs CLI 418 条，交集 416，VLAN 与端口 ifIndex 各 400/400 吻合），但走的是华为私有表而非 Q-BRIDGE 标准表——**标准表在这批设备上没有可用样本**。`T_snmp` 只有链式 GETNEXT 的 7.4 秒，不是可承诺值（见 §15.1）。结论逐条见 §十五与 §4.3.1。
- §10.2 的 `T = 4s` 只属于 CLI 回退包络，仍是估算。**SNMP 主路径的建议副本数要等 §2.5 的样本量补到每台 20 个成功样本**——口径已定但只测了 3 轮，**现阶段的 2.79 秒是中位数不是 P95**。向导里的 `T_onboard = 15s` 只用于预填初值（默认档为 8 / 18 / 48），不是 `T_snmp`；且实测最慢的一台（821，17.42 秒）已经超过 15 秒，**它是多数设备的宽上界，不是全网上界**。某一台改走 CLI 后，`T_round` 改为该次实测秒数，`K_i` 只加 VTY，重算前 SLA 无效。
- **不得按 FDB 行数外推采集耗时**（2026-10-13 实测）。821（393 行）一轮 17.42 秒，852（410 行）2.79 秒——行数更少反而慢 6.2 倍；406 与 819 同为 S6730，470 行与 39 行只差 1.5 倍。耗时由 agent 的每包响应决定，不由表的大小决定。§15.1 明写要测的「>5000 条 FDB 的设备」，其耗时**不能从现有样本按比例推出来**。
- 阻断没有固定的 5–15 秒承诺。设备正在采集时要等锁，最坏是一次 `COLLECT_TIMEOUT_SEC`（默认 30 秒，待 §15.2 回填）。
- 端口 `role` 需人工标注。首次纳管全部为 `unknown`，即**全部不可阻断**。这是有意的安全默认，意味着"上线即具备自动阻断"不成立，二期已含人工梳理成本。
- `bind_type=port` 绑定外行为为"放行 + 告警"；若客户要求强制绑定，需另立策略项且默认关闭（§5.3）。
- DHCP 指纹仍需三期引入 SPAN 探针，届时架构不再是纯交换机侧（§十三）。
- **L2 接入交换机的 IP 归属依赖 L3 设备反查**（§4.4），若汇聚层未纳管，该部分终端将无 IP 记录。纳管范围应至少覆盖所有有 SVI 的三层设备。
- **上联 trunk 追加 VLAN 尚未经真机验证。** 只覆盖华为，命令语义以 §15.8 为准。未锁定前不能 apply。路径上有非华为交换机则拒绝。本功能不开启 GVRP / MVRP。
- **凭证档案一期只走界面接口，不对外暴露**，因此 §8.1 的 `credential:write` scope 实际未被校验——界面走会话 Token，而 `users.role` 不参与鉴权、`roles` 表尚未灌入。任何一个能登录的人都能建改档案。二期把档案管理放进 §8.3 时必须补上 scope 与二次确认，见 §7.6.8。
- **凭证的连通性未验证。** resolve 只改本地加密快照，不连设备。一期 `SNMP_COLLECT_ENABLED` 关闭，档案填错口令不会有任何报错提示，只会在 §15.1 的真机阶段暴露。轮换顺序必须先改设备再改档案，见 §7.6.4。
- **档案不支持批量导出或导入**。ntopng 有 CSV/JSON 按固定列序导入，本方案一期没有——批量登记几十台时应先建一份档案，再用同一档案逐台登记，本身就不需要导入凭证。
- **AES-192 / AES-256 没有标准 OID**（§7.6.9.5）。`snmpPrivProtocols` 在 IANA 注册下只到 `.2.4`（AES-128），RFC 7860 定义的是 **auth** 一侧的 SHA-2、不是 priv。这两档只能试企业号（Blumenthal）那一族，华为 VRP 实际用哪一族要 §15.1 实测。PySNMP 7.1.30 四个常量都在，切换不改依赖，但在实测前这两档不能算已验证，界面上也不标「推荐」。
- **固件升级后不会自动重探 `mac_source`**（§4.3.1）。现有重探触发只有「值为 `unknown`」「人工点按钮」「SSH 档案重新 resolve」三条。一台 V200R010 升级到支持 SNMP FDB 的固件后，结论不会自己翻转，仍会走 CLI，直到人工重探。要自动翻转需要持久化一份 `sysDescr` 快照并在版本变化时比对，属于待补项。
- **`display mac-address statistics` 在 V200R010 上不存在**（返回 `Wrong parameter found`）。需要 MAC 总数时只能解析 `display mac-address` 的完整输出，不能依赖这条统计命令。
- **真实设备的端口描述带员工姓名**（§十六）。`ifAlias` 实测 10 条非空、7 条在 up 口上，内容按原样落盘不脱敏（用途就是运维查归属）。另：`ifIndex 52` 对应 `GigabitEthernet0/0/48`——**ifIndex 与端口号不是一回事**，不要用 ifIndex 去推端口号。
- **别拿一次截断的读取给设备定性。** 曾据一次被截断的 `display mac-address` 读取，把这台设备判成「纯二层过路、所有 MAC 都在 GE0/0/52」。实际是 **416 条**，跨 9 个 VLAN、4 个端口（`GE0/0/52` 409、`GE0/0/48` 5、`GE0/0/6` 与 `GE0/0/12` 各 1），其中 VLAN 241 就有 16 条——它是个正常的带 SVI 网关的接入交换机。**截断的读取会造出「设备很简单」的错误印象，进而推出「这台不受影响」的错误结论。** 取数脚本必须报告读到的行数，夹具必须与人工核对过。
- **PySNMP 支持的算法多于华为支持的**（§7.6.9.3）。PySNMP 有 RFC 7630/7860 的 SHA-2 系列，华为 VRP 的 `authentication-mode` 只有 `md5` 与 `sha`，因此界面上不提供 SHA-2。将来接其他厂商时要重新评估这个交集，不能直接把华为的枚举复制过去。
- **`003_credentials.sql` 仍未在任何库上执行过**，旧库增量的 `ALTER TABLE ... ADD COLUMN ... REFERENCES` 语法未在达梦上验证过。开发库 `dm8-NetPulse` 走的是**重建空库**（`DROP ... CASCADE` 后重跑 `001_schema.sql`），因此不需要这个脚本。`004_mac_source.sql` 已在开发库上执行并核查通过（加 2 列 + CHECK 约束），`005_mac_source_l2mam.sql` 同样已执行（放宽 CHECK 到四个取值，含 `snmp_l2mam`），但这两者都只在**已含 `credential_profiles` 的库**上有效——先跑 003 还是先重建 001，取决于旧库处于哪一版，两条路不要混着走。旧库用户要自己确认这一步（§15.6）。
- **改完后端要确认监听进程是新起的那个。** 本次界面实测曾打在一个上一轮会话遗留的旧进程上，`POST /credential-profiles` 返回 405，排查方向一度指向前端。改完后端后若发现行为没变，先看 8080 端口的持有进程和启动时间。

---

## 十九、 V6 相对 V5 的关键取舍

下列取舍在 V7 中仍然有效。第 1 条的默认分项已由 §2.2 改成 SNMP 主路径；全网 CLI 回退时仍用这里的公式。

1. **会话数 K 按分项相加**：CLI 回退包络是 `K(P) = 1 + P/1800 + P/3600`。CLI 命令合并进同一次 SSH，用实测 `T` 重算，不把 K 翻倍。
2. **通道三按设备类型分层**：L2 没有 ARP。多台 L3 命中时先选接入 VLAN 的网关。`ip_source` 写在 `device_ledger`。
3. **离线只在本轮成功结果上结算**，并且只处理 `current_switch_id` 落在本轮成功交换机上的行。阈值是 `ceil(MAC 老化 / P) + 1`，不是固定 3 轮。采集失败由 `last_collect_time` 超过 `2 × P` 单独告警。
4. **预检仍是两条**：本机 VLAN 表里要有该 VLAN。需要跨交换机时，最短上联要已放行；本机以外都没有该 VLAN 时，第 2 条为 `pass`。1 小时过期。trunk 与 voice VLAN 口不做 `isolate_vlan`。远端终点是 VLAN 表，不是 `switch_svis`。细则在 §5.5。
5. **幂等键是 `(client_id, idem_key)`**。`client_id` 来自 Token。插入成功者执行；进行中的冲突返回 `409`。
6. **这台开发库改不了 `LENGTH_IN_CHAR`**。能出现汉字的 `VARCHAR` 按 UTF-8 乘 3，见 §17.2。以后若实例能按字符计长，再把列宽改回字符容量。
7. **审计留存 DDL**：外键先删后建；`is_active` 只添加一次；不提供交换机的物理删除。
8. **阻断晚于本轮结算**：先合并 MAC、判漂移和级联，再投递 `enforce`。Trap 不推迟周期轮询，也不给缺席 MAC 加轮次。

---

## 二十、 V7 相对 V6 的关键取舍

1. **MAC、ARP、LLDP 的默认采集改为 PySNMP**，叶名对照 `SNMP::Info`。MAC 与 ARP 的 CLI 只在标准表为空或 walk 失败时使用。LLDP 第一版不走 CLI。
2. **SSH 的默认 K 改为 `P/3600`**（只剩配置备份）。撤销「每台每轮为 MAC 记一次 SSH、为 LLDP 记 `P/1800`」。工人净空是 `S = Σ(T_round,i) / W`，`T_round` 是该设备这一轮的墙钟秒数。撤销把 `W ≥ Σ(T_i×K_i)/P` 用于 SNMP 主路径。§2.3 的 2 / 5 / 14 只属于 CLI 回退包络，包络内 `T_round = T × K(P)`。
3. **`shutdown` 优先写 `ifAdminStatus`**。`isolate_vlan` 仍走 Netmiko，命令对照 PacketFence `_setVlan` 的效果后自行重写。
4. **不引入第二套协议栈或代理**。不把 PacketFence、FreeNAC 的源码放进仓库。FreeNAC 不作为参考实现。
5. **一轮收口用 beat 的 barrier 任务**，不用会在子任务失败时跳过回调的 Celery `chord`。它等到本轮华为设备进入成功、失败、丢弃、超时或熔断。上一轮未结束时不投下一轮。
6. **华为 VRP 的 CLI 回退解析器定为 ntc-templates**，模板 `huawei_vrp_display_mac-address`。SNMP 仍是主路径。第一版没有第二种交换机。海康不使用该库。
7. **轻量运维的第一项是上联 trunk 追加一个 VLAN**（§二十一）。与阻断分开，先 dry-run。只改通向「已有该 VLAN 的 SVI」的最短上联。回到已经离开的交换机的边不延伸；没有简单路径，或跳数大于 8，才整单拒绝。隔离预检不复用这条 SVI 终点，见 §5.5。apply 用 `op_state` 从 `planned` 到 `applying` 的条件更新互斥。不把它写成 GVRP/MVRP，也不调用 `save_config()`。
8. **开发库改为达梦 DM8。** 撤销「先用 PostgreSQL、四期再适配达梦」。ORM 仍用标准类型。建表语句直接按 §十七 写成达梦语法。以后换库只改 SQL。
9. **采集副本数可人工配置。** 向导按台数和 `T_onboard = 15s` 预填初值；§2.3 默认周期下 20 / 50 / 200 台为 8 / 18 / 48。运行满样本后按各台 P95 工时给建议值，确认后才写入 `COLLECT_REPLICAS`。样本未到之前，轮次超过 `P` 或采集队列积压就提示。应用不自己启停容器。周期采集的工时不再乘 `K_ssh` 或 `K_cli`。
10. **第一版只适配华为 VRP。** 思科、H3C、锐捷、中兴只保留 TODO，不写命令，也不纳管。原因：先把一条厂商路径做成可核对的样本，避免多套未验证命令同时进入实现。

---

## 二十一、 轻量运维：上联 trunk 追加一个 VLAN

操作者在接入交换机的一条 trunk 上要放行一个新 VLAN 时，沿 LLDP 上联，把**同一个 VLAN** 追加到路径上每一跳对应的 trunk。这是按需的 SSH，不是周期采集，不进入 `K_ssh`，也不改变 §2.2 和 §2.3。

它不判断终端该不该进网，不写 `block_records`，也不由 `enforce` 任务触发。预检发现上联没放行时仍然只降级为 `alert`（§5.5），不能调用本节。

### 21.1 不做的事

- 不开启 GVRP、MVRP 或 VTP。这些协议会在基础链路上扩散 VLAN；隔离 VLAN 一旦登记过宽，二层范围会变大。产品不下发打开它们的命令。
- 不创建 VLAN，不删除 VLAN，不改 native VLAN、access VLAN、`link_type` 或 `role`。一次只追加一个 VLAN。
- 不把放行列表替换成「只剩这一个 VLAN」。华为部分 VRP 上，`port trunk allow-pass vlan <id>` 会覆盖整表。本节不把这串文字当成追加命令。§15.8 确认是追加语义时，才允许只提交这一个 VLAN；确认是替换语义时，提交的集合必须等于「本次读到的集合 ∪ {新 VLAN}」。确认不了的固件不得 apply。
- 第一版每一跳都必须是已纳管的华为。路径上出现其他品牌或未纳管设备，dry-run 标出该跳，apply 整单拒绝。不为这些品牌编写命令。
- 海康摄像头不是交换机，不登录，不解析。
- 不调用 Netmiko `save_config()`。准入路径仍然禁止 `write memory` / `save`。

### 21.2 谁来调用

人机界面和外部接口走同一套服务。外部路径：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/external/ops/trunk-vlan:dry-run` | 只读走查，写出计划 |
| POST | `/api/v1/external/ops/trunk-vlan:apply` | 按同一票据执行计划 |

两支都要求 scope `ops:trunk-vlan`。`operator` 与 `client_id` 取自 Token，不取自请求体。幂等键是 body 里的 `ticket_id`。指纹是起点 `switch_id`、起点 `port_ifindex`、`vlan_id`。换 VLAN 或换起点视为另一张票据，返回 `409`。

`vlan_id` 只接受 1–4094。起点必须是已纳管、`is_active = true` 的交换机上的端口，并用 `port_ifindex` 定位。

票据状态写在 `api_idempotency.op_state`：`planned` → `applying` → `applied` 或 `failed`。也可以停在 `refused`（路径不完整或命令未锁定）。同一 `(client_id, ticket_id)` 只有一行。不靠第二条 `INSERT` 区分 dry-run 和 apply。规则：

1. 第一次必须是 dry-run。没有这一行时直接 apply 返回 `409`，不为 apply 再插一行。
2. dry-run 插入一行。`response_body` 仍为空时再次调用返回 `409`。
3. 走查结束把 `op_state` 写成 `planned`，并把计划与 `dry_run_digest` 写入 `response_body`。`op_state = planned` 且还没有任何跳被写入时，同一指纹可以再跑 dry-run，覆盖计划和摘要。
4. apply 的 body 必须带 `confirm: true` 和上一次 dry-run 的 `dry_run_digest`。缺 `confirm` 返回 `400`。指纹或摘要与该行不一致时返回 `409`，`op_state` 保持 `planned`，不写设备。
5. apply 的互斥是一条条件更新：`op_state` 从 `planned` 改为 `applying`，并且指纹与 `dry_run_digest` 都匹配。影响行数是 1 的一方才写设备，并持有 §8.2 第 7 条的 Redis 锁。锁还在时，另一支 apply 返回 `409`，响应带 `op_state`，不得再写。
6. 抢到 `applying` 的一方按 §21.3 重走一遍。现场摘要与票据不一致、且尚未写入任何跳：把 `op_state` 改回 `planned`，返回 `409`。锁过期且还没有任何跳写入，同样改回 `planned`。已经有跳写入时改为 `failed`，返回已记录的部分结果，不自动撤回。「已经写入」指 `response_body` 里已经有该跳的提交结果，见 §21.4。`applied`、`failed`、`refused` 的重放只返回记录下来的结果。

计划和结果放在已有的 `api_idempotency.response_body` 与 `audit_logs.detail`（`action` 取 `trunk_vlan_dry_run` 或 `trunk_vlan_apply`）。不新增表（§7.2 的第 26 张是凭证档案，与本功能无关）。`op_state` 必须是列，不能只放在 JSON 里，否则条件更新无法作为互斥。

### 21.3 路径怎么走

任务名 `trunk_vlan_append`，进 `ops` 队列，由只消费 `ops` 的那个进程执行。不新增容器。

终点是 `switch_svis` 里已经有目标 `vlan_id` 的交换机。路径只保留落在「从起点交换机到这样一台交换机的最短路径」上的 LLDP 上联。两条上联都在某条最短路径上时，两条都保留。不在这些路径上的旁路上联不改。已经拥有该 VLAN 的交换机是终点，不再向更远处扩散。

LLDP 的周期是 §2.2 的 30 分钟。新鲜度只看这条路径要用的边。起点交换机自己的 `switch_svis` 已有该 VLAN 时，计划只有点名的那一跳，不因为其他邻居过期而拒绝。这一跳的放行集合按 §21.4 当场读取。

0 行是空结果。同一事务提交前，其他会话仍看见上一份完整结果。SVI 为 0 只说明这台没有三层网关，接入交换机可以留在路径上。

本轮 LLDP 任务尚未进入成功、失败、丢弃、超时、熔断：60 分钟内有上一轮成功结果就用上一轮，否则返回 `409`，不把票据写成 `refused`。本轮已经成功：用本轮，包括 0 行邻居。本轮是失败、丢弃、超时或熔断：60 分钟内有上一轮就用上一轮，否则 `refused`。

1. 起点端口必须 `role = uplink`、`link_type = trunk`、`oper_status = up`。否则整单 `refused`。`user` / `unknown` / `phone` / `ap` / `trusted` 以及 access、hybrid 都不改。起点交换机自己的 `switch_svis` 已有该 VLAN 时，不再向更远处扩散。点名的端口尚未放行，计划里只保留这一跳；已经放行则这一跳为 `noop`。起点还没有该 VLAN 时，点名的端口还必须落在一条最短路径上，否则整单拒绝。
2. 用 §十二 的 LLDP 建图。对端不在资产里、对端端口对不上 `port_ifindex`、链路是孤儿或低置信度、或者 `collected_at` 早于 60 分钟，这条边不能用。采用哪一轮邻居，按本节上面的新鲜度规则。本轮尚未终态且没有 60 分钟内的上一轮时返回 `409`，不写 `refused`。因此找不到任何到达终点的简单路径时，apply 才 `refused`。起点自己已有该 VLAN 时，不要求再找到更远的终点。
3. 起点还没有该 VLAN 时，在可用边上做最短路径。会把已经离开的交换机再连回去的边不拿来延伸。没有任何简单路径到达终点时，整单拒绝。
4. 这条最短路径的跳数大于 `TRUNK_VLAN_MAX_HOPS = 8` 时，整单拒绝。跳数从起点端口算起。起点自己已有该 VLAN 时，计划只有点名的那一跳，不按 8 跳去找更远的终点。
5. 同一端口落在多条最短路径上时只处理一次。

路径不完整、命令未锁定，或出现不允许改的端口时，dry-run 仍返回已经认出的跳和原因，apply 整单拒绝。不把「已知的前半段」先推上去。不开启 GVRP 或 MVRP。

`dry_run_digest` 是规范化 JSON 的 SHA-256，十六进制小写。每一跳包含 `switch_id`、`port_ifindex`、排序后的现行 VLAN 集合、动作（`append` 或 `noop`）、对端 `switch_id` 与 `port_ifindex`（结束则为空），以及不完整的原因。VLAN 集合来自这一次会话读到的运行配置，不来自 `switch_ports.allowed_vlans`。

### 21.4 怎么改设备

执行顺序是从接入侧到远端，一跳一跳来。每一跳单独占用该交换机的 per-host 锁。续租按 §2.4，放在独立定时任务上，间隔 10 秒，`LOCK_TTL` 仍是 `COLLECT_TIMEOUT_SEC + 15`。续租失败则停止写设备。超时先关 SSH 再解锁。不把多台的锁一起握住。每一跳读回结束后，马上把该跳结果写入 `response_body`，再处理下一跳。正文里还没有该跳的提交结果时，恢复先读设备：集合里已经有目标 VLAN，则这一跳记 `noop`，不再写，也不保存；集合对不上计划里的旧集合，也对不上「计划里的旧集合并上这个 VLAN」，则记 `failed`，不自动撤回。

这一跳的会话里：

1. 先读现行放行集合。已经包含目标 VLAN 则记 `noop`，不写、不保存。
2. 按 §15.8 锁定的语义提交「只增加这一个 VLAN」的变更。禁止发出效果等于「放行集合 = {新 VLAN}」的命令。
3. 再读一次。成功的判据是新集合等于旧集合并上这个 VLAN，不能多，也不能少。
4. 读回不一致：这一跳记失败，不保存，后面的跳不再碰。
5. 读回一致并且集合确实变了：才允许保存这一跳的启动配置，使重启后还在。保存命令和确认提示只用 §15.8 记下来的交互，不用 `save_config()`。华为样本未通过前不发送 `save`。
6. 保存失败：停止后续跳。审计写明这一跳的运行配置已改、启动配置未保存。不自动撤回已经成功的跳。撤回同样是在改 trunk。

**会话用的 SSH 口令来自 `switches.ssh_password_encrypted` 的解析快照**，即绑定在该交换机上的 SSH 档案（§7.6.3），不是每次现读档案表。路径上某一跳没有绑定 SSH 档案（或快照为空）时，该跳记失败并停止，不回退到"随便试一个档案"。

成功写入的交换机，把该交换机全部端口的 `precheck_status` 置为 `unknown` 并清空 `precheck_time`。上联放行刚被改过，旧的 `pass` 不能继续用于 `isolate_vlan`（§5.5）。不在这里回写 `native_vlan` 或 `allowed_vlans`。下一轮采集才更新这两列。

锁被运维占用时，该交换机的周期采集会等到锁释放。若因此错过本轮，按 §4.5 视作这台采集失败：`miss_rounds` 不增不减。

```mermaid
sequenceDiagram
    participant OP as 操作者
    participant API
    participant Q as ops队列
    participant SW as 交换机
    OP->>API: dry-run，ticket_id 与起点、VLAN
    API->>Q: 只读走查
    Q->>SW: 持 per-host 锁，读放行集合
    Q-->>API: 路径与 dry_run_digest
    API-->>OP: planned
    OP->>API: apply，同一 ticket_id 与 digest
    API->>Q: 从接入侧逐跳追加
    Q->>SW: 写入并读回，一致后才保存这一跳
    Q-->>API: applied 或停在失败跳
```

### 21.5 与准入的边界

`shutdown` 和 `isolate_vlan` 仍不保存配置。本节的保存不能被阻断任务复用。`ops` 任务不得调用阻断，阻断任务不得调用本节。

交付放在三期，因为路径依赖 LLDP。二期阻断不包含这项功能。apply 还要等 §15.8 通过。
