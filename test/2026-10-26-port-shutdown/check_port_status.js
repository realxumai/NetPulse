// 端口角色页「状态」列校验（2026-10-26）
//
// 起因：2797 `241.51|17-2#_BZJ3` 的 `GigabitEthernet0/0/23` 学到 345 个 MAC，
// 却没有一个配置参数（`link_type` 空、`access_vlan` 空），`admin=up` 且 `oper=up`。
// 要判断它是「弃用没拔线」还是「漏配的级联」，必须先能看见它的管理态和运行态——
// 这两列库里一直有，接口一直没给。
//
// 这个脚本做两件事：
//   1. **行为测试**：把 app.js 里的 `portStatus` 抽出来真跑一遍，守三种状态的分流
//      （`shutdown` / `up` / `无链路` / `未采集`）——文案和颜色错一个，运维就会
//      把「线还插着、口也没关」看成「已经关了」。
//   2. **结构测试**：`index.html` 里这一列真的绑了 `portStatus`，且位置在「端口」和
//      「注释」之间（它和端口名一样是「这个口是什么」，不是「人怎么用它」）。
//
// 跑法：node check_port_status.js

const fs = require("fs");
const path = require("path");

// 2026-11-04：三处路径原写死 `D:/test/NetPulse`（Windows 时代），迁到 Linux 后
// 一跑就 ENOENT——**脚本自己坏了，报的错却像是「端口状态列没了」**。
// 改成按脚本位置反推仓库根，与 `2026-10-28-topology-impl` / `2026-10-26-w3-3` 同一口径。
const ROOT = path.resolve(__dirname, "..", "..");

const APP = fs.readFileSync(path.join(ROOT, "frontend", "static", "app.js"), "utf8");
const HTML = fs.readFileSync(path.join(ROOT, "frontend", "static", "index.html"), "utf8");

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

// 从 app.js 里按花括号配对截出 `function portStatus(...) {...}` 整段。
// 不按 `\n    }` 截：函数体里有多层嵌套，缩进对不齐会截早。
function cutFunction(source, name) {
  const start = source.indexOf(`function ${name}(`);
  assert(start >= 0, `找不到 ${name}`);
  const open = source.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < source.length; i += 1) {
    const ch = source[i];
    if (ch === "{") depth += 1;
    else if (ch === "}") {
      depth -= 1;
      if (depth === 0) return source.slice(start, i + 1);
    }
  }
  throw new Error(`${name} 的花括号没配对`);
}

const portStatus = new Function(`${cutFunction(APP, "portStatus")}; return portStatus;`)();

console.log("\n[1] 四种状态的分流");
check("管理态 down → shutdown（文案必须是这个词，运维照着它去 undo）", () => {
  const got = portStatus({ admin_status: "down", oper_status: "down", last_poll_time: "2026-10-26T08:00:00" });
  assert(got.text === "shutdown", `实际 ${got.text}`);
  assert(got.type === "warning", `shutdown 要显眼，type 实际 ${got.type}`);
});
check("管理态 up + 运行态 up → up", () => {
  const got = portStatus({ admin_status: "up", oper_status: "up", last_poll_time: "2026-10-26T08:00:00" });
  assert(got.text === "up", `实际 ${got.text}`);
  assert(got.type === "success", `type 实际 ${got.type}`);
});
check("管理态 up + 运行态 down → 无链路（没关，是线不通）", () => {
  const got = portStatus({ admin_status: "up", oper_status: "down", last_poll_time: "2026-10-26T08:00:00" });
  assert(got.text === "无链路", `实际 ${got.text}`);
  assert(got.text !== "shutdown", "这一格是「没人关过这个口」，不能画成 shutdown");
});
check("没采过（last_poll_time 空）→ 未采集，绝不画成 up", () => {
  // `set_port_role` 在采集之前建的行，admin_status 是模型 default 「up」，
  // 那是默认值不是设备事实。照画的后果：运维以为口是开的就去关，或以为线通着。
  const got = portStatus({ admin_status: "up", oper_status: "down", last_poll_time: null });
  assert(got.text === "未采集", `实际 ${got.text}`);
});
check("缺字段的行不抛异常（老接口 / 手工造的行）", () => {
  for (const row of [null, undefined, {}, { last_poll_time: "2026-10-26T08:00:00" }]) {
    const got = portStatus(row);
    assert(got && typeof got.text === "string" && got.text, `行 ${JSON.stringify(row)} 没给出文案`);
  }
});
check("提示里带上两个原始状态（省掉一次 SSH）", () => {
  const got = portStatus({ admin_status: "up", oper_status: "down", last_poll_time: "2026-10-26T08:00:00" });
  assert(/管理态 up/.test(got.tip), `tip 缺管理态：${got.tip}`);
  assert(/运行态 down/.test(got.tip), `tip 缺运行态：${got.tip}`);
});

console.log("\n[2] 页面结构");
check("端口表里有「状态」列且绑了 portStatus", () => {
  const start = HTML.indexOf('v-show="page === \'ports\'"');
  assert(start >= 0, "找不到端口角色 section");
  const end = HTML.indexOf("</section>", start);
  const section = HTML.slice(start, end);
  assert(/label="状态"/.test(section), "端口表没有「状态」列");
  assert(/portStatus\(scope\.row\)/.test(section), "状态列没绑 portStatus");
});
check("状态列在「端口」之后、「注释」之前", () => {
  const start = HTML.indexOf('v-show="page === \'ports\'"');
  const section = HTML.slice(start, HTML.indexOf("</section>", start));
  const iPort = section.indexOf('prop="port_name"');
  const iStatus = section.indexOf('label="状态"');
  const iDesc = section.indexOf('prop="description"');
  assert(iPort >= 0 && iStatus >= 0 && iDesc >= 0, "三个列没找齐");
  assert(iPort < iStatus && iStatus < iDesc, `顺序不对：端口 ${iPort} / 状态 ${iStatus} / 注释 ${iDesc}`);
});
check("portStatus 已从 setup 导出（否则模板里取不到，整列空白）", () => {
  const marker = "roleType, linkTone, portStatus";
  assert(APP.includes(marker), "setup 的返回对象里没有 portStatus");
});

console.log("\n[3] 数据来源");
check("后端 list_ports 给了三个字段", () => {
  const SVC = fs.readFileSync(path.join(ROOT, "backend", "netpulse", "services.py"), "utf8");
  const start = SVC.indexOf("def list_ports(");
  assert(start >= 0, "找不到 list_ports");
  const block = SVC.slice(start, SVC.indexOf("\ndef ", start + 10));
  for (const field of ['"admin_status"', '"oper_status"', '"last_poll_time"']) {
    assert(block.includes(field), `list_ports 没返回 ${field}`);
  }
});

console.log("\n[4] 建议列要把它现形");
const suggestionText = new Function(`${cutFunction(APP, "suggestionText")}; return suggestionText;`)();
check("noconfig → 说清 MAC 数与对端，并给一个动作", () => {
  const text = suggestionText({
    port_name: "GigabitEthernet0/0/23", mac_count: 345,
    suggestion: { reason: "noconfig", peer: "17-2#_BZJ3" },
  });
  // 不带 MAC 数的提示等于没说——345 和 3 是两回事
  assert(/345/.test(text), `文案没带 MAC 数：${text}`);
  assert(/17-2#_BZJ3/.test(text), `文案没带对端：${text}`);
  assert(/该不该在/.test(text), `文案没给动作：${text}`);
});
check("没有对端也能出文案（「查不到对端」本身是结论）", () => {
  const text = suggestionText({
    port_name: "GigabitEthernet0/0/23", mac_count: 345,
    suggestion: { reason: "noconfig", peer: null },
  });
  assert(text && /345/.test(text), `实际 ${text}`);
});
check("「标为用户」候选排除这类口", () => {
  const start = APP.indexOf("const plainUserCandidates");
  assert(start >= 0, "找不到 plainUserCandidates");
  const block = APP.slice(start, APP.indexOf("}))", start));
  assert(/noconfig/.test(block), "候选里没排除「没配置却高 MAC」的口");
});

console.log(`\n===== 结果：${passed} 通过 / ${failures.length} 失败 =====`);
if (failures.length) {
  failures.forEach((f) => console.log(`  - ${f.name}: ${f.message}`));
  process.exit(1);
}
