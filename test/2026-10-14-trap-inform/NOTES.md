# §15.10 第 8 条本地闭环：INFORM 到底是不是「不需要逐台 engineID」

## 目的

2026-10-14 在 `.27`（V200R022C00SPC500）用 `?` 确认华为 VRP **支持
`snmp-agent target-host inform`**，据此 V7 §21.6.2 已从 TRAP 改成 INFORM。

但改方案的全部理由是一条**引用来的说法**——net-snmp 官方 wiki：

> INFORM 的权威引擎是**接收方**，`createUser` **不需要 `-e`**；
> 而 TRAP 的权威引擎是**发送方**，*must be tied to the EngineID sending the trap*。

**引用不是实测。**而且本仓库已经吃过六次「照抄别处写法而不核」的亏
（OID 四次、PySNMP 参数名一次、`?` 探针一次）。所以把它验掉。

纯本机回环，不碰真机、不碰设备。

## 结果

| 用例 | notifyType | 接收端 `securityEngineId` | 期望 | 实测 |
|---|---|---|---|---|
| **F** | inform | **不传**（用本地默认） | 收到 | **收到** ✓ |
| **G** | inform | 传**错误的** | **收不到** | **收不到** ✓ |
| **H**（对照） | trap | 传**错误的** | 收不到 | **收不到** ✓ |

三个用例全部符合预期，exit code 0。

## 结论一：准确表述比原来写的更重要

**INFORM 不是「engineID 随便传都无所谓」。**

- F（**不传**）→ 用的是**本地默认**，而接收端自己的 engineID 正是 INFORM 场景下的权威引擎，
  所以本地化出来的密钥是对的 → **收得到**。
- G（**传错**）→ 本地化密钥是按那个错值算出来的 → **收不到**。

所以准确说法是：

> **INFORM 的权威引擎是接收端自己，所以接收端做密钥本地化时用它自己那一个 engineID 即可——
> 一条 usmUser 收全网，`securityEngineId` 只配一次（或干脆不传）。**
> **传错仍然失败**，因为 `add_v3_user` 是**当场把本地化结果算好存表**的
> （`localize_key(masterKey, securityEngineId)`，见第 6 条 NOTES）。

**这个区别不是吹毛求疵。**如果照「不需要 engineID，所以可以随便填」去实现，
给 77 台各填一个不同的值，结果是**一台都收不到**，而且**全部静默失败、不报错**。
V7 §21.6.2 的表格已按这个准确表述改写。

## 结论二：PySNMP 确实自动应答，NetPulse 侧不必写应答代码

INFORM 属 `rfc3411.CONFIRMED_CLASS_PDUS`，**要求接收端应答**。
实测发送端在 INFORM 场景下**拿到了应答**，说明 `pysnmp/entity/rfc3413/ntfrcv.py`
的 `process_pdu` 对该类 PDU 已内置应答（构造 response PDU 后
`message_dispatcher.return_response_pdu(...)`）。

所以 §21.6.2 那句「trap-listener 不必改造成收发，`NotificationReceiver` 照旧装即可」
**有实测支撑**，不是读源码的推断。

## 过程中的一次预期错误（比通过更重要）

首跑时用例 G 的预期写的是「**传错了也该收到** —— 证明 INFORM 根本不按发送方 engineID 找凭据」。

**实测收到 0 条，与预期相反。**

差一点就按错的那个结论去写 V7。**这里多跑一个反向用例的价值就在这里**：
只跑 F 的话，会得出「INFORM 对 engineID 毫无要求」这个**过度泛化**的结论，
而它恰好会诱导出上面那种「每台填一个」的错误实现。

**教训**：验证一条"某参数不重要"的说法时，**必须配一个反向用例**，
否则只能证明"不重要"的一个方向，推不出"完全不重要"。

## 仍未覆盖

以上只证明 **PySNMP 这一侧**的机制。**真机华为设备发来的 INFORM 能否被收下未测**——
取决于 §15.10.1 第 1 条（`inform address udp-domain <ip>` 之后的完整关键字、
要不要 `agent-engine`）与第 3 条（Trap 侧 v3 怎么打开）。

**§21.6 的 apply 仍被 §15.10.1 阻塞。**

## 另记：原定的 INIORM 文档调研已不需要

本条原计划先派一路联网调研华为官方文档里 INFORM 的完整语法。
**该 subagent 因网络不可达失败（`getaddrinfo ENOTFOUND`）**，但**不影响结论**——
真机 `?` 拿到的证据（`target-host ?` 下确有 `inform`、`inform ?` 下确有 `address`）
比文档更权威，且剩下的语法细节属于 §15.10.1 的待验项。

**查不到了、但已经有更硬的证据，是可以接受的结论形态；查不到又没别的证据，才是缺口。**

## 复现

```
backend\.venv\Scripts\python.exe test\2026-10-14-trap-inform\loopback_inform.py
```

退出码 0 表示三个用例全部符合预期。脚本自带留档 `run-output.txt`（UTF-8、LF）。

## 是否已回写

**已回写**：

| 位置 | 回写了什么 |
|---|---|
| V7 §21.6.2 | **把「凭据由接收端自己的 engineID 决定」改写为准确表述**，并显式警告「不是随便填，传错照样静默失败」；应答免写补上实测标注 |
| `CHANGELOG.md` | 本条全部结论 + 那次预期错误 |
| AGENTS.md | INFORM 的准确语义（避免后人误实现） |

## 敏感信息

**本目录不含任何真机 IP、community、口令或 Token。**
`looptest-*` 是本地回环占位值，`0x80007db0…` 是构造的假 engineID。
本条不涉及真机，故无设备型号/固件可填。