"""CLI 回退取数与门槛。见 V7 §4.3 与计划 2-1。

**不连任何设备**：Netmiko 与凭证解析都被替换掉，只验「什么时候开 SSH、
开之前过不过固件门槛、连上以后发什么命令」。
"""

import unittest
from unittest.mock import patch

from netpulse.cli_mac import V600_BLOCKED
from netpulse.collect_round import FAILURE_TO_TERMINAL
from netpulse.collect_worker import cli_text_for, read_cli_mac_text
from netpulse.mac_probe import read_mac_text, strip_cli_banner
from netpulse.snmp_source import CollectionFailed

BANNER = """Info: The max number of VTY users is 5, and the number
      of current VTY users on line is 1.
      The current login time is 2026-10-20 08:00:00.
MAC Address    VLAN/VSI/BD   Learned-From        Type
--------------------------------------------------------------
aa:bb:cc:dd:ee:ff  321/-/-      GE0/0/5             dynamic
"""


class Switch:
    """只带采集路径读到的字段。"""

    def __init__(self, *, mac_source="cli", firmware="V200R022C00SPC500",
                 ip="192.0.2.10", ssh_port=22):
        self.mac_source = mac_source
        self.firmware_version = firmware
        self.ip_address = ip
        self.ssh_port = ssh_port


class FakeConnection:
    def __init__(self, raw):
        self.raw = raw
        self.commands = []
        self.disconnected = False

    def send_command(self, command, read_timeout=None):
        self.commands.append((command, read_timeout))
        return self.raw

    def disconnect(self):
        self.disconnected = True


class StripBannerTests(unittest.TestCase):
    def test_three_banner_lines_are_removed(self):
        text = strip_cli_banner(BANNER)
        self.assertNotIn("Info: The max number of VTY", text)
        self.assertNotIn("of current VTY users on line", text)
        self.assertNotIn("The current login time is", text)
        self.assertTrue(text.startswith("MAC Address"))

    def test_blank_output_stays_blank(self):
        self.assertEqual(strip_cli_banner(""), "")


class ReadMacTextTests(unittest.TestCase):
    def _credentials(self, **extra):
        base = {"ip_address": "192.0.2.10", "ssh_port": 22,
                "ssh_username": "u1", "ssh_password": "p1"}
        base.update(extra)
        return base

    def test_uses_netmiko_and_returns_stripped_text(self):
        conn = FakeConnection(BANNER)
        with patch("netmiko.ConnectHandler", return_value=conn) as handler:
            text = read_mac_text(self._credentials(), conn_timeout=7, read_timeout=41)
        kwargs = handler.call_args.kwargs
        self.assertEqual(kwargs["device_type"], "huawei_vrp")
        self.assertEqual(kwargs["host"], "192.0.2.10")
        self.assertEqual(kwargs["port"], 22)
        self.assertEqual(kwargs["conn_timeout"], 7)
        # 只读命令：**不许出现 configuration / system-view / save**
        self.assertEqual(conn.commands, [("display mac-address", 41)])
        self.assertTrue(conn.disconnected)
        self.assertNotIn("Info: The max number of VTY", text)

    def test_empty_output_is_parse_failure_not_empty_table(self):
        conn = FakeConnection("Info: The max number of VTY users is 5.\n")
        with patch("netmiko.ConnectHandler", return_value=conn):
            with self.assertRaises(CollectionFailed) as caught:
                read_mac_text(self._credentials())
        self.assertEqual(caught.exception.reason, "cli_parse")

    def test_connect_error_is_cli_connect(self):
        with patch("netmiko.ConnectHandler", side_effect=OSError("unreachable")):
            with self.assertRaises(CollectionFailed) as caught:
                read_mac_text(self._credentials())
        self.assertEqual(caught.exception.reason, "cli_connect")

    def test_missing_credentials_does_not_connect(self):
        with patch("netmiko.ConnectHandler", side_effect=AssertionError("不许连")):
            with self.assertRaises(CollectionFailed) as caught:
                read_mac_text(self._credentials(ssh_password=None))
        self.assertEqual(caught.exception.reason, "cli_connect")

    def test_cli_connect_counts_as_failure_not_drop(self):
        """连不上 = 采了但没成（`failure`）。**不能记成 drop**——drop 是「我们还不能采」。"""
        self.assertEqual(FAILURE_TO_TERMINAL["cli_connect"], "failure")


class GateTests(unittest.TestCase):
    def test_v600_and_empty_firmware_never_open_ssh(self):
        for firmware in (V600_BLOCKED, None, "", "V200R999C00SPC000"):
            with self.subTest(firmware=firmware):
                with patch("netmiko.ConnectHandler", side_effect=AssertionError("不许连")):
                    with self.assertRaises(Exception) as caught:
                        read_cli_mac_text(Switch(firmware=firmware), keys=None)
                self.assertEqual(type(caught.exception).__name__, "FetchNotReady")

    def test_gated_firmware_reads_with_resolved_credentials(self):
        with patch("netpulse.services._probe_credentials",
                   return_value={"ip_address": "192.0.2.10", "ssh_port": 22,
                                 "ssh_username": "u1", "ssh_password": "p1"}) as creds:
            with patch("netpulse.mac_probe.read_mac_text", return_value="MAC Address") as reader:
                text = read_cli_mac_text(Switch(firmware="V200R022C00SPC500"), keys=["k"])
        self.assertEqual(text, "MAC Address")
        creds.assert_called_once()
        reader.assert_called_once()


class CliTextForTests(unittest.TestCase):
    def test_snmp_device_never_calls_reader(self):
        """SNMP 设备调一下 reader 就等于全网点亮 VTY。"""
        def boom(_switch):
            raise AssertionError("SNMP 设备不该读 CLI")

        self.assertIsNone(cli_text_for(
            Switch(mac_source="snmp_l2mam"), cli_text_fn=boom,
            walk_fn=None, column_fn=None, keys=None,
        ))

    def test_cli_device_uses_injected_reader(self):
        self.assertEqual(cli_text_for(
            Switch(), cli_text_fn=lambda _switch: "raw",
            walk_fn=None, column_fn=None, keys=None,
        ), "raw")

    def test_offline_injection_skips_real_ssh(self):
        with patch("netpulse.collect_worker.read_cli_mac_text",
                   side_effect=AssertionError("不许真连")):
            self.assertIsNone(cli_text_for(
                Switch(), cli_text_fn=None,
                walk_fn=lambda *a, **k: [], column_fn=None, keys=None,
            ))

    def test_cli_device_without_injection_reads(self):
        with patch("netpulse.collect_worker.read_cli_mac_text",
                   return_value="raw") as reader:
            self.assertEqual(cli_text_for(
                Switch(), cli_text_fn=None, walk_fn=None, column_fn=None, keys=["k"],
            ), "raw")
        reader.assert_called_once()


if __name__ == "__main__":
    unittest.main()
