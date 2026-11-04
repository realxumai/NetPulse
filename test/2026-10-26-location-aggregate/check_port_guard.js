// 端口角色页的「聚合口」护栏校验（2026-10-26，2026-11-04 重写为行为测试）
//
// 起因：聚合/干道口（Eth-Trunk1 等）从这一版起会进 `switch_ports`（后端
// `port_kind` 返回 `aggregate`），于是会出现在「端口角色」页的表格里。
// 它们**不能被标成用户**——2895 的 `Eth-Trunk1` 上压着 248 个下游 MAC，
// 标成用户等于把它交给阻断判定（后端 `enforce_plan.is_access_port` 会拒，
// 但按钮上就不该给这个选项）。
//
// 逻辑本身的判据在后端单测里（`tests/test_rules.py::TerminalPlaceTests`、
// `tests/test_enforce_plan.py::PortTypeGuardTests`）；这里守的是前端这两处：
// `plainUserCandidates` 的排除分支、`suggestionText` 的聚合口文案。
//
// 跑法：node check_port_guard.js
//
// ---- 2026-11-04 重写说明 ----
// 原版三条断言都是「源码文本里有没有 Eth-Trunk 这个词」，其中第 [3] 条更离谱：
// 它在**测试自己身上**又抄了一份正则（`const AGGREGATE = /^(Eth-Trunk|...)\d/i`），
// 然后拿这份抄件做断言——`app.js` 里的正则删掉也不会红。
//
// 第 [1] 条同样是个空壳：它断言 `SRC.slice(start, "}))")` 这段里有 `Eth-Trunk`，
// 而这段里正好有一句注释「MAC（2895 的 Eth-Trunk1 上是 248 个）」。
// 把排除分支改成 `if (false) return false;` 之后**依然全绿**——注释替代码通过了断言。
//
// 现在改成把 app.js 里的真函数抠出来跑：排除分支、正则、文案三处都靠**行为**判定。

const fs = require("fs");
const path = require("path");

// 2026-11-04：路径原写死 `D:/test/NetPulse`（Windows 时代），迁到 Linux 后必然 ENOENT。
// 改成按脚本位置反推仓库根（`test/<日期>-<主题>/` 的上两级）。
const SRC = fs.readFileSync(
  path.join(__dirname, "..", "..", "frontend", "static", "app.js"), "utf8");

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

// ---- 从源码里抠函数 ----
// 取不到就抛错。**静默跳过等于没测**（同 `2026-10-14-comma-ip-list` 的口径）。
function cutFunction(src, name) {
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`app.js 里找不到 function ${name}`);
  let depth = 0;
  let seen = false;
  for (let i = src.indexOf("{", start); i < src.length; i++) {
    if (src[i] === "{") { depth += 1; seen = true; }
    else if (src[i] === "}") {
      depth -= 1;
      if (seen && depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`function ${name} 的花括号没配平`);
}
// 抠出 `anchor` 之后那个箭头函数的**函数体**（不含外层花括号）。
function cutArrowBody(src, anchor) {
  const at = src.indexOf(anchor);
  if (at < 0) throw new Error(`找不到锚点：${anchor.slice(0, 40)}`);
  const open = src.indexOf("{", at + anchor.length);
  if (open < 0) throw new Error("锚点之后没有函数体");
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    if (src[i] === "{") depth += 1;
    else if (src[i] === "}") {
      depth -= 1;
      if (depth === 0) return src.slice(open + 1, i);
    }
  }
  throw new Error("箭头函数的花括号没配平");
}

const CANDIDATE_ANCHOR = "const plainUserCandidates = computed(() => ports.value.filter((row) =>";
const isCandidate = new Function(
  "row", cutArrowBody(SRC, CANDIDATE_ANCHOR),
);
const suggestionText = new Function(
  cutFunction(SRC, "suggestionText") + "; return suggestionText;",
)();

// 同一份判据在 app.js 里出现两处（候选排除、建议列文案），**必须同源**。
const AGG_LITERAL = /\^\(Eth-Trunk\|Bridge-Aggregation\|Ip-Trunk\|Vbdif\)\\d/i;
const aggLiteralHits = SRC.split(AGG_LITERAL).length - 1;
const AGGREGATE = new Function(`return /^(Eth-Trunk|Bridge-Aggregation|Ip-Trunk|Vbdif)\\d/i`)();

console.log("\n[1] 「标为用户」候选排除聚合口（真跑判据）");
check("聚合口被排除，同形制的普通口被保留", () => {
  // **关键**：聚合口那条故意给 `link_type: "access"`、无 suggestion——
  // 也就是除了「名字像聚合口」之外，它满足成为用户口的一切条件。
  // 否则它会因为 `link_type === "trunk"` 被排除，**断言照样通过**，
  // 而真正守的那条排除分支删掉也不会红（2026-11-04 修的就是这个）。
  const agg = { port_name: "Eth-Trunk1", role: "unknown", link_type: "access", mac_count: 248 };
  const plain = { port_name: "GigabitEthernet0/0/1", role: "unknown", link_type: "access", mac_count: 3 };
  assert(isCandidate(agg) === false, "Eth-Trunk1 进了「标为用户」候选——它一个口压着 248 个下游 MAC");
  assert(isCandidate(plain) === true,
    "同形制的普通口也没进候选：说明上一条不是聚合分支排除的，是夹具落在别的一侧");
});
check("四类聚合口的名字都覆盖到（别只挡 Eth-Trunk）", () => {
  for (const name of ["Eth-Trunk2", "Bridge-Aggregation12", "Ip-Trunk1", "Vbdif100"]) {
    const row = { port_name: name, role: "unknown", link_type: "access" };
    assert(isCandidate(row) === false, `${name} 进了候选，这一类聚合口没挡`);
  }
});
check("不出草率的扩大化：普通口、裸名字都照常进候选", () => {
  for (const name of ["GigabitEthernet0/0/1", "XGigabitEthernet0/0/5", "Eth-Trunk"]) {
    const row = { port_name: name, role: "unknown", link_type: "access" };
    assert(isCandidate(row) === true, `${name} 被误挡在候选外（这类口本来能标用户）`);
  }
});

console.log("\n[2] 建议列说清聚合口的身份（真跑文案）");
check("聚合口给出 MAC 数与「不做准入 / 不作终端位置」", () => {
  const text = suggestionText({ port_name: "Eth-Trunk1", mac_count: 248 });
  assert(/聚合口/.test(text), `文案里没写「聚合口」：${text}`);
  assert(text.includes("248"), `文案没带上 MAC 数（运维靠它判断是不是干道）：${text}`);
  assert(/不做准入/.test(text), `没说清不做准入：${text}`);
  assert(/不作终端位置/.test(text), `没说清不作终端位置：${text}`);
});
check("普通口不套聚合口文案（别把这一格写成一句话）", () => {
  const text = suggestionText({
    port_name: "GigabitEthernet0/0/1", mac_count: 3,
    suggestion: { reason: "lldp", peer: "sw-core-1" },
  });
  assert(!/聚合口/.test(text), `普通口被套了聚合口文案：${text}`);
  assert(/建议上联/.test(text), `普通口的文案丢了：${text}`);
});

console.log("\n[3] 两处判据同源，且正则口径是「带编号的才算」");
check("候选排除分支与建议列用的是同一个正则字面量", () => {
  assert(aggLiteralHits >= 2,
    `app.js 里只有 ${aggLiteralHits} 处聚合口正则：候选与文案应当共用同一份判据`);
  const branchBlock = cutArrowBody(SRC, CANDIDATE_ANCHOR);
  assert(AGG_LITERAL.test(branchBlock), "候选排除分支里没有聚合口正则（只靠注释是挡不住的）");
  assert(AGG_LITERAL.test(cutFunction(SRC, "suggestionText")), "suggestionText 里没有聚合口正则");
});
check("聚合口判据：带编号的才算，裸名字不算", () => {
  for (const name of ["Eth-Trunk1", "Eth-Trunk10", "Bridge-Aggregation12", "Ip-Trunk1", "Vbdif100"]) {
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
