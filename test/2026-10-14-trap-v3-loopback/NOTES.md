# §15.10 第 6 条：v3 TRAP 接收端 `securityEngineId` 路线本地闭环验证

## 目的

验一件事：**PySNMP 7.1.30 能不能按「发送方的 engineID」收下并解密 v3 TRAP。**

这是 V7 §15.10.2 第 6 条，**v3 方案成立与否的单点**。不验它，§21.6 的整节设计都没有依据。

## 为什么用本机回环，不碰真机

`.27` 是库里**唯一可做写入实验的交换机**，§十五 多处实验已经排在它上面。再往它身上压一个 trap 下发实验，
风险不可控；而本条要验的**恰好只涉及 PySNMP 库本身**，不涉及设备行为。

所以做法是：同一进程起两个 `SnmpEngine`，一个冒充设备（`snmpEngineID` 固定为
`0x80007db034c0ffee0001`，u1 / SHA / AES-128），一个当接收端（`127.0.0.1:16200`）。
**纯 loopback，不发任何真机流量。**

`162` 是特权端口，Windows 上绑要提权，所以用 `16200`。

## 结果

| 用例 | 接收端 `securityEngineId` | 期望 | 实测 |
|---|---|---|---|
| **A 正例** | 设备 engineID | 收到并解密成功 | **收到，3 个 varbind** |
| **B 对照** | 不传（走本地默认 engineID） | 验签失败 | 未收到 |
| **C 反例** | 另一个 engineID | 验签失败 | 未收到 |

用例 A 收到的 varbind：

```
1.3.6.1.2.1.1.3.0           = 0                              # sysUpTime.0（TRAP 惯例）
1.3.6.1.6.3.1.1.4.1.0       = 1.3.6.1.6.3.1.1.5.3           # snmpTrapOID.0 = linkDown
1.3.6.1.2.1.2.2.1.1         = 7                              # ifIndex.1 = 7
```

后两条正是 V7 §4.2 判定所需的字段。**三个用例全部符合预期，exit code 0。**

## 三个结论

### 1. 走 `securityEngineId`，不是 `securityName`（**本条初稿写错了**）

V7 §21.6.2 初稿写的是 `securityName=<设备 engineID>`。**错的。**

查 `pysnmp/entity/config.py` 的 `add_v3_user`：

```python
tblIdx1 = usmUserEntry.getInstIdFromIndices(securityEngineId, securityName)
...
if securityName is None:
    securityName = userName          # ← securityName 就是用户名
```

`securityName` 是**用户名**，engineID 要走 `securityEngineId`。填错的直接后果是索引对不上、
**静默收不到任何 trap**（不报错）。

**成因与 AGENTS.md 记的 OID 错误同款：凭印象写参数名，没打开源码看。**差别在于这次是
查源码时才发现的——**照抄 net-snmp 的 `-e <engineID>` 语义直接套到 PySNMP 上会错**，
两者参数不同源。

### 2. 为什么 engineID 传错就必然收不到（比"索引对不上"深一层）

`add_v3_user` 里会**当场做密钥本地化并存表**：

```python
localAuthKey = AUTH_SERVICES[authProtocol].localize_key(masterAuthKey, securityEngineId)
localPrivKey = PRIV_SERVICES[privProtocol].localize_key(authProtocol, masterPrivKey, securityEngineId)
```

用的是 `securityEngineId`。而 USM 的密钥本地化（RFC 3414 A.2）**依赖引擎 ID**——
**同一个口令在不同 engineID 下派生出不同的本地化密钥**。

所以 engineID 传错时，**即使 authKey / privKey 口令完全正确也验签失败**（用例 C 就是）。

这重新解释了 net-snmp 的 `createUser -e <engineID>`：**它解决的不是"索引对上"，是"本地化用对引擎"。**

反过来也推出了一条硬约束：**接收端必须预先知道每台的 engineID**，trap-listener 是常驻进程，
跑起来之后没有"每次现场 discovery"这回事。这是 `switches.snmp_engine_id` 列存在的真正理由。

### 3. 顺带测出三条取值坑（已写进 V7 §21.6.2 的表格）

| 坑 | 现象 |
|---|---|
| `OctetString(hexValue="0x8000...")` | pyasn1 `ValueError: invalid literal for int()`。**不带 `0x` 前缀** |
| engineID 传裸十六进制字符串 | 不报错，**静默收不到**（本地化算错） |
| varbind 值传 Python `int` | `'int' object has no attribute 'getTagSet'`，**必须传 pyasn1 的 `Integer`** |

另外两个 API 层面的事，与本仓库直接相关：PySNMP 7 的 hlapi **没有 `VbString`**（已删），
`NotificationType` 的方法是 **`add_varbinds`**（snake_case）不是 `addVarbinds`；
`UdpTransportTarget` 在 **`pysnmp.hlapi.v3arch.asyncio.transport`**，不在 `pysnmp.hlapi.transport`。

## 顺带实证：§3.2 的 MIB 自检不是纸上谈兵

脚本**没有加载 MIB**，收到的 `snmpTrapOID.0` 打印出来是**数字 OID 而不是符号名**。

也就是说：**MIB 没装载，就分不出 linkUp 和 linkDown**，§4.2 的判定无从谈起。
LibreNMS 那条自检（检测到 `iso.3.6.1.6.3.1.1.4.1.0` 就报 MIB 没配好）因此不是形式主义，
是这条实测的直接后果。

## 本条**没有**覆盖什么

**不许把第 6 条当成"全通过"。**以上只证明 **PySNMP 这一侧的链路成立**。

**真机华为交换机发过来的 trap 能否被这条链路收下，尚未测。**那取决于：

- §15.10.1 第 1–5 条——设备侧 `snmp-agent target-host` 的语法、`sys-info version` 一致性、
  配置模式下设备到底发不发 trap；
- §15.10.2 第 7 条——真机 engineID 是否稳定、重启后变不变。

**所以 V7 §21.6 的 apply 仍被 §15.10.1 阻塞。**

## 复现

```
backend\.venv\Scripts\python.exe test\2026-10-14-trap-v3-loopback\loopback_v3_trap.py
```

脚本自带留档：跑完把输出写到同目录 `run-output.txt`（UTF-8、LF），
避免经过 PowerShell 管道时二次编码转换。退出码 0 表示三个用例全部符合预期。

## 是否已回写

**已回写**，本条结论不是只留在这里：

| 位置 | 回写了什么 |
|---|---|
| V7 §15.10 第 6 条 | 标注已测通 + 三个用例结果 + 明确"未覆盖真机" |
| V7 §21.6.2 | **更正参数名**（`securityName` → `securityEngineId`）+ 三条取值坑 + 密钥本地化的解释 |
| V7 §7.6.9.7 | 补「为什么 engineID 传错就收不到」，不只说索引 |
| V7 §3.2 | MIB 自检补上实证依据 |
| V7 §7.3 `models.py` 注释 | 更正索引描述 |
| `sql/dm8/007_snmp_engine_id.sql` 注释 | 更正参数名 + 补本地化原因 |
| `CHANGELOG.md` | 5 条带时间戳的条目 |

## 敏感信息

**本目录不含任何真机 IP、community、口令或 Token。**脚本里的
`looptest-auth-key-0123456789` / `looptest-priv-key-0123456789` 是本地回环占位值，
`0x80007db034c0ffee0001` 是构造的假 engineID，**不是任何真机上的值**。
本条不涉及真机，故无设备型号/固件可填。