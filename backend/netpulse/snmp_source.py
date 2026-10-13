"""MAC 采集口。样本通过前不连接设备，也不做 CLI 回退。"""

from netpulse.checks import MAC_SOURCE_UNKNOWN


class CollectionNotReady(Exception):
    pass


class MacSource:
    """设备到了之后换成 PySNMP 的 dot1qTpFdbPort。现在调用即失败。"""

    def walk(self, switch_id: int) -> list[dict]:
        raise CollectionNotReady("§15.1 尚未用华为样本对账，不发起 SNMP")


def cli_fallback(_text: str) -> list[dict]:
    raise CollectionNotReady("V200/V600 夹具未通过，CLI 回退关闭")


def probe_pending(switch_id: int) -> str:
    """这台设备当前该记的 mac_source 值。探测未实现时一律 unknown。"""
    return MAC_SOURCE_UNKNOWN


def probe(switch_id: int, credentials: dict) -> dict:
    """MAC 采集路径与型号的探测实现，见 netpulse.mac_probe。

    这里只做转发，是为了让 services 层不必知道实现细节；采集侧 MacSource.walk
    仍然拒绝连接设备（一期不采集）。探测是否放行由调用方按 SNMP_PROBE_ENABLED
    决定——**与管周期采集的 SNMP_COLLECT_ENABLED 是两个开关**，理由见 collect_shell。
    """
    from netpulse.mac_probe import probe as _probe

    return _probe(switch_id, credentials)
