# NetPulse 变更日志

本文件记录对项目内容的实质性变更，用于后续追溯"某段结论/某个约束是什么时候、因为什么被改动的"。

维护规则见 `AGENTS.md` 的「变更日志维护」章节。**每次修改项目文件后必须同步更新本文件。**

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。时间戳格式为 `YYYY-MM-DD HH:mm:ss`（本机时间，24 小时制），**精确到秒，不使用纯日期**。

---

## [未发布]

### 现场验证回写：真机 S5720-52P-LI-AC（2026-10-12）

- **15:14:33** 新增 V7 §4.3.1「采集路径按型号分叉」：`switches` 增 `mac_source`（`unknown`/`snmp`/`cli`）与 `mac_source_checked_at`，一次探测后落库，不在每轮重判。**为什么落库**：采集 worker 多副本常驻，内存缓存会让每个副本各探一次、进程重启后又回到未探测；存库则所有副本读同一行、跨重启存活、结论可追溯。参照 LibreNMS 的 `devices.features`，已按 AGENTS.md 口径补进 §1.6（GPL-3.0，不作依赖、不拷贝源码，只借语义）。**默认必须是 `unknown` 不能是 `snmp`**：预设为 `snmp` 会让未探测的设备在 V200R010 上拿到一次「成功但 0 行」，被 §4.3 的空表语义当成「这台交换机没有 MAC」，再按 §4.5 把在线终端静默打成离线。
- **15:14:33** **撤销上一轮「FDB 读不到是 SNMPv3 VACM 视图未放行」的结论。** 根因是取证前提错误：当时拿 ARP 表里的 MAC 去查 VLAN 241/300，而那些是设备自身 SVI 的 MAC，本来就不该出现在 FDB 里。SSH 打通后用真实 FDB 条目重查：设备 `dot1qTpFdbPort` / `dot1dTpFdbPort` 恒 0 行，但 `display mac-address` 有 28 条；设备侧 `snmp-agent mib-view included HWview internet` 的掩码 `F0` 已覆盖 `1.3.6.1.2.1` 整棵树；整棵 `1.3.6.1.2.1.17` 枚举可见 `GETNEXT(1.3.6.1.2.1.17.5.1.4)` 直接跳过该子树，而同子树的 `dot1dBasePortTable`（45 行）与 `dot1qVlanTable`（4094 行）正常。**结论：V200R010 固件未通过 SNMP 提供这两张表，不是 VACM，放行视图无用。** 不撤销 V7 原有约束，只是把 §15.1 的状态从「阻塞待查」改成「该固件主路径不通过，走 CLI 回退」。
- **15:14:33** V7 §1.6 把 `paramiko` 锁定版本从隐含的最新版改为显式 **`paramiko==3.5.1`**，`vendor/wheels` 同步换轮子（离线安装已验证可解析）。**原因**：现场 V200R010 只提供 `diffie-hellman-group-exchange-sha1` 与 `diffie-hellman-group14-sha1`，paramiko 4.x / 5.x 的 KEX 表与设备**交集为空**，调算法列表无效，CLI 回退、配置备份、`isolate_vlan`、§二十一 全部不可用；netmiko 4.8.0 的依赖声明是 `paramiko>=3.5.1`（`>=4.0` 只挂 `par4` extra），降级合法。已在真机实测连通。安全交代见 §十六。
- **15:14:33** V7 §9 新增「SSH 算法前置条件」与纳管时的 KEX 预检，并写明**不以 `ssh server key-exchange` 为解法**：华为公开的命令参考覆盖的是 V200R024 及以后，V200R010 是否支持未经验证，现场也禁止改设备配置。**为什么强调前置**：KEX 协商失败发生在登录之前，报错不像「口令错了」，排查方向容易指错。
- **15:14:33** V7 §5.5 预检第 1、2 条改为**按 VLAN 定点 GET**（`dot1qVlanStaticName.<vid>` / `dot1qVlanStaticEgressPorts.<vid>`），禁止 walk 整张 VLAN 表。**原因**：实测 `dot1qVlanStaticName` 走一遍 78.71 秒、`dot1qVlanStaticEgressPort` 65–67 秒，都是 4094 行，按 `PRECHECK_TTL = 1 小时` × 200 台算 per-host 锁占用 200 × 70s ≈ 3.9 小时/小时，不可接受；定点 GET < 1 秒。同时写死一条约束：**采集路径不读 `dot1qVlanTable`**，防止以后有人为「补 VLAN 名称」把整表 walk 加回采集路径。§2.5 与 §10.2 同步注明 `T_snmp` / `Load` 不含该表。
- **15:14:33** V7 §5.5 补一条实测结论：**不能靠 `dot1qVlanStaticName` 是否为空判断 VLAN 是否存在**——这台设备「名字为空」和「VLAN 不存在」是同一种表现，判断依据只能是定点 GET 是否报 `noSuchInstance`。
- **15:14:33** 更正 V7 §7.6.9.5 的一处规格错误：原文写「RFC 7860 用 `1.3.6.1.6.3.10.1.2.5` / `.2.6`」是**错的**。`snmpPrivProtocols` 在 IANA 注册下只有 4 个子节点（`.1` noPriv / `.2` DES / `.3` 3DES / `.4` AES-128），**没有 `.5` 与 `.6`**；RFC 7860 的标题是 *HMAC-SHA-2 Authentication Protocols in USM for SNMPv3*，定义的是 **auth** 一侧（挂 `snmpAuthProtocols`，该注册点 7 个子节点），与 priv 无关。AES-128 有标准 OID 是因为 RFC 3826 专门为它申请了注册点，AES-192 / AES-256 从未进过标准注册点，只能落在企业号（Blumenthal）那一族。§15.1 的实测项同步改为只试企业号族。**为什么必须更正**：写标准 OID 会让人以为有标准可依，实测时会先去试不存在的 `.2.5`。
- **15:14:33** V7 §4.4 补「接入层但兼做本 VLAN 网关」这一类，并写明**不能用设备角色或命名判断有无 SVI**，判据只能是实际读到的 `switch_svis`。**原因**：现场这台设备装在配线间、52 个 GE 接入口，却带 `Vlanif241` / `Vlanif300` 两个 SVI，ARP 表 42 条。原表第一行「纯 L2 接入 ARP 为空」在这台设备上不成立。同节补第二个反例：FDB 里有 VLAN 189/190 共 28 条而本机无对应 SVI，说明「FDB 里有、ARP 里没有」是正常状态，`l3_reverse` 匹配失败不应当成采集异常。
- **15:14:33** V7 §16 新增两条：SSH 库版本的安全交代（Terrapin 只影响 3.4.0 之前，3.5.1 不受影响；CVE-2026-44405 是 CVSS 2.3 的 Low 项且只针对 RSA 密钥签名，本方案走口令认证不触发），以及「锁 3.5.1 不等于放开旧算法」——KEX 白名单强算法在前，显式禁用 `ssh-dss` 与 `diffie-hellman-group1-sha1`。
- **15:14:33** V7 §16 与 §十八 新增「端口描述带个人信息」：现场 `ifAlias` 有 **10 条非空描述、内容是员工姓名拼音**，其中 7 条在 up 口上。采集 `ifDescr` / `ifAlias` 一定会收进 `switch_ports.description`，因此与台账里的姓名/IP/MAC 同属个人信息，走同样的最小化采集、访问控制与保留期限。**同时写明端口描述不能作为端口归属判据**，只认人工标注的 `role`。**为什么重要**：原方案只把终端台账列为个人信息，漏了设备侧的配置文本，而这一路是自动采集的、不经人工确认。
- **15:14:33** V7 §十八 新增三条遗留：固件升级后不会自动重探 `mac_source`（缺 `sysDescr` 快照，先靠人工按钮）；`display mac-address statistics` 在 V200R010 上不存在；`ifIndex 52` 对应 `GigabitEthernet0/0/48`，**ifIndex 与端口号不是一回事**。同时改写「没有连过任何真交换机」这句——现在连过，只读，写入类动作仍未验证。
- **15:14:33** V7 §15.1 状态表化：SNMP 主路径**不通过（针对该固件）**、V200 CLI 样本**已取得**、ntc-templates 模板解析**未通过**（本轮取数用的是临时正则不是模板，不能声称通过）、V600 样本未取、`T_snmp` **未取得**（该设备 SNMP 侧 FDB 恒空，拿不到非空样本，须换一台 SNMP 侧 FDB 有行的设备补测）。**§15.1 不解除 go/no-go**，但 SSH 已打通，CLI 侧验证不再受阻断，可立即补做。
- **15:14:33** 代码落地：`models.py`（2 列 + CHECK 约束）、`checks.py`（`MAC_SOURCES`、`SSH_KEX_ALGORITHMS`、`SSH_DISABLED_ALGORITHMS`）、`snmp_source.py`（`probe` / `probe_pending`，与 `MacSource.walk` 共用「不连设备」前提）、`services.py`（`probe_mac_source`，不结算、不碰 `miss_rounds`、不刷 `last_collect_time`，探测不通过就不写时间戳）、`httpapi.py`（`POST /api/v1/switches/{id}/probe-mac-source`）、`sql/dm8/004_mac_source.sql`（增量脚本，已在开发库执行并核查）、`frontend/static/`（台账页「MAC 来源」只读标签 + 「重新探测」按钮，提示条把内部原因码翻成人话）。
- **15:14:33** 测试 46 → 58 项，连跑三次稳定；接口直驱 11 项、无头 Chrome + CDP 纯 DOM 交互 11 项全过。

- **17:19:59** 前端补一处**由本轮引入的显示缺陷**：`mac_source_checked_at` 之前恒为 `null`，模板里直接印出来无所谓；探测跑通后它第一次有值，页面就露出原始 ISO 串 `2026-10-12T09:12:07Z`。新增 `fmtTime()`（`app.js`）转成本地时区的 `MM-DD HH:mm:ss`，`mac_source` 与 `last_collect_time` 两处共用；`null` / 非法值一律回 `—` 而不是 `Invalid Date`。顺带把 `v-if` 的守卫从 `mac_source !== 'unknown'` 收紧为 `mac_source && mac_source !== 'unknown'`——原写法在 `mac_source` 为 `null` 时会渲染出一个只有时间的孤零零单元格。**为什么要现在改**：这不是旧账，是本轮把值填上之后才暴露的，不改就等于本轮交付了一个脏界面。
- **17:19:59** **CDP 验证从 11 项扩到 17 项，重点补的是「逐行标签与接口取值一一对应」。** 原断言只验「有未探测」，这在三台都 `unknown` 的时代够用；三级化之后不够了——**模板里少写一个 `v-else-if` 只会让那一行空白，集合里恰好有那个取值时最容易被当成「渲染正常」漏过去**。现在的断言是：拉接口原始 `mac_source`，按行序与 DOM 单元格首行文本逐个比对，映射表 `unknown→未探测 / snmp→SNMP 标准 / snmp_l2mam→SNMP 私有MIB / cli→CLI`，任一行对不上就报出 id、取值与期望；另加「无空单元格」「页面不出现原始枚举值 `snmp_l2mam`」。实测 8 台设备 17/17 通过。
- **17:19:59** **接口验证脚本 `check_api_after_l2mam.py` 覆盖的不只是取值**：派生位 `mac_via_snmp` 与枚举自洽（`unknown`/`cli` 为假，`snmp`/`snmp_l2mam` 为真，逐台验）、**返回里不含任何凭证明文或密文字段**、已探测的必须有 `checked_at`、**未探测的必须没有** `checked_at`（探测没通过就不刷时间，否则会让人以为探测过了）。实测 8 台全部满足，分布 `cli=1 / snmp_l2mam=2 / unknown=5`。
- **17:19:59** 验证用的登录账号走一次性用户 `l2mam-verify`（`make_verify_user.py` 建、`disable_verify_user.py` 停）。**为什么不用 admin**：admin 的口令只存在于启动进程的环境变量里，脚本取不到，也不该取。**验证完已停用并复验登录返回 401**——口令是公开写在脚本里的弱口令，不能长期可登录；`ensure()` 遇到同名用户会直接返回、既不改口令也不看启用状态，所以两个脚本分开做「开」和「关」，不会互相踩。
- **18:04:12** **补做一次脱敏复查，发现并修掉两个漏洞**（AGENTS.md 要求「真机 IP、community、口令、Token 一律用占位符」，之前的处理只覆盖了两个 JSON）。① **五个探针脚本硬编了真机地址**，已按本目录既有约定改成 `os.environ["NP_SSH_HOST"]`（`probe_fdb_final.py` / `probe_fdb_index.py` / `probe_fdb_vlan_cmp.py` / `probe_l2mam_tables.py` / `probe_view_and_l2mam.py`）——**为什么不直接抹成占位**：那样脚本就不能再跑了，而 AGENTS.md 要求的是「用占位符」不是「删掉」，既满足脱敏又保住可执行性，六个文件改完逐一 `py_compile` 通过。② **`scrub_ips.py` 漏了 OID 索引形态**：ARP 的键是 `3.6.1.2.1.4.22.1.2.57.192.127.241`（`ipNetToMediaPhysAddress` 索引 `<ifIndex>.<ip1>.<ip2>.<ip3>.<ip4>`，末段被上游截掉只剩三段），而 `SUBNETS` 是 `192\.127\.\d{1,3}\.\d{1,3}` **要求四段**，所以一处都没匹配到，`snmp_summary.json` 里 8 处网段原样留着。新增 `scrub_ips_oidform.py` 处理三段形态，**按原串段数产出同形状的占位**（三段还三段）以免破坏 OID 索引语义，并保证同一地址在任何文件里映射到同一占位、可交叉比对。**为什么单独写脚本不改正则**：四段形态要保持首两段不变、三段形态会被当成完整地址的一部分，混在一个正则里容易互相吃掉。
- **18:31:47** **更正上一条的诊断，并记录「不脱敏」的决定。** 上一条把成因写成「`collect_snmp.py:311`
  的 ARP 分支**没走** `token()`」是错的——读 311 行就能看到 ARP 分支**也调了** `token()`。真正的缺陷在
  `token()` 内部：FDB 传进来的是 6 段 ASCII 十六进制，走哈希分支；ARP 传进来的是 PySNMP `OctetString`
  的字符串形式（latin-1 字节串），`split(":")` 拿不到 6 段，于是落到 `len(parts) != 6` 的兜底分支——
  **兜底返回的是 `"m?" + clean[:8]`（原文前 8 个字符），不是哈希**。所以这是**兜底分支的缺陷**
  （该哈希时没哈希），不是调用点的遗漏。**两类输入的差别值得记住：OID 索引能拿到干净的 ASCII 数字，
  列值拿到的是二进制。**
- **18:31:47** **决定：MAC 不脱敏，保持原样。** 本产品以 MAC 为核心识别键，`fdb_raw_display.txt` 与
  `snmp_raw_trimmed.json` 里的 MAC 是复核 ntc-templates 解析、比对 SNMP↔CLI 两侧采集的唯一依据，
  脱敏等于把证据换成不可复现的结论；端口描述里的员工姓名同理（`switch_ports.description` 的用途就是
  让运维查到「这个口是谁的」）。**代价是这个兜底分支在别的场景还会再咬人**——只要有第二处传二进制进
  `token()` 就会重演同样的泄漏，所以缺陷本身要记着，只是现在不动：`token()` 是本目录的临时脚本不是产品代码，
  产品侧的 MAC 归一化走的是 `backend/netpulse` 里「统一小写冒号格式」那条硬约束，两者不是一回事。
  为免下一个 Agent 把它当新缺陷再报一遍，**已在 `AGENTS.md` 的 `test/` 约定里明写「MAC 不在脱敏范围」
  并写清准确成因**，另记 `test/2026-10-12-device-verify/NOTES.md` §17、`collect_snmp.py` 的 `token()`
  docstring 也加了注记。
### `hwdbDynFdbTable` 可用 —— MAC 采集路径从两级改三级

- **17:19:59** **推翻「华为私有 MIB 不是出路」的结论，V7 §4.3.1 的路径由两级改为三级：`unknown` → `snmp` → `snmp_l2mam` → `cli`。** 根因是**动态 MAC 地址表就在华为私有 `HUAWEI-L2MAM-MIB` 的 `hwdbDynFdbTable` 里**（`1.3.6.1.4.1.2011.5.25.42.2.1.3`，列 4 可读，索引 = `[MAC 6 字节][VLAN][VSI 名长度][VSI 名]`，实测恒 9 段）。同一次抓取对账：SNMP 416 条 vs CLI 418 条（相隔 8.9 秒，MAC 老化 300 秒），**交集 416、一致率 99.5%，VLAN 400/400、端口 ifIndex 400/400 逐条吻合**。**为什么不走标准表就退 CLI**：Q-BRIDGE 的 `dot1qTpFdbPort` / `dot1dTpFdbPort` 在 V200R010 的 agent 树里确实不存在（同视图同子树 5 张表 2 读 3 不读，视图配置是正确的），但私有表能读，之前判「私有 MIB 也不行」是**比对方法的错**，不是设备的错。
- **17:19:59** **记下判定「私有 MIB 不可用」时的两个方法错误，避免后续 Agent 重犯。** ① 拿**相隔 40 多分钟**的两次抓取做比对，而 MAC 老化只有 300 秒，交集必然为空——**比对两个来源必须同一时刻取**；② 两侧 **MAC 归一化规则不一致**（CLI 输出 `000d:810d:19b4` 省略前导零，SNMP 解出 `00:0d:81:0d:19:b4`），字符串永远不相等——**归一化不是入库时才做的事，是比对前就要做的事**，这正是 AGENTS.md 那条硬约束的本意。另有第三处：探针自身把索引当「长度+字节」切分，MAC 整体错位。**结论：探针报异常时先怀疑探针，再怀疑设备。**
- **17:19:59** V7 新增 **§4.3.2**「华为私有 MIB 的动态 MAC 地址表」，写死索引布局与三个坑：① 第 1 列 `hwDynFdbMac` 是 `not-accessible` 的**索引对象，agent 不供**，对它 walk 得 0 行是正常的，索引必须从可访问的列（列 4）反推；② **MAC 不带长度前缀**，按 SMIv2 的「长度+各字节」去解会整体错一位；③ `hwDynFdbVsiName` 恒为 `1.48`。并注明**编号随 MIB 版本变**（本仓库这版 V2.52 是 `.3`，Observium 浏览器那版是 `.29`），**照仓库原文写，不要照网上的编号**。
- **17:19:59** V7 §15.1 状态表**收敛**：SNMP↔CLI 对账**已达成**（走私有表），`T_snmp` **已取得 7.4 秒 / 416 行**，但明确标注**这是链式 GETNEXT 的值、还没用 GETBULK，不是可承诺值**，且 §十五第 1 项相应改为「用 GETBULK 重测」。同时**撤掉「该设备 SNMP 侧 FDB 恒空、拿不到非空样本」的旧表述**。**为什么仍不解除 go/no-go**：Q-BRIDGE 标准表在这批设备上**没有可用样本**（唯一实现它的新设备还没遇到），**不能拿私有表的耗时冒充标准表的耗时**，这一点要在 §2.3 容量表里注明。
- **17:19:59** **三台在册设备全部跑通真实探测**（走产品自己的 `netpulse.services.probe_mac_source()`，不是临时脚本，写进去的是探测结论而非人手填）：111 S5720 / V200R010 → `snmp_l2mam`；319 S2700 / **V100R006** → `snmp_l2mam`；320 S5735S / V200R021 → `cli`。**结论：固件越老反而越可能走私有表**——S2700 是 V100R006，比 S5720 还老一代却照样有私有表；V200R021 那台两条 SNMP 路径都没有。**固件差异只能实测，不能按版本号推断。**
- **17:19:59** **§2.1 / §2.5 的 SSH 占用口径改为按设备数加权。** 新增派生位 **`mac_via_snmp`**（`mac_source ∈ {snmp, snmp_l2mam}`，**不存列**，接口返回）：`K_i` 只看这个位，**不看 `mac_source` 的具体取值**——两个 SNMP 路径都是 `+0`，`cli` 才是 `+1`。`collect_snmp` 的 P95 样本**含两级 SNMP**（读哪张 MIB 不同但都不占 VTY，工时口径相同）。**为什么要改**：原写法隐含「SNMP 主路径为主」的乐观假设，实测三台里两台走私有表、**一台占 SSH**，按乐观假设算 VTY 会严重低估。
- **17:19:59** **新增 `backend/netpulse/mac_probe.py`：后端第一段真实的 MAC 采集路径探测实现。** 三级判据按序试、**先标准后私有、最后才占 SSH**，前两级都**要求有行**（0 行不算通过——现场 V200R010 的 Q-BRIDGE 恒 0 行但 FDB 实际 416 条）。**为什么放在 `mac_probe.py` 而不是 `snmp_source.py`**：后者是采集口，一期必须保持 `walk` 拒绝连接设备；探测是独立能力，由调用方按 `SNMP_COLLECT_ENABLED` 放行，`snmp_source.probe()` 只做转发。索引解码抽成 `_decode_l2mam_index()` 并有单测覆盖（含段数不对、出现 >255 八位组时**拒绝而不是硬解**）。CLI 级走 Netmiko 而非裸 paramiko（VRP 分页会打 `---- More ----`，模板抛 `TextFSMError`），并剥离 VTY 提示头。**探测不结算、不碰 `miss_rounds`、不刷 `last_collect_time`、MAC 明文不落库不回传。**
- **17:19:59** **MIB 原文落盘 `vendor/mibs/huawei/`（19 个文件，依赖闭包 31 个模块）+ `README.md` + `check_closure.py`。** **为什么要留**：本项目 SNMP 代码走数字 OID 不加载 MIB，但**索引布局只能从 MIB 原文读**——没有它就只能猜，猜错就把「MAC 表」读成别的表，本次两次错误定性都源于此。`HUAWEI-*` 取自 LibreNMS `mibs/huawei/`、**原文保留华为版权头一字未改**，其余取自 netdisco-mibs `rfc/`，均按 §1.6「只带 PoC 证明需要的 MIB、保留原文」。`check_closure.py` 递归展开 IMPORTS 并逐符号核对，**所有非 external 的导入符号都能在来源模块里找到定义**；仍有 3 个缺失（`RFC-1212` / `RMON-MIB` / `TOKEN-RING-RMON-MIB`，GitHub API 限流），是 **`RMON2-MIB` 自己的**传递依赖，**不影响 `HUAWEI-L2MAM-MIB` 的任何对象**，已在 README 与脚本的 `TOLERATED_MISSING` 里如实标注而不是悄悄忽略。
- **17:19:59** 代码与建表语句同步：新增 `sql/dm8/005_mac_source_l2mam.sql`（**先 `DROP CONSTRAINT` 再重建**——CHECK 里加了新值，旧约束会拒绝它），已在开发库执行并核查；`001_schema.sql` 与 `models.py` 的 CHECK 放宽到四个取值；`checks.py` 加 `MAC_SOURCES_VIA_SNMP` 与 L2MAM 的三个 OID 常量；`services.py` 三处返回与 `probe_mac_source` 的三段返回统一带上 `mac_via_snmp`；前端台账页「SNMP」标签拆成「SNMP 标准」/「SNMP 私有MIB」，提示文案同步。**`'snmp_l2mam'` 正好 10 个字符，列宽 `VARCHAR(10)` 不加宽**（已加断言防回归）。
- **17:19:59** 测试 58 → **62 项全通过**，连跑两次稳定。新增覆盖：`mac_source` 四值枚举全合法且默认值不是 `snmp`、`mac_via_snmp` 派生位对四个取值逐一验证、`_decode_l2mam_index()` 的正反例、CHECK 约束**接受全部合法值**（原来只测了拒绝非法值，放宽约束后必须补正向测试）。
### 测试缺陷修复

- **15:14:33** 修 `backend/tests/test_dm.py` 三处隔离缺陷：它直接跑在共享开发库上，而这三处断言假设「库里只有测试数据」——`count(*)` 全表计数、`huawei_ids()` 集合相等、`next(kind == "snmp")` 取列表第一个。库里登记了真机后三条全挂。**改为按测试自己的键精确定位**（按 IP 过滤计数、按 id 断言归属、按 profile id 取行）。**为什么这是缺陷而不是环境问题**：测试必须在有真实数据的库上也能跑，否则开发库里一登记真机就全线红灯。
- **15:14:33** 把 `test_dm.py` 的夹具从 `DmTests` 拆成独立的 `DmFixture`，`DmTests` 与新增的 `MacSourceDmTests` 都继承它。**原因**：继承 `unittest.TestCase` 会把父类的测试方法一起重跑，测试数从 58 虚增到 74。

### 测试工作区

- **15:14:33** `test/2026-10-12-device-verify/scrub_ips.py` 一次性脱敏本目录全部落盘产物，合计 94 处业务网段地址 + 12 处员工姓名标识，全部换成 `0.<md5 派生>` 与 `p-描述-NN` 占位，JSON 仍然合法、跨来源对账能力保留。**纠正上一轮的错误说法**：「改 `analyze.py` 一处即可」是错的——ARP 的 IPv4 还作为 OID 索引的一部分出现（`ipNetToMediaPhysAddress` 索引为 `<ifIndex>.<ip1>.<ip2>.<ip3>.<ip4>`），只改 `analyze.py` 的话原始采集文件 `snmp_raw_trimmed.json` 里仍留着 **84 处**，`report_data.json` 里另有 **10 处**。
- **15:14:33** 更正 `test/2026-10-12-device-verify/NOTES.md` 第三节的两处错误：原文写「仅 GE0/0/1 有端口描述」「唯一有描述的口当前 down」，实测 `ifAlias` **10 条非空、7 条在 up 口上**。原因：上一轮没有对 `ifAlias` 的 57 行逐条统计。

### 探针自身的三处错误更正

- **15:54:01** **更正「FDB 只有 28 条」这个数字——实际是 416 条。** 原因是 `cli_dump_fdb.py` 用裸 paramiko 的 `recv` 循环读取，VRP 在 28 行后分页停下、读取提前结束，而当时没有核对行数就下了结论。实际：416 条全部 `dynamic`，跨 9 个 VLAN（`190` 227、`191` 66、`300` 47、`193` 22、`192` 19、`241` 16、`195` 12、`189` 4、`321` 3），4 个端口（`GE0/0/52` 409、`GE0/0/48` 5、`GE0/0/6` 与 `GE0/0/12` 各 1），缺端口 0 条、缺 VLAN 0 条。**由此还推翻了此前对这台设备的定性**——原先据 28 条判它是「纯二层过路、所有 MAC 都在 GE0/0/52」，实际它是个正常的带 SVI 网关的接入交换机（VLAN 241 有 16 条）。V7 §4.3.1、§4.4、§15.1、§十八 与本目录 NOTES.md 全部同步更正，并写进 §十八 提醒：截断的读取会造出「设备很简单」的错误印象，进而推出「这台不受影响」的错误结论。
- **15:54:01** **更正「私有子树 0 个节点」这个结论——那是探针的 bug，不是设备为空。** `probe_private_tree.py` 只统计深度 ≤2 的节点，而华为私有子树实际深度到 12，于是 **11,338 个 varbind 全被筛成 0**。设备明明有数据，被探针筛没了。**教训写进 §4.3.1：探针报「0 行」时，先查探针本身，再归因到设备。**
- **15:54:01** 更正 V7 §4.3.1 对 VACM 掩码 `F0` 的解读：先前写成覆盖 `directory/mgmt/mib-2/transmission`。按 RFC 3415 的掩码语义，置位对应 `internet` 之下的第 1..4 号子标识符，即 `directory(1)/mgmt(2)/experimental(3)/private(4)`——**含 `private`，也就是 `1.3.6.1.4.1` 企业子树同样放行**。这与「私有子树有数据」一致，原来的解读反而对不上。

### 现场验证第二轮：三个关键问题的收敛（2026-10-12 下午）

- **15:54:01** **回答「SNMP 侧 FDB 要不要开」：不用开，也开不出来。** `HUAWEI-L2MAM-MIB`（根对象 `1.3.6.1.4.1.2011.5.25.42.2`，官方 EDOC1100129255 用其中的 `hwDynMacAddrQueryTable` 按条件查动态 MAC）在这台设备上**存在且可以走**——整棵子树 11,338 个 varbind、14 张表。但拿 CLI 已知的 MAC（`00b0:d0:53:84:4d` → `0.176.208.83.132` 形式）在其索引里搜索，**一条都没命中**。Q-BRIDGE 的两张 FDB 表在 agent 树里也不存在（`GETNEXT` 直接跳过）。**两条路都断，且都不是配置问题——固件没把动态 MAC 表放进 SNMP，改配置不会有用。** 结论写进 §4.3.1 与 §15.1。
- **15:54:01** **V200 的 ntc-templates 模板复核 → 通过。** 锁定版 `huawei_vrp_display_mac-address` 解析夹具 `fdb_raw_display.txt`（33,630 字符 / 422 行）出 **416 条**，`destination_address` / `destination_port` / `vlan_id` / `type` 四列齐全，缺端口 0、缺 VLAN 0。§4.3 与 §15.1 的「模板未通过」改为「已通过」。
- **15:54:01** V7 §4.3 补两条实测约束（均在模板复核过程中踩出来）：**抓夹具与生产回退路径都必须走 netmiko**，裸 paramiko 的 `exec_command` 不发 `screen-length 0 temporary`，VRP 按终端宽度分页、28 行就打出 `---- More ----`，模板抛 `TextFSMError`——这正是 §九「分页用该驱动的 `screen-length 0 temporary`，不自写分页状态机」的实测依据；**喂模板前必须去掉 VTY 提示头**（三行，第一行 `Info: The max number of VTY users is 10, and the number` **行首没有空格**，按前导空格匹配会漏掉），模板抛 `TextFSMError: State Error raised`。这三条是登录横幅不是命令回显，不能依赖驱动自动剥离。
- **15:54:01** §15.1 的未通过项收窄为**一项**：仍需在一台 SNMP 侧 FDB 有行的设备上补主路径对账与 `T_snmp`（本机 SNMP 侧恒空，拿不到非空样本）。CLI 侧已不再阻塞。**V600 样本按决定后遇到再处理，不计入当前门槛**，已在 §15.1 状态表与 §十八 记录。

### 端口描述不脱敏（撤销上一条）

- **15:54:01** **撤销 15:14:33 那条「端口描述按个人信息处理」的设计，改为按原样落盘、不脱敏。** 理由：`switch_ports.description` 的用途就是让运维查到「这个口是谁的」，姓名本身就是有效信息，脱敏会让这份数据失去意义。已撤销的落盘替换全部还原——用 `recover_ifalias.py` 从设备重新取回 `ifAlias` 权威值，按 ifIndex 写回 `snmp_raw_trimmed.json` 与 `snmp_summary.json`。**还原时不能反向替换占位符**：上一轮的占位号与真实值的对应关系是手算的、算错了（把 `songchaoyang` 标成了 `xumai-sxf-box` 的槽位），只能按 ifIndex 重新取。V7 §16 相应改写为「原样落盘不脱敏」，但**保留**两条约束：端口描述是人工填的，**不能作为端口归属的判据**，只认人工标注的 `role`；`description` 不受 NetPulse 控制、可能过期，**不能当台账依据**，台账身份以 §5.3 的白名单绑定为准。
- **15:54:01** `test/2026-10-12-device-verify/scrub_ips.py` 收敛为只处理 IPv4，移除姓名脱敏逻辑（`SENSITIVE_TOKENS` 与 `scrub_names()` 已删）。业务网段地址的 94 处脱敏保留。

### 变更日志机制

- **16:51:49** 新增本文件，并新增 `AGENTS.md`「变更日志维护」章节，规定每次改动后必须维护。
- **16:51:49** 变更日志时间戳由纯日期改为精确到时分秒。
  原因：本项目单日迭代密集（一次审计会话内即产生 V4、AGENTS.md、CHANGELOG.md 三份文件），
  仅按日期分组无法判断同一分钟内改动的先后顺序与因果关系。

### 新增 V5 设计文档

- **17:02:06** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V5.md`（937 行，19 节）。
  针对 V4 审计发现的 5 个阻断级、14 个高风险、7 个中等问题完成修订。
  数据模型从 16 张表扩至 20 张表（新增 `port_config_snapshots`、`api_idempotency`、
  `roles`/`permissions`/`user_roles`/`role_permissions`）。

- **17:02:06** 新增中等问题（V4-P2）的推荐修改意见，已全部落入 V5 §1.3。

### 工作区与约定

- **17:07:07** 新增 `test/` 目录，用于存放临时性测试与验证文件（PoC 脚本、解析样本、输出留档）。
  原因：V5 §十五 列出多项待实测的 PoC，其执行产物需要一个明确归属，否则会散落在仓库根目录或被误当作设计文档。
  同目录新增 `README.md` 明确该目录**不是测试套件、不构成产品结论、不参与交付**。
- **17:07:07** 修正 `AGENTS.md` 中因 V5 产生而过时的描述：当前规格由 V4 改为 V5；版本规则由"保持 V3 冻结"改为"保持 V3、V4 冻结"；
  端口护栏约束由 V4 的黑名单式（`uplink`/`trusted` 永不阻断）更新为 V5 的白名单式（**仅 `role='user'` 可阻断**），
  并补充配置快照回写、级联端口保护两条 V5 新增约束；审计编号约定改为指向本文件的「审计编号索引」。
  原因：AGENTS.md 若停留在 V4 口径，会诱导后续改动把 V5 已修正的设计改回去。

### 新增 V6 设计文档

- **17:30:35** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V6.md`（973 行，19 节）。
  针对 V5 审计发现的 4 个阻断级、7 个高风险、5 个中等问题完成修订。
  表数量更正为 23 张（V5 标称 20 张但漏列 `role_permissions`）。

- **17:30:35** **并发度模型引入会话数 K**（V5-P0-3）。V5 的容量表只预算了 MAC 表轮询，
  漏掉 V5 自己新增的通道三采集会话——这是 V5 批评 V4 的同一类错误。V6 改为 `W ≥ N×T×K/P`，
  按 K=1.2 重算各档并发（20→2、50→5、200→17、500→24），并明确通道三优先走 SNMP 以压低 K。
  原因：K 若按 CLI 回退（K=2.2）会使 200 台规模所需 worker 接近翻倍，直接影响部署成本。

- **17:30:35** **`miss_rounds` 仅在成功采集后递增**（V5-P0-4）。
  原因：V5 用轮次计数替代墙钟差来判断离线，但熔断、SSH 超时、队列丢弃都会造成连续取不到 MAC，
  误判来源只是从时钟换成了计数，故障模式并未消失。V6 把"采集健康度"与"终端离线"彻底分离，
  后者只看成功采集结果，前者由 `last_collect_time` 陈旧告警独立反映。

- **17:30:35** **修正审计留存 DDL**（V5-P0-1）。
  原因：V5 对 `config_backups.switch_id`、`task_runs.switch_id` 执行 `ADD COLUMN`，
  但这两列在 V4 中已存在，重复加列会直接报错。要改的是外键级联行为，正确写法是先 `DROP CONSTRAINT` 再重建。
  V6 同时记录了 `IF EXISTS` 在达梦 DM8 下的可用性待 PoC 确认。

- **17:30:35** **通道三按设备类型分层**（V5-P1-1）。
  原因：V5 称"从各纳管交换机采集 ARP 表天然覆盖所有网段"属过度声明——纯 L2 接入交换机通常无 VLAN SVI，
  ARP 表为空。V6 明确 L2 设备的终端 IP 需从上联 L3 设备反查，并在 `device_ledger` 增加 `ip_source` 标注来源。

- **17:30:35** **预检结论拆为三列**（V5-P1-4）。`isolate_vlan_id` 由一列三义拆为
  `isolate_vlan_id` + `precheck_status` + `precheck_time`，并明确策略与预检不一致时拒绝执行。

- **17:30:35** **幂等键改按 `client_name` 归属**（V5-P1-2）。
  原因：V5 按 `token_id` 唯一，但 OA 凭证轮换或多副本会使用不同 Token，
  同一 `approval_ticket_id` 会产生多条记录导致重复写入。业务键归属应是调用方系统，不是某次签发的凭证。

- **17:30:35** **达梦 DM8 中文字段按 3 倍字节放大**（V5-P1-6）。
  原因：达梦 `VARCHAR(n)` 按字节计长，UTF-8 下一个汉字占 3 字节，`device_name VARCHAR(100)` 只能放约 33 个汉字
  且**静默截断**——这是跨库兼容中最容易被忽略的一类静默故障。V6 规定 DAO 层统一放大 3 倍，
  并在 PoC §15.6 增加中文写入回归。

- **17:30:35** 补出 `switches.is_active` 的完整 ORM 定义（V5-P1-5），
  补 `detection_events.event_type` 完整枚举含 `binding_violation`（V5-P1-7），
  策略表补 `ck_policy_scope` 约束（V4-P2-22 落地）。
  原因：V5 修完模型与 DDL 漂移问题后又复现一次，V6 明确"§7.3 是权威模型，§7.4/7.5 DDL 与之一致"。

- **17:30:35** PoC 清单明确 **go/no-go 门槛仅为 §15.1（MAC 表解析）与 §15.2（并发实测）**（V5-P2-5），
  并新增"负载仿真验证"作为规模化验证的唯一手段（V5-P1-3）。
  原因：V4/V5 的 SLA 错误都源于"用单台测时延推算全网"，而 PoC 阶段也无法用几台真机实测 200 台规模。

- **17:30:35** 修正 `AGENTS.md` 中因 V6 产生而过时的描述：当前规格由 V5 改为 V6；版本规则由"保持 V3、V4 冻结"改为"保持 V3、V4、V5 冻结"；
  审计编号索引补入 V5 审计命名空间，后续新审计改用 `V6-Pn`。
  新增两条不可回退约束：**`miss_rounds` 仅成功采集后递增**（V5-P0-4）、
  **并发度计算必须含会话数 K**（V5-P0-3）。
  原因：同上——指令文件若停留在 V5 口径，会诱导后续改动退回 V6 已修正的缺陷。

### V6 初稿审计落盘

- **2026-10-10 21:46:57** 按 V6 初稿审计修订正文（`V6-P0-1`～`V6-P0-3`、`V6-P1-1`～`V6-P1-8`、`V6-P2-1`～`V6-P2-6`），并改 `AGENTS.md` 中会把旧算法写回去的约束。下列各条写明撤销了初稿的哪一句、为什么撤销。

- **2026-10-10 21:46:57** **撤销初稿 `K=1.2` 与 CLI 回退 `K=2.2`（V6-P0-1）。**
  初稿把 K 标成「SNMP 通道三 + 摊销」，分项相加只有约 1.05；同时又要求 MAC 与 ARP 合并为一次 SSH，容量表却按两次 SSH 把 K 写成 2.2。
  现行为 `K(P) = 1 + P/1800 + P/3600`。20/50/200 台建议 W 改为 **2 / 5 / 14**。超过 200 台不再给建议 W（撤销 500 台、W=24 那一行，它和「另行评估」是两套承诺）。
  ARP 走 CLI 时默认并进同一次 SSH，用实测 `T` 重算；只有合并不了的那一台 `K_i += 1`。发现延迟改为 `max(P, S)`，且要求 `S ≤ P`，不再把 `P` 与 `S` 相加。20 台与 50 台的发现延迟都改为 ≤ 2 分钟。

- **2026-10-10 21:46:57** **收紧 `miss_rounds` 的观察域，并补上从未出现的 DDL（V6-P0-2、V6-P1-7、V6-P1-8）。**
  初稿写「采集成功且 MAC 未出现就加一」。台账是全网一行一个 MAC，其他交换机的成功采集会把在线终端打成离线。
  现改为本轮成功结果收齐后结算，只处理 `current_switch_id` 落在本轮成功交换机上的行。
  撤销固定 3 轮：阈值改为 `ceil(300 / P) + 1`，避免短于交换机 MAC 老化时间。
  `device_ledger.miss_rounds` 与 `device_ledger.ip_source` 写入 §7.3 和 §7.4。未给 DDL 的表改以 V5 为基线，**撤销「沿用 V4」**——V4 没有 `miss_rounds`。
  §十四的「每小时约 12 万行」改为 12 万次 upsert，台账仍约 3000 行。

- **2026-10-10 21:46:57** **去掉重复的 `ADD COLUMN is_active`（V6-P0-3）。**
  初稿在 §7.4 和 §7.5 各加一次，第二句会因列已存在失败，与 V5-P0-1 是同一类错误。现在全库只保留 §7.4 的那一次。

- **2026-10-10 21:46:57** **撤销「enforce 可抢占采集会话」（V6-P1-1）。**
  Celery 取消不了阻塞在 Netmiko 里的 SSH，强行断开会留下 VTY。对外不再承诺固定 5–15 秒。阻断等待带租约的 per-host 锁，最坏加上一次 `COLLECT_TIMEOUT_SEC`（默认 30 秒，待实测回填）。

- **2026-10-10 21:46:57** **幂等主体从 `client_name` 改为 `client_id`（V6-P1-2、V6-P2-4、V6-P2-5）。**
  撤销「`(client_name, idem_key)` 唯一即可」：`client_name` 在 Token 表上不唯一，两个都叫 OA 的系统会串单；初稿也没写这个名字必须来自 Token。
  新增 `api_clients`（第 24 张表），Token 引用它，幂等键为 `(client_id, idem_key)`。
  撤销「冲突后直接返回首次响应」：响应未回填时返回 `409`，只有插入成功的一方执行。达梦不写 `ON CONFLICT`。
  幂等行过期后先查业务表，禁止同一票据再执行一次。防重放增加 `X-Nonce`。
  `users.role` 退出鉴权；人机走 RBAC，外部接口只看 Token scope。
  示例时间戳由错误的 `1789012345` 改为 `1789045945`（`2026-09-10T13:12:25Z`）。

- **2026-10-10 21:46:57** **补回隔离预检条件，并加宽回滚快照（V6-P1-3、V6-P1-4）。**
  预检仍须确认 VLAN 存在且上联 trunk 已放行，`PRECHECK_TTL = 1 小时`。策略按 port > switch > global，同一范围只允许一条启用策略，无命中视为 `alert`。
  **撤销「trunk 口须先转 access」**：trunk / voice VLAN 口直接拒绝 `isolate_vlan`。快照增加 `link_type`、`native_vlan`、`allowed_vlans`、`voice_vlan`。
  解除阻断必须命中未释放的 `block_records`。`suspect_cascade` 每轮重算，低于阈值清除。

- **2026-10-10 21:46:57** **写清 IP 归属与软删除（V6-P1-5、V6-P1-6）。**
  多台 L3 命中同一 MAC 时，先选接入 VLAN 的网关。`ip_mac_conflict` 定义为同一 VLAN、同一 IP、两个 MAC。SNMP ARP 必须带 VLAN context。
  软删除只走 `is_active=false`，调度与阻断都跳过；不提供 `DELETE FROM switches`。快照外键改为 `ON DELETE RESTRICT`。
  **撤销「DAO 层把中文字段乘 3」**：权威模型没有跟着改，乘 3 也不是对症。现行要求达梦 `LENGTH_IN_CHAR=1`，超长由应用拒绝，不假设数据库静默截断。

### V6 复审

- **2026-10-10 21:55:28** **阻断改到本轮 MAC 结算之后（V6-P0-4）。**
  复审发现：单台采集回调里就投递 `enforce`，同一轮另一台交换机上的同一 MAC 来不及合并，漂移会被当成未授权接入去关端口。时序图还把 `miss_rounds` 画在单台成功分支里，和 §4.5 相反。
  现规定采集回调只入缓冲。结算完成、处理完 `mac_flap` 与 `suspect_cascade` 之后才投递阻断。白名单放行先于级联判断。`isolate_vlan` 预检失败的分支不再落到后面的下发步骤。

- **2026-10-10 21:55:28** **锁必须续租，采集队列不再按 IP 分片（V6-P1-9）。**
  `LOCK_TTL` 默认短于可能的长尾采集。不续租的话，会话还在，锁已经过期，第二路 SSH 会进来。现要求持有者每 10 秒续租，超时先关套接字再解锁。
  撤销「按 switch_ip 哈希到固定队列」：热分片会让 `S = Σ(T_i×K_i)/W` 不再是上界。所有采集 worker 共用一个 `collect` 队列，串行只靠 per-host 锁。

- **2026-10-10 21:55:28** **启用策略用 `scope_key` 做唯一约束；误判不再改 global 策略的 action（V6-P1-10）。**
  只 SELECT 再 INSERT 挡不住并发的第二条 global 策略，而且 UNIQUE 对 NULL 不互斥。启用时写入非空 `scope_key`，禁用时置 NULL。
  撤销「把该策略对该端口降级为 alert」：改 global 策略的 `action` 会波及所有端口。改为该端口 `enforce_suppressed=true`，只告警，直到人工清除。

- **2026-10-10 21:55:28** **Trap 不得推迟周期轮询，也不得给缺席 MAC 加轮次（V6-P1-11）。**
  60 秒最小间隔若作用于一切采集，会把 `P=60s` 的周期点推后，§2.3 的上界不成立。现仅丢弃过密的 Trap 触发。周期点照常采集。Trap 成功可以归零已出现的 MAC，但不对缺席 MAC 加 `miss_rounds`。

- **2026-10-10 21:55:28** **补上网关、上联集合，并区分失败的阻断记录（V6-P1-12）。**
  新增 `switch_svis`（第 25 张表）。接入 VLAN 的网关 = 拥有该 VLAN SVI 的 L3，不再使用没有载体的 `collected_at`。上联集合定义为同一交换机上 `role=uplink` 且 up 的端口；集合为空则预检失败。
  `ip_mac_conflict` 只告警。CLI 失败写入 `result=failed` 且 `released=true`，解除接口只接受 `result=success` 且未释放的记录。`skipped_*` 不进 `block_records`。
  预检过期的判断写成 `now - precheck_time > 1 小时`，避免把时间戳和「1 小时」这个时长直接比。

### 新增 V7 设计文档

- **2026-10-10 22:58:23** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V7.md`，并把当前规格从 V6 改为 V7。V3–V6 冻结。`AGENTS.md` 与 `test/README.md` 的回写目标改为 V7。
  原因：功能点若在成熟开源实现里已经存在，就引用该实现，不再自写交换机 CLI、MIB 和任务队列。

- **2026-10-10 22:58:23** **MAC 与 LLDP 的默认采集改为 PySNMP。** 叶名对照 Netdisco 的 `SNMP::Info`（`fw_mac`、`fw_port`、`bp_index`、`at_paddr`、`at_netaddr`、`LLDP-MIB`）。CLI 只在标准表为空或 walk 失败时经 Netmiko 回退。锐捷使用已有的 `device_type=ruijie_os`，PoC 证明登录失败之前不自写驱动。
  **撤销「每台每轮为 MAC 记一次 SSH、为 LLDP 记 `P/1800`」作为默认基线。** 这两项在 Netdisco 里本来就是 SNMP，继续占 VTY 没有依据。SSH 的默认 `K_ssh(P) = P/3600`，只摊每小时一次的配置备份。`W ≥ Σ(T_i×K_i)/P` 保留。V6 的建议 `W` 2 / 5 / 14 降为「全网 CLI 回退」包络。`T_snmp` 实测之前不发布新的建议 `W`。

- **2026-10-10 22:58:23** **`shutdown` 优先写 `ifAdminStatus`。** `isolate_vlan` 仍走 Netmiko，效果对照 PacketFence `_setVlan`，命令用 Python 重写。不调用 `save_config()`，不使用 RADIUS CoA。
  PacketFence 是 GPL-2.0，FreeNAC 自 2009 年起处于维护模式且面向 VMPS。两者的源码都不进入仓库，FreeNAC 不作为参考实现。运行时依赖只有 PySNMP、Netmiko、Celery。
  一轮收口用 beat 的 barrier 任务。不用 Celery `chord` 做结算：子任务失败时它会跳过回调，一台交换机失败就会让整轮停住。

- **2026-10-10 23:23:24** **华为 VRP 的 CLI 回退解析器定为 ntc-templates。** MAC 使用模板 `huawei_vrp_display_mac-address`，同一回退会话中的 ARP 使用能匹配实机输出的 `huawei_vrp_display_arp_brief` 或 `huawei_vrp_display_arp_all`。库版本锁定。V200 与 V600 分开用现场样本验证，未通过前该型号不得走 CLI 回退。解析失败或条目没有端口时，本轮记失败，不用残表结算。
  原因：现场设备以华为、中兴交换机和海康摄像头为主。ntc-templates 已有华为 VRP 的 MAC 模板，许可是 Apache-2.0。它没有中兴的 `show mac` 模板，摄像头也没有 MAC 表可解析，所以范围只限华为 VRP。SNMP 仍是主路径。`AGENTS.md` 已写入这条约束。

- **2026-10-10 23:32:12** **增加轻量运维：沿 LLDP 上联给 trunk 追加一个 VLAN。** 写入 V7 §二十一，并在 §8.3 增加 dry-run 与 apply。默认只读走查；apply 使用同一 `ticket_id` 和 `dry_run_digest`，且要 `confirm: true`。一次只追加一个 VLAN，从接入侧逐跳执行，读回必须等于原集合并上这个 VLAN。路径不完整、命令未锁定或中途失败则停止，不自动回滚已成功的跳。任务走 `ops` 队列，由现有 `worker-enforce` 消费，不计入 `K_ssh`。不新增表。交付放在三期，apply 还要等 §15.8。
  原因：现场会在接入交换机 trunk 上新增 VLAN，然后要在每一跳上联 trunk 上再放行一次。成熟网管没有现成按钮。GVRP/MVRP 会把 VLAN 扩散到不该到的范围，所以不采用。华为 `port trunk allow-pass vlan` 在部分 VRP 上会覆盖整表，因此未按固件确认语义前不得下发。中兴命令未锁定，不在方案里编造。准入路径仍然不保存配置；只有这一条运维路径在读回成功后可以保存该跳，且仍然禁止 `save_config()`。`AGENTS.md` 已把这条例外和「不得并进阻断」写进约束。

- **2026-10-10 23:42:31** **开发库改为达梦 DM8，方案不再使用 PostgreSQL。** 撤销「PostgreSQL 先行、四期再适配达梦」。一期按 V7 §7.4 在达梦建库。ORM 仍用标准 SQLAlchemy 类型。建表语句改为达梦语法：`BIGINT IDENTITY(1,1)`、`TINYINT`、`CLOB`、`TIMESTAMP`。时间由应用层写 UTC，不建数据库触发器。唯一约束冲突用 `INSERT` 捕获，不写 `ON CONFLICT`。删外键先查 `user_constraints`。`LENGTH_IN_CHAR=1` 保留。§15.6 改为建库前提，不再是四期事项。以后换库只改 §7.4 与 §7.5。
  原因：应用已经用 ORM，数据库差异集中在建表语句。继续把达梦留到最后一期，会让模型和 DDL 各写一套。`AGENTS.md` 已改成开发库就是达梦。

- **2026-10-10 23:57:33** **采集副本数改为可人工配置。** 新增 V7 §2.5。向导按计划台数 `N`、周期 `P` 和占位耗时 `T_onboard = 6s` 预填 `COLLECT_REPLICAS`，提交前可以改。运行满 24 小时且每台至少 20 次成功周期采集后，用 `task_runs` 的 P95 耗时计算建议值；再确认一次才写入目标。应用不挂载 Docker socket，不因任务启停容器。
  **工人副本不再用 `T_snmp × K_ssh`。** `K_ssh` 仍只数 SSH。SNMP walk 每轮按一次工时进入 `Load`，CLI 回退和配置备份分项相加，再除以 0.7 向上取整。建议值是「`S ≤ P` 且占用率不超过 70%」下的最小整数。`AGENTS.md` 已同步。
  原因：原公式把不占 VTY 的 SNMP walk 乘上约 0.02 的 `K_ssh`，会把副本数算得过小。副本要能先按台数开工，再凭日志修正，并且必须由人确认后才改常驻份数。

- **2026-10-11 08:42:09** **采集净空改为按墙钟工时，向导占位改为 15 秒。** 撤销把 `S = Σ(T_i × K_i) / W` 和 `W ≥ Σ(T_i × K_i) / P` 用于 SNMP 主路径：`K_ssh = P/3600` 乘上 walk 耗时会把副本数缩小约两个数量级。现行 `S = Σ(T_round,i) / W`，`T_round` 是该设备这一轮的墙钟秒数；周期采集只计一次，备份按 `T_backup × P/3600` 摊入。`K_i` 只对照 VTY。
  撤销向导 `T_onboard = 6s`。改为 15 秒（单次超时 30 秒的一半），`W_init = max(1, ceil(N × 15 / P / 0.7))`。§2.3 默认周期下 20 / 50 / 200 台预填 **8 / 18 / 48**。这三个数不是建议 `W`，也没有发现延迟承诺。
  样本规则仍是 24 小时、每台至少 20 次成功周期采集。建议改为 `Load = Σ(T_p95,i / P) + Σ(T_backup,i / 3600)`，`W_rec = max(1, ceil(Load / 0.7))`，`S = Load × P / W`。`collect_snmp` 与 `collect_cli` 合成一台的一个 P95，不再乘 `K_cli`。确认前不改 `COLLECT_REPLICAS`。样本未到时，轮次超过 `P` 或 `collect` 队列积压就提示，不自动改副本。CLI 回退包络 2 / 5 / 14 保留，其 `T_round = T × K(P)`。`AGENTS.md` 已同步。
  原因：Oxidized 用 `ceil(台数 × 耗时 / 间隔)`、LibreNMS 用「消耗工时 < 工人数 × 周期」，都按墙钟秒数定并发，不用 SSH 会话数去乘 SNMP。本方案的 24 小时门槛比 Oxidized 的逐任务重算慢，所以初值必须偏宽，并且积压要当天可见。

- **2026-10-11 09:13:27** **写入审计后直接采纳的 8 条，不新开审计编号。** 采集工时公式保持 08:42:09 的版本，本条不改它。
  1. 上联 trunk 的 dry-run 与 apply 共用一行 `(client_id, ticket_id)`。`op_state` 是 `api_idempotency` 的列。apply 只有把 `planned` 条件更新为 `applying` 且影响行数为 1 时才写设备。尚未写入任何跳时，现场摘要不一致就改回 `planned`。`applied` / `failed` / `refused` 的重放只返回已记录结果。不靠第二条 `INSERT`，也不新增第 26 张表。原因：已回填的 dry-run 响应会被 §8.2 第 4 条当成「已经执行过」，第二次 apply 会直接返回计划而不改设备；两支并发 apply 也会同时写入。
  2. 空库只执行 §7.4 的 25 张达梦 `CREATE`。主键和外键都是 `BIGINT`，ORM 仍用 `Integer`。`switch_ports` 增加由采集回写的 `native_vlan`、`allowed_vlans`。四张流水表按月 `INTERVAL` 分区，主键包含时间列，因为达梦水平分区的主键必须包含分区键。`api_idempotency` 的业务唯一索引是 `GLOBAL (client_id, idem_key)`，不把 `created_at` 加进去；达梦若拒绝，则这张表不分区，按 `expires_at` 删除。§7.5 只重建旧库上仍为 `CASCADE` 的外键，不再 `CREATE switches_deleted_log`，也不再 `ADD COLUMN`。原因：旧脚本从 `switch_ports` 建起，引用尚未创建的 `switches`，未给 DDL 的表又被退回 V4/V5，空库无法一次建完，而且 `INTEGER` 外键对不上 `BIGINT` 主键。
  3. SNMP 读写凭证分开：`snmp_write_community_encrypted` 与 SNMPv3 的 user、auth、priv 都加密存放。写凭证为空或 SET 被拒绝时，`shutdown` 改走 Netmiko。禁止用 `snmp_community_encrypted` 做 SET。原因：读 community 通常没有写权限，用它 SET 会失败后又没有明确退路。
  4. 同一端口已有 `result = success` 且 `released = false` 的阻断记录时，不再投递 `enforce`。`mac_flap` 只记事件。解除阻断只有设备确认恢复成功才把 `released` 写成 true；失败保持 false，原因写入 `audit_logs.detail`，记录仍可再次解除。原因：每轮都对已关闭的端口重复下发，以及恢复失败却标成已释放，都会让端口状态和台账对不上。
  5. trunk 路径止于 `switch_svis` 已有目标 VLAN 的交换机，只保留到该终点的最短上联；等长的两条都保留，旁路上联不改。环路或超过 `TRUNK_VLAN_MAX_HOPS = 8` 整单拒绝。路径不完整或命令未锁定时不先推前半段。成功写入的交换机，其全部端口的预检改为 `unknown`，`allowed_vlans` 仍等下一轮采集回写。原因：沿所有 up 的上联扩散会改到不在去往网关的路径上的 trunk。
  6. 删掉「拓扑周期还没定」。LLDP 周期就是 §2.2 的 30 分钟。`collected_at` 早于 60 分钟，或没有邻居行，apply 拒绝。
  7. 一轮 barrier 等到每台进入成功、失败、丢弃或超时（`COLLECT_TIMEOUT_SEC`）再结算。还在执行的不当成失败。超时不改 `miss_rounds`，也不刷新 `last_collect_time`。仍不用 Celery `chord`。原因：按时钟收口会把尚未返回的交换机算进失败，缺席 MAC 的结算就会偏。
  8. 思科桥表必须带 `community@vlan` 或 SNMPv3 context，不带 context 的表不得用于结算。华为与 H3C 在基础 community 上 walk `dot1qTpFdbPort`，索引是 `dot1qFdbId` + MAC；华为端口映射优先 `hwL2IfPortIfIndex`。`community@vlan` 在华为或 H3C 上为空，不能单独触发 CLI。CLI 文本仍只用锁定的 ntc-templates。原因：把思科的 VLAN context 套到华为上，会把其实有 Q-BRIDGE 行的设备误判成空表并退回 CLI。
  `AGENTS.md` 已同步超时终态、华为 Q-BRIDGE 主路径，以及 trunk 的最短路径和 `op_state` 条件更新。

- **2026-10-11 09:36:23** **第一版只适配华为 VRP。** 思科 IOS/IOS-XE、思科 NX-OS、H3C、锐捷、中兴从可执行的适配矩阵改为 §九 的 TODO，不写 `device_type`、MIB 上下文或命令。纳管只接受 `vendor=huawei`。调度只拉取华为。MAC、ARP、隔离 VLAN、CLI 回退和 §十五 的 PoC 只保留华为路径。trunk 路径上出现非华为交换机则整单拒绝。海康仍然不登录。
  原因：多套未在现场锁定的命令一起写进规格，实现时会把占位命令当成已验证路径。先做通华为的样本，其他品牌后期再单独立项。`AGENTS.md` 已改成第一版不得为其他品牌写驱动。

- **2026-10-11 09:45:50** **写入复审的 16 条修改，不新开审计编号。**
  1. 华为 MAC 只 walk `dot1qTpFdbPort`。`dot1dTpFdbPort` 不再采 MAC。`hwL2IfPortIfIndex` 在 Q-BRIDGE 有行时也做端口映射。原因：传统桥表常常只有默认 VLAN 的残行，会被当成非空标准表。
  2. 隔离 VLAN 预检的上联集合改为与 §21.3 同一条最短路径。等长的两条都要放行，更长的旁路上联不查。原因：原先要求每一个 up 的上联都放行，trunk 追加成功后预检仍然失败。
  3. barrier 的分母是本轮华为设备。熔断在投递前记为终态。上一轮 barrier 未结束时不投下一轮。终态含成功、失败、丢弃、超时、熔断。原因：熔断设备不属于旧的四种终态，barrier 会一直等；两轮重叠会把 `miss_rounds` 加两次。
  4. `applying` 持有按票据的 Redis 锁。锁还在时另一支 apply 返回 `409`。锁过期且未写入则改回 `planned`；已写入则改为 `failed`，返回部分结果，不自动撤回。原因：进程在写成终态前退出会把票据永久停在 `applying`。
  5. 预检第 1 条改为当场读 `dot1qVlanStaticName`。样本未通过前不能判 `pass`。第一版仍不创建 VLAN。`switch_svis` 不证明二层 VLAN 存在。原因：不创建 VLAN 又要求 VLAN 已存在，却没有读取办法。
  6. 积压提示改为「尚未进入上述五种终态」，或采集队列长度持续大于 0。仍不改 `COLLECT_REPLICAS`。
  7. `suspect_cascade` 大于阈值置位，小于或等于阈值清除。等于阈值不再保持旧值。
  8. `event_type` 注释补上 `skipped_protected` 与 `skipped_cascade`。不加 CHECK。
  9. 白名单指纹覆盖方法、路径、MAC 和 PUT 的目标 `status`。同一票据先开通再停用返回 `409`，停用换新票据。
  10. 本轮周期 MAC 表成功时，结算只用这份表。60 秒内的另一份只在周期采集没有成功时顶上。
  11. `arp_via_cli` 注释改为：仅 ARP 走 CLI 时 `K_i += 1`；已因 MAC 回退加过 1 的不再加第二次。`K` 不乘 `T_round`。
  12. 写明分区表的 ORM 逻辑主键是 `id`，达梦主键是 `(id, 时间列)`。§15.6 确认 `IDENTITY` 全表唯一；若按分区各发一套，改为序列。不把 `created_at` 加进幂等唯一索引。
  13. LLDP 与 `switch_svis` 在同一事务里替换。§21 读到 0 行时，本轮采集未结束返回 `409`；上一轮仍在 60 分钟内则用上一轮。原因：先删后插会让 dry-run 把空窗看成没有邻居。
  14. 纳管只看 `vendor=huawei`。`device_type` 只在调用 Netmiko 时由代码选定，不加列。
  15. 同一 `worker-enforce` 镜像起两个进程，分别只消费 `enforce` 和 `ops`。不新增镜像，不自动改副本数。
  16. 起点交换机自己的 `switch_svis` 已有该 VLAN 时，只处理点名的那一跳，不再向外扩散。尚未放行则计划保留这一跳，已经放行则为 `noop`。撤销「计划为空、不改任何 trunk」。
  `AGENTS.md` 已同步 barrier 终态、级联阈值、Q-BRIDGE 主路径，以及预检上联集合和 `applying` 的锁。

- **2026-10-11 10:12:58** **写入复审的 11 条修改，不新开审计编号。**
  1. 隔离预检第 2 条的远端终点改为其他华为的 `dot1qVlanStaticName`，不再用 `switch_svis`。除本机外都没有该 VLAN 时，上联集合为空，第 2 条记 `pass`。未读完保持 `unknown`。放行集合候选叶是 `dot1qVlanStaticEgressPorts`，样本未通过不能 `pass`。撤销 09:45:50 第 2 条「预检与 §21.3 共用 SVI 终点」的理由：隔离 VLAN 通常没有网关，那条规则会让 `isolate_vlan` 永远降级为 `alert`。
  2. 未释放成功记录只在采集仍看到阻断效果时禁止再投递。端口已回到启动配置时写 `block_drift`，下一轮可再下发并更换 `snapshot_id`，不另插第二条未释放记录，仍然不保存。运行态已等于快照时，解除只标 `released`，不再下发恢复命令。原因：不保存使重启会撤掉阻断，旧规则又禁止再下发，兜底之后准入停在「记录仍显示阻断」。
  3. §21.3 新鲜度只看路径上的边。0 行是空结果，SVI 为 0 不拒绝。本轮 LLDP 未终态时，60 分钟内有上一轮就用上一轮，否则 `409`。撤销 09:45:50 第 13 条「0 行即本轮尚未结束」的理由：事务替换后读者看不到空窗，纯二层交换机的 SVI 本来就是 0 行；原先的绝对拒绝会挡住「起点已有 VLAN、只改点名一跳」。
  4. 二期按 §2.2 用 SNMP 采 LLDP，只入库供预检。三期才做拓扑展示和 trunk 追加。原因：预检在二期就要用邻居，分期表原先把 LLDP 放到三期。
  5. 白名单和解除阻断的 `request_fingerprint` 改为 SHA-256 十六进制。原因：PUT 的方法、路径、MAC 和 `status` 原文会超过 `VARCHAR(64)`。
  6. LLDP 第一版不走 CLI。walk 成功且 0 行记成功空表；失败不加 `K_i`。原因：§十二 允许空表回退 CLI，但没有锁定命令，边缘交换机没有邻居时会占 VTY。
  7. 预检用到的邻居须在 60 分钟内。下发 `isolate_vlan` 时再查一次，过期则降级 `alert` 并清空预检。本机隔离不看邻居时间。`PRECHECK_TTL` 仍是 1 小时。
  8. 熔断改为 `CIRCUIT_FAILS = 5`，休息时间 `min(P × 2^k, 15 分钟)`。丢弃不计数。一次成功清零。原因：原先只写「连续失败 N 次」，N 没有数。
  9. per-host 锁和票据锁的续租放到独立定时任务。续租失败则停止写设备。原因：Netmiko 堵住工作线程时，10 秒续租不会发生，45 秒后第二路会话可以进来。
  10. 每一跳读回后立刻写入 `response_body`。「已经写入」以这份正文为准。恢复时正文还没有该跳，先读设备：已含目标 VLAN 则记 `noop`，集合对不上计划则 `failed`，不自动撤回。
  11. `AGENTS.md` 的上联约束改为：回到已离开交换机的边不延伸；没有简单路径或超过 8 跳才整单拒绝。并写入预检终点、0 行语义、`block_drift` 后再下发，以及 LLDP 不走 CLI。原因：旧条文仍写「环路整单拒绝」和「预检使用 SVI 上联集合」，后续改动会把本次结论改回去。

- **2026-10-11 11:00:44** **空库建表脚本落盘，并在 `dm8-NetPulse` 上执行通过。依赖按锁定 wheel 存放。**
  可执行脚本是 `sql/dm8/001_schema.sql`，业务用户 `NETPULSE` 下建齐 25 张表。`sql/dm8/002_legacy_fk.sql` 只给旧库，这次没执行。
  达梦把 `MODEL` 当作保留字，不加引号时建表和查询都报 `-2007`。交换机型号列改为 `"model"`，§7.3 用 `quote=True`。原因：这是列名和保留字撞车，不是类型写错。
  这台 disql 按 GBK 预扫描脚本。UTF-8 注释里的 `。` `，` `（）` `「」` 会把换行吃进注释，随后把下一行的 `BIGINT` 误报成 `-2007`。脚本仍保存为 UTF-8，交给 disql 之前转成 GBK。库字符集仍是 UTF-8。
  §15.6 在这台库上的结果：100 个汉字写入 `VARCHAR(300)` 成功（`LENGTH` 100，`LENGTHB` 300），101 个报 `-6169`；`scope_key` 的两个 NULL 可以共存；分区表 `IDENTITY` 跨月是 1 和 2；`GLOBAL` 唯一索引拒绝跨月重复的 `(client_id, idem_key)`（`-6602`）。因此不改用序列，也不取消 `api_idempotency` 分区。删除交换机时端口行级联消失。`LIMIT`/`OFFSET` 可用。
  直接依赖锁定在 `backend/requirements.txt`。传递依赖的 wheel 放在 `vendor/wheels`（当前 51 个，Windows CPython 3.14），不拆包，不放虚拟环境。`redis` 从 8.1.0 改锁到 6.4.0，因为 Celery 5.6.3 的 kombu 5.6 要求 `redis>=4.5.2,<6.5`。`ntc-templates==9.3.0` 含 `huawei_vrp_display_mac-address.textfsm`。Vue 3.5.43 的包是 `vendor/npm/vue-3.5.43.tgz`。PyPI 没有 `sqlalchemy-dm`，建表不走 ORM。PacketFence 与 FreeNAC 的源码不进仓库。

- **2026-10-11 11:52:00** **落了一期骨架，仍不连接交换机。**
  代码在 `backend/netpulse`。纳管只接受 `vendor=huawei`，其他品牌在插入前返回 `400`。端口角色由人工写入 `switch_ports`。白名单开通和停用走 `approval_ticket_id`，冲突指纹或空的 `response_body` 返回 `409`，已回填的响应原样重放。`operator` 与 `client_id` 取自登录或 Token。默认不投递 `enforce`。调度只拉启用的华为，失败、丢弃、超时、熔断不刷新 `last_collect_time`。`MacSource.walk` 在样本通过前直接拒绝，避免没有设备时把全网记成采集失败。向导预览不写 `COLLECT_REPLICAS`；确认后写入 Redis 键 `netpulse:COLLECT_REPLICAS`（本机没有 Redis 时用 `backend/.runtime`），并记审计。不新增表，不启停容器。
  原因：设备还要过几天才到，§15.1 和 §15.2 过不了，但这几项不依赖真机。若现在就把 SNMP walk 接上，调度会把连不上的交换机记成失败。
  同一条目把两处原先没写死的字节序补进 V7。HMAC 是方法、路径、时间戳、nonce 四段用 `\n` 连接后再接原始 body。指纹各段也用 `\n` 连接。一期 `status` 只接受 `active` 和 `disabled`，绑定只接受 `global` 且 `bindings` 为空。原因：代码已经按这个算，规格不写分隔符的话，下一次实现会对不上。
  `AGENTS.md` 不再把仓库说成纯文档，并改掉「这台实例 `LENGTH_IN_CHAR=1`」。这台库的该参数是只读 0，列宽已经乘 3。撤销那句的理由：照着去改 `dm.ini` 会得到 `-836`，或者让后面的人把已加宽的列改回去。
  达梦方言不读驱动的 `lastrowid`（那不是 `IDENTITY`），插入后用 `@@IDENTITY`。连接改为手动提交，否则失败语句会留下前一条插入。布尔按 0/1 绑定。`model` 继续加引号。
  明确没做：阻断、隔离 VLAN、LLDP 入库、trunk 追加、配置备份、Trap、per-host 锁续租、台账结算落库。`backend/tests` 33 项通过，其中达梦往返用的是测试行并已删掉。这不是 §15.1，也不是 §15.2。环境没有 `httpx`，没有跑 HTTP 客户端。`vendor/wheels` 仍是 Windows CPython 3.14，不能装进 Linux 容器。

- **2026-10-11 12:10:46** **补上一期人机界面，以及界面要用的列表接口。**
  页面在 `frontend/static`：登录、只登记华为、手工端口角色、全局白名单、台账、告警、审计、副本数向导。Vue 3.5.43 与 Element Plus 2.14.7 用锁定包里的浏览器构建，不提交 `node_modules`。Vis-network、阻断、隔离、解除阻断、trunk 和在线 MAC 表没有做。
  原因：这些页面只读写已经有的表和人工录入，不需要交换机。若现在把采集状态画成「正常」，会把还没接通的轮询说成已经在跑。
  界面走会话 Token，不走外部 HMAC。白名单在界面上 `source=manual`，不占用 OA 的 `approval_ticket_id`。列表最多 200 行，响应不带回 community 或 SSH 口令。向导预览仍不写 `COLLECT_REPLICAS`，未勾选确认时保存返回 `400`。任一启用用户可以登录，因为 `roles` 还没有灌入；`users.role` 继续不参与鉴权。
  用无头 Chrome 走通了登录、登记交换机、端口角色、白名单停用，以及未确认时不能写入副本数。测试行和临时用户已删除。`backend/tests` 现为 34 项。

- **2026-10-11 12:50:10** **空库脚本写入默认界面用户 `admin`。**
  `sql/dm8/001_schema.sql` 与 V7 §7.4 在建表之后增加一条 `INSERT`。登录用户名是 `admin`，口令原文是 `admin`，`password_hash` 只存 `pbkdf2_sha256`。已有同名用户时不覆盖。`users.role` 仍取默认 `viewer`，不参与鉴权。
  原因：界面已经要求登录，但 `users` 没有初始行，打开页面无法进入。这次只在已建好的库上执行了这条插入，没有重建 25 张表。入库后用同一哈希核对口令通过。

- **2026-10-11 12:54:13** **登录后可从用户菜单修改自己的口令。**
  右上角用户名展开「修改密码」和「退出登录」。对话框填写当前口令、新口令和确认口令。接口是 `PUT /api/v1/session/password`，只改当前会话用户。当前口令错误返回 `400`，会话继续有效。审计动作 `change_password` 不写口令原文。
  原因：默认账号 `admin` 的口令也是 `admin`，需要在界面上改掉，而又不能把改口令做成未登录接口。

- **2026-10-11 14:29:18** **补记界面重排，并补上改密后的测试数。**
  `frontend/static` 的布局改为控制台：登录页左侧说明、右侧表单；侧栏按资产、准入、系统分组；顶栏是当前位置和用户菜单。每页有标题和一句说明，表单与列表分卡片。状态用标签，没有数据时用空状态。窄屏把侧栏收成顶部可横滑入口。接口、字段和阻断规则都没有改。
  原因：12:10:46 的页面是组件默认堆叠，登记项挤在一行，空表看不出下一步。这次只改呈现。
  同时补记 12:54:13 漏写的测试数。改密之后 `backend/tests` 是 35 项，不再是 12:10:46 写下的 34 项。原因：当时条目只写了接口，没有把新增的那一项算进去。

- **2026-10-12 10:03:19** **新增凭证档案：交换机登记改为「名称 + IP + 选档案」，不再逐台填 community 与 SSH 口令。** 不新开审计编号。
  1. 新增第 26 张表 `credential_profiles`，是 SNMP 与 SSH 凭证的**唯一真相**。用 `kind` 区分 `snmp` / `ssh`，两张档案而非一张合成档案——两者的认证方式、轮换周期和责任人通常不同，合成一份会导致改 community 时被迫连带改 SSH 口令；3 份 SNMP × 3 份 SSH 也会变成 9 个档案。档案名唯一，`enabled` 软删除，`revision` 每次内容变更 +1。
  2. `switches` 增加 `snmp_profile_id`、`ssh_profile_id`（均 `ON DELETE RESTRICT`）、`snmp_profile_revision`、`ssh_profile_revision`、`credential_resolved_at`。原有 `*_encrypted` 列**不删**，降级为**解析快照**：服务端在登记、改绑或显式 resolve 时把档案的值解密后重新加密写入。**任何路径都不再接受请求体直填。**
  3. 保留快照而不是让采集路径每次 JOIN 档案：§4.3、§4.4、§5.6、§九、§10.1、§二十一 六条已闭合的读路径全部在读 `switches` 上那几列，改成 JOIN 会让六处同时变动。代价是两处可能不一致，`revision` 就是对账用的版本戳；`switches.snmp_profile_revision < 档案.revision` 即「待生效」，列表页显示标签。
  4. **改档案不自动改设备。** `PUT` 只让 `revision + 1`，要 `POST .../resolve` 才落到交换机。理由：一次编辑不可能让 200 台在同一瞬间换掉密码；做成自动生效的结果是 NetPulse 认为凭证已换、设备还在用旧口令，表现为全网采集失败，而根因在设备侧，极难定位。轮换顺序固定为**先改设备 → 再改档案 → 再 resolve**。resolve 不连设备、不写设备配置、不占 per-host 锁、不计入 `K_ssh`，重复执行幂等。
  5. 被交换机引用的档案拒绝停用，返回 `409` 与引用清单。档案只停用不删除，也没有 `credential_profiles_deleted_log` 一类的留痕表，因为它不存在物理删除路径。
  6. 登记交换机时 `snmp_profile_id` 必填（为空 `400`），`ssh_profile_id` 可留空。SNMP 是一期唯一采集主路径，不绑定等于登记一台注定采集失败的设备；SSH 只服务于 CLI 回退、配置备份、`isolate_vlan` 与 §二十一，留空只是这台设备不参与这几条路径。
  7. `snmp_profile_id` / `ssh_profile_id` 允许为 NULL，用于存量设备与「先建台账后接档案」。`switches` 上的旧凭证列保留，所以**不需要数据迁移**。
  8. 列表与详情接口永不返回凭证明文或密文，只回 `has_read_community` / `has_write_community` / `has_auth_key` / `has_priv_key` / `has_password` 布尔，与 `users.password_hash`、§8.7 交换机列表同一口径。`audit_logs` 的 `detail` 只记改动的**字段名**不记值。`created_by` / `updated_by` 取自会话用户。
  9. **撤销 §7.2 的「不为此再增加第 26 张表」整体封顶。** 该约束原本只针对 `COLLECT_REPLICAS`（写 Redis 键）与 §二十一 的 `op_state`（挂 `api_idempotency` 的列），两者仍然成立、仍然不建表；§二十一 与 `stores.py` 里提到「第 26 张表」的地方已改为不带序号的说法。撤销的是「表总数止于 25」。原因：`switches` 上逐台直填意味着 200 台就是 200 份 community、200 份口令散在 200 行，一次全网改密要改 200 行，任何一次导出设备清单都可能把 200 份口令一起带走。
  10. §8.1 的 `credential:write` scope 落到具体对象：档案的建、改、停用、resolve 与交换机的绑定、改绑。一期这些接口**只在界面暴露**，不进 §8.3 的对外清单，因此一期实际不校验 scope（界面走会话 Token，`users.role` 不参与鉴权、`roles` 未灌入）。这条限制记入 §十八。
  原因：现场是按厂商分组管的，同一型号的几十台交换机用同一套 community 和同一个 SSH 账号。让登记人每次凭记忆或翻文档去填，迟早会填错，而且填错之后没有任何地方能看出「第 3 号和第 7 号用的不是同一个口令」。凭证预设把「用哪套账号」变成一次选择，把「改密」变成一次改档案加一次显式 resolve。
  开源参照记在 §1.6，均**只借语义、不引依赖**：Oxidized 的 `vars:` 全局预设加每节点 `vars_map` 的分层优先级，以及 source 文件可用 GPG 加密，对应本方案的档案 + 引用与加密存储；NetBox 作为反面参照，其核心不存设备凭证、`netbox.netbox.netbox_device` 模块没有任何用户名/口令参数，所以不能照它做成「设备上不带凭证」；ntopng 每台各存一份 community 与 v3 九字段、另有默认值预填，其中**默认值预填**与 CSV/JSON 的列序可借鉴，**逐台各存一份**不采用。ntopng 是 GPL-3.0，作不作依赖与 PacketFence 同样处理。
  配套改动：`001_schema.sql` 建表序号整体后移一位并插入 `credential_profiles`；新增 `sql/dm8/003_credentials.sql` 给已建过 25 张表的旧库做增量（建表 + 5 个 `ADD COLUMN`，空库不执行）；§15.6 增加四条档案验证项（`CHECK` 拒绝第三种 `kind`、同名拒绝、两个 `RESTRICT` 外键挡住 `DELETE`、resolve 前后密文与 `revision` 一致性）。§二十一 写明逐跳会话用的是快照、该跳没有 SSH 档案即失败停止。§十三 的一期 MVP 交付内容加入「建凭证档案并按档案登记」。
  **本次只改规格与脚本，代码全部未实现**：`backend/netpulse/models.py` 还没有 `CredentialProfile` 与 `switches` 的 5 个新列，`services.create_switch` 仍接受请求体里的 `snmp_community` 与 `ssh_password` 直填，`httpapi.py` 还没有档案接口，前端没有档案页。因此 §7.1 的「模型与 DDL 一致」目前**尚未成立**，这是本次改动留下的已知缺口，必须在下一次实现里补齐——先把 ORM 与服务层改成档案引用，才算兑现 §7.6。`001_schema.sql` 与 `003_credentials.sql` 均**未在 `dm8-NetPulse` 上执行**，建库验证仍停在 2026-10-11 的 25 张表状态。
  `AGENTS.md` 的凭证条目从「必须加密存储」扩为「加密存储且只有一个真相」，写入档案、快照、resolve、轮换顺序、被引用拒停五条。

- **2026-10-12 10:09:54** **补全 SNMP 版本与 auth/priv 算法的选择规则，新增 §7.6.9。** 不新开审计编号。本次是 10:03:19 那条的设计细化，不改档案/引用/resolve 的任何一条结论。
  1. `snmp_version` 取 `v1` / `v2c` / `v3` 三值，默认仍是 `v2c`。三者在 PySNMP 里是同一套 API，只换 `mpModel`，不产生分支代码。`v1` 保留是因为华为命令里有，不给就是人为设障，但不作默认值也不进向导初值。
  2. **安全级别由字段推导，不新增 `snmp_security_level` 列。** LibreNMS 存 `authlevel`、ntopng 的 CSV 模板有 `LEVEL`、`SNMP::Info` 的参数是 `SecLevel`，本方案三项都不跟。auth 空 priv 空 = `noAuthNoPriv`；auth 有 priv 空 = `authNoPriv`；两者都有 = `authPriv`；auth 空 priv 有 = 非法 `400`。理由是这三值完全由另外两列决定，单独存一列会造出「`authPriv` 但没填 priv key」这种设备侧不存在的状态；华为 CLI 的 `authentication-mode` 与 `privacy-mode` 本身也是两个独立可选关键字，填了哪个就是哪一级。
  3. **auth 算法只开放 `MD5` / `SHA`，不开放 PySNMP 的 SHA-2 系列。** 华为 VRP 的 `snmp-agent usm-user v3 ... authentication-mode` 官方命令参考只给 `md5` 和 `sha` 两个值（华为企业技术支持 DOC1000047414、EDOC1100208827）。PySNMP 7.1.30 按 RFC 7630/7860 实现了 `usmHMAC128SHA224AuthProtocol` 到 `usmHMAC384SHA512AuthProtocol`，但**库里能选不等于设备支持**，界面上给了只会连不上，而且 SNMPv3 连不上时 PySNMP 抛的是认证失败，排查时容易先怀疑口令不怀疑算法。取交集，不取超集。
  4. **priv 算法取 `DES` / `3DES` / `AES-128` / `AES-192` / `AES-256`**，对应华为的 `des56` / `3des168` / `aes128` / `aes192` / `aes256`。注意 `des56` 与 `3des168` 是华为写法而非 RFC 里的 `DES` 与 `3DES`，档案里存通用名，映射写在 §7.6.9.5。`DES` 保留但标注不推荐——56 位密钥不满足等保 2.0 访问控制项，但相当一批老华为只支持 `des56`，不给这个选项那批设备就纳管不了。
  5. **AES-192 / AES-256 的 OID 归属不在本次拍板。** 这两档有两个并存草案族：RFC 7860 用 `1.3.6.1.6.3.10.1.2.5` / `.2.6`，早期企业号草案用别的树（PySNMP 里分别是 `usmAesCfb192Protocol` = `1.3.6.1.4.1.9.12.6.1.101`、`usmAesCfb256Protocol` = `.102`，以及 `usmAesBlumenthalCfb192Protocol` = `1.3.6.1.4.1.9.12.6.1.1`、`usmAesBlumenthalCfb256Protocol` = `.2`）。华为 VRP 实际用哪一族要 §15.1 实测。处理办法是映射表对这两档保留候选，实测出结论再回写 §7.6.9.5；在那之前这两个取值不得写成确定值。
  6. **`DES` / `3DES` / `AES-128` / `MD5` / `SHA` 五项到 PySNMP 常量的映射已在锁定的 7.1.30 上实测核对过**（直接读 `backend/.venv` 里该版本 `pysnmp.hlapi.v3arch.asyncio` 的常量元组取值），不是照文档抄的：`usmHMACMD5AuthProtocol` = `1.3.6.1.6.3.10.1.1.2`、`usmHMACSHAAuthProtocol` = `.1.1.3`、`usmDESPrivProtocol` = `1.3.6.1.6.3.10.1.2.2`、`usm3DESEDEPrivProtocol` = `.2.3`、`usmAesCfb128Protocol` = `.2.4`。
  7. **OID 与 PySNMP 常量的映射写在代码里，不入库。** 档案只存人类可读名。理由：OID 是实现细节不是业务事实，PySNMP 升级或厂商采用不同草案时改映射表即可，入库就成了第二真相。
  8. **`v3` 下 `snmp_write_community_encrypted` 必须为空。** SNMPv3 没有写 community，读写由 VACM 视图控制。§5.6 的 `shutdown` 优先写 `ifAdminStatus` 时，v3 走 `snmp_v3_user` 加 auth/priv 三元组；两处必须一致，否则 v3 设备会因「写凭证为空」每次都回退 Netmiko，白占一次 SSH。
  9. auth key 与 priv key 至少 8 字符（USM 要求，Net-SNMP 的 `-a` 建用户报同一下限），应用层校验，超长过短都 `400`。可为口令也可为十六进制串，档案不区分，输入框不校验字符集。**不存 engineID**——密钥本地化由 PySNMP 发现 `snmpEngineID` 后自动完成，engineID 属于设备且设备重建即失效。
  10. 新增一条 `CHECK`：`ck_credential_profile_snmp`（有 priv 必须有 auth）。与原有的 `ck_credential_profile_kind` 一起构成两条 `CHECK`，**但算法名不建 `CHECK`**——与 §七 的 `event_type` 同一口径，算法名写错不会静默，PySNMP 建 USM 用户时会直接抛异常，而 `kind` 写错会静默返回空。
  11. 界面上**安全级别不单独做输入框**，由 auth/priv 组合推导后在表单下方显示，让操作者看见结论而不给一个能填错的输入项。选 `v3` 时读 community 与写 community 两项禁用并置空。
  原因：把「PySNMP 支持什么」直接当成「档案能填什么」是这一项最容易犯的错。PySNMP 是通用库，算法集比单厂商设备宽得多；照库的枚举发选项，现场登记的人会选到一个设备根本不支持的组合，而失败信息（认证失败）指向的是口令，排查方向会被带偏。同理，AES-192/256 的 OID 族在不同厂商之间并不统一，在没有真机结论前先猜一个，会把一台本来能纳管的交换机变成连不上。
  改动落点：V7 新增 §7.6.9（7 个子节），§7.3 补 `CheckConstraint` 与列注释，§7.4 与 `sql/dm8/001_schema.sql`、`sql/dm8/003_credentials.sql` 同步 `ck_credential_profile_snmp` 与枚举注释，§15.1 增加 SNMPv3 凭证的真机验证项（含 AES-192/256 的 OID 归属实测），§十八 增加三条限制，§8.7 的档案页表单说明写明派生级别。仍未实现任何代码，也仍未在 `dm8-NetPulse` 上执行脚本。

- **2026-10-12 10:14:23** **`AGENTS.md` 新增「方案计划前先查开源参照（必须遵守）」章节。** 不新开审计编号。这是流程规则，不改任何设计结论。
  规定任何新功能或既有设计的改动，**在动笔写方案之前**先去 V7 §1.6 表里列出的开源产品查一遍有无可直接参照的内容。§1.6 是唯一入口，发现该表没有但功能相关的成熟项目按同一口径补进 §1.6。查完必须落到 `直接依赖` / `只借用语义` / `不采用` 三列之一，并写具体做法而不是"参考了 X 的思路"这种空话。
  同时定下四条来自本次实际教训的细则：
  1. **必须核实，不许凭印象**，优先读一手材料，优先级为「本仓库 `backend/.venv` 锁定版本的源码 > 项目官方命令参考 / 官方文档 > 官方文档站 > 二手文章」。理由：本次写凭证档案时预设 ntopng 采用引用式档案，实际查下来它是每台各存一份 community 与 v3 九字段、另有 Preferences 默认值预填，预设错了整段设计理由都要重写。同理，PySNMP 的算法常量是直接读锁定版本 `pysnmp.hlapi.v3arch.asyncio` 核对的，不是照文档抄的。
  2. **通用库的枚举不等于设备支持的枚举**，差集要在方案里显式写出并取交集（V7 §7.6.9 即此条实例）。
  3. **查了但结论不确定的不要猜**，写明候选与适用条件，把实测挂到 §十五，实测前不得写成确定值（`AES-192` / `AES-256` 的 OID 族即是此例）。
  4. **查不到也要留痕**，写明"已查过 §1.6 全部项目，没有现成做法，本节为自写"并给出理由，否则"没查"和"查了没有"分不出来。
  许可边界沿用 §1.6：GPL 项目（PacketFence GPL-2.0、ntopng GPL-3.0）与维护模式项目（FreeNAC）只读文档、借语义，不作依赖、不拷源码、不放仓库。结论一律回写 V7 并记 `CHANGELOG.md`，因为参照实现的事实会过期。
  原因：本次加凭证档案时，§1.6 表里新增的 Oxidized / NetBox / ntopng 三行确实直接改变了设计（两条成了依据，一条成了反面教材）。但这套查证动作原本只是临场发挥，没有沉淀成规则；下一次换个人做同样的事，很可能又变成凭印象写。这条规则同时把"查不到"也变成可留痕的动作，避免"没查"被当成"查过"。

- **2026-10-12 10:52:29** **凭证档案的代码落地，交换机登记改为「名称 + IP + 选档案」。** 不新开审计编号。兑现 10:03:19 与 10:09:54 两条的规格。
  1. `models.py` 补 `CredentialProfile` 与 `switches` 的 5 个新列，两个外键带 `ondelete="RESTRICT"`，两条 `CHECK` 与 §7.4 一致。`switch_ports` 顺带补齐 `Index('ix_port_role')` 与 `ondelete='CASCADE'`。**§7.1 的「模型与 DDL 一致」至此成立**，10:03:19 记下的那个缺口关闭。
  2. `services.py` 新增 `create_credential_profile`、`update_credential_profile`、`deactivate_credential_profile`、`resolve_profile`、`rebind_switch_credentials`、`list_credential_profiles`、`credential_profile_public`，以及 `checks.py` 里的 `derive_security_level`、`require_enum`、`require_min_chars` 与四个枚举常量。`create_switch` 的 `community` / `ssh_username` / `ssh_password` 三个参数**删除**，换成 `snmp_profile_id`（必填）与 `ssh_profile_id`（选填）——§7.1 不接受请求体直填，留着旧参数等于留后门。调用点共 7 处（`httpapi.py` 1、`test_dm.py` 6）全部改完。
  3. `httpapi.py` 新增 6 条路由。`ApiError` 增加 `data` 字段，用于停用被引用档案时回带 `switch_id` 清单；错误响应在有 `data` 时附上。
  4. 界面新增「资产 → 凭证档案」页（菜单首位），SNMP / SSH 两个分组；登记表单从 6 项收缩到 5 项，community / SSH 用户 / SSH 口令三个输入框移除。安全级别是**只读文字**不是输入框。auth 下拉只给 `MD5` / `SHA`，priv 下拉五项且 `DES` 标「不推荐」。
  5. **实现中改了两条规格语义并已回写 V7**：一是 `PUT` 的 `revision` 只在**凭证字段**变化时才 +1，只改名称或说明不算；二是判断「变没变」必须比明文不能比密文。后者的原因写进了 §7.6.4——Fernet 每次加密都换随机 IV，同一段口令重加密后密文必然不同，按密文比对会把任何一次保存都判成轮换。
  6. 对账只看 `kind` 对应的那一半列。`ssh_port` 在 DDL 上带 `DEFAULT 22`，达梦会把默认值填进去，SNMP 档案读回来也是 22，拿它判断「这个字段被改过吗」必然误判。
  7. **`PUT` 是部分更新**，HTTP 层只把 body 里真实存在的键交给服务层。原先一律传 `None` 会让服务层读成「把这个字段清空」，一次「只改说明」就能抹掉已有 community。
  8. `parse_optional_json`：停用接口原本强制解析 body，客户端不带 body 直接 POST 会拿到 `400 json`。新增该函数后停用与 resolve 都可不带 body。
  9. **顺手修好 `test_dm.py` 的共享库隔离缺陷**（`test/2026-10-12-env-check/NOTES.md` 记的那一条）。`_wipe()` 补上凭证档案清理，台账改为先按 MAC 再按归属交换机删（交换机被删后 `current_switch_id` 置空，只按 switch_id 删会漏），审计断言从 `select(...).one()` 改为按 `username` 过滤。`backend/tests` 从 **35 项（3 项失败）变成 46 项全通过，连跑三次稳定**。
  10. 空库已重建。`dm8-NetPulse` 上 `DROP ... CASCADE` 清空后重跑 `001_schema.sql` 的 44 条语句，建齐 26 张，档案排在 `switches` 之前。`users` 的 `admin` 默认行写入 1 条。测试数据已清理，库停在只有 `admin` 一个用户的空状态。
  验证结果：`test/2026-10-12-credential-rebuild/` 下三个脚本 + 一个无头 Chrome 检查全部通过——§15.6 的四条建库检查项 4/4；ASGI 直驱接口 31/31（含「审计不含任一明文」「被引用档案停用返 409 带清单」「resolve 幂等」「缺 SNMP 档案 400」）；无头 Chrome 走 DOM 交互 31/31（含「auth 下拉只有两项」「v3 下 community 禁用」「三个输入框已不在 DOM」）。结论已回写 §7.6.3、§7.6.4、§8.7、§15.6、§十八。
  **过程中最值得记的一条**：界面实测曾全部打在一个上一轮会话遗留的旧 uvicorn 进程上——`POST /credential-profiles` 返回 405，排查方向一度指向前端和路由。改完后端若发现行为没变，**先确认监听进程是新起的那个**（看端口持有进程与启动时间）。已写进 §十八。
  仍未做：`003_credentials.sql` 未执行，旧库增量的 `ALTER TABLE ... ADD COLUMN ... REFERENCES` 语法未验证；SNMPv3 真实连通与 `AES-192` / `AES-256` 的 OID 族归属要等 §15.1；环境没有 `httpx`，接口验证用的是自写的最小 ASGI 调用器而非 `starlette.testclient`。

---

## 2026-10-10

### 新增

- **16:42:19** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V4.md`。
  基于对 V3 的可行性审计，将数据模型从 3 张表补全至 16 张表，补充 4 张 Mermaid 时序图
  （检测链路、阻断链路、解除阻断、OA 联动），新增对外接口鉴权闭环、多厂商适配矩阵、
  SSH 调度器设计、分期路线与 PoC 清单。
  时间取自该文件最后写入时间。
- **16:51:18** 新增 `AGENTS.md`，固化版本规则、9 条不可回退约束与变更日志维护要求。
  时间取自该文件最后写入时间。

### 审计结论（V3 → V4 的修订依据）

以下为审计发现并已在 V4 中修复的问题，编号在文档与本文件中保持稳定：

- **P0-1** 依赖 SNMP Trap 做"实时非法接入"监听不可行（标准 MIB 无此事件、UDP 丢包）→ 改为
  linkUp Trap + MAC 表轮询 + 网段扫描三通道，SLA 修正为分钟级发现。
- **P0-2** 阻断动作可能关闭级联口/上行口导致全网中断 → 新增 `switch_ports.role`
  与三级降级，默认仅告警。
- **P0-3** "DHCP 指纹识别"无数据采集通道 → 降级至三期（需 SPAN 探针），
  一期仅保留 OUI + 主动探测。
- **P0-4** 数据模型仅 3 张表且存在硬伤（MAC 唯一约束与多端口绑定冲突、端口未存 ifIndex、
  MAC 未归一化）→ 补全至 16 张表，绑定关系独立成表，凭证全部加密。
- **P1-1 ~ P1-7** 多厂商 CLI 适配、隔离 VLAN 前置条件、SSH 并发调度、LLDP 拓扑定位、
  达梦 DM8 适配、对接口鉴权幂等越权、凭证与 162 端口部署细节。

### 已知问题

- 四个 P0 缺陷均只在**文档层面**完成修订，尚未经真机验证。
  验证前提见 V4 §十四「开工前 PoC 清单」。
- V5 的 SLA 分档与并发度表依赖实测基准 `T = 4s`，该值尚未实测（见 V5 §十八）。
- V5 的全部修订同样**未经真机验证**，V5 §十五 已把 PoC 第 1 项改为"多厂商 MAC 表输出解析"，
  优先级高于 CLI 下发——检测链路的地基比阻断地基更容易塌。

---

## 审计编号索引

为避免语义混淆，三轮审计使用不同命名空间，**编号一经分配不再变更或复用**：

| 命名空间 | 出处 | 覆盖范围 | 状态 |
|---|---|---|---|
| `P0-1 ~ P0-4`、`P1-1 ~ P1-7` | V3 审计 | V3 文档缺陷 | 已在 V4 闭合 |
| `V4-P0-1 ~ V4-P0-5`、`V4-P1-1 ~ V4-P1-14`、`V4-P2-18 ~ V4-P2-24` | V4 审计 | V4 文档缺陷 | 已在 V5 闭合 |
| `V5-P0-1 ~ V5-P0-4`、`V5-P1-1 ~ V5-P1-7`、`V5-P2-1 ~ V5-P2-5` | V5 审计 | V5 文档缺陷 | 已在 V6 闭合 |
| `V6-P0-1 ~ V6-P0-4`、`V6-P1-1 ~ V6-P1-12`、`V6-P2-1 ~ V6-P2-6` | V6 初稿审计与复审 | V6 文档缺陷 | 已落入 V6 §1.4、§1.5 与正文 |

> V4 审计的 P2 编号从 18 起编号，是为避开 V3 审计已占用的 1–17 号段。
