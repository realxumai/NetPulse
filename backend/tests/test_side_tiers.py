"""W2-1：旁路列按档位降频（V7 §4.3.8）。

三组判据，各盯一件事：
① **档位判定是纯函数**：`round_no % N == switch_id % N`，T0 每轮、
   其余各档错开；分档覆盖必须与 `SIDE_COLUMNS` 完全一致（少一列多一列都失败）。
② **降频不能把数据弄丢**：某档这轮没采 → 该列不在 blob 里 → 解析层跳过 →
   **旧值保留**。其中端口描述是重点：「这轮没问」不等于「设备上没有」。
③ **判定链路不受降频影响**：`if_admin` / `if_oper` 在 T0 里，**每轮都采**，
   `admin_status` / `oper_status` 不能因为降频而变旧值。
"""

import unittest
from datetime import datetime

from netpulse.collect_columns import (
    SIDE_COLUMNS,
    SIDE_TIERS,
    columns_for_tiers,
    parse_if_table,
    side_column_walker,
    tiers_due,
    walk_side_columns,
)
from netpulse.collect_worker import (
    mark_tiers_done,
    tiers_for_switch,
)
from netpulse.checks import IF_ADMIN_STATUS, IF_DESCR, IF_NAME, IF_OPER_STATUS

NOW = datetime(2026, 10, 22, 8, 0, 0)


class _Value:
    def __init__(self, raw=None, number=None):
        self._raw = raw
        self._number = number

    def asOctets(self):
        return self._raw if self._raw is not None else b""

    def __int__(self):
        return self._number


def _blob(admin=1, oper=1, descr=b"GigabitEthernet0/0/9"):
    """一份最小可用的接口表 blob。"""
    out = {}
    out["if_name"] = {
        "oid_base": IF_NAME, "completed": True, "stop_reason": "end_of_column",
        "values": [{"oid": IF_NAME + ".9", "text": "GigabitEthernet0/0/9"}],
    }
    out["if_descr"] = {
        "oid_base": IF_DESCR, "completed": True, "stop_reason": "end_of_column",
        "values": [{"oid": IF_DESCR + ".9", "text": descr.decode("latin-1")}],
    }
    for name, base, number in (("if_admin", IF_ADMIN_STATUS, admin),
                               ("if_oper", IF_OPER_STATUS, oper)):
        out[name] = {
            "oid_base": base, "completed": True, "stop_reason": "end_of_column",
            "values": [{"oid": base + ".9", "int": number}],
        }
    return out


class TierPlanTests(unittest.TestCase):
    def test_every_column_is_in_exactly_one_tier(self):
        """分档必须覆盖全部列，且不多不少。

        **导入期就会炸**（`collect_columns` 里有断言），这里再钉一次是因为
        「漏一列」的代价是那一列每轮都白采或永远不采，而两种都不会报错。
        """
        names = [name for _label, _every, group in SIDE_TIERS for name in group]
        self.assertEqual(sorted(names), sorted(name for name, _base in SIDE_COLUMNS))
        self.assertEqual(len(names), len(set(names)))

    def test_t0_is_collected_every_round_for_every_switch(self):
        """判定必需的列（if_name / if_admin / if_oper）**永远每轮采**。"""
        for round_no in range(0, 60):
            for switch_id in (1, 7, 111, 3172):
                self.assertIn("T0", tiers_due(round_no, switch_id))

    def test_higher_tiers_are_staggered_by_switch_id(self):
        """同一档里每台设备的采集轮次错开 `switch_id % N`。

        不这样的话会出现「所有设备同时到点」的一轮——那一轮的墙钟和现在一样，
        降频就白做了。
        """
        for label, every, _names in SIDE_TIERS:
            if every <= 1:
                continue
            for switch_id in (3, 11, 111):
                hits = [r for r in range(0, every * 3)
                        if label in tiers_due(r, switch_id)]
                self.assertTrue(hits, f"{label} 对 {switch_id} 一轮都没轮到")
                # 每 N 轮恰好一次
                self.assertEqual(len(hits), 3)
                self.assertEqual([hits[1] - hits[0], hits[2] - hits[1]], [every, every])

    def test_a_round_spreads_the_devices(self):
        """每轮里同一档只应有约 `总台数 / N` 台设备。"""
        devices = list(range(1, 78))
        for label, every, _names in SIDE_TIERS:
            if every <= 1:
                continue
            for round_no in (0, 1, 2):
                hit = [d for d in devices if label in tiers_due(round_no, d)]
                self.assertLessEqual(len(hit), len(devices) // every + 1)

    def test_columns_for_tiers_keeps_the_original_order(self):
        columns = columns_for_tiers(("T0", "T1"))
        names = [name for name, _base in columns]
        # 顺序是 `SIDE_COLUMNS` 的原顺序，**不是档位顺序**——
        # 列序固定下来，逐列计时的样本才可比。
        self.assertEqual(names, ["if_name", "if_descr", "if_admin", "if_oper",
                                 "if_alias"])
        order = [name for name, _base in SIDE_COLUMNS]
        self.assertEqual(names, [n for n in order if n in names])

    def test_untried_tiers_are_forced_into_the_first_round(self):
        """从没试过的档位**这轮必采**——新登记的设备要有完整数据。"""
        labels = tiers_for_switch(111, round_no=3, done=None)
        self.assertEqual(set(labels), {"T0", "T1", "T2", "T3", "T4"})

    def test_tried_tiers_are_not_forced_again(self):
        """试过的档位不再强制；到点才采。"""
        done = "T0,T1,T2,T3,T4"
        labels = tiers_for_switch(111, round_no=1, done=done)
        # 111 % 5 == 1 -> T1 到点；111 % 10 == 1 -> T2 到点；111 % 20 != 1 -> T3 不到
        self.assertIn("T0", labels)
        self.assertIn("T1", labels)
        self.assertIn("T2", labels)
        self.assertNotIn("T3", labels)
        self.assertNotIn("T4", labels)

    def test_mark_tiers_done_only_grows(self):
        self.assertEqual(mark_tiers_done(None, ["T0"]), "T0")
        self.assertEqual(mark_tiers_done("T0", ["T0", "T1"]), "T0,T1")
        self.assertEqual(mark_tiers_done("T1,T0", ["T0"]), "T1,T0")


class ColumnRetentionTests(unittest.TestCase):
    """降频的核心承诺：**这轮没采的列，旧值保留**。"""

    def test_missing_if_descr_still_yields_the_interface_table(self):
        """描述列缺席时接口表**不能整张丢掉**——admin/oper 是判定链路的地基。"""
        blob = _blob()
        blob.pop("if_descr")
        rows = parse_if_table(blob)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["admin_status"], "up")
        self.assertEqual(rows[0]["oper_status"], "up")
        self.assertFalse(rows[0]["descr_known"])
        self.assertFalse(rows[0]["alias_known"])

    def test_a_column_absent_from_the_blob_is_treated_as_incomplete(self):
        """降频 = 该列**不出现在 blob 里**；解析层当成残列跳过，旧值保留。"""
        blob = _blob()
        blob.pop("if_descr")
        rows = parse_if_table(blob)
        self.assertEqual(rows[0]["description"], "")

    def test_walking_only_the_t0_columns_leaves_the_rest_out_of_the_blob(self):
        """只采 T0 时，blob 里就三列——这是省时间的机制本身。"""
        wanted = {name for name, _base in columns_for_tiers(("T0",))}
        self.assertEqual(wanted, {"if_name", "if_admin", "if_oper"})

        seen = []

        async def fake(_credentials, _userdata, base, **kwargs):
            seen.append(base)
            kwargs["row_sink"](base + ".9", _Value(number=1))
            return [], {"completed": True, "stop_reason": "end_of_column"}

        blob = walk_side_columns(
            {"snmp_version": "v2c", "community": "fixture"}, walk_fn=fake,
            columns=columns_for_tiers(("T0",)),
        )
        self.assertEqual(sorted(blob), ["if_admin", "if_name", "if_oper"])
        self.assertEqual(len(seen), 3)

    def test_side_column_walker_passes_the_per_switch_columns(self):
        """列集合是**按台**给的：同一轮里不同设备要的列不一样。"""
        asked = []

        async def fake(_credentials, _userdata, base, **kwargs):
            asked.append(base)
            return [], {"completed": True, "stop_reason": "end_of_column"}

        def columns_for(switch):
            return columns_for_tiers(("T0",)) if switch.id == 1 else columns_for_tiers(("T1",))

        walker = side_column_walker(
            column_fn=None, walk_fn=object(), keys=object(), side_walk=fake,
            columns_for=columns_for,
        )
        from types import SimpleNamespace
        walker(SimpleNamespace(id=1), {"snmp_version": "v2c", "community": "fixture"})
        self.assertEqual(len(asked), 3)


if __name__ == "__main__":
    unittest.main()
