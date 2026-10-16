"""按 A6 的拓扑结果挑本轮采集目标：邻居多的优先，再覆盖两棵子树与多种固件。"""
import importlib.util, json, sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "test" / "2026-10-16-p0-raw-varbinds"))
spec = importlib.util.spec_from_file_location(
    "collector", ROOT / "test" / "2026-10-16-p0-raw-varbinds" / "collect_raw_varbinds.py")
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)

topo = json.load(open(ROOT / "test" / "2026-10-14-a-class-test-plan" /
                      "a6_lldp_topo.json", encoding="utf-8"))
inspect = json.load(open(ROOT / "test" / "2026-10-14-dot27-collection" /
                         "inspect.json", encoding="utf-8"))
keys, switches = collector.coll.load_switches()
by_id = {s["id"]: s for s in switches}

# inspect.json 的结构先看一眼
sample = inspect[0] if isinstance(inspect, list) else next(iter(inspect.values()))
print("inspect 字段:", list(sample)[:12] if isinstance(sample, dict) else type(sample))

deg = Counter()
for e in topo["edges"]:
    deg[e["from_id"]] += 1
ranked = deg.most_common(14)
print("\n按 LLDP 出边数排名（同时给出固件与子树）：")
picked = []
for sid, n in ranked:
    s = by_id.get(sid)
    if s is None or s["profile"] is None:
        print(f"  id={sid:<5} 边{n:<4} —— 不在库/无档案")
        continue
    grp = s["ip"].split(".")[0]     # 占位，分组要预筛才知道
    print(f"  id={sid:<5} 边{n:<4} {s['ip']:<16} {s['firmware']:<22} {s['name']}")
    picked.append(s["ip"])

# .27 一定要在：它是唯一有 VLAN 名的样本（vlan_name 4 行有内容）
if "192.127.241.27" not in picked:
    picked.append("192.127.241.27")
print("\n目标 IP：", ",".join(picked))