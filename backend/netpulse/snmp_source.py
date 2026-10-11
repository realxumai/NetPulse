"""MAC 采集口。样本通过前不连接设备，也不做 CLI 回退。"""


class CollectionNotReady(Exception):
    pass


class MacSource:
    """设备到了之后换成 PySNMP 的 dot1qTpFdbPort。现在调用即失败。"""

    def walk(self, switch_id: int) -> list[dict]:
        raise CollectionNotReady("§15.1 尚未用华为样本对账，不发起 SNMP")


def cli_fallback(_text: str) -> list[dict]:
    raise CollectionNotReady("V200/V600 夹具未通过，CLI 回退关闭")
