"""隔离 VLAN 预检（V7 §5.5）的判据单测。

**全部离线**：不连设备、不连库。设备读取用假 reader，库内事实用手工 context。
达梦那一段在 `test_precheck_dm.py`（要连真库，连不上就跳过）。

## 这里最要紧的三条

1. **读不到一律 `unknown`**，不许折成 `pass`，也不许折成 `fail`；
2. **远端没读完就是 `unknown`**——漏读一台就可能漏掉一个持有该 VLAN 的
   远端终点，于是「只在本机隔离」这个 `pass` 是假的；
3. **每一跳查两端**——只查路径方向的本端口会漏掉「对端口不放行」，
   而漏掉的后果是假通过。
"""

import unittest
from datetime import datetime, timedelta

from netpulse.precheck_service import (
    PRECHECK_TTL,
    PrecheckReader,
    _worst,
    evaluate,
    persist,
    summarize,
)

NOW = datetime(2026, 10, 20, 18, 0, 0)


class FakeReader(PrecheckReader):
    """按 `switch_id` 造设备回答。默认「这台没有这个 VLAN」。

    `present` 的值是 `{"state": ..., "name": ...}`：`name` 是 VLAN 名字，
    远端终点按**同名**判定，不按 VLAN 号。
    """

    def __init__(self, present=None, egress=None):
        self.present = present or {}
        self.egress = egress or {}
        self.present_calls = []
        self.egress_calls = []

    async def vlan_present(self, switch, vlan_id):
        self.present_calls.append((switch["id"], vlan_id))
        item = self.present.get(switch["id"],
                                {"state": "absent", "name": None, "error": None})
        return {"state": item["state"], "name": item.get("name"),
                "error": item.get("error")}

    async def vlan_egress(self, switch, vlan_id):
        self.egress_calls.append((switch["id"], vlan_id))
        item = self.egress.get(switch["id"], {
            "status": "unknown", "reason": "egress_unread",
            "ports": None, "ifindex_to_bridge": {},
        })
        return item


def named(name="VLAN 0321"):
    """一台有这个 VLAN 的设备。"""
    return {"state": "value", "name": name, "error": None}


class FakePort:
    """`persist()` 只需要能写三个属性。"""

    def __init__(self):
        self.precheck_status = "unknown"
        self.precheck_time = None
        self.isolate_vlan_id = None


def device(switch_id, **extra):
    base = {"id": switch_id, "firmware": "V200R022C00SPC500",
            "credentials": {"community": "secret"}, "userdata": object(),
            "prepare_error": None}
    base.update(extra)
    return base


def edge(src, dst, ifindex, link_type="trunk", collected_at=NOW, ambiguous=False):
    return {"src": src, "dst": dst, "local_port_ifindex": ifindex,
            "link_type": link_type, "collected_at": collected_at,
            "ambiguous": ambiguous}


def make_context(*, local_id=1, peers=(), edges=(), vlan_id=177):
    """手工 context。`edges` 传**已经对称化**的边（load_context 就这么给）。"""
    edge_index = {(e["src"], e["dst"]): e for e in edges}
    switches = {local_id: device(local_id)}
    for peer in peers:
        switches[peer["id"]] = peer
    return {
        "vlan_id": vlan_id,
        "local": device(local_id),
        "port": {"id": 1, "port_ifindex": 9, "port_name": "GE0/0/9",
                 "link_type": "access"},
        "peers": list(peers),
        "switches": switches,
        "edges": list(edges),
        "edge_index": edge_index,
    }


def egress_ok(ifindex_to_bridge, ports):
    return {"status": "ok", "reason": "egress_read", "ports": set(ports),
            "ifindex_to_bridge": ifindex_to_bridge, "offset": 1,
            "bridge_port": None}


class LocalConditionTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_vlan_absent_is_fail(self):
        reader = FakeReader(present={1: {"state": "absent", "error": "NoSuchInstance"}})
        result = await evaluate(make_context(), reader=reader, now=NOW)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["reason"], "vlan_not_on_switch")

    async def test_local_vlan_timeout_is_unknown_not_fail(self):
        reader = FakeReader(present={1: {"state": "timeout", "error": "8s"}})
        result = await evaluate(make_context(), reader=reader, now=NOW)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "local_vlan_timeout")

    async def test_local_credentials_broken_is_unknown(self):
        context = make_context()
        context["local"]["userdata"] = None
        context["local"]["prepare_error"] = "KeyError: 'auth_protocol'"
        result = await evaluate(context, reader=FakeReader(), now=NOW)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "local_credentials_incomplete")


class RemoteHolderTests(unittest.IsolatedAsyncioTestCase):
    async def test_unread_remote_keeps_unknown(self):
        # 一台远端读不到 → 不许当成「它没有这个 VLAN」
        peer = device(2)
        reader = FakeReader(present={
            1: named(),
            2: {"state": "timeout", "error": "8s"},
        })
        context = make_context(local_id=1, peers=[peer])
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "remote_unread")
        self.assertEqual(result["unread"][0]["switch_id"], 2)

    async def test_no_remote_holder_is_local_only_pass(self):
        # 远端都没有这个 VLAN → 只在本机隔离，第 2 条记 pass
        peer = device(2)
        reader = FakeReader(present={
            1: named(),
            2: {"state": "absent", "error": "NoSuchInstance"},
        })
        context = make_context(local_id=1, peers=[peer])
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reason"], "local_only")
        # 本机隔离不用读 egress
        self.assertEqual(reader.egress_calls, [])

    async def test_peer_without_credentials_counts_as_unread(self):
        peer = device(2, userdata=None, prepare_error="凭证不全")
        reader = FakeReader(present={1: named()})
        context = make_context(local_id=1, peers=[peer])
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "remote_unread")

    async def test_a_differently_named_vlan_is_still_the_same_vlan(self):
        """802.1Q 的 VLAN 号是全局的：同号即同一广播域，**名字不参与判据**。

        现场绝大多数 VLAN 没有名字（实测 111 的 93 / 195 / 321 全是空串），
        按名字匹配等于把预检永远卡在 `unknown`。
        远端那台因此**仍然是一个远端终点** → 没有路径就是 `fail`，不是 `local_only`。
        """
        peer = device(2)
        reader = FakeReader(present={
            1: named("VLAN 0321"),
            2: named("VLAN 0321-其他业务"),
        })
        context = make_context(local_id=1, peers=[peer])
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["reason"], "no_path_or_too_long")

    async def test_local_vlan_without_a_name_still_proceeds(self):
        """本机这个 VLAN 没有名字 → **不阻塞**：判据是存在性，不是名字。"""
        reader = FakeReader(present={1: {"state": "value", "name": "",
                                         "error": None}})
        result = await evaluate(make_context(), reader=reader, now=NOW)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reason"], "local_only")

    async def test_remote_vlan_without_a_name_still_counts_as_a_holder(self):
        """远端这个 VLAN 没名字：它存在，就算一个可能相关的终点。"""
        peer = device(2)
        reader = FakeReader(present={
            1: named("VLAN 0321"),
            2: {"state": "value", "name": "", "error": None},
        })
        context = make_context(local_id=1, peers=[peer],
                               edges=[edge(1, 2, 10), edge(2, 1, 20)])
        reader.egress = {1: egress_ok({10: 5}, {5}),
                         2: egress_ok({20: 6}, {6})}
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reason"], "egress_all_pass")


class HopTests(unittest.IsolatedAsyncioTestCase):
    def _two_switch_context(self, *, reverse_known=True, reverse_ports=(6,),
                            link_type="trunk"):
        peer = device(2)
        edges = [
            edge(1, 2, 10, link_type=link_type),
            edge(2, 1, 20 if reverse_known else None,
                 link_type="trunk" if reverse_known else None),
        ]
        context = make_context(local_id=1, peers=[peer], edges=edges)
        reader = FakeReader(
            present={1: named(),
                     2: named()},
            egress={
                1: egress_ok({10: 5}, {5}),
                2: egress_ok({20: 6}, set(reverse_ports)),
            },
        )
        return context, reader

    async def test_both_ends_carry_the_vlan_passes(self):
        context, reader = self._two_switch_context()
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reason"], "egress_all_pass")
        self.assertEqual(result["paths"], [[1, 2]])

    async def test_reverse_side_not_carrying_fails_the_hop(self):
        # 只有 A→B 那一侧放行，B 侧朝 A 的口不放行 → 这一跳不通
        context, reader = self._two_switch_context(reverse_ports=())
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["reason"], "edge_not_egress")

    async def test_unknown_reverse_side_is_not_a_pass(self):
        # 反向那一侧没采到 LLDP → 不知道它朝哪个口 → unknown，不许当 pass
        context, reader = self._two_switch_context(reverse_known=False)
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "edge_unread")

    async def test_non_trunk_port_is_unknown(self):
        # 未配过 VLAN 的口会出现在每个 VLAN 的 egress 里，不能拿它问
        context, reader = self._two_switch_context(link_type="hybrid")
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "edge_unread")

    async def test_stale_lldp_edge_is_not_used(self):
        # 邻居记录超过 60 分钟 → 这条边不能用 → 找不到路径 → fail
        peer = device(2)
        stale = NOW - timedelta(minutes=90)
        edges = [edge(1, 2, 10, collected_at=stale),
                 edge(2, 1, 20, collected_at=stale)]
        context = make_context(local_id=1, peers=[peer], edges=edges)
        reader = FakeReader(present={1: named(),
                                     2: named()})
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["reason"], "no_path_or_too_long")

    async def test_no_path_to_the_holder_fails(self):
        peer = device(2)
        context = make_context(local_id=1, peers=[peer], edges=[])
        reader = FakeReader(present={1: named(),
                                     2: named()})
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["reason"], "no_path_or_too_long")

    async def test_egress_read_failure_on_a_hop_is_unknown(self):
        peer = device(2)
        edges = [edge(1, 2, 10), edge(2, 1, 20)]
        context = make_context(local_id=1, peers=[peer], edges=edges)
        reader = FakeReader(
            present={1: named(),
                     2: named()},
            egress={1: egress_ok({10: 5}, {5})},
        )
        result = await evaluate(context, reader=reader, now=NOW)
        self.assertEqual(result["status"], "unknown")


class PersistTests(unittest.TestCase):
    def test_pass_writes_the_vlan_id(self):
        port = FakePort()
        persist(None, port, {"status": "pass", "reason": "egress_all_pass"},
                vlan_id=177, now=NOW)
        self.assertEqual(port.precheck_status, "pass")
        self.assertEqual(port.precheck_time, NOW)
        self.assertEqual(port.isolate_vlan_id, 177)

    def test_fail_clears_the_stale_vlan_id(self):
        port = FakePort()
        port.isolate_vlan_id = 177
        persist(None, port, {"status": "fail", "reason": "vlan_not_on_switch"},
                vlan_id=177, now=NOW)
        self.assertEqual(port.precheck_status, "fail")
        # 残留的旧值就是假信息：这一列只在 status='pass' 时有效
        self.assertIsNone(port.isolate_vlan_id)

    def test_unknown_clears_the_stale_vlan_id(self):
        port = FakePort()
        port.isolate_vlan_id = 177
        persist(None, port, {"status": "unknown", "reason": "edge_unread"},
                vlan_id=177, now=NOW)
        self.assertIsNone(port.isolate_vlan_id)


class SummaryTests(unittest.TestCase):
    def test_summary_has_no_credentials(self):
        result = summarize({"status": "pass", "reason": "egress_all_pass",
                             "vlan_id": 177}, switch_id=1, port_ifindex=9, now=NOW)
        blob = repr(result)
        self.assertNotIn("secret", blob)
        self.assertNotIn("community", blob)
        self.assertEqual(result["expires_at"],
                         (NOW + PRECHECK_TTL).isoformat())


class WorstTests(unittest.TestCase):
    def test_fail_beats_unknown_beats_pass(self):
        self.assertEqual(_worst("pass", "unknown"), "unknown")
        self.assertEqual(_worst("unknown", "fail"), "fail")
        self.assertEqual(_worst("pass", "pass"), "pass")


if __name__ == "__main__":
    unittest.main()
