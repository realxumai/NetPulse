"""设备能力自检验（2026-11-08，§26）。

判据全部离线、纯文本；钉死的重点是**四态语义的边界**（2026-11-08 用户拍板）：
残缺 = 有部分命令但使能不完整（纯配置维度）；可下发 = 叠加角标（动作维度）；
trap 具备 = target-host 指向 NetPulse + notify-view 覆盖 + IFNET on。
"""
import unittest
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest import mock
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402

from netpulse import switch_capability as sc

_NOW = datetime(2026, 11, 8, 4, 0, 0)
_FRESH = _NOW - timedelta(hours=6)


def _cfg(*lines: str) -> str:
    return "\n".join(lines)


_26_CONFIG = _cfg(
    "snmp-agent sys-info version v3",
    "snmp-agent usm-user v3 u1 group nms01 authentication-mode sha2a-256 %^%dummy%^% privacy aes256 %^%dummy%^%",
    "snmp-agent group v3 nms01 privacy read-view HWview",
    "snmp-agent trap disable",
    "snmp-agent target-host trap address udp-domain 10.9.9.9 params securityname u1 v3 privacy",
    "clock timezone Beijing,Chongqing,Hongkon,Urumqi add 08:00:00",
    "ntp-service unicast-server 192.127.8.2",
    "info-center loghost 192.127.6.3",
)

_R010 = "V200R010C00SPC600"
_R024 = "V200R024C00SPC500"
_R023 = "V200R023C00SPC100"   # 不在任何 pack 白名单里


class TrapCapabilityTests(unittest.TestCase):
    def _env(self, address="192.127.32.11"):
        return patch.dict("os.environ", {"TRAP_RECEIVE_ADDRESS": address})

    def test_full_pieces_pointing_to_us_is_ok(self):
        config = _26_CONFIG.replace("snmp-agent trap disable", "snmp-agent trap enable") \
            .replace("10.9.9.9", "192.127.32.11") \
            .replace("privacy read-view HWview", "privacy read-view HWview notify-view HWview") \
            + "\nsnmp-agent mib-view included HWview 1.3.6.1" \
            + "\nsnmp-agent trap enable feature-name IFNET"
        with self._env():
            cap = sc.trap_capability(config, firmware=_R010)
        self.assertEqual(cap.state, sc.OK)
        self.assertFalse(cap.pushable)          # 具备的台不需要推
        self.assertTrue(cap.detail["receive_address_configured"])

    def test_partial_missing_notify_view_with_pushable_firmware(self):
        # .26 真实基线形态：有 usm/group/target-host，缺 notify-view + IFNET off。
        with self._env():
            cap = sc.trap_capability(_26_CONFIG, firmware=_R010)
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertTrue(cap.pushable)
        self.assertIn("notify-view", "、".join(cap.detail["missing"]))

    def test_partial_missing_notify_view_without_pushable_firmware(self):
        with self._env():
            cap = sc.trap_capability(_26_CONFIG, firmware=_R023)
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertFalse(cap.pushable)          # 残缺是配置维度，白名单只管角标

    def test_target_host_pointing_elsewhere_is_partial(self):
        config = _26_CONFIG.replace("snmp-agent trap disable", "snmp-agent trap enable") \
            + "\nsnmp-agent trap enable feature-name IFNET"
        with self._env(address="192.127.32.11"):
            cap = sc.trap_capability(config, firmware=_R024)
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertTrue(any("未指向 NetPulse" in m for m in cap.detail["missing"]))

    def test_receive_address_unset_degrades_with_honest_detail(self):
        with patch.dict("os.environ", {}, clear=True):
            cap = sc.trap_capability(_26_CONFIG, firmware=_R010)
        self.assertFalse(cap.detail["receive_address_configured"])
        # 未配置时降级为「配了即具备（指向未核）」，但不允许谎称指向已核。
        self.assertFalse(cap.detail["receive_address"] and
                         cap.state == sc.OK and
                         "未核" not in str(cap.detail))

    def test_no_snmp_at_all_is_none(self):
        with self._env():
            cap = sc.trap_capability("sysname foo\n#", firmware=_R010)
        self.assertEqual(cap.state, sc.NONE)
        self.assertTrue(cap.pushable)           # 无·可下发：三件全缺但固件可推

    def test_pushable_firmware_set_follows_pack_registry(self):
        # 白名单并集来自 PACKS，不许另抄口径。
        self.assertEqual(sc._TRAP_PUSHABLE_FW,
                         {fw for p in __import__("netpulse.config_pack", fromlist=["PACKS"]).PACKS.values()
                          for fw in p.tested_firmwares})
        with self._env():
            self.assertTrue(sc.trap_capability(_26_CONFIG, firmware=_R024).pushable)


class NonTrapCapabilityTests(unittest.TestCase):
    def test_syslog_ok_counts_ips_and_ignores_source_lines(self):
        cap = sc.syslog_capability(_26_CONFIG)
        self.assertEqual(cap.state, sc.OK)
        self.assertEqual(cap.detail["loghost_ips"], ["192.127.6.3"])

    def test_syslog_partial_when_only_source_line(self):
        cap = sc.syslog_capability("info-center loghost source Vlanif241")
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertTrue(cap.detail["source_line_only"])

    def test_syslog_none(self):
        self.assertEqual(sc.syslog_capability("sysname foo").state, sc.NONE)

    def test_timezone_ok_at_plus_eight(self):
        self.assertEqual(sc.timezone_capability(_26_CONFIG).state, sc.OK)

    def test_timezone_partial_at_other_offset(self):
        cap = sc.timezone_capability("clock timezone UTC minus 00:00:00")
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertIn("残缺", cap.summary)

    def test_timezone_none(self):
        self.assertEqual(sc.timezone_capability("sysname foo").state, sc.NONE)

    def test_ntp_ok(self):
        cap = sc.ntp_capability(_26_CONFIG)
        self.assertEqual(cap.state, sc.OK)
        self.assertEqual(cap.detail["ntp_servers"], ["192.127.8.2"])

    def test_ntp_partial_when_only_disable_lines(self):
        # 11-07 普查实测：1 台只有 `ntp-service ipv6 server disable` 一类行。
        cap = sc.ntp_capability("ntp-service ipv6 server disable")
        self.assertEqual(cap.state, sc.PARTIAL)

    def test_ntp_none(self):
        self.assertEqual(sc.ntp_capability("sysname foo").state, sc.NONE)


class JudgeTests(unittest.TestCase):
    def test_stale_backup_still_judges_but_flags(self):
        """2026-11-08 改：超龄备份照常判（全网备份可能普遍超龄，藏掉=页面没用），
        只把 stale 旗标交给调用方红显。无备份的行才整行 no_backup。"""
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=_NOW - timedelta(days=8), now=_NOW)
        self.assertTrue(judged["backup_stale"])
        self.assertEqual(judged["capabilities"]["ntp_server"].state, sc.OK)
        self.assertEqual(judged["capabilities"]["syslog_center"].state, sc.OK)

    def test_missing_backup_degrades_whole_row(self):
        judged = sc.judge(None, firmware=_R010, backup_at=None, now=_NOW)
        self.assertFalse(judged["backup_stale"])   # 没有 = 不叫超龄，是压根没有
        self.assertEqual(judged["capabilities"]["trap_send"].state, sc.NO_BACKUP)

    def test_fresh_backup_judges_normally(self):
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=_FRESH, now=_NOW)
        self.assertFalse(judged["backup_stale"])
        self.assertEqual(judged["capabilities"]["ntp_server"].state, sc.OK)
        self.assertEqual(judged["capabilities"]["syslog_center"].state, sc.OK)

    def test_capability_json_shape(self):
        cap = sc.trap_capability(_26_CONFIG, firmware=_R010)
        data = sc.capability_json(cap)
        self.assertEqual(set(data), {"code", "state", "pushable", "summary", "detail"})


if __name__ == "__main__":
    unittest.main()


class EndpointTests(unittest.TestCase):
    """端点层：路由在位、汇总口径正确、无备份的行降级。"""

    def _app(self, engine):
        from fastapi import FastAPI
        from fastapi.responses import JSONResponse

        from netpulse import httpapi_protected
        from netpulse.errors import ApiError

        probe = FastAPI()

        @probe.exception_handler(ApiError)
        async def on_api_error(_request, exc):
            return JSONResponse({"code": exc.status, "message": exc.message},
                                status_code=exc.status)

        for key, value in {"engine": engine, "keys": ["k"], "master_raw": b"raw",
                           "clock": lambda: datetime.now(timezone.utc),
                           "redis": None}.items():
            setattr(probe.state, key, value)
        for route in httpapi_protected.protected.routes:
            if getattr(route, "path", "").startswith("/api/v1/switch-capabilities"):
                probe.router.routes.append(route)
        return probe

    def _seed(self, engine):
        from sqlalchemy.orm import Session as OrmSession

        from netpulse.models import ConfigBackup, Switch

        from netpulse.db import utcnow
        with OrmSession(engine) as session:
            live = Switch(name="4#3F_ICN", ip_address="192.127.241.26",
                          firmware_version=_R010,
                          last_collect_time=utcnow())
            ghost = Switch(name="5#1F_ICN", ip_address="192.127.241.14",
                           firmware_version=_R010)
            session.add_all([live, ghost])
            session.flush()
            session.add(ConfigBackup(switch_id=live.id, content=_26_CONFIG,
                                     created_at=utcnow()))
            session.commit()
            return live.id, ghost.id

    def test_rows_summary_and_degradation(self):
        import json as _json

        from asgi_support import call  # noqa: E402
        from netpulse import httpapi_protected
        from netpulse.models import Base

        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        engine = self.engine
        app = self._app(engine)
        with mock.patch.object(httpapi_protected, "user_from_session",
                               return_value=mock.Mock(username="alice")):
            status, _, body = call(app, method="GET",
                                   path="/api/v1/switch-capabilities",
                                   headers={"authorization": "Bearer t"})
        self.assertEqual(status, 200)
        data = _json.loads(body)["data"]
        self.assertEqual(data["summary"]["total"], 2)
        self.assertEqual(data["summary"]["online"], 1)
        self.assertEqual(data["summary"]["stale_backup"], 1)
        by_id = {row["switch_id"]: row for row in data["rows"]}
        live_caps = by_id[self.live_id]["capabilities"]
        # .26 基线形态：残缺（缺 notify-view 等）、固件在白名单 → 可下发角标真
        self.assertEqual(live_caps["trap_send"]["state"], sc.PARTIAL)
        self.assertTrue(live_caps["trap_send"]["pushable"])
        self.assertEqual(live_caps["ntp_server"]["state"], sc.OK)
        ghost_caps = by_id[self.ghost_id]["capabilities"]
        self.assertEqual(ghost_caps["trap_send"]["state"], sc.NO_BACKUP)
        self.assertFalse(ghost_caps["trap_send"]["pushable"])
        self.assertFalse(by_id[self.ghost_id]["online"])

    def setUp(self):
        from netpulse.models import Base

        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.live_id, self.ghost_id = self._seed(self.engine)

    def tearDown(self):
        self.engine.dispose()
