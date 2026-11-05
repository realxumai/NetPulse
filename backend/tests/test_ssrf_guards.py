"""B2-3：SSRF 目标校验（2026-11-05，H-07）。

两条判据**刻意不同**：交换机登记会让服务端主动连那个地址，但 77 台全是内网，
所以只挡特殊段 + 可选白名单；webhook 是服务端把事件 POST 出去，默认挡掉
所有内网/保留/回环地址，现场内网告警平台要显式配白名单。
"""

import unittest
from unittest import mock
from urllib.parse import urlsplit

from netpulse import alert_channels
from netpulse.errors import ApiError
from netpulse.iprange import expand_ip_range, validate_managed_ip


class ManagedIpTests(unittest.TestCase):
    def test_rejects_special_addresses(self):
        for value in ("127.0.0.1", "::1", "169.254.169.254", "224.0.0.1",
                      "0.0.0.0", "240.0.0.1", "not-an-ip", ""):
            with self.subTest(value=value):
                with self.assertRaises(ApiError) as ctx:
                    validate_managed_ip(value)
                self.assertEqual(ctx.exception.status, 400)

    def test_allows_private_management_addresses(self):
        """现网 77 台全是内网地址，禁止私网等于把整个产品关掉。"""
        for value in ("10.20.30.40", "192.168.1.1", "172.16.0.9"):
            self.assertEqual(validate_managed_ip(value), value)
        self.assertEqual(validate_managed_ip("  10.0.0.7 "), "10.0.0.7")

    def test_optional_cidr_allowlist(self):
        with mock.patch.dict("os.environ", {"NETPULSE_MANAGED_CIDRS": "10.0.0.0/8, 172.16.0.0/12"}):
            self.assertEqual(validate_managed_ip("10.1.2.3"), "10.1.2.3")
            with self.assertRaises(ApiError) as ctx:
                validate_managed_ip("192.168.1.1")
            self.assertEqual(ctx.exception.message, "ip_address_not_managed")

    def test_expanded_range_rejects_special_addresses(self):
        for text in ("127.0.0.1", "127.0.0.0/30", "169.254.169.254"):
            with self.subTest(text=text):
                with self.assertRaises(ApiError):
                    expand_ip_range(text)
        self.assertEqual(expand_ip_range("10.0.0.0/30"),
                         ["10.0.0.0", "10.0.0.1", "10.0.0.2", "10.0.0.3"])


class WebhookTargetTests(unittest.TestCase):
    def test_rejects_internal_targets(self):
        for url in ("http://127.0.0.1:6379/", "http://169.254.169.254/latest/meta-data/",
                    "http://10.0.0.5:8080/hook", "http://192.168.1.1/", "http://[::1]/"):
            with self.subTest(url=url):
                with self.assertRaises(ApiError) as ctx:
                    alert_channels._check_webhook_target(urlsplit(url))
                self.assertEqual(ctx.exception.message, "url_target")

    def test_allows_domain_names(self):
        """域名静态判断不了解析结果，DNS rebinding 是已知残余风险（出网防火墙兜底）。"""
        alert_channels._check_webhook_target(urlsplit("https://alerts.example.com/hook"))

    def test_explicit_cidr_allowlist_for_onprem_platform(self):
        with mock.patch.dict("os.environ", {"NETPULSE_WEBHOOK_ALLOW_CIDRS": "10.20.0.0/16"}):
            alert_channels._check_webhook_target(urlsplit("https://10.20.3.4/hook"))
            with self.assertRaises(ApiError):
                alert_channels._check_webhook_target(urlsplit("https://10.21.3.4/hook"))

    def test_normalize_config_rejects_loopback_webhook(self):
        with self.assertRaises(ApiError) as ctx:
            alert_channels.normalize_config({"url": "http://127.0.0.1:6379/", "method": "POST"})
        self.assertEqual(ctx.exception.message, "url_target")


if __name__ == "__main__":
    unittest.main()
