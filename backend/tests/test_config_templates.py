"""配置模板库（`config_templates`，§30.6 双层）检验；表号口径已弃用。

钉死的重点：
- 双层分工——字典是证据底账不动，表是可下发模板；种子只造「形态」不造「值」。
- 幂等与安全：manual 行绝不覆盖、异源冲突不动行、同源重导=修正。
- 能力页修复参考**查表优先**：trap 全件命中才用表（partial-hit 会漏件），
  非 trap 有 enabled 行即用；查不到回退 §30.5 字典/同固件备份。
- 证据纪律不因「可维护」豁免：导入行 write_verified 恒 0、hazard_note 随行。
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402

from netpulse import config_templates as ct
from netpulse import switch_capability as sc
from netpulse.models import Base, ConfigTemplate

_NOW = datetime(2026, 11, 8, 6, 0, 0)

_OK_CONFIG = "\n".join([
    "clock timezone Beijing,Chongqing,Hongkon,Urumqi add 08:00:00",
    "ntp-service unicast-server 192.127.8.2",
    "info-center loghost 192.127.6.3",
])
_BAD_TZ_CONFIG = _OK_CONFIG.replace("add 08:00:00", "minus 05:00:00")

_R010 = "V200R010C00SPC600"


class HarvestTests(unittest.TestCase):
    def test_dictionary_rows_cover_trap_family(self):
        rows = ct.dictionary_rows()
        firmwares = {r.firmware_version for r in rows}
        self.assertEqual(len(firmwares), 13)
        self.assertEqual(len(rows), 13 * 4)      # 4 键 × 13 固件
        for row in rows:
            self.assertEqual(row.capability_code, "trap_send")
            self.assertEqual(row.source, ct.SOURCE_DICTIONARY)
            self.assertEqual(row.evidence_level, "live_probe")
            self.assertTrue(row.hazard_note)      # 撤销残留警示必须随行
        by_key = {r.item_key: r for r in rows
                  if r.firmware_version == _R010}
        self.assertIn("NAC_IP", by_key["target_host"].placeholders)
        self.assertTrue(by_key["target_host"].undo_command)

    def test_link_traps_undo_key_is_not_prefixed_with_enable(self):
        """§30.26：字典里是 `undo_link_traps`，item_key 是 `enable_link_traps`。

        原来按 `undo_` + item_key 拼接取不到值 ⇒ 13 个固件的 feature 模板行
        `undo_command` 全为 None，与字典路径给出的同一条修复参考自相矛盾。
        """
        from netpulse import firmware_profiles as fp

        rows = ct.dictionary_rows()
        links = [r for r in rows if r.item_key == "enable_link_traps"]
        self.assertTrue(links)
        for row in links:
            with self.subTest(firmware=row.firmware_version):
                self.assertTrue(row.undo_command)
                self.assertEqual(
                    row.undo_command,
                    fp.all_profiles()[row.firmware_version].drafts()["commands"]["undo_link_traps"])
                self.assertIn("撤销", row.hazard_note)

    def test_template_undo_matches_the_pack_command_for_every_firmware(self):
        """§30.28：模板库（能力页）与票据给的是**同一个**撤销骨架，不许再漂移。

        占位符替换成同一组地址/用户名后，逐固件与产品命令出口全等；
        `V100R006C05` 是短形态、其余 12 个长形态，这条对拍同时钉住两者。
        """
        from netpulse import config_pack as cp

        addr, user = "192.127.32.11", "u1"
        targets = {row.firmware_version: row for row in ct.dictionary_rows()
                   if row.item_key == "target_host"}
        self.assertEqual(len(targets), 13)
        for fw, row in targets.items():
            with self.subTest(firmware=fw):
                expected = (row.undo_command
                            .replace("<NAC_IP>", addr)
                            .replace("<USER>", user))
                self.assertEqual(
                    cp.TRAP_TARGET.undo_commands(addr, user, fw), [expected])

    def test_peer_rows_dedupe_per_firmware_and_parameterize(self):
        pairs = [
            (_R010, "A", _OK_CONFIG),
            (_R010, "B", _OK_CONFIG),              # 同固件第二台：不重复落行
            (_R010, "C", _BAD_TZ_CONFIG),          # 时区残缺样本：不进样本池
        ]
        rows = ct.peer_rows(pairs)
        keys = [(r.firmware_version, r.capability_code) for r in rows]
        self.assertEqual(len(keys), len(set(keys)))
        by_code = {r.capability_code: r for r in rows}
        self.assertEqual(by_code["syslog_center"].command,
                         "info-center loghost <IP>")
        self.assertEqual(by_code["ntp_server"].command,
                         "ntp-service unicast-server <IP>")
        self.assertEqual(by_code["clock_timezone"].command,
                         "clock timezone <NAME> add 08:00:00")
        self.assertIn("A", by_code["syslog_center"].source_detail)
        self.assertEqual(by_code["syslog_center"].evidence_level, "backup_only")


class ApplySeedTests(unittest.TestCase):
    def setUp(self):
        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(self.engine)

    def _rows(self):
        return [
            ct.TemplateRow(_R010, "ntp_server", "ntp_server",
                           "ntp-service unicast-server <IP>", None, "IP",
                           "backup_only", ct.SOURCE_PEER, "来自 A", "h1"),
            ct.TemplateRow(_R010, "trap_send", "notify_view",
                           "<GROUP_LINE> notify-view <VIEW>",
                           "<ORIGINAL_GROUP_LINE>", "GROUP_LINE,VIEW",
                           "live_probe", ct.SOURCE_DICTIONARY, "字典", "h2"),
        ]

    def _seeded(self):
        from sqlalchemy.orm import Session

        with Session(self.engine) as session:
            return ct.apply_seed(session, self._rows())

    def test_insert_then_idempotent(self):
        counts = self._seeded()
        self.assertEqual(counts["inserted"], 2)
        counts = self._seeded()
        self.assertEqual((counts["inserted"], counts["unchanged"]), (0, 2))

    def test_same_source_update_and_manual_never_overwritten(self):
        from sqlalchemy.orm import Session

        self._seeded()
        revised = [ct.TemplateRow(
            _R010, "ntp_server", "ntp_server",
            "ntp-service unicast-server <NTP_IP>", None, "NTP_IP",
            "backup_only", ct.SOURCE_PEER, "来自 B（修正）", "h1+")]
        with Session(self.engine) as session:
            counts = ct.apply_seed(session, revised)
        self.assertEqual(counts["updated"], 1)       # 同源内容变 → 修正
        with Session(self.engine) as session:
            ntp = session.query(ConfigTemplate).filter_by(
                item_key="ntp_server").one()
            self.assertEqual(ntp.command, "ntp-service unicast-server <NTP_IP>")
            self.assertFalse(ntp.write_verified)      # 修正后仍归零
        # manual 行（新键）先落库；后续同键导入（字典/同固件）都不许打回去。
        manual = [ct.TemplateRow(
            _R010, "clock_timezone", "timezone",
            "人工核对的形态", None, None,
            "manual", ct.SOURCE_MANUAL, "现场实测", "现场警示")]
        with Session(self.engine) as session:
            counts = ct.apply_seed(session, manual)
        self.assertEqual(counts["inserted"], 1)
        peer_again = [ct.TemplateRow(
            _R010, "clock_timezone", "timezone",
            "clock timezone <NAME> add 08:00:00", None, "NAME",
            "backup_only", ct.SOURCE_PEER, "来自 A", "h")]
        with Session(self.engine) as session:
            counts = ct.apply_seed(session, peer_again)
        self.assertEqual(counts["manual_kept"], 1)
        with Session(self.engine) as session:
            tz = session.query(ConfigTemplate).filter_by(
                item_key="timezone").one()
            self.assertEqual(tz.command, "人工核对的形态")

    def test_cross_source_conflict_counted_not_applied(self):
        from sqlalchemy.orm import Session

        self._seeded()
        conflicting = [ct.TemplateRow(
            _R010, "ntp_server", "ntp_server",
            "别的来源形态", None, None,
            "backup_only", ct.SOURCE_DICTIONARY, "字典", "h")]
        with Session(self.engine) as session:
            counts = ct.apply_seed(session, conflicting)
        self.assertEqual(counts["conflicts"], 1)
        with Session(self.engine) as session:
            ntp = session.query(ConfigTemplate).filter_by(
                item_key="ntp_server").one()
            self.assertEqual(ntp.command, "ntp-service unicast-server <IP>")

    def test_seed_full_run_counts(self):
        from sqlalchemy.orm import Session

        with Session(self.engine) as session:
            # harvest_from_db 在空库上没有备份 → 只有字典一路。
            counts = ct.seed(session)
        self.assertEqual(counts["inserted"], 52)
        self.assertEqual(counts["dictionary"], 52)


class RemediationFromTemplatesTests(unittest.TestCase):
    def _index(self):
        return {(_R010, "trap_send"): [
            {"item_key": "notify_view", "command": "<G> notify-view <V>",
             "undo_command": "undo it", "evidence_level": "live_probe",
             "write_verified": False, "source_detail": "字典",
             "hazard_note": "残留警示"},
            {"item_key": "enable_link_traps",
             "command": "snmp-agent trap enable feature-name IFNET",
             "undo_command": "undo snmp-agent trap enable feature-name IFNET",
             "evidence_level": "live_probe", "write_verified": False,
             "source_detail": "字典", "hazard_note": "残留警示"},
            {"item_key": "target_host",
             "command": "snmp-agent target-host trap address udp-domain <NAC_IP>",
             "undo_command": None, "evidence_level": "live_probe",
             "write_verified": False, "source_detail": "字典",
             "hazard_note": "残留警示"},
        ]}

    def test_trap_all_pieces_hit_uses_table(self):
        rem = sc.remediation_from_templates(
            "trap_send", _R010,
            ["notify-view", "IFNET 开关", "target-host 未指向 NetPulse（现为 x）"],
            self._index())
        self.assertIsNotNone(rem)
        self.assertEqual(rem["source"], "config_templates")
        self.assertFalse(rem["executable"])
        self.assertTrue(rem["verification_pending"])   # write_verified 全 0
        self.assertEqual({i["missing"] for i in rem["items"]},
                         {"notify-view", "IFNET 开关",
                          "target-host 未指向 NetPulse（现为 x）"})
        self.assertTrue(all(i["hazard"] for i in rem["items"]))

    def test_trap_partial_hit_falls_back(self):
        self.assertIsNone(sc.remediation_from_templates(
            "trap_send", _R010, ["notify-view", "IFNET 开关", "全局开关在 disable"],
            self._index()))                             # 表里没有 global_trap_enable

    def test_non_trap_uses_any_enabled_row(self):
        index = {(_R010, "ntp_server"): [{
            "item_key": "ntp_server", "command": "ntp-service unicast-server <IP>",
            "undo_command": None, "evidence_level": "backup_only",
            "write_verified": False, "source_detail": "来自 A",
            "hazard_note": "h"}]}
        rem = sc.remediation_from_templates("ntp_server", _R010, None, index)
        self.assertEqual(rem["source"], "config_templates")
        self.assertEqual(rem["items"][0]["missing"], "NTP 服务器")

    def test_unknown_firmware_returns_none(self):
        self.assertIsNone(sc.remediation_from_templates(
            "trap_send", "V999", ["notify-view"], self._index()))


class EndpointTests(unittest.TestCase):
    """/config-templates 与能力页查表优先。"""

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
            path = getattr(route, "path", "")
            if path.startswith("/api/v1/switch-capabilities") or \
                    path.startswith("/api/v1/config-templates"):
                probe.router.routes.append(route)
        return probe

    def _seed(self, engine):
        from sqlalchemy.orm import Session as OrmSession

        from netpulse.models import ConfigBackup, Switch

        from netpulse.db import utcnow

        with OrmSession(engine) as session:
            sw = Switch(name="4#3F_ICN", ip_address="192.127.241.26",
                        firmware_version=_R010, last_collect_time=utcnow())
            session.add(sw)
            session.flush()
            session.add(ConfigBackup(switch_id=sw.id,
                                     # 故意不含 ntp 行：让 ntp_server 判 none，
                                     # 才会走到修复参考的查表路径。
                                     content=_OK_CONFIG.replace(
                                         "ntp-service unicast-server 192.127.8.2\n", ""),
                                     created_at=utcnow()))
            session.add(ConfigTemplate(
                firmware_version=_R010, capability_code="ntp_server",
                item_key="ntp_server", command="ntp-service unicast-server <IP>",
                evidence_level="backup_only", write_verified=False,
                source=ct.SOURCE_PEER, source_detail="来自 A",
                hazard_note="h", enabled=True, created_by=ct.SYSTEM))
            session.commit()
            return sw.id

    def setUp(self):
        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.switch_id = self._seed(self.engine)

    def tearDown(self):
        self.engine.dispose()

    def _get(self, app, path, query=b""):
        import json as _json

        from netpulse import httpapi_protected

        with mock.patch.object(httpapi_protected, "user_from_session",
                               return_value=mock.Mock(username="alice")):
            status, _, body = call(app, method="GET", path=path, query=query,
                                   headers={"authorization": "Bearer t"})
        return status, _json.loads(body)

    def test_config_templates_endpoint_filters(self):
        app = self._app(self.engine)
        status, body = self._get(app, "/api/v1/config-templates")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["total"], 1)
        row = body["data"]["rows"][0]
        self.assertEqual(row["capability_code"], "ntp_server")
        self.assertFalse(row["write_verified"])
        status, body = self._get(
            app, "/api/v1/config-templates",
            query=b"capability_code=trap_send")
        self.assertEqual(body["data"]["total"], 0)

    def test_capabilities_remediation_prefers_table(self):
        app = self._app(self.engine)
        status, body = self._get(app, "/api/v1/switch-capabilities")
        self.assertEqual(status, 200)
        row = body["data"]["rows"][0]
        # ntp_server 在模板表有行 → 修复参考来自模板库（不再走同固件备份）。
        rem = row["capabilities"]["ntp_server"]["remediation"]
        self.assertEqual(rem["source"], "config_templates")
        self.assertEqual(rem["items"][0]["command"],
                         "ntp-service unicast-server <IP>")
        # trap 没有模板行 → 回退字典（R010 已建档）。
        trap_rem = row["capabilities"]["trap_send"]["remediation"]
        self.assertEqual(trap_rem["source"], "firmware_dictionary")
        self.assertTrue(trap_rem["profiled"])


if __name__ == "__main__":
    unittest.main()
