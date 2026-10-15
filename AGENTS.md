# AGENTS.md

## 交流语言（必须遵守）

**必须使用中文与用户交流。** 所有回复、提问、总结、解释一律用中文输出，包括进度说明与最终结论。技术标识符（字段名、命令、库名、枚举值如 `alert` / `shutdown` / `port_ifindex`）保留原文，不要翻译。

## 本仓库是什么

当前规格仍是 V7。一期骨架代码在 `backend/`，建表脚本在 `sql/dm8/`，锁定的 wheel 在 `vendor/wheels/`。不要删这些目录，也不要把虚拟环境提交进去。

- `NetPulse 轻量级网络准入产品设计与技术方案 V3.md` — 原始设计文档。**已被取代，不要在这里新增功能。**
- `NetPulse 轻量级网络准入产品设计与技术方案 V4.md` — 上一版规格，**已被 V5 取代，不要在这里新增设计**。
- `NetPulse 轻量级网络准入产品设计与技术方案 V5.md` — 上一版规格，**已被 V6 取代，不要在这里新增设计**。
- `NetPulse 轻量级网络准入产品设计与技术方案 V6.md` — 上一版规格，**已被 V7 取代，不要在这里新增设计**。
- `NetPulse 轻量级网络准入产品设计与技术方案 V7.md` — **当前规格**，所有设计改动都写在这里。
- `CHANGELOG.md` — 变更日志，**每次改动后必须维护**（见下节）。
- `AGENTS.md` — 本文件。
- `backend/` — 一期骨架。不连接交换机，不投递 `enforce`，不做解除阻断、隔离 VLAN、LLDP 入库、trunk 追加、配置备份和 Trap destination 下发（后者 **2026-10-14 已出设计**，见 V7 §21.6，代码未写，属三期）。
- `frontend/static/` — 一期界面。登录、华为登记、端口角色、全局白名单、台账、告警、审计、副本数向导。不做拓扑和阻断。Vue 与 Element Plus 用 `vendor/npm` 里的锁定包。
- `test/` — **临时测试与验证工作区**（见下节）。PoC 脚本、解析样本、输出留档、一次性笔记放这里。

规则测试在 `backend/tests`，用标准库 `unittest`。单测通过也不等于 §15.1 或 §15.2 已经用真机通过。文档约束仍然要逐条对照。

## test/ 目录使用约定

`test/` 用于存放临时性的测试、验证、试验文件。它**不是测试套件**。不要在这里引入 pytest、unittest 或测试配置。

- `test/` 中的内容**不构成产品结论**，不参与交付。权威文档是 V7。可重复的规则测试放 `backend/tests`，不要放进这里。
- **命名带日期**（如 `2026-10-10-mac-parse-cisco/`），便于识别新旧与清理。
- 每个子目录放一份 `NOTES.md`，写清验证目的、设备型号/版本、结论、**是否已回写到 V7**。
- **结论必须回写**：若验证发现与 V7 冲突（如 §九 的 `device_type` 或 MIB 叶名有误、§15.2 的 `T_snmp`、§十五 的 PoC 结论），必须更新 V7 并记入 `CHANGELOG.md`，不能只留在 `test/`——这里的内容随时可清理。
- 敏感信息（真机 IP、community、口令、Token）一律用占位符。
- **MAC 地址不在脱敏范围内，不要脱敏。** 本产品以 MAC 为核心识别键，夹具里的 MAC 是复核
  ntc-templates 解析、比对 SNMP↔CLI 两侧采集的唯一依据；抹掉就等于把证据变成不可复现的结论。
  2026-10-12 复查时发现 `snmp_raw_trimmed.json` / `snmp_summary.json` 里 42 条 ARP MAC 是
  6 字节原始值（形态 `m?<ç\x86ª\x86\x80`），**已确认保持原样是有意决定，不是遗漏**。
  准确成因：`collect_snmp.py:311` 的 ARP 分支**也调了 `token()`**，但入参是 PySNMP 的 latin-1
  字节串而非冒号分隔的十六进制，于是落到 `token()` 里 `len(parts) != 6` 的兜底分支——
  **兜底返回的是 `"m?" + clean[:8]`（原文前 8 字符），不是哈希**。同理，**端口描述里的员工姓名
  也不脱敏**。详见 `CHANGELOG.md` 与 `test/2026-10-12-device-verify/NOTES.md` §17。
- 复查脱敏时如果只看到「MAC 是原始值」就当成缺陷上报，属于重复劳动——**先查本条**。
- 可随时清理，清理前确认结论已回写。

## 变更日志维护（必须遵守）

**每次对项目文件做任何实质性修改后，必须同步更新 `CHANGELOG.md`。** 这是后续 Agent 追溯"某个结论/约束是什么时候、因为什么被改的"的唯一依据，漏记等于丢失上下文。

维护要求：

- 在 `## [未发布]` 段落下追加本次改动，**不要**为每次改动新建日期段落——尚未定版的内容都归在未发布区，定版时再合并到日期。
- **每条记录必须带精确到秒的时间戳**，格式 `YYYY-MM-DD HH:mm:ss`（24 小时制），写在条目开头，如 `- **16:51:49** 新增 ...`。**不要使用纯日期**。
  取时间用 `Get-Date -Format "yyyy-MM-dd HH:mm:ss"`。回填历史条目时，用文件的 `LastWriteTime` 而不是估算时间，避免编造。
- 写清**改了什么**以及**为什么改**。"为什么"尤其重要：V6 的多处设计看起来绕（例如不用 Trap 做判定、默认只告警、SLA 宁保守不冒进、引入会话数 K），正是因为前几版的做法被审计否定了。不记原因，后人容易把它们当冗余"优化"掉。
- 涉及审计编号 `P0-x` / `P1-x` 的改动，编号必须原样沿用，不要新造编号。
- 只记录**实质性**变更：设计、约束、数据模型、接口、规则的增删改。错别字、排版、措辞润色不用记。
- 如果某次改动**撤销**了之前某条变更的动机，在当次条目里显式写明"撤销 XXX 的理由"，不要静默改掉结论。

## 版本规则

历史版本（V3、V4、V5、V6）是**有意保留的审计基线**：它们记录的是*当时的设想*，V7 记录的是*当前可落地的方案*。V3 中有若干表述是**故意保留的错误说法**（例如"实时阻断"），当后续版本写着"V3 的 X 表述在工程上无法兑现"时，那是有意保留的历史记录，不是待修复的疏漏。

**保持 V3、V4、V5、V6 冻结。** 所有变更写入 V7，包括对既有章节的修订。

## 方案计划前先查开源参照（必须遵守）

**任何新功能、或对既有设计做改动，在动笔写方案之前，先去 V7 §1.6 表里列出的开源产品查一遍有无可直接参照的内容。** 这条不是建议，是前置步骤：没查就写出来的方案，后面很难说清"为什么不是照抄它"。

- **查哪些项目**：V7 §1.6 表中列出的全部，包括 PySNMP、Netmiko、Celery + Redis、Netdisco 与 `SNMP::Info`、netdisco-mibs、PacketFence、FreeNAC、ntc-templates、Oxidized、NetBox、ntopng。该表是唯一入口——发现该表没有但功能相关的成熟项目，按同一口径补进 §1.6。
- **查完要落到 §1.6 的哪一列**：`直接依赖`、`只借用语义，不拷贝源码`、或 `不采用`。三选一，不允许含糊过去。
- **必须写具体做法，不写空话。** "参考了 NetBox 的模型设计"这种句子没有信息量。要写清楚**它具体怎么做**——用了哪个模块、哪个 MIB 叶、哪个命令序列、字段怎么组织、优先级怎么排，以及我们取哪一部分、不取哪一部分。凭证档案那一节就是照这个标准写的：Oxidized 的 `vars` / `vars_map` 分层与 GPG 加密 source、NetBox 核心不存设备凭证、ntopng 每台各存一份加默认值预填——三条都是查出来的具体做法，其中两条直接改变了设计。
- **必须核实，不许凭印象。** 这一点有现成教训：写凭证档案时预设 ntopng 采用"引用式档案"，实际查下来它是每台设备各存一份 SNMP 读/写 community 与 v3 九字段，另有 Preferences 默认值预填。预设错了，后面的设计理由就整段作废。**优先读一手材料**：本仓库 `backend/.venv` 里锁定版本的源码 > 项目官方命令参考 / 官方文档 > 官方文档站 > 二手文章。
- **通用库的枚举不等于设备支持的枚举。** 查 PySNMP 有什么算法不等于华为能用什么——两者的差集要在方案里显式写出来并取交集（V7 §7.6.9 就是这条的实例）。凡是把"库支持"直接当"可选"的选项，都要停一下。
- **查了但结论不确定的，不要猜。** 写明候选与各自的适用条件，把实测挂到 §十五 的某一项，实测前不得写成确定值（`AES-192` / `AES-256` 的 OID 族即是此例）。
- **查不到也要留痕。** 明确写"已查过 §1.6 全部项目，没有现成做法，本节为自写"，并给出自写理由。**没有这一条，"没查"和"查了没有"就分不出来了。**
- **许可边界照 §1.6 执行。** GPL 项目（PacketFence GPL-2.0、ntopng GPL-3.0）与维护模式项目（FreeNAC）只读文档、借语义，不作依赖、不拷源码、不放仓库。与 PacketFence 同样处理。
- **结论回写 V7 对应章节并记 `CHANGELOG.md`**，理由与"不采用某项目的原因"都要写。参照实现的事实会过期，写进文档才不会随记忆散失。

## 不可回退的约束（must）

以下每一条的存在，都是因为缺失它会让产品出问题（审计过程见 V6 §1.1、§1.2 与 §1.4；复用边界见 V7 §1.6）。任何触及检测、阻断或数据模型的改动都必须保持这些约束：

- **默认动作是 `alert`，绝不能是 `shutdown`。** 三级降级（`alert` → `isolate_vlan` → `shutdown`）只在误报率被证明可控后才逐步放开。永远不要引入默认阻断。**`isolate_vlan` 还要多过一道固件白名单**（V7 §5.2 第 6 条、§5.6 第 2 条，2026-10-14 定案走方向②）：它只在**已实测**支持隔离 VLAN 命令的固件上执行，其余固件（含 `firmware_version` 为空、认不出，以及清单为空）一律降级为 `shutdown`，且降级必须在 `block_records.action_taken` 与 `detection_events.detail` 里显式留痕。**禁止静默替换**——`isolate_vlan` 保留二层可达性，`shutdown` 是断链路，静默换掉等于运维以为做了隔离、实际把人踢下线了。清单的键是 `switches.firmware_version`，**不是型号**；初始为空即全网降级；入册只认实测，不认官方文档，也不做自动探测（判定要发**写**命令）。固件能力判定排在 §5.5 预检之前。
- **只有显式标注 `role='user'` 的端口才可能被阻断。** 护栏为白名单式（V4 审计 `V5-P0-4` 引入）：`uplink`/`trusted`/`phone`/`ap`/`unknown` 全部永不阻断，`unknown`（含新纳管端口）降级为 `alert`。任何新增阻断路径都必须先过这一关。
- **`miss_rounds` 只在一轮成功采集结算时更新。** 禁止每台交换机返回时给「本表没有的 MAC」加一。只处理 `current_switch_id` 落在本轮成功交换机上的台账行；采集失败、被丢弃、超时、熔断期间不增不减，也不刷新 `last_collect_time`。barrier 的分母是本轮 `vendor=huawei` 且 `is_active=true` 的设备。熔断在投递前就记为终态。终态是成功、失败、丢弃、超时、熔断。上一轮 barrier 未结束时不投下一轮。不在时钟到达时把还在执行的交换机当成失败。离线阈值是 `ceil(MAC_AGING_SEC / P) + 1`（默认老化 300 秒），不是固定 3 轮。采集健康度看 `last_collect_time` 是否超过 `2 × P`（V6-P0-2、V6-P1-7）。
- **并发度分两项。** `K_i` 只数 SSH，默认 `K_ssh(P) = P/3600`（MAC、ARP、LLDP 走 SNMP，只把每小时一次的配置备份摊进 VTY）。净空是 `S = Σ(T_round,i) / W`，`T_round` 是该设备这一轮的墙钟秒数。工人副本数按 V7 §2.5 的工时 `Load` 计算。周期采集每轮算一次，禁止把 `T_snmp` 或 `T_round` 乘上 `K_ssh` / `K_cli`。全网退回 CLI 时才使用 V6 的包络 `K(P) = 1 + P/1800 + P/3600`，此时 `T_round = T × K(P)`，已生效的副本数不得低于 2 / 5 / 14。禁止把这份包络当成 SNMP 主路径的建议 `W`。向导用 `T_onboard = 15s` 预填初值（默认档 8 / 18 / 48），这个数不是建议 `W`，也不是 `T_snmp`。建议值未经人工确认不得改 `COLLECT_REPLICAS`。应用不挂载 Docker socket，不自己启停容器。禁止使用未分项的常数 `1.2`。同一台的 CLI 回退合并进一次 SSH，用实测秒数作为 `T_round`，禁止把全网 K 写成 `2.2`（V6-P0-1，V7 §2.1、§2.2、§2.5）。
- **端口下发的变更不回写 `switch_ports` 配置列**，一律由采集轮询回写（单一真相原则）。阻断前必须快照到 `port_config_snapshots`，否则解除阻断时无原值可恢复（V4-P0-3）。
- **单端口 MAC 数大于阈值标记 `suspect_cascade`，该端口禁止自动阻断。** 每轮按当前 MAC 数重算，小于或等于阈值必须清除，禁止一次误标后永久粘住。下挂小交换机/AP/话机共口会导致按端口阻断连带切断合法设备（V4-P0-5，V6-P1-4）。
- **准入的 `shutdown` 与 `isolate_vlan` 绝不下发保存命令。** 不执行 `write memory` / `save`。设备重启后端口必须自动恢复——这是最后一道兜底。重启或人工把端口带回启动配置后，下一轮可以再次下发，仍然不保存。**例外只有两处，都不是准入路径**——V7 §二十一 上联 trunk 追加在读回成功后按 PoC 记录的命令保存这一跳；V7 §21.6 Trap destination 下发**默认不保存**，保存是 **per-operation 显式勾选项**（照 SolarWinds NCM 的形态），勾选后仍在读回一致才保存。任何路径都禁止调用 Netmiko `save_config()`。
  - **§21.6 比 §21.4 更保守，这是有意的**：§21.4 是"读回一致且确实变了就自动保存"，§21.6 改成"默认不勾、勾了才保存"。SolarWinds 官方社区里其人员给的理由是：*"If a change happens to cause problems, you can relatively quickly recover from it with a reboot of the device **as long as the change is not written to memory**"*。**把保存做成显式动作，比系统替操作者决定更稳。**
  - **默认不保存与防自激环冲突时以接收侧为准**：设备侧的"屏蔽 NetPulse 账号上报"若未保存，重启即失效，所以 §3.3 第 5 条要求**接收侧那半边不依赖设备侧任何配置**，必须始终生效。
- **检测以轮询为主，不是以 Trap 为主。** SNMP Trap 走 UDP 会丢包，且 MIB-II 根本没有"新 MAC 出现"这类事件。Trap 只作为"立即触发一次轮询"的信号，永远不是判定依据。Trap 不得推迟周期轮询，也不得给缺席 MAC 增加 `miss_rounds`（V6-P1-11）。
  - **Trap 的"立即触发一次轮询"是自写，不是抄 SolarWinds。** NPM 全站**没有**这条链路（唯一的即时轮询是人工 `Poll Now`），它的加速手段是 **fast-poll**——轮询失败后 120 秒内密集重试。引用时不要把这段说成业界通行做法。
  - **"trap 不可靠"是 RFC 层面的事实，不是任何厂商的书面结论。** SolarWinds 当前官方文档里**没有一页**说过它不可靠、需轮询兜底或两者会不一致。引就引协议层，**不要假借厂商背书**（V7 §1.6 SolarWinds 行末已标注）。
  - **Trap 接收用 PySNMP 的底层 API，不是 hlapi。** `pysnmp==7.1.30` 的 `hlapi/v3arch/asyncio/` 下只有 `ntforg.py`（发送），**没有接收接口**；Trap 接收只有 `pysnmp/entity/rfc3413/ntfrcv.py` 的 `NotificationReceiver(snmpEngine, cbFun, cbCtx=None)`。V7 §3.2 原先只写"由锁定版本的 PySNMP 接收"，没写层级。
  - **防自激环（V7 §3.3 第 5 条）**：NetPulse 自己下发配置所产生的 Trap 必须丢弃，否则批量下发会自激成任务风暴。**原前四条管的是端口级洪峰，自激环是设备级——总量在阈值之下，但每台被下发的设备都会触发一次自己的采集，量小不代表不成立。**必须双向做（接收侧按 per-host 锁名单丢弃 + 设备侧屏蔽自身账号上报），只做一侧都不够。
  - **收到未翻译的原始 TrapOID 是接收端的锅。** 文本里出现 `iso.3.6.1.6.3.1.1.4.1.0` 即 MIB 装载有问题，报错放弃处理，别去查设备。已实测：无 MIB 时 `snmpTrapOID.0` 就是数字 OID，**分不出 linkUp 和 linkDown**。
  - **v3 TRAP 接收端走 `securityEngineId`，不是 `securityName`（本仓库第 6 次同款错误，2026-10-14 实测更正）。** `securityName` 是**用户名**（源码 `if securityName is None: securityName = userName`），填 engineID 会让 `usmUserEntry` 索引对不上、**静默收不到任何 trap**。**成因与上面那条 OID 同款：凭印象写参数名，没打开源码。**照抄 net-snmp 的 `createUser -e <engineID>` 直接套到 PySNMP 上会错——两者参数不同源。
  - **engineID 传错时，口令全对也验签失败**，因为 PySNMP 在 `add_v3_user` 里当场做密钥本地化 `localize_key(masterKey, securityEngineId)`，而 **USM 密钥本地化依赖引擎 ID**（RFC 3414 A.2）。所以 `switches.snmp_engine_id` 存在**不是因为索引要对上，是因为本地化要用对引擎**。
  - **取值坑（均已实测）**：`OctetString(hexValue=...)` **不带 `0x` 前缀**（带了 pyasn1 `ValueError`）；engineID 必须传 `OctetString`，传裸字符串静默失败；PySNMP 7 **没有 `VbString`**，varbind 值必须传 pyasn1 的 `Integer`，方法是 `add_varbinds`（snake_case），`UdpTransportTarget` 在 `pysnmp.hlapi.v3arch.asyncio.transport`。
  - **本仓库第 6 次同款错误的共同形状**：拿一个没核实过的标识符（OID、参数名、命令语法）去测/去写，把"没核过"当成"就是这样"，再用它支持一个预设判断。**查源码时才发现的，说明前一次是凭印象。**
- **Trap destination 走 `inform`，不走 `trap`（2026-10-14 真机 `?` 确认 + 本地回环验证，V7 §21.6.2）。** 华为 VRP **支持 `snmp-agent target-host inform`**；INFORM 的权威引擎在**接收方**、`createUser` **不需要 `-e`**；PySNMP **不用写应答代码**——`ntfrcv.py` 的 `process_pdu` 对 `CONFIRMED_CLASS_PDUS` 已内置 `return_response_pdu`（**实测发送端拿到了应答**）。
  - **⚠ "一条 usmUser 收全网"的准确含义是「`securityEngineId` 只配一次（或干脆不传）」，不是「engineID 可以随便填」。** 实测：**不传 → 收得到**（默认就是接收端自己那个）；**传错 → 收不到**（本地化密钥按错值算的）。**照「随便填」实现成每台一个，就是全网收不到且没有任何报错。**
  - `switches.snmp_engine_id` 与 `sql/dm8/007_snmp_engine_id.sql` **只服务 TRAP 路线**，INFORM 全链路真机跑通后即可撤。
- **验证「某参数不重要」必须配一个反向用例。** 本次只跑「不传 → 通过」会得出过度泛化的结论，而那个结论恰好会诱导出错误实现。**推不出「完全不重要」，只能证明「不重要」的一个方向。**
- **`snmp-agent sys-info version` 的 Trap 行不是独立开关，而是随 target-host 联动（2026-10-14 实测，原结论已作废）。**
  `.27` 实测：配 inform v3 之前 Trap 行 `SNMPv3:disable` → 配完 **`enable`** → **undo 掉 target-host 后自动回到 `disable`**；
  而 running config 里 `sys-info version` **始终只有一行**（Polling 侧）。
  **所以「必须先单独下 `sys-info version trap v3`」是错的——那条命令不存在、也不该找。**
  版本与级别写在 target-host 的 `params` 里就够了。**读这一行仍有价值：Trap 行全 disable 就说明这台还没有 target-host，直接判 `refused`。**
- **「用报错信息当答案」比打 `?` 安全，优先用。** `Error: Incomplete command found at '^' position.` 里的 `^`
  指向的正是**第一个不被接受的位置**，由此直接得出「`params` 必填」「版本必填」等结论；
  `Error: Too many parameters found` 说明**参数给多了**（写 `undo` 时尤其有用）；
  `Error: The specified target host does not exist.` 说明**撤销的正确性可验证**（找不到对象 = 本来就没有），
  比「undo 无回显」好用。**`?` 一旦参数够全就会执行命令，报错则完全不会动任何东西——两者不可互换。**
- **「漏写 SNMP 版本会静默降级成 v1」在 `.27`（V200R022C00SPC500）上不成立——设备直接拒绝。**
  实测漏写 `v3 privacy` 回 `Error:Incomplete command found at '^' position.`，`^` 落在用户名之后 → **版本是必填项**。
  **但这不等于全局结论**：官方文档 EDOC1100208827 明写 *"If no SNMP version is specified… SNMPv1 is used by default"*，
  **实测赢文档只能限定在这一台这一版上，其他固件（尤其 V600）仍按「可能静默降级」对待。**
  **写代码时不要把「本固件会静默降级」写进注释或错误处理**——按拒绝处理即可，**对不存在的行为做防御是另一类错误**。
- **★ 用 `?` 做 CLI 探针的安全判据只有一条：只对「还有必填参数没给」的那一层打 `?`。**
  此时命令不完整，帮助必然打印，不可能执行。（2026-10-14 三次安全探针全部符合，哈希前后一致。）
  **`?` 的边界**：末层给出的是**值格式**（如 `X.X.X.X  IP address of target host`）而不是关键字列表，
  说明该关键字是这层的最后一个——**此时 `?` 已经答不了「它后面还有什么」，只能真配一次看报错。**
  - **`?` 在参数已完整时不触发帮助，而是直接把命令执行掉。** `snmp-agent trap enable feature-name ifnet ?`
    就这么下发了一条真实配置——因为 `trap-name` 可选、帮助里给了 `<cr>`。**任何 `?` 探针列表都不能包含一条本身就能 `<cr>` 执行的命令。**
  - **裸 `snmp-agent trap enable` = 全局打开所有 trap**，且弹 `[Y/N]`。**绝不能发裸形态**；而这条提示本身也是陷阱——弹出后**后续命令的首字母会被当成 Y/N 的答案，整个序列错乱**。
- **`undo` 的参数形态可能与正向命令不同，**不要照抄。实测三写法：正向完整形式
  `… params securityname u1 v3 privacy` → **`Too many parameters`**；**`… params securityname u1`（截断到用户名）→ 成功**；
  不带 `params` → `Incomplete command`。**「不为反向操作另写模板」这条纪律的具体反例：形态相同不代表参数集合相同。**
  **且撤销后必须读回确认**——`trap enable` 那次撤销就留下了不可再撤的 `undo …` 残留行。
- **★ 定位"那台可写设备"不要用 `ssh_profile_id`。** 它是**共享档案**——`151` 绑着 **76 台**。按它查出来的第一条是另一台**生产设备**，本次因此在一台上进了 `system-view`。**按 `switches.id = 3172` 精确定位**，并在连上后**先比 sysname，不符立即断开、一条命令都不跑**。§15.9 记的写入实验机是 `id=3172`（S5735S-S48T4X-A / V200R022C00SPC500 / sysname `test`）。
- **★ 写类实验前后要比 running config 的哈希。** 本次就是靠它抓到了 `?` 静默执行导致的配置变化——**那一发无回显、不报错，只表现为哈希变了**，没有这道比对就发现不了。这是 §15.9「写动作与记录动作分离」的延伸：**记录动作本身也要能被校验**。
- **达梦两个已踩到的写法坑**：`model` 是**保留字**，`where(Switch.model == ...)` 报 `[CODE:-2007]`；`dm_dialect.DMBoolean` **只重写了 `bind_processor`、没重写 `literal_processor`**，所以 `.is_(True)` 生成 `= true` 同样报错，要用 `== True`。**待确认生产代码里有没有 `is_(True)` 的用法——若有则是潜伏缺陷。**
- **自动阻断必须晚于本轮 MAC 结算。** 单台采集回调只入缓冲。先合并本轮成功表、处理 `mac_flap` 与 `suspect_cascade`，再投递 `enforce`。同一端口已有未释放成功阻断、且采集仍看到阻断效果时，不再投递。采集看到端口已回到启动配置时写 `block_drift`，记录保持未释放，下一轮可以再下发，下发前重新快照。同一端口不保留两条未释放成功记录。采集 worker 共用一个 `collect` 队列，禁止按 IP 哈希到固定队列（V6-P0-4、V6-P1-9）。
- **MAC 地址在所有入口统一归一化为小写冒号格式**（`aa:bb:cc:dd:ee:ff`）。示例中出现的 `AA-BB-CC-DD-EE-FF` 必须在入库前归一化。
- **端口双字段存储** —— `port_ifindex`（定位用）与 `port_name`（展示用）。绑定与阻断都以 ifIndex 为准。各厂商命名不同（`Gi0/5` / `GigabitEthernet0/5` / `GE0/0/5`）。
- **调用方传入的身份不可信。** `operator` 与 `client_id` 必须取自 API Token 及其所属 `api_clients`，绝不能取自请求体。写接口以 `approval_ticket_id` / `ticket_id` 作为幂等键，分区键是 `client_id`（V6-P1-2）。
- **凭证必须加密存储，且只有一个真相。** V3 中明文的 `snmp_community` 列是已列明的缺陷，不要重新引入任何明文凭证字段。SNMP 与 SSH 凭证的真相来源是 `credential_profiles`（V7 §7.6），`switches` 只存 `snmp_profile_id` / `ssh_profile_id` 两个引用；`switches` 上原有的 `*_encrypted` 列降级为**解析快照**，由服务端在登记、改绑或显式 resolve 时写入，**任何路径都不接受请求体直填**。改档案 `revision + 1` 但**不自动改设备**——一次编辑不可能让 200 台同时换密码，做成自动生效只会表现为全网采集失败。轮换顺序固定为：先改设备 → 再改档案 → 再 resolve。被引用的档案拒绝停用（`409`），档案只停用不删除。列表与详情接口永不返回凭证明文或密文，只回 `has_*` 布尔。**算法枚举取「PySNMP 支持」与「华为 VRP 支持」的交集，不要把库的枚举照抄给界面**（V7 §7.6.9）：auth 只有 `MD5` / `SHA`，priv 只有 `DES` / `3DES` / `AES-128` / `AES-192` / `AES-256`。安全级别由 auth/priv 组合推导，不单独存列。`v3` 下写 community 必须为空。`AES-192` / `AES-256` 的 OID 族在 §15.1 实测前没有定论，不得写成确定值。
- **开发库是达梦 DM8。** ORM 只使用标准 SQLAlchemy 类型，不使用 `JSONB`、UUID 列或数组，也不把模型写成达梦方言类型。建表语句以 V7 §7.4 为准。以后换库只改建表语句，不改模型。这台实例的 `LENGTH_IN_CHAR` 是只读 0，人可读字段的 `VARCHAR` 已按字符容量乘 3。不要把 `dm.ini` 改成 `LENGTH_IN_CHAR=1`，也不要为此重启达梦。
- **一期不做周期采集。** `SNMP_COLLECT_ENABLED` 默认关闭。即使打开，`MacSource.walk` 仍拒绝，不能把没有交换机写成采集失败。CLI 回退保持关闭。`COLLECT_REPLICAS` 写在 Redis 键 `netpulse:COLLECT_REPLICAS`，不新增表（§7.2 的第 26 张是 `credential_profiles`，与本条无关）。向导预览不写这个键。应用不挂载 Docker socket。`docker-compose.redis.yml` 只提供 Redis。
  - **2026-10-13 修订**：本条原先写的是「一期不连接设备」。现在**人工触发的主动探测是真连设备的**——界面上点「重新探测」，会发 SNMP 读 sysDescr 与 FDB 表，读不到 CLI 表时还会开一次 SSH 跑 `display mac-address`。**为什么放开**：§15.1 的对账已达成（`hwdbDynFdbTable` 与 CLI 一致率 99.5%），探测又是人在界面上点一下、跑完就结束的单次只读动作，与「按周期自动采集并驱动结算」是两件风险完全不同的事。
  - **两个开关必须保持独立，不要合并。** `SNMP_COLLECT_ENABLED`（默认关）只管周期采集；`SNMP_PROBE_ENABLED`（**默认开**）只管主动探测。合并的后果是打开探测会连带让 celery beat 注册 60 秒一次的 `collect_tick`，一期那是空转。测试里也**必须**把 `SNMP_PROBE_ENABLED` 压成 0，否则单元测试会真的发包（实测耗时从 2 秒涨到 75 秒）。
  - **探测要放线程池。** `POST /switches/{id}/probe-mac-source` 里用 `run_in_threadpool` 包住整个 `probe_mac_source`。CLI 那一级要开 SSH 会话、VRP 还会分页翻页，整趟可能 20 秒以上；跑在事件循环上会把整个服务卡死，而且探测内部用 `asyncio.run` 驱动 PySNMP，在事件循环里调用直接抛 `RuntimeError`。
- **协议栈和队列不自写。** SNMP 只用锁定版本的 PySNMP，SSH 只用锁定版本的 Netmiko，任务只用 Celery。MAC / ARP / LLDP 的默认路径是标准 MIB，叶名对照 `SNMP::Info`。禁止把 PacketFence 或 FreeNAC 的源码放进仓库；FreeNAC 不作为参考实现。禁止调用 Netmiko `save_config()`。
- **第一版只适配华为 VRP。** 只调度 `vendor=huawei`。思科、H3C、锐捷、中兴是 TODO，不写驱动、不采集、不阻断、不改 trunk。路径上出现非华为交换机，trunk apply 整单拒绝。海康摄像头不登录。
- **华为 VRP 的 CLI 回退只用锁定版本的 ntc-templates。** MAC 模板是 `huawei_vrp_display_mac-address`。该固件的现场样本未通过前，不得让该型号走 CLI 回退。解析失败或条目没有端口时，本轮记失败，不用残表结算。不要把这套模板用于华为以外的设备。LLDP 第一版只有 SNMP。walk 成功且 0 行记成功空表；失败不加 `K_i`，不编造 `display lldp`。SNMP 主路径只 walk 基础 community 上的 `dot1qTpFdbPort`（索引含 `dot1qFdbId`）。**取数阶梯四级**：Q-BRIDGE `dot1qTpFdbPort`（记 `snmp`）→ 私有 `hwdbDynFdbPort` 的 2011/56813 **两棵都试**（记 `snmp_l2mam`）→ **标准 BRIDGE-MIB `dot1dTpFdbPort`（`1.3.6.1.2.1.17.4.3.1.2`，记 `snmp`）**→ CLI（记 `cli`）。第③级是**企业号不认识时的兜底**，命中就不要退去占 SSH 会话；它返回桥端口号，要经 `dot1dBasePortIfIndex` 映射，且索引里没有 VLAN，所以排在私有表后面。**别再把它记成「读不到 / 不采 MAC」**——那是 2026-10-13 拿不存在的 OID `.4.3.1.1.2` 测出来的错结论，见 V7 §4.3.1 更正框（这是本仓库第 5 次同款 OID 错误）。`hwL2IfPortIfIndex` 在 Q-BRIDGE 有行时也要用来做端口映射。`community@vlan` 为空不能单独触发 CLI。
- **SNMP walk 只有一份实现：`backend/netpulse/snmp_walk.py` 的 `walk_column()`。** 各处探测脚本
  不许各写一份 walk，逐表逐设备的差异用 `method` 参数表达（`"bulk"` / `"next"`），不靠复制粘贴改。
  **GETBULK 会把下一个列的条目混进同一个响应**（现场 YunShan / V600R023C00SPC500 的
  `hwdbDynFdbTable` 实测：`repetitions=64` 的第 4 包返回 64 个 varbind，落在目标列的只有 13 个，
  首个 OID 是 `…3.1.4.…` 而末个是 `…3.1.8.…`）。所以必须：① 先挑出**落在目标列**的 varbind
  （前缀用「目标列 + `.`」，不能只判 `startswith(base)`）；② 用其中**最后一个**的 OID 当下一包游标；
  ③ **只有整包一个目标列的 varbind 都没有**才判定到头。天真的写法（拿整包最后一个当游标、
  末个不在目标前缀就 break）会把同包内的目标列行一起丢掉，205 行读成 192 行，**表现为「设备
  少报了 13 条 MAC」，与真实覆盖缺口在现象上无法区分**。GETNEXT 一次一个 varbind，
  天然不受影响——所以现有走 GETNEXT 的代码是对的；**切 GETBULK 前必须先把这个模块用起来**。
  **GETBULK 已是默认取数方式**（全网 21 台 × 7 列实测都能走完，0 轮作废），
  GETNEXT 只在 GETBULK `completed` 为假或读到 0 行时兜底。见 V7 §4.3.3。
- **探针报的数字在归因到设备之前，先查探针。** 本仓库已经因为跳过这一步把「探针的错」
  当成「设备的缺陷」上报过**四次**：① V7 §4.3.1「私有 MIB 也不行，一条都没命中」——
  比对方法的产物（两次相隔 40 多分钟的抓取，而老化只有 300 秒；两侧 MAC 归一化不一致；
  索引切分错位）；② 「私有子树 0 个节点」——脚本只统计深度 ≤2 的节点，
  11,338 个 varbind 被筛成 0；③ 「V600 上少报 17 条 MAC，是稳定的覆盖缺口，
  不是老化、不是探针错」——**那句话写「不是探针错」时手上没有任何证据**，
  只是查设备比查自己容易，就先查了设备；④ 「407 的 GETBULK 实现不完整」——
  实际是 RFC 3416 §4.2.3 规定的表尾越界，**我的计数口径把必然当成了异常**。
  **四次的共同点都是先查了设备、没先查探针。** 排除法要真正排除**每一个**候选，
  不能只排除那个不方便查的；复现不了、换一种取数方式就变了的差异，默认先怀疑探针。
- **OID 必须对着 `vendor/mibs` 的原文核，不靠记忆、不照网上的编号。** 用
  `python test/2026-10-13-measure-plan/resolve_oids.py` 跑一遍即可，它直接解析原文。
  **同一张 MIB 在 Observium 浏览器上就把 `hwdbDynFdbTable` 编成 `.29`。** 已因此踩过：
  ① `hwL2IfPortIfIndex` 一度记成 `…2011.5.25.41.1.1.1.1`，真身是
  `1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`——`.41` 分支下根本不是二层接口表，
  据此得出的「这张表最贵、占 4.90 秒」量的不是这张表；
  ② `dot1dTpPort` 记成 `…17.1.4.1.1.1`，真身 `1.3.6.1.2.1.17.4.4.1.1`；
  ③ `dot1dBasePortTable` 记成 `…17.1.1.1`，那是 `dot1dBaseBridgeAddress.1`，
  据此得出的「这张表全 0 行、兜底接不住」也是错的——真身 `…17.1.4`，
  按列 `dot1dBasePortIfIndex`（`…17.1.4.1.2`）实测**六台全有行**。
  **测量还要认层级**：walk 一个 entry 会把该表所有列都拉一遍，那不是采集里会发生的事；
  `T_snmp` 的口径必须是**列级**求和。
- **walk 走完没有，必须说出来。** `report["completed"]` 只在
  `stop_reason == "end_of_column"` 时为真。**中途超时 / 设备报错 / 触到 row_cap
  三种情况下 `rows` 都是残表**，而残表和「表就这么小」在返回值上长得一模一样。
  现场抓到过：407 上一次 GETNEXT 只取到 47 行而整表约 205 行，单包超时被静默 break 了。
  **把残表当整表等于凭空造出一次「设备少报了 158 条 MAC」**，而且这次连跨列指标都不会非零。
  `completed` 为假时本轮按**采集失败**记，不更新 `last_collect_time`，
  不拿残表推进 `miss_rounds`。
- **跨列指标只算「中途」。** GETBULK 的最后一个包越过表尾是 **RFC 3416 §4.2.3 规定的正常
  行为**（它返回游标的 N 个后继），所以**每次成功 walk 都必然**有一个包混进别的列。
  把表尾那次也算进「跨列」，这个指标**恒 ≥1、携带不了任何信息**——仓库里已经这么废掉过一版，
  还因为「所有样本都出现了 X」而误判成设备缺陷。`crossed_mid_walk` 只统计
  「某包越了列、而后面的包里又出现本列的行」，**正常应当是 0**（现场 21 台 × 7 列实测全 0）。
  **「所有样本都出现了 X」不等于「X 是异常」，要先问 X 是不是必然出现。**
  判设备缺陷之前先答三个问题：同样的行为在**别的设备**上出现吗？**这是规范允许的吗**？
  **计数口径本身对吗**？三条各漏一条，就会把客户端的 bug 写成设备的缺陷。
- **不得按 FDB 行数外推采集耗时。** 现场实测：821（S5700S，393 行）一轮 17.42 秒，
  852（S5720S，410 行）一轮 2.79 秒——**行数更少反而慢 6.2 倍**；
  406 与 819 同为 S6730，470 行与 39 行只差 1.5 倍。**耗时由 agent 的每包响应决定，
  不由表的大小决定。** V7 §十五 要测的「>5000 条 FDB 的设备」，
  其耗时不能从现有样本按比例推出来，只能等真的遇到那台设备再测。
  见 V7 §2.5、§4.3.3、§4.3.4。
- **上联 trunk 追加 VLAN 与阻断分开。** 先 dry-run，确认后再逐跳追加一个 VLAN。路径只包含通向「`switch_svis` 已有该 VLAN」的最短上联；等长的两条都保留，旁路上联不改。回到已经离开的交换机的边不延伸；没有简单路径，或跳数大于 8，才整单拒绝。起点自己已有该 VLAN 时，只处理点名的那一跳，不再向外扩散。新鲜度只看路径上的边。本轮 LLDP 尚未终态时，60 分钟内有上一轮就用上一轮，否则 `409` 且不写 `refused`；本轮成功则用本轮，0 行邻居也是成功。SVI 为 0 不拒绝。隔离预检的远端终点是 VLAN 表（`dot1qVlanStaticName`），不是 `switch_svis`；除本机外都没有该 VLAN 时，预检第 2 条为 `pass`。apply 用 `op_state` 从 `planned` 条件更新为 `applying`，并持有按票据的 Redis 锁。续租在独立定时任务上。`response_body` 里还没有该跳的提交结果算尚未写入：锁过期或续租失败则改回 `planned`；已经写入则 `failed`，不自动撤回。不开启 GVRP/MVRP，不把放行列表替换成只含这个 VLAN，不在预检失败或阻断时自动改 trunk。第一版不创建 VLAN。非华为交换机不得编造命令，apply 整单拒绝。见 V7 §5.5、§九、§二十一。

## 写作规范

- **改本仓库的文本文件一律用 Edit 工具或 Python 脚本改，不要用 PowerShell 的
  `Set-Content` / `Add-Content` / `WriteAllLines` / `WriteAllText`。** Windows 上
  `.NET` 的写文本方法默认写 `\r\n`，而仓库里存的一律是 LF，一次整块改写就会把
  整个文件污染。`.gitattributes` 只保证**入库**时归一化，工作区里的文件照样是 CRLF，
  于是 `git diff` 干净、但校验脚本一查就报行尾符不对，容易误判成别的问题。
  **这条已经踩了两次**（V7 / 建表语句 / CHANGELOG 一轮，CHANGELOG / NOTES 又一轮）。
  要在 PowerShell 里改也行，但改完必须逐字节把 `\r\n` 换回 `\n`。
- 与现有文档保持一致，使用中文。
- **审计编号必须保持稳定**，且**不要新造编号**。已分配编号见 `CHANGELOG.md` 的「审计编号索引」：`P0-x`/`P1-x`（V3 审计）、`V4-P0-x`/`V4-P1-x`/`V4-P2-x`（V4 审计）、`V5-P0-x`/`V5-P1-x`/`V5-P2-x`（V5 审计）。这些编号被 V6 §一 与多节交叉引用，改动会造成引用失效。V6 已分配 `V6-P0-1 ~ V6-P0-4`、`V6-P1-1 ~ V6-P1-12`、`V6-P2-1 ~ V6-P2-6`（见 V6 §1.4 与 §1.5）。这些编号不要复用，也不要另起一套。
- 改 V7 时同步改 `CHANGELOG.md`；**不要**为了省事去动 V3、V4、V5、V6。
- PoC 验证产物放 `test/`（带日期命名），但**结论必须回写 V7 对应章节**并记入 `CHANGELOG.md`。
- 时序图使用 Mermaid 代码块，必须保持语法有效——图能否正确渲染是本仓库唯一的"校验手段"。
- 文件系统为 Windows。文件名含空格与中文字符，shell 命令中要给路径加引号。
