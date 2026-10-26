// 端口角色页的「聚合口」护栏校验（2026-10-26）
//
// 起因：聚合/干道口（Eth-Trunk1 等）从这一版起会进 `switch_ports`（后端
// `port_kind` 返回 `aggregate`），于是会出现在「端口角色」页的表格里。
// 它们**不能被标成用户**——2895 的 `Eth-Trunk1` 上压着 248 个下游 MAC，
// 标成用户等于把它交给阻断判定（后端 `enforce_plan.is_access_port` 会拒，
// 但按钮上就不该给这个选项）。
//
// 这个脚本不跑 Vue，只对 `app.js` 源码做定点断言——它守的是「别顺手删掉那两个正则」。
// 逻辑本身的判据在后端单测里（`tests/test_rules.py::TerminalPlaceTests`、
// `tests/test_enforce_plan.py::PortTypeGuardTests`）。
//
// 跑法：node check_port_guard.js

const fs = require("fs");

const SRC = fs.readFileSync("D:/test/NetPulse/frontend/static/app.js", "utf8");

let passed = 0;
const failures = [];
function check(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (exc) {
    failures.push({ name, message: exc && exc.message });
    console.log(`  FAIL  ${name}\n        ${exc && exc.message}`);
  }
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

// 与 app.js 里那两处保持同一份正则（改动必须三处一致，见 NOTES.md）。
const AGGREGATE = /^(Eth-Trunk|Bridge-Aggregation|Ip-Trunk|Vbdif)\d/i;

console.log("\n[1] 「标为用户」候选排除聚合口");
check("plainUserCandidates 里有聚合口的排除分支", () => {
  const start = SRC.indexOf("const plainUserCandidates");
  assert(start >= 0, "找不到 plainUserCandidates");
  const block = SRC.slice(start, SRC.indexOf("}))", start));
  assert(/Eth-Trunk/.test(block), "候选里没有排除聚合口的分支");
});

console.log("\n[2] 建议列说清聚合口的身份");
check("suggestionText 对聚合口给的是「不做准入/不作终端位置」，不是空串", () => {
  const start = SRC.indexOf("function suggestionText");
  assert(start >= 0, "找不到 suggestionText");
  const block = SRC.slice(start, SRC.indexOf("\n    }", start));
  assert(/Eth-Trunk/.test(block), "suggestionText 没有聚合口分支");
  assert(/聚合口/.test(block), "文案里没有「聚合口」字样");
  assert(/mac_count/.test(block), "文案没有带上这个口的 MAC 数（运维靠它判断是不是干道）");
});

console.log("\n[3] 正则口径");
check("聚合口判据：带编号的才算，裸名字不算", () => {
  for (const name of ["Eth-Trunk1", "Eth-Trunk10", "Bridge-Aggregation12", "Ip-Trunk1"]) {
    assert(AGGREGATE.test(name), `${name} 应判为聚合口`);
  }
  for (const name of ["Eth-Trunk", "GE0/0/1", "GigabitEthernet0/0/1", ""]) {
    assert(!AGGREGATE.test(name), `${name} 不该判为聚合口`);
  }
});

console.log(`\n===== 结果：${passed} 通过 / ${failures.length} 失败 =====`);
if (failures.length) {
  failures.forEach((f) => console.log(`  - ${f.name}: ${f.message}`));
  process.exit(1);
}
