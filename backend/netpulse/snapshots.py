"""用已经拿到的端口配置原文做快照。不连设备，也不用库里的端口列冒充。"""

from __future__ import annotations

from netpulse.cli_feedback import parse_port_config
from netpulse.models import PortConfigSnapshot


def snapshot_from_cli(text: str, *, switch_id: int, port_ifindex: int, port_name: str | None,
                      port_role: str | None, reason: str, now) -> PortConfigSnapshot:
    """配置里没出现的字段保持空。`shutdown` 行不在时，管理状态也不填 up。"""
    parsed = parse_port_config(text)
    admin = "down" if parsed.admin_shutdown else None
    return PortConfigSnapshot(
        switch_id=switch_id,
        port_ifindex=port_ifindex,
        port_name=port_name or parsed.port,
        link_type=parsed.link_type,
        access_vlan=parsed.access_vlan,
        native_vlan=parsed.native_vlan,
        allowed_vlans=parsed.allowed_vlans,
        voice_vlan=None,
        admin_status=admin,
        port_role=port_role,
        reason=reason,
        consumed=False,
        created_at=now,
    )
