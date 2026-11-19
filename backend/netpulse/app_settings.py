"""网页可改的运维参数（2026-11-09，V7 §30.14）。

**真相来源是文件 `backend/.runtime/app_settings.json`，不新增表**：V7 §7.2
的表清单纪律与 `collect_replicas.json`（副本数 / 周期）是同一条——运行参数
不进表。该文件由 API 进程写、API 进程读，目录 `backend/.runtime/` 属主就是
服务账号，不需要动 `/etc/netpulse.env`（受管环境里 `/etc` 不可写）。

优先级：**网页设置 > 环境变量 `TRAP_RECEIVE_ADDRESS` > 未配置**。
env 保留为部署时的兜底/初始值，但**不再需要改它换地址**：网页改完下一次
请求立刻生效，不用重启 API。两者都在且不一致时 `state()["env_conflict"]`
为真，界面必须写明「生效的是网页设置」——否则运维改了 env 却看不到变化，
会去查一个根本没坏的地方。

**回落必须可见**（与 `stores.py` 同一条纪律）：文件读不了、JSON 坏、或里面
的值不是合法 IPv4，都不悄悄用 env 顶上，而是忽略该来源并在 `warning` 里
标出来；能力端点把 warning 透给页面。静默回落会让「地址已配」与「配了但
没生效」长得一模一样。

写入是原子替换（同目录临时文件 + `os.replace`），避免进程读到半截 JSON；
进程内用锁串行化，跨进程场景当前没有（单 API 实例），文档里写明这一边界。
"""
from __future__ import annotations

import ipaddress
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

#: 环境变量名。**唯一定义处**；`switch_capability.RECEIVE_ADDRESS_ENV`
#: 引用它，避免两处字符串漂移。
ENV_KEY = "TRAP_RECEIVE_ADDRESS"

#: 配置文件路径。测试用 `patch.object(app_settings, "SETTINGS_PATH", tmp)` 隔离。
ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = ROOT / "backend" / ".runtime" / "app_settings.json"

KEY = "trap_receive_address"

SOURCE_WEB = "web"
SOURCE_ENV = "env"
SOURCE_UNSET = "unset"

WARN_STORED_INVALID = "stored_invalid"
WARN_ENV_INVALID = "env_invalid"
WARN_UNREADABLE = "unreadable"
WARN_CORRUPT = "corrupt"

_LOCK = threading.RLock()
#: path -> ((mtime_ns, size), payload, warning)。能力端点 77 台逐台判据时
#: 每次读同一份文件，stat 命中就直接用缓存，不重复解析 JSON。
_CACHE: dict[str, tuple[tuple[int, int], dict, str | None]] = {}


def normalize_address(raw: object) -> str:
    """规范化一个接收端 IPv4；不合法抛 `ValueError("receive_address")`。

    比 `config_pack.validate_target()` 多挡掉的只有「明显不可能是接收端」
    的几类：未指定 / 回环 / 多播 / 受限广播。**凡是这里收下的值一定也能过
    下发闸门的 `validate_target()`**，不会出现「网页存下了、下发却报
    target_address」。反过来闸门比这里宽，是历史行为，本期不放宽也不收紧。
    """
    if not isinstance(raw, str):
        raise ValueError("receive_address")
    text = raw.strip()
    if not text or len(text) > 64:
        raise ValueError("receive_address")
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError as exc:
        raise ValueError("receive_address") from exc
    if parsed.version != 4 or (parsed.is_unspecified or parsed.is_loopback
                               or parsed.is_multicast or parsed.is_reserved):
        raise ValueError("receive_address")
    return str(parsed)


def _env_address() -> tuple[str | None, str | None]:
    """`(合法 env 值, warning)`。env 空 = 未配置，不是错误。"""
    raw = (os.environ.get(ENV_KEY) or "").strip()
    if not raw:
        return None, None
    try:
        return normalize_address(raw), None
    except ValueError:
        return None, WARN_ENV_INVALID


def _read_payload(path: Path) -> tuple[dict, str | None]:
    """读文件。`(payload, warning)`；任何坏形状都回落到空字典但留下痕迹。"""
    try:
        stat = path.stat()
    except FileNotFoundError:
        signature = (-1, -1)
    except OSError:
        _CACHE.pop(str(path), None)
        return {}, WARN_UNREADABLE
    else:
        signature = (stat.st_mtime_ns, stat.st_size)

    key = str(path)
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1], cached[2]

    try:
        raw = path.read_text(encoding="utf-8")
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise ValueError("settings root is not an object")
        warning = None
    except FileNotFoundError:
        payload, warning = {}, None
    except (OSError, UnicodeError):
        payload, warning = {}, WARN_UNREADABLE
    except (ValueError, TypeError):
        payload, warning = {}, WARN_CORRUPT
    _CACHE[key] = (signature, payload, warning)
    return payload, warning


def _write_payload(path: Path, payload: dict) -> None:
    """原子替换：同目录临时文件 → fsync → os.replace。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)
    _CACHE.pop(str(path), None)


def _entry(payload: dict) -> dict:
    value = payload.get(KEY)
    return value if isinstance(value, dict) else {}


def state(path: Path | None = None) -> dict:
    """当前生效值与**它是哪来的**。纯读，不抛异常，不写文件。

    `address` 是判据（trap「具备」的指向）与下发预填唯一该用的值；
    `stored_address` / `env_address` 是给运维看的两个来源原值。
    """
    target = Path(path or SETTINGS_PATH)
    with _LOCK:
        payload, warning = _read_payload(target)
    entry = _entry(payload)
    stored_raw = entry.get("value")
    stored = None
    if stored_raw is not None:
        try:
            stored = normalize_address(stored_raw)
        except ValueError:
            warning = warning or WARN_STORED_INVALID

    env, env_warning = _env_address()
    # 两处来源同时异常时不能吞掉后者（§30.27）：按去重顺序拼起来。
    warnings = [code for code in (warning, env_warning) if code]
    warning = ";".join(dict.fromkeys(warnings)) or None

    if stored:
        address, source = stored, SOURCE_WEB
    elif env:
        address, source = env, SOURCE_ENV
    else:
        address, source = None, SOURCE_UNSET

    return {
        "address": address,
        "source": source,
        "stored_address": stored_raw if isinstance(stored_raw, str) else None,
        "env_address": env,
        "env_conflict": bool(stored and env and stored != env),
        "updated_at": entry.get("updated_at"),
        "updated_by": entry.get("updated_by"),
        "warning": warning,
        "env_key": ENV_KEY,
    }


def receive_address(path: Path | None = None) -> str | None:
    """判据用的有效地址（`switch_capability.receive_address()` 转调这里）。"""
    return state(path)["address"]


def _timestamp(now: datetime | None) -> str:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    # 跨线时间串唯一出口是 db.iso()（V7 §3240），这里不许另写一份格式化。
    from netpulse import db
    return db.iso(moment)


def save(raw: object, *, operator: str, now: datetime | None = None,
         path: Path | None = None) -> dict:
    """写入网页设置并返回**写入后**的 state。非法地址一律拒绝，不落盘。"""
    value = normalize_address(raw)
    target = Path(path or SETTINGS_PATH)
    with _LOCK:
        payload, _ = _read_payload(target)
        payload[KEY] = {
            "value": value,
            "updated_at": _timestamp(now),
            "updated_by": str(operator or "")[:150],
        }
        _write_payload(target, payload)
    return state(target)


def clear(*, operator: str, now: datetime | None = None,
          path: Path | None = None) -> dict:
    """清除网页设置（回落 env / 未配置），保留文件里其它键。

    清除写一条 `cleared_at` / `cleared_by`，让「从来没设过」与「设过又清了」
    分得开——否则文件里只剩空对象，运维看不出是不是有人动过。
    """
    target = Path(path or SETTINGS_PATH)
    with _LOCK:
        payload, _ = _read_payload(target)
        payload.pop(KEY, None)
        payload[KEY + "_last_clear"] = {
            "at": _timestamp(now),
            "by": str(operator or "")[:150],
        }
        _write_payload(target, payload)
    return state(target)
