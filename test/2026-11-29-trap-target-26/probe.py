"""`.26` trap-target 入册实测：新增 -> 独立读回 -> 撤销 -> 哈希回基线。

用法：cd backend && .venv/bin/python ../test/2026-11-29-trap-target-26/probe.py

只操作 `snmp-agent target-host`，不 save、不重启、不碰端口。
每个写命令单独一条 SSH；每次读回也换新会话，避免会话缓冲区错位。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse import config_pack as cp  # noqa: E402
from netpulse.cli_feedback import parse_cli_feedback  # noqa: E402
from netpulse.config_push import DeviceSession  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.host_lock import RedisHostLock, Renewer, redis_client  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.running_config import checksum_of  # noqa: E402

SWITCH_ID = 111
EXPECTED_NAME = "241.26|4#3F_ICN"
EXPECTED_FIRMWARE = "V200R010C00SPC600"
BASELINE_ADDRESS = "192.127.32.11"
TEST_ADDRESS = "192.127.32.20"
USER = "u1"


def open_device(switch, keys) -> DeviceSession:
    return DeviceSession(switch, keys, conn_timeout=30)


def snapshot(switch, keys) -> dict:
    dev = open_device(switch, keys)
    try:
        config = dev.read_config()
        display = dev.read_targets().strip()
    finally:
        dev.close()
    entries = cp.target_host_entries(config)
    return {
        "running_sha256": checksum_of(config),
        "targets": [
            {key: entry[key] for key in ("form", "address", "user", "version", "level")}
            for entry in entries
        ],
        "target_host_display": display,
    }


def send_one(switch, keys, command: str) -> dict:
    dev = open_device(switch, keys)
    try:
        echo = dev.send_config_line(command)
    finally:
        dev.close()
    feedback = parse_cli_feedback(echo)
    return {"command": command, "echo": echo, "errors": list(feedback.errors)}


def has_target(state: dict, address: str) -> bool:
    return any(
        item["form"] == "trap" and item["address"] == address
        and item["user"] == USER and item["version"] == "v3"
        and item["level"] == "privacy"
        for item in state["targets"]
    )


def main() -> int:
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            raise SystemExit("switch 111 not found")
        if switch.name != EXPECTED_NAME or switch.firmware_version != EXPECTED_FIRMWARE:
            raise SystemExit(
                f"identity mismatch: name={switch.name!r} firmware={switch.firmware_version!r}"
            )

    report = {
        "switch_id": SWITCH_ID,
        "name": switch.name,
        "firmware": switch.firmware_version,
        "baseline_address": BASELINE_ADDRESS,
        "test_address": TEST_ADDRESS,
        "saved": False,
        "steps": {},
        "passed": False,
    }
    lock = RedisHostLock(redis_client(), ttl_sec=180)
    if not lock.try_acquire(SWITCH_ID):
        raise SystemExit("per-host lock busy; no command sent")
    renewer = Renewer(lock, interval_sec=10)
    renewer.track(SWITCH_ID)
    renewer.start()

    def writable() -> bool:
        return not lock.renew_failed(SWITCH_ID)

    try:
        before = snapshot(switch, keys)
        report["steps"]["before"] = before
        if before["targets"] != [{
            "form": "trap", "address": BASELINE_ADDRESS, "user": USER,
            "version": "v3", "level": "privacy",
        }]:
            report["error"] = "baseline target-host is not the expected single entry"
            return 2

        forward = cp.commands(TEST_ADDRESS, USER)
        if not writable() or len(forward) != 1:
            raise RuntimeError("write guard failed before forward command")
        report["steps"]["forward"] = send_one(switch, keys, forward[0])
        after_add = snapshot(switch, keys)
        report["steps"]["after_add"] = after_add
        report["forward_readback_ok"] = (
            has_target(after_add, TEST_ADDRESS) and has_target(after_add, BASELINE_ADDRESS)
        )

        undo = cp.undo_commands(TEST_ADDRESS, USER, firmware=switch.firmware_version)
        if not writable() or len(undo) != 1:
            raise RuntimeError("write guard failed before undo command")
        report["steps"]["undo"] = send_one(switch, keys, undo[0])
        after_undo = snapshot(switch, keys)
        report["steps"]["after_undo"] = after_undo
        report["undo_removed_test_target"] = not has_target(after_undo, TEST_ADDRESS)
        report["baseline_target_retained"] = has_target(after_undo, BASELINE_ADDRESS)
        report["hash_restored"] = after_undo["running_sha256"] == before["running_sha256"]
        report["passed"] = all((
            not report["steps"]["forward"]["errors"],
            not report["steps"]["undo"]["errors"],
            report["forward_readback_ok"],
            report["undo_removed_test_target"],
            report["baseline_target_retained"],
            report["hash_restored"],
        ))
        return 0 if report["passed"] else 1
    finally:
        try:
            final = snapshot(switch, keys)
            report["steps"]["final"] = final
            if has_target(final, TEST_ADDRESS) and writable():
                undo = cp.undo_commands(TEST_ADDRESS, USER, firmware=switch.firmware_version)
                if len(undo) == 1:
                    report["steps"]["rescue_undo"] = send_one(switch, keys, undo[0])
                    report["steps"]["final_after_rescue"] = snapshot(switch, keys)
        finally:
            renewer.stop()
            lock.release(SWITCH_ID)
            output = Path(__file__).with_name("result.json")
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
