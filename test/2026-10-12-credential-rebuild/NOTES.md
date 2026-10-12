# 2026-10-12 凭证档案：重建空库与真机外验证

## 验证目的

把交换机登记改成「名称 + IP + 选档案」（V7 §7.6 / §7.6.9）之后，需要确认三件事：

1. 达梦上 26 张表能不能一次建齐，新增的两条 `CHECK` 与两个 `RESTRICT` 外键是否真的生效；
2. 服务层与接口在真实库上的行为是否符合规格，尤其是 resolve 的版本对账与「审计不落明文」；
3. 界面上新的档案页与收缩后的登记页能不能用，尤其是算法下拉只给交集枚举。

## 环境

- Windows / Python 3.14.5（`backend/.venv`，48 个锁定依赖）
- 达梦 DM8：容器 `dm8-NetPulse`，宿主端口 5236
- Redis：容器 `netpulse-redis-1`，端口 6379
- 无头 Chrome：`C:\Program Files\Google\Chrome\Application\chrome.exe`

## 脚本

| 文件 | 用途 |
|---|---|
| `rebuild.py` | 删掉全部表，再逐句执行 `sql/dm8/001_schema.sql`，核对建齐 26 张 |
| `verify_constraints.py` | §15.6 为凭证档案新增的四条建库检查项 |
| `e2e_credential.py` | 用 ASGI 协议直接驱动 FastAPI 应用，走完档案全流程 |
| `cdp-check.js`（临时目录） | 无头 Chrome + CDP，纯 DOM 驱动走一遍界面 |

**`rebuild.py` 不经过 disql**，而是用 dmPython 逐句执行，因此不受 §7.4 记的 GBK 预扫描问题影响。这条路子以后重建空库可以直接用。

## 结论

### 建库

- 25 张表全部 `DROP ... CASCADE` 后重跑 `001_schema.sql`，共 44 条语句，建齐 **26 张**。`credential_profiles` 排在 `switches` 之前，外键顺序正确。`users` 里的 `admin` 默认行写入 1 条。
- `ALTER TABLE ... ADD COLUMN ... REFERENCES` 这条路径**本次没有验证**——按用户决定走的是重建空库，`003_credentials.sql` 仍是未执行状态。这条留到真的需要旧库增量时再验。

### §15.6 的四条检查项（全部通过）

| 检查项 | 结果 |
|---|---|
| `ck_credential_profile_kind` 拒绝第三种 `kind` | `kind='snmpv4'` 被拒 |
| `uq_credential_profile_name` 拒绝同名 | 停用后同名仍被拒（不物理删除，所以停用不等于让出名字） |
| `ck_credential_profile_snmp` 拒绝「有 priv 无 auth」 | 被拒；`SHA` + `AES-128` 可写入 |
| 两个 `RESTRICT` 外键挡住对被引用档案的 `DELETE` | 挡住；解绑后可删 |

另外确认：**改档案不会让 `switches.snmp_profile_revision` 自动联动**，版本戳保持原值，这正是 §7.6.3「待生效」的判定依据。

### 服务层与接口（ASGI 直驱，31 项全通过）

- 建 SNMP / SSH / v3 三种档案，响应均不含任何明文或密文，只回 `has_*` 布尔
- 枚举拒绝：`SHA-256`、`AES`、`aes128`、`3DES168`、7 位密钥、有 priv 无 auth、v3 带 community
- `v3` + `SHA` + `AES-128` 推导为 `authPriv`
- 登记交换机缺 `snmp_profile_id` → `400 snmp_profile_id`；IP 重复 → `409`
- 改档案 → 列表 `credential_state` 变 `stale`；`resolve` 连跑两次幂等 → 变 `active`
- 停用被引用档案 → `409`，`data.referenced_switches` 带出 `switch_id` 清单
- 改绑到 v3 档案后，`switches` 快照的 `snmp_v3_user` 与 `snmp_priv_protocol` 跟着更新
- `audit_logs` 里四类动作齐全，且不含 community、SSH 口令、auth key、priv key 任一明文

### 界面（无头 Chrome + CDP，31 项全通过）

- 菜单首项是「凭证档案」，排在「交换机」前
- SNMP / SSH 两个分组；安全级别以只读文字显示 `noAuthNoPriv` / `authPriv`，不是输入框
- 选 `v3` 后读/写 community 两个输入框**变禁用**，v3 字段展开
- **auth 下拉只有 `MD5` / `SHA` 两项**；priv 下拉五项且 `DES` 标注「不推荐」——确认没有把 PySNMP 的 SHA-2 系列漏给界面
- 三个档案都能建；登记页两个下拉可用，community / SSH 用户 / SSH 口令三个输入框均已不在 DOM 里
- 登记成功后列表显示档案名，且不带「待生效」/「未绑定」标签
- 档案与交换机接口的响应体里不含任何明文

## 过程中发现并修掉的问题

1. **端口 8080 上跑着上一轮会话留下的旧进程**，导致界面实测全部打在一个不含新接口的旧服务上（`POST /credential-profiles` 返 405）。这是本次一度误判「前端没生效」的原因。**教训：改完后端要确认监听进程是新起的那个。**
2. `ssh_port` 在 DDL 上带 `DEFAULT 22`，SNMP 档案读回来也是 22，导致「这个字段被改过吗」的判断失真。改为按 `kind` 只比对应的一半列。
3. **Fernet 每次加密都换随机 IV**，同一段口令重加密后密文必然不同。一开始按密文比对版本，把「只改了一句说明」误判成轮换。改为按**明文**比对。
4. `PUT /credential-profiles/{id}` 的 HTTP 层原本把所有字段都传成 `None`，而服务层用 `key in fields` 判断是否要更新，结果一次「只改说明」把已有的 community 抹了。改为只传 body 里真实存在的键。
5. 停用接口原本强制解析 JSON body，客户端不带 body 直接 POST 会拿到 `400 json`。加了 `parse_optional_json`。
6. `create_switch` 原本直接 `session.get(CredentialProfile, None)`，SQLAlchemy 2.x 会警告。新增 `None` 前置判断。
7. `test_dm.py` 的 `_wipe()` 漏了凭证档案，且只按 `switch_id` 删台账（交换机被删后 `current_switch_id` 置空就删不掉了）。审计断言用 `select(...).one()` 在共享开发库上会撞上 `admin` 的真实行。改为按 MAC 先删台账、审计断言加 `username` 过滤。**`backend/tests` 从 35 项（3 项失败）变成 46 项全通过，连跑三次稳定。**

## 仍未验证

- **`003_credentials.sql` 未执行**：旧库增量路径（`ALTER TABLE ... ADD COLUMN ... REFERENCES`）的达梦语法还没验证过。
- **SNMPv3 真实连通**：设备还没到，§15.1 里的 `AES-192` / `AES-256` OID 族归属仍未定论。
- 接口层没有用 httpx 驱动——环境里没有该包，而本仓库只做离线安装。为此写了一个最小 ASGI 调用器直驱应用，能拿到真实状态码，但没有覆盖中间件之外的浏览器端行为。

## 是否已回写到 V7

是。回写内容：

- §7.6.4 补「只有凭证字段变了才 `revision + 1`」，并说明为什么要按明文而不是密文比对
- §7.6.3 的对账规则补上按 `kind` 取对应列、`ssh_port` 的 `DEFAULT 22` 不参与判断
- §8.7 补 `PUT` 的部分更新语义与停用接口可不带 body
- §15.6 记录本次在 `dm8-NetPulse` 上的四条检查结果
- §十八 相应限制项更新