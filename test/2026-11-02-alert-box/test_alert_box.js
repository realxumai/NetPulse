// 设备状态页「告警提示框」逻辑验证（2026-11-02，V7 §26.8）
//
// 做法与 test/2026-10-30-status-list/test_status_list.js 一致：**不复制逻辑**，
// 直接加载真实的 frontend/static/app.js，用最小 Vue 桩把 setup() 跑起来，
// 再对返回的 `statusAlerts()` 断言。测的是线上那份代码。
//
// 重点验七件事：
//   ① 「轮子在跑但一台都没采到」必须成为**第一条**，且带着库里的失败原因原文
//      （2026-10-30 那次 fd 泄漏缺的就是这一行）；
//   ② 这一条与停摆同时成立时**合并成一条**，不重复报两遍；
//   ③ 纯停摆（没有轮次结果）仍走原文案，「不是这批设备同时掉线」不许丢；
//   ④ **任何一条都不许出现「离线」字样**（文案纪律 §26.7）；
//   ⑤ 停摆时**不再列逐台异常计数**（那时每一行都被降成「采样过期」，计数无意义）；
//   ⑥ 未释放阻断记录单独一条；全绿且全在线时**整框为空**（不发「正常」）；
//   ⑦ 新前端 + 旧后端（缺 `last_round`）要显式说「后端版本过旧」，不能静默当正常。
//
// 跑法：node test/2026-11-02-alert-box/test_alert_box.js

const fs = require("fs");
const path = require("path");

const APP_JS = path.join(__dirname, "..", "..", "frontend", "static", "app.js");
const INDEX_HTML = path.join(__dirname, "..", "..", "frontend", "static", "index.html");

// ---------- 最小 Vue 桩 ----------
const watchers = [];
function makeRef(value) {
  return { get value() { return value; }, set value(next) { value = next; } };
}
function makeComputed(fnOrOptions) {
  const get = typeof fnOrOptions === "function" ? fnOrOptions : fnOrOptions.get;
  const set = typeof fnOrOptions === "function" ? null : fnOrOptions.set;
  const box = {};
  Object.defineProperty(box, "value", {
    get() { return get(); },
    set(next) { if (set) set(next); else throw new Error("computed 是只读的"); },
    configurable: true,
  });
  return box;
}
function makeWatch(sources, cb) {
  const list = Array.isArray(sources) ? sources : [sources];
  watchers.push({ list, cb, last: list.map((s) => s.value) });
}

let capturedOptions = null;
const VueStub = {
  createApp(options) {
    capturedOptions = options;
    const chain = { use() { return chain; }, component() { return chain; }, mount() { return chain; } };
    return chain;
  },
  ref: makeRef,
  computed: makeComputed,
  watch: makeWatch,
  onMounted() {},
  onUnmounted() {},
  nextTick() { return Promise.resolve(); },
};

const storage = new Map();
const storageStub = {
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => storage.set(k, String(v)),
  removeItem: (k) => storage.delete(k),
};
global.sessionStorage = storageStub;
global.localStorage = storageStub;
global.document = {
  createElement: () => ({ style: {}, appendChild() {}, setAttribute() {}, addEventListener() {} }),
  addEventListener() {},
  removeEventListener() {},
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  body: { appendChild() {}, removeChild() {}, classList: { add() {}, remove() {} } },
};
global.window = {
  innerWidth: 1600,
  addEventListener() {},
  removeEventListener() {},
  open() {},
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  location: { href: "", reload() {} },
};
global.location = global.window.location;
global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ code: 0, data: [] }) });
global.ElementPlus = { install() {} };
global.ElementPlusLocaleZhCn = {};
global.Vue = VueStub;

const src = fs.readFileSync(APP_JS, "utf8");
(0, eval)(src);
if (!capturedOptions || typeof capturedOptions.setup !== "function") {
  console.error("未能捕获 setup()，桩可能与 app.js 结构不符");
  process.exit(2);
}
const b = capturedOptions.setup();

// ---------- 断言工具 ----------
let passed = 0;
const failures = [];
function check(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (exc) {
    failures.push(name);
    console.log(`  FAIL  ${name}\n        ${exc && exc.message}`);
  }
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}
function isoAgo(seconds) {
  return new Date(Date.now() - seconds * 1000).toISOString().replace(/\.\d+Z$/, "Z");
}

// ---------- 造数据 ----------
const LABELS = {
  online: "在线", snmp_down: "SNMP 不可达", unreachable: "网络不可达",
  unconfigured: "未配置采集凭证", stale: "采样过期", paused: "人工停采", never: "未采样",
};
function row(id, display) {
  // 2026-11-04：状态与采样拆成两个正交维度（§26.3）。`stale` **不再是一种设备状态**，
  // 它只是「采样过期」；设备侧仍是 `online`。夹具必须两个字段都给——
  // `statusSummaryRows()` 按 `reach_state` 汇总，只给 `state` 会让「1 台不在线」
  // 那条**凭空消失**（⑥c 就是这么红的），而这不是功能坏了，是夹具停在拆维之前。
  const reach = display === "stale" ? "online" : display;
  return {
    id, name: `sw-${id}`, ip_address: `10.0.0.${id}`, is_active: true,
    state: reach,
    reach_state: reach,
    reach_label: LABELS[reach],
    freshness: display === "stale" ? "stale" : "fresh",
    freshness_label: display === "stale" ? "采样过期" : "新鲜",
    age_sec: display === "stale" ? 1200 : 120,
    observed_at: isoAgo(120), state_since: isoAgo(600),
    display_state: display, state_label: LABELS[display],
    ports_total: 48, ports_up: 40, cpu_percent: 12, mem_percent: 30,
    load_enabled: true, collect_ok: true, last_error: null, round_no: 1, flapping: false,
    paused: false, paused_info: null,
    availability: {
      "24h": { samples: 100, coverage: 0.9, availability: 0.99, displayable: true, collect_rate: 0.98 },
      "7d": { samples: 400, coverage: 0.9, availability: 0.98, displayable: true, collect_rate: 0.97 },
      "180d": { samples: 900, coverage: 0.9, availability: 0.97, displayable: true, collect_rate: 0.96 },
    },
  };
}
function data(summary, displays) {
  return { summary, switches: displays.map((d, i) => row(i + 1, d)) };
}
const HEALTHY = {
  period_sec: 150, stalled: false, stall_threshold_sec: 300, last_collect_at: isoAgo(60),
  load_enabled: true, load_every_rounds: 10, open_block_records: 0,
  last_round: { started_at: isoAgo(60), settled: true, success: 76, attempted: 77,
                counts: { success: 76, unreachable: 1 }, first_error: "unreachable: icmp_failed: exit=1" },
};

console.log("\n[告警提示框：六条判据]");

check("① 全量失败轮排第一，且带库里的失败原因原文", () => {
  const alerts = b.statusAlerts(data({
    ...HEALTHY, stalled: true,
    last_round: { started_at: isoAgo(90), settled: true, success: 0, attempted: 77,
                  counts: { failure: 77 }, first_error: "OSError: [Errno 24] Too many open files" },
  }, new Array(77).fill("stale")));
  assert(alerts.length >= 1, "全量失败轮必须至少有一条");
  assert(alerts[0].level === "error", `第一条应是 error，实际 ${alerts[0].level}`);
  assert(/77 台全部采集失败，一台都没采到/.test(alerts[0].title), `标题不对：${alerts[0].title}`);
  assert(alerts[0].detail.indexOf("[Errno 24] Too many open files") !== -1,
    `原因原文没端上来：${alerts[0].detail}`);
});

check("② 与停摆同时成立时合并成一条，不重复报两遍", () => {
  const alerts = b.statusAlerts(data({
    ...HEALTHY, stalled: true,
    last_round: { started_at: isoAgo(90), settled: true, success: 0, attempted: 77,
                  counts: { failure: 77 }, first_error: "OSError: [Errno 24]" },
  }, new Array(77).fill("stale")));
  const stallLines = alerts.filter((a) => /采集已停摆|全部采集失败/.test(a.title));
  assert(stallLines.length === 1, `停摆与全量失败应合并成一条，实际 ${stallLines.length} 条`);
  assert(/阈值 300 秒/.test(alerts[0].detail), `合并后仍要带停摆阈值：${alerts[0].detail}`);
});

check("③ 纯停摆（没有轮次结果）走原文案，「不是这批设备同时掉线」不许丢", () => {
  const alerts = b.statusAlerts(data({ ...HEALTHY, stalled: true, last_round: null },
    new Array(77).fill("stale")));
  assert(alerts.length === 1, `应只有停摆一条，实际 ${alerts.length}`);
  assert(/采集已停摆/.test(alerts[0].title), `标题不对：${alerts[0].title}`);
  assert(alerts[0].detail.indexOf("不是这批设备同时掉线") !== -1,
    `D16 那句文案丢了：${alerts[0].detail}`);
});

check("④ 任何一条都不出现「离线」", () => {
  const fixtures = [
    data(HEALTHY, ["online", "unreachable", "snmp_down"]),
    data({ ...HEALTHY, stalled: true, last_round: { started_at: isoAgo(90), settled: true, success: 0, attempted: 77, counts: { failure: 77 }, first_error: "x" } }, new Array(77).fill("stale")),
    data({ ...HEALTHY, open_block_records: 2 }, ["online", "paused"]),
  ];
  for (const fixture of fixtures) {
    for (const item of b.statusAlerts(fixture)) {
      const text = item.title + (item.detail || "");
      assert(text.indexOf("离线") === -1, `文案纪律：出现了「离线」——${text}`);
    }
  }
});

check("⑤ 停摆时不列逐台异常计数", () => {
  const alerts = b.statusAlerts(data({ ...HEALTHY, stalled: true }, new Array(77).fill("stale")));
  assert(!alerts.some((a) => /台不在线/.test(a.title)),
    `停摆时逐台计数无信息量：${JSON.stringify(alerts)}`);
});

check("⑥a 未释放阻断记录单独一条并给出去处", () => {
  const alerts = b.statusAlerts(data({ ...HEALTHY, open_block_records: 2 }, ["online", "online"]));
  const line = alerts.find((a) => /2 条阻断记录尚未释放/.test(a.title));
  assert(line, `没有阻断那一条：${JSON.stringify(alerts)}`);
  assert(line.detail.indexOf("阻断记录") !== -1, `要指路到「准入 → 阻断记录」：${line.detail}`);
  assert(line.level === "warning", `未释放不是采集故障，应 warning：${line.level}`);
});

check("⑥b 全在线、有阻断为 0、轮次正常 → 整框为空（不发「正常」）", () => {
  const alerts = b.statusAlerts(data({ ...HEALTHY,
    last_round: { started_at: isoAgo(60), settled: true, success: 77, attempted: 77, counts: { success: 77 }, first_error: null },
  }, new Array(77).fill("online")));
  assert(alerts.length === 0, `全绿不该有任何提示：${JSON.stringify(alerts)}`);
});

check("⑥c 有 1 台不在线时给计数并指向「只看异常」", () => {
  const alerts = b.statusAlerts(data(HEALTHY, [...new Array(76).fill("online"), "unreachable"]));
  assert(alerts.length === 1, `应只有一条：${JSON.stringify(alerts)}`);
  assert(/1 台不在线/.test(alerts[0].title), `标题不对：${alerts[0].title}`);
  assert(alerts[0].detail.indexOf("网络不可达 1 台") !== -1, `要列出台数：${alerts[0].detail}`);
  assert(alerts[0].detail.indexOf("只看异常") !== -1, `要指向筛选器：${alerts[0].detail}`);
});

check("⑦ 缺 last_round（新前端 + 旧后端）要显式说版本过旧", () => {
  const legacy = { ...HEALTHY };
  delete legacy.last_round;
  const alerts = b.statusAlerts(data(legacy, ["online", "online"]));
  const line = alerts.find((a) => /后端版本过旧/.test(a.title));
  assert(line, `缺字段必须明说：${JSON.stringify(alerts)}`);
  assert(line.level === "warning", "版本不齐是 warning，不是静默");
});

console.log("\n[模板接线]");

const HTML = fs.readFileSync(INDEX_HTML, "utf8");
const start = HTML.indexOf('v-show="page === \'status\'"');
const statusSeg = HTML.slice(start, start + 12000);

check("提示框只有一处渲染，且走 statusAlerts(statusData)", () => {
  const uses = (HTML.match(/statusAlerts\(statusData\)/g) || []).length;
  assert(uses === 2, `v-if 与 v-for 各一处，应 2 处，实际 ${uses}`);
  assert(statusSeg.indexOf('class="st-alerts"') !== -1, "状态页段里没有 .st-alerts 容器");
});

check("原来那条独立停摆横幅已并入提示框（同一条判据不许画两遍）", () => {
  assert(statusSeg.indexOf("statusData.summary.stalled\"") === -1,
    "还留着独立的 stalled el-alert，会与提示框重复");
  const appSrc = fs.readFileSync(APP_JS, "utf8");
  assert(appSrc.indexOf("采集已停摆：") !== -1, "停摆文案必须在 app.js 里保下来");
});

check("提示框不引用接口没给的字段（前端不做计数）", () => {
  assert(statusSeg.indexOf("scope.row.handled") === -1, "库里没有「已处理」这一路的可用口径");
});

console.log(`\n通过 ${passed} 项，失败 ${failures.length} 项`);
process.exit(failures.length ? 1 : 0);
