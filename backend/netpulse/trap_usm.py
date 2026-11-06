"""trap 接收端的 USM 凭据注册：**双注册**，以及它为什么不能简化成一条。

## 为什么每条凭据要注册**两条** `usmUser`

trap 的权威引擎是**发送方**（RFC 3414 §3.2；V7 §21.6.2）。接收端按
`(securityEngineId, securityName)` 找本地化密钥，**engineID 不对就验签失败**，
而失败是**静默的**：接收端只是把包丢掉，设备侧一切正常。

2026-11-06 用 `.27` 的 9 个真机 trap 原字节做过两臂对照
（`backend/tests/test_trap_receive_path.py` 把它钉成了单测）：

| 注册形态 | 结果 |
|---|---|
| 本地 engineID + 设备 engineID（双注册） | **9/9 收下**，六项 `usmStats*` 全 0 |
| **只**注册本地 engineID | **0 条**，`usmStatsUnknownUserNames` 逐个递增到 **9** |

所以 `local` 那条**不是冗余**：INFORM 形态的权威引擎是接收方，走的是它；
`device` 那条是 TRAP 形态唯一能用的。**两条都要，且判据是两条的本地化密钥不同**
（同 engineID 时两条会落同一行、后一条覆盖前一条，不会报错）。

## 为什么这里**没有** timeline 预热 / 保活

2026-11-06 12:20 曾按「USM timeline 从未建立」写成规格，13:5x 被真机重放推翻：
`processIncomingMsg` 的 3.2.6 会在 3.2.7 之前**无条件**用报文自带的 `boots/time`
写 `__timeline`，所以合法报文永远走不到那个 `raise`。**加预热只是多一个常驻定时任务。**
`test_trap_receive_path.py::test_accepted_without_any_prewarm` 盯着这条，别再加回来。

## 判据为什么抽成 `plan_registrations()` 纯函数

「少注册一条不报错」这个形状**只能在调用之前判断**：真正漏了，观测上只是那台
静默 0 条。所以把「该注册哪些」抽成纯函数，跳过原因逐条可数
（`missing_engine_id` / `bad_engine_id` / `not_v3` …），
`trap_stats` 把它们下发到 `/api/v1/trap/stats`，现场才有第一眼读数。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from pysnmp.entity import config
from pysnmp.proto import rfc1902

log = logging.getLogger(__name__)

#: 档案里的协议名 → PySNMP 的 `config` 服务 ID。
#:
#: **只收 V7 §7.6.9 交集里的值**（auth 只 MD5/SHA，priv 只 DES/3DES/AES-128/192/256）。
#: `config` 里还有 SHA224/256/384/512 与 Blumenthal 变体，**PySNMP 支持 ≠ 华为支持**，
#: 与 §7.6.9 同一条规矩：不在交集里的一律当配置错误跳过，不猜。
AUTH_PROTOCOLS = {
    "MD5": config.USM_AUTH_HMAC96_MD5,
    "SHA": config.USM_AUTH_HMAC96_SHA,
}
PRIV_PROTOCOLS = {
    "DES": config.USM_PRIV_CBC56_DES,
    "3DES": config.USM_PRIV_CBC168_3DES,
    "AES-128": config.USM_PRIV_CFB128_AES,
    "AES-192": config.USM_PRIV_CFB192_AES,
    "AES-256": config.USM_PRIV_CFB256_AES,
}

#: 注册的两条各是什么。**这两个词会出现在观测接口里**，别改成语义更模糊的名字。
SCOPE_LOCAL = "local"      # 接收端自己的 engineID（INFORM 形态的权威引擎）
SCOPE_DEVICE = "device"    # 设备自己的 engineID（TRAP 形态的权威引擎）

#: 跳过原因。**每一个都是「这台收不到 trap」的一种具体原因**，
#: 不允许合并成一句 `invalid`——合并等于把「没配 engineID」与「协议填错」混成一件事。
SKIP_NOT_V3 = "not_v3"
SKIP_MISSING_USER = "missing_user"
SKIP_MISSING_AUTH_KEY = "missing_auth_key"
SKIP_MISSING_ENGINE_ID = "missing_engine_id"
SKIP_BAD_ENGINE_ID = "bad_engine_id"
SKIP_UNSUPPORTED_AUTH = "unsupported_auth_protocol"
SKIP_UNSUPPORTED_PRIV = "unsupported_priv_protocol"
SKIP_PRIV_WITHOUT_AUTH = "priv_without_auth"
SKIP_DUPLICATE_ENGINE_ID = "duplicate_engine_id"


@dataclass(frozen=True)
class Registration:
    """一条待写入 `usmUser` 的记录。`engine_id_hex is None` 表示本地那条。"""

    scope: str
    user: str
    auth_protocol: int
    auth_key: str
    priv_protocol: int | None
    priv_key: str | None
    engine_id_hex: str | None = None
    switch_id: int | None = None

    @property
    def is_local(self) -> bool:
        return self.engine_id_hex is None


@dataclass(frozen=True)
class Skip:
    """一台设备**不会**被注册（因此它发出的 trap 一定收不到）。"""

    switch_id: int | None
    reason: str
    detail: str = ""


@dataclass
class RegisterResult:
    registered: int = 0
    failed: list[tuple[Registration, str]] = field(default_factory=list)

    @property
    def failed_count(self) -> int:
        return len(self.failed)


def _field(row, name, default=None):
    """兼容 dict 与 ORM 行：单测传 dict，生产传 `Switch`。"""
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def normalize_engine_id(raw: str | None) -> str | None:
    """把 `local-engineid` 的原文规范成**大写、无分隔、偶数长度**的十六进制串。

    现场可能拿到 `8000DDED...`、`0x8000DDED...`、`80:00:dd:ed:...` 三种写法
    （`display` 输出与人工抄录各一种），**解析不出来就返回 `None` 并让这台 skip**——
    绝不能「猜一个」：猜错的形状是接收端静默收不到，而设备侧完全正常。

    为什么不在这里转 `OctetString`：转换会抛 `ValueError`，而本函数要在
    注册之前、在「计划」阶段就给出可数的跳过原因。转换放在 `register_all`。
    """
    if not raw:
        return None
    text = str(raw).strip()
    if text[:2].lower() == "0x":
        text = text[2:]
    # 分隔符（冒号/空格/连字符/点）在抄录里都出现过；`.27` 实测是无分隔。
    text = "".join(ch for ch in text if ch not in " :.-")
    if not text or len(text) % 2:
        return None
    try:
        bytes.fromhex(text)
    except ValueError:
        return None
    return text.upper()


def _same_credential(a: Registration, b: Registration) -> bool:
    return (
        a.user == b.user
        and a.auth_protocol == b.auth_protocol
        and a.auth_key == b.auth_key
        and a.priv_protocol == b.priv_protocol
        and a.priv_key == b.priv_key
    )


def plan_registrations(rows) -> tuple[list[Registration], list[Skip]]:
    """算出该往 `usmUser` 里写哪些行。**纯函数**：不连设备、不读库、不碰 MIB。

    `rows` 的每一项是一个 dict 或 `Switch` 行，字段：
    `switch_id` / `snmp_version` / `snmp_v3_user` / `snmp_auth_protocol` /
    `auth_key`（**明文**，调用方已解密）/ `snmp_priv_protocol` / `priv_key` /
    `snmp_engine_id`。

    返回 `(registrations, skips)`。顺序有语义：**本地那条在前**，设备逐台在后，
    这样「两台设备用了同一组口令」时本地那条只注册一次。
    """
    registrations: list[Registration] = []
    skips: list[Skip] = []
    seen_local: list[Registration] = []
    seen_engine: dict[str, Registration] = {}

    for row in rows:
        switch_id = _field(row, "switch_id", _field(row, "id"))
        version = (_field(row, "snmp_version") or "").strip().lower()
        if version != "v3":
            # v2c 收 trap 也能收，但那是另一条路（community 不是 USM），
            # 本期不做：`usmUser` 表里没有可注册的东西，**不能假装注册了**。
            skips.append(Skip(switch_id, SKIP_NOT_V3, f"version={version or '空'}"))
            continue

        user = (_field(row, "snmp_v3_user") or "").strip()
        if not user:
            skips.append(Skip(switch_id, SKIP_MISSING_USER))
            continue

        auth_key = _field(row, "auth_key") or ""
        auth_name = (_field(row, "snmp_auth_protocol") or "").strip().upper()
        if not auth_key or not auth_name:
            skips.append(Skip(switch_id, SKIP_MISSING_AUTH_KEY))
            continue
        auth_protocol = AUTH_PROTOCOLS.get(auth_name)
        if auth_protocol is None:
            skips.append(Skip(switch_id, SKIP_UNSUPPORTED_AUTH, auth_name))
            continue

        priv_name = (_field(row, "snmp_priv_protocol") or "").strip().upper()
        priv_key = _field(row, "priv_key") or ""
        priv_protocol = None
        if priv_name or priv_key:
            # USM 规定 priv 必须与 auth 同时存在，这里 auth 一定有值；
            # 但「填了 priv 却没给 key」是数据缺陷，要单独计数而不是静默降级成 authNoPriv
            # ——降级之后设备发的 authPriv trap 会 `DecryptionErrors` 递增，更难查。
            if not priv_name or not priv_key:
                skips.append(Skip(switch_id, SKIP_UNSUPPORTED_PRIV,
                                  f"protocol={priv_name or '空'} key={'有' if priv_key else '空'}"))
                continue
            priv_protocol = PRIV_PROTOCOLS.get(priv_name)
            if priv_protocol is None:
                skips.append(Skip(switch_id, SKIP_UNSUPPORTED_PRIV, priv_name))
                continue

        # ① 本地那条：同一组 (user, 协议, 口令) 只需要一行。
        local = Registration(SCOPE_LOCAL, user, auth_protocol, auth_key,
                             priv_protocol, priv_key or None)
        if not any(_same_credential(local, seen) for seen in seen_local):
            seen_local.append(local)
            registrations.append(local)
        else:
            # 重复的本地条目是**正常的**（77 台共用一份档案），不算 skip、不计数。
            pass

        # ② 设备那条：**这一条才是 TRAP 形态的承重件**。
        engine_hex = normalize_engine_id(_field(row, "snmp_engine_id"))
        if engine_hex is None:
            raw = _field(row, "snmp_engine_id")
            skips.append(Skip(switch_id,
                               SKIP_MISSING_ENGINE_ID if not raw else SKIP_BAD_ENGINE_ID,
                               str(raw or "")))
            continue
        device = Registration(SCOPE_DEVICE, user, auth_protocol, auth_key,
                              priv_protocol, priv_key or None,
                              engine_id_hex=engine_hex, switch_id=switch_id)
        previous = seen_engine.get(engine_hex)
        if previous is not None and _same_credential(previous, device):
            # 两台设备报了同一个 engineID + 同一组口令：`usmUser` 索引相同，
            # 第二条会覆盖第一条（不报错）。**设备重建/克隆的典型症状**，
            # 记下来才有得查——否则「A 能收、B 不能收」永远解释不了。
            skips.append(Skip(switch_id, SKIP_DUPLICATE_ENGINE_ID,
                              f"{engine_hex}（与 switch {previous.switch_id} 相同）"))
            continue
        seen_engine[engine_hex] = device
        registrations.append(device)

    return registrations, skips


def register_all(snmp_engine, registrations) -> RegisterResult:
    """把计划写进 `usmUser`。

    **单条失败不许中断其余**：漏注册一台的代价是「那台静默 0 条」，
    而抛异常中断的代价是「全部 0 条」——后者更糟，所以这里逐条捕获并返回 `failed`。
    调用方（listener）必须把 `failed` 记进日志与计数，**不许只看返回值不处理**。
    """
    result = RegisterResult()
    for registration in registrations:
        kwargs = {}
        if registration.engine_id_hex:
            try:
                kwargs["securityEngineId"] = rfc1902.OctetString(
                    hexValue=registration.engine_id_hex)
            except (ValueError, TypeError) as exc:
                result.failed.append((registration, f"{type(exc).__name__}: {exc}"))
                continue
        try:
            config.add_v3_user(
                snmp_engine,
                registration.user,
                registration.auth_protocol,
                registration.auth_key,
                registration.priv_protocol,
                registration.priv_key,
                **kwargs,
            )
        except Exception as exc:  # noqa: BLE001 —— 一条坏行不能拖垮整个 listener
            result.failed.append((registration, f"{type(exc).__name__}: {exc}"))
            continue
        result.registered += 1
    return result


def snmp_credential(switch, profile, keys) -> dict:
    """把「设备覆盖列 + 档案」合成一份**明文**凭据（只读，不写库）。

    覆盖列优先：`switches.*_encrypted` 是解析快照（V7 §7.6.3），
    有值就以它为准，没有才回落到档案。与采集侧 `credential_for_switch` 同一口径；
    **两边口径必须一致**，否则会出现「采集用 A 口令成功、接收端用 B 口令收不到」。

    任何一步解密失败都**不放行半个凭据**：返回的 dict 里对应键为 `None`，
    由 `plan_registrations` 记成具体 skip 原因。
    """
    from netpulse.crypto import decrypt

    def pick(field_name):
        stored = _field(switch, f"{field_name}_encrypted")
        if stored:
            return decrypt(keys, stored)
        return _field(profile, field_name) if profile is not None else None

    return {
        "switch_id": _field(switch, "id"),
        "snmp_version": _field(switch, "snmp_version") or _field(profile, "snmp_version"),
        "snmp_v3_user": _field(switch, "snmp_v3_user") or _field(profile, "snmp_v3_user"),
        "snmp_auth_protocol": _field(switch, "snmp_auth_protocol")
        or _field(profile, "snmp_auth_protocol"),
        "auth_key": pick("snmp_auth_key"),
        "snmp_priv_protocol": _field(switch, "snmp_priv_protocol")
        or _field(profile, "snmp_priv_protocol"),
        "priv_key": pick("snmp_priv_key"),
        "snmp_engine_id": _field(switch, "snmp_engine_id"),
    }


def describe(registrations, skips) -> dict:
    """观测接口与日志用的一行摘要。**分 scope 数、按原因数**，不合并。"""
    by_scope = {SCOPE_LOCAL: 0, SCOPE_DEVICE: 0}
    for registration in registrations:
        by_scope[registration.scope] = by_scope.get(registration.scope, 0) + 1
    by_reason: dict[str, int] = {}
    for skip in skips:
        by_reason[skip.reason] = by_reason.get(skip.reason, 0) + 1
    return {
        "registered": dict(by_scope),
        "skipped": by_reason,
        # 「有多少台配不出设备那条」是现场第一眼要看的数：它等于「有多少台
        # 即使开了 trap 也一定收不到」，而 `usmStatsUnknownUserNames` 是它的**事后**表现。
        "devices_without_engine_id": by_reason.get(SKIP_MISSING_ENGINE_ID, 0)
        + by_reason.get(SKIP_BAD_ENGINE_ID, 0),
    }
