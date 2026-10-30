// 设备状态页「筛选 / 排序 / 分页」逻辑验证（2026-10-30）
//
// 做法与 test/2026-10-27-switch-paging/test_switch_paging.js 一致：**不复制逻辑**，
// 直接加载真实的 frontend/static/app.js，用最小 Vue 桩把 setup() 跑起来，再对返回的
// ref / computed 断言。测的是线上那份代码。
//
// 重点验六件事：
//   ① 默认页长 15，总页数按全集算；
//   ② 排序对**全集**生效（跨页比较），不是「当前页内部排一次」；
//   ③ 设备名 / 管理 IP 是两列各自可排，IP 按每段数值比；
//   ④ 「未采到 / 样本不足」两个方向都沉底——**倒序也不许翻到第一屏**；
//   ⑤ 状态列正序 = 该看的在前，online 在最后；「只看异常」排除在线与人工停采；
//   ⑥ 条件一变回第 1 页，页码越界被夹回最后一页。
//
// 跑法：node test/2026-10-30-status-list/test_status_list.js

const fs = require("fs");
const path = require("path");

const APP_JS = path.join(__dirname, "..", "..", "frontend", "static", "app.js");

// ---------- 最小 Vue 桩 ----------
const watchers = [];
function makeRef(value) {
  return {
    get value() { return value; },
    set value(next) { value = next; },
  };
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
function flushWatchers() {
  watchers.forEach((w) => {
    const now = w.list.map((s) => s.value);
    const changed = now.some((v, i) => v !== w.last[i]);
    w.last = now;
    if (changed) w.cb(now, w.last);
  });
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

// ---------- 浏览器全局桩 ----------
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
// 记下最后一次请求的 URL：「端口」入口点的必须是台账那一份接口。
let lastFetch = null;
global.fetch = async (url) => {
  lastFetch = url;
  return { ok: true, status: 200, json: async () => ({ code: 0, data: [] }) };
};
global.ElementPlus = { install() {} };
global.ElementPlusLocaleZhCn = {};
global.Vue = VueStub;

// ---------- 加载真实 app.js ----------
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
function stateOf(row) { return row.display_state; }

// ---------- 造数据 ----------
// 47 台；IP 尾段故意与 id 反向，且含 .9 / .10 这类字符串序会排错的；
// 状态按 7 种轮转（保证每种都有）；每 7 台里另有 2 台「未采样」以外的异常分布。
const STATES = ["online", "snmp_down", "unreachable", "unconfigured", "stale", "paused", "never"];
const LABELS = {
  online: "在线", snmp_down: "SNMP 不可达", unreachable: "网络不可达",
  unconfigured: "未配置采集凭证", stale: "采样过期", paused: "人工停采", never: "未采样",
};
const rows = [];
for (let i = 1; i <= 47; i += 1) {
  const display = STATES[(i - 1) % STATES.length];
  rows.push({
    id: i,
    name: `sw-${String(i).padStart(2, "0")}`,
    ip_address: `10.0.0.${48 - i}`,
    is_active: true,
    state: display === "paused" || display === "never" ? null : display,
    observed_at: display === "never" ? null : "2026-10-30T10:00:00",
    state_since: "2026-10-30T09:00:00",
    display_state: display,
    state_label: LABELS[display],
    note: null,
    icmp_ok: null,
    icmp_rtt_ms: null,
    snmp_ok: null,
    uptime_seconds: display === "never" ? null : 1000 * i,
    // 每 7 台里 1 台「未采到」（load 开着、值为 NULL），1 台负载开关关掉（未启用）
    cpu_percent: (i % 7 === 0 || i % 7 === 1) ? null : 10 + i,
    mem_percent: i % 7 === 0 ? null : 20 + i,
    load_enabled: i % 7 !== 1,
    collect_ok: true,
    last_error: null,
    round_no: 1,
    availability: {
      "24h": i % 3 === 0
        ? { samples: 3, coverage: 0.1, availability: null, displayable: false, collect_rate: 1 }
        : { samples: 100, coverage: 0.95, availability: (i % 50) / 50, displayable: true, collect_rate: 1 },
      "7d": { samples: 100, coverage: 0.9, availability: (i % 40) / 40, displayable: true, collect_rate: 1 },
      "180d": { samples: 100, coverage: 0.9, availability: (i % 30) / 30, displayable: true, collect_rate: 1 },
    },
    flapping: false,
    paused: display === "paused",
    paused_info: display === "paused" ? { paused_at: "2026-10-30T08:00:00", note: "更换" } : null,
  });
}
b.statusData.value = {
  summary: { period_sec: 150, stalled: false, load_enabled: true, load_every_rounds: 10 },
  switches: rows,
};

console.log("\n[设备状态列表：分页]");

check("默认页长 15，总页数按全集算（47 台 → 4 页）", () => {
  assert(b.statusPageSize.value === 15, `页长应为 15，实际 ${b.statusPageSize.value}`);
  assert(b.statusTotal.value === 47, `总数应为 47，实际 ${b.statusTotal.value}`);
  assert(b.statusRows.value.length === 15, `第 1 页应为 15 行，实际 ${b.statusRows.value.length}`);
  b.statusCurrentPage.value = 4;
  assert(b.statusRows.value.length === 2, `第 4 页应为 2 行，实际 ${b.statusRows.value.length}`);
});

check("page-sizes 为 15 / 30 / 50（默认 15）", () => {
  assert(JSON.stringify(b.statusPageSizes) === JSON.stringify([15, 30, 50]),
    `实际 ${JSON.stringify(b.statusPageSizes)}`);
});

console.log("\n[设备状态列表：排序]");

check("默认 IP 正序，且对全集生效（第 1 页首行是最小 IP）", () => {
  b.statusCurrentPage.value = 1;
  // i=1..47 对应尾段 47..1，最小 IP 是 .1（i=47 那台）
  const first = b.statusRows.value[0];
  assert(first.ip_address === "10.0.0.1", `首行应为 10.0.0.1，实际 ${first.ip_address}`);
});

check("IP 按每段数值比：.9 在 .10 之前", () => {
  b.statusPageSize.value = 50;
  flushWatchers();
  const ips = b.statusRows.value.map((r) => r.ip_address);
  const idx9 = ips.indexOf("10.0.0.9");
  const idx10 = ips.indexOf("10.0.0.10");
  assert(idx9 !== -1 && idx10 !== -1, "50 行里应同时含 .9 与 .10");
  assert(idx9 < idx10, `字符串序会把 .10 排在 .9 前面，实际 .9@${idx9} / .10@${idx10}`);
});

check("IP 降序对全集生效：第 1 页首行是全表最大 IP（跨页比较）", () => {
  b.statusPageSize.value = 15;
  flushWatchers();
  b.onStatusSortChange({ prop: "ip_address", order: "descending" });
  const first = b.statusRows.value[0];
  assert(first.ip_address === "10.0.0.47", `降序首行应为 .47，实际 ${first.ip_address}`);
  b.statusCurrentPage.value = 2;
  // 第 2 页首行必须小于第 1 页末行（全序），而不是从页内最大值重新开始
  assert(Number(b.statusRows.value[0].ip_address.split(".")[3]) < 33,
    `第 2 页首行应接在第 1 页之后，实际 ${b.statusRows.value[0].ip_address}`);
});

check("设备名列可独立排序（按名称）", () => {
  b.statusPageSize.value = 50;
  flushWatchers();
  b.onStatusSortChange({ prop: "name", order: "descending" });
  assert(b.statusRows.value[0].name === "sw-47", `名称降序首行应为 sw-47，实际 ${b.statusRows.value[0].name}`);
});

check("状态列正序 = 该看的在前，online 最后", () => {
  b.onStatusSortChange({ prop: "display_state", order: "ascending" });
  const first = b.statusRows.value[0];
  assert(stateOf(first) === "snmp_down", `正序首行应为 snmp_down，实际 ${stateOf(first)}`);
  const all = b.statusRows.value;
  assert(stateOf(all[all.length - 1]) === "online",
    `正序末行应为 online，实际 ${stateOf(all[all.length - 1])}`);
});

check("CPU 列：未采到 / 未启用沉底，**倒序也不翻到最前**", () => {
  b.onStatusSortChange({ prop: "cpu_percent", order: "descending" });
  const desc = b.statusRows.value;
  const lastDesc = desc[desc.length - 1];
  assert(lastDesc.cpu_percent === null || !lastDesc.load_enabled,
    `降序末行应为「未采到 / 未启用」，实际 ${lastDesc.name} cpu=${lastDesc.cpu_percent} load=${lastDesc.load_enabled}`);
  const numeric = desc.filter((r) => r.load_enabled && r.cpu_percent !== null);
  assert(desc[0].cpu_percent !== null && desc[0].cpu_percent >= numeric[1].cpu_percent,
    `降序首行应是最大数值，实际 ${desc[0].cpu_percent}`);

  b.onStatusSortChange({ prop: "cpu_percent", order: "ascending" });
  const asc = b.statusRows.value;
  const lastAsc = asc[asc.length - 1];
  assert(lastAsc.cpu_percent === null || !lastAsc.load_enabled,
    `正序末行也应为「未采到 / 未启用」，实际 ${lastAsc.name}`);
  // 关键回归：未采到不许被当成 0 排在最前
  assert(!(asc[0].cpu_percent === null && asc[0].load_enabled),
    `正序首行不该是「未采到」，实际 ${asc[0].name}`);
});

check("可用性列：displayable=false（样本不足）沉底，两个方向都一样", () => {
  b.onStatusSortChange({ prop: "availability_24h", order: "ascending" });
  const asc = b.statusRows.value;
  assert(asc[asc.length - 1].availability["24h"].displayable === false,
    `正序末行应为样本不足，实际 ${asc[asc.length - 1].name}`);
  b.onStatusSortChange({ prop: "availability_24h", order: "descending" });
  const desc = b.statusRows.value;
  assert(desc[desc.length - 1].availability["24h"].displayable === false,
    `降序末行应为样本不足，实际 ${desc[desc.length - 1].name}`);
});

console.log("\n[设备状态列表：筛选]");

check("关键字搜设备名", () => {
  b.onStatusSortChange({ prop: "ip_address", order: "ascending" });
  b.statusQuery.value = "sw-1";
  flushWatchers();
  // sw-10..sw-19 共 10 台（sw-01 不含子串 sw-1）
  assert(b.statusTotal.value === 10, `应命中 10 台，实际 ${b.statusTotal.value}`);
});

check("关键字搜管理 IP", () => {
  b.statusQuery.value = "10.0.0.4";
  flushWatchers();
  // .4 / .40 ~ .47 共 9 台
  assert(b.statusTotal.value === 9, `应命中 9 台，实际 ${b.statusTotal.value}`);
});

check("关键字的筛选条件一变就回第 1 页", () => {
  b.statusQuery.value = "";
  flushWatchers();
  b.statusPageSize.value = 15;
  flushWatchers();
  b.statusCurrentPage.value = 3;
  b.statusQuery.value = "sw-0";
  flushWatchers();
  assert(b.statusCurrentPage.value === 1, `筛选后应回第 1 页，实际 ${b.statusCurrentPage.value}`);
  assert(b.statusTotal.value === 9, `sw-0 应命中 9 台，实际 ${b.statusTotal.value}`);
});

check("状态筛选逐项生效（含未采样 / 采样过期）", () => {
  b.statusQuery.value = "";
  flushWatchers();
  b.statusStateFilter.value = "never";
  flushWatchers();
  const all = b.statusRows.value;
  assert(all.length === 6, `never 应 6 台，实际 ${all.length}`);
  assert(all.every((r) => r.display_state === "never"), "结果里混进了别的状态");
  b.statusStateFilter.value = "stale";
  flushWatchers();
  assert(b.statusRows.value.every((r) => r.display_state === "stale"), "stale 筛选结果不对");
  b.statusStateFilter.value = "";
  flushWatchers();
});

check("「只看异常」排除在线与人工停采，保留未采样 / 采样过期", () => {
  b.statusPageSize.value = 50;      // 一页看完，才能查全集里出现过哪些状态
  b.statusAbnormalOnly.value = true;
  flushWatchers();
  const all = b.statusRows.value;
  const states = new Set(all.map(stateOf));
  assert(all.length === 34, `应剩 34 台（47 − 在线 7 − 人工停采 6），实际 ${all.length}`);
  assert(!states.has("online"), "「只看异常」里不该有在线");
  assert(!states.has("paused"), "「只看异常」里不该有人工停采");
  assert(states.has("never") && states.has("stale"), "未采样 / 采样过期应算异常");
  b.statusAbnormalOnly.value = false;
  flushWatchers();
});

check("筛选后总数为 0 时不崩（空结果）", () => {
  b.statusQuery.value = "不存在的设备名";
  flushWatchers();
  assert(b.statusTotal.value === 0, `应为 0，实际 ${b.statusTotal.value}`);
  assert(b.statusRows.value.length === 0, "空结果不该还有行");
  b.statusQuery.value = "";
  flushWatchers();
});

console.log("\n[设备状态列表：页码夹紧]");

check("页长改成 50 后页码夹回第 1 页，且一次给出全部 47 行", () => {
  b.statusQuery.value = "";
  b.statusStateFilter.value = "";
  b.statusAbnormalOnly.value = false;
  flushWatchers();
  b.statusCurrentPage.value = 3;
  b.statusPageSize.value = 50;
  flushWatchers();
  assert(b.statusCurrentPage.value === 1, `应夹回第 1 页，实际 ${b.statusCurrentPage.value}`);
  assert(b.statusRows.value.length === 47, `应 47 行，实际 ${b.statusRows.value.length}`);
});

check("数据变少（47 → 10 台）后页码夹回最后一页", () => {
  b.statusPageSize.value = 15;
  flushWatchers();
  b.statusCurrentPage.value = 3;
  b.statusData.value = Object.assign({}, b.statusData.value, { switches: rows.slice(0, 10) });
  flushWatchers();
  assert(b.statusCurrentPage.value === 1, `应夹回第 1 页，实际 ${b.statusCurrentPage.value}`);
  assert(b.statusRows.value.length === 10, `应 10 行，实际 ${b.statusRows.value.length}`);
});

// 2026-10-30 同一轮：设备名点开详情、端口点开端口面板。后者**必须复用**台账那份
// （`openPortPanel` + `port-panel-body`），所以模板这一侧也钉一下——逻辑测不到模板。
console.log("\n[设备状态列表：设备名 / 端口 两个点击入口]");

const HTML = fs.readFileSync(
  path.join(__dirname, "..", "..", "frontend", "static", "index.html"), "utf8");
// 锚点要用 `v-show` 那一段：`page === 'status'` 在侧栏导航里也出现一次，
// 从那里开始切会把台账整块也圈进来（台账本来就有 `scope.row.port_count`）。
const statusSeg = HTML.slice(
  HTML.indexOf("\"page === 'status'\""), HTML.indexOf("设备详情 · "));

check("点「端口」走的是台账那份 openPortPanel，请求同一个端口面板接口", () => {
  assert(typeof b.openPortPanel === "function", "setup 必须导出 openPortPanel");
  b.portPanelVisible.value = false;
  // 状态行只有 id / name / ports_*，确认它够用（不需要台账的 port_count）
  b.openPortPanel({ id: 42, name: "sw-42", ports_up: 6, ports_total: 8 });
  assert(b.portPanelVisible.value === true, "应打开端口弹层");
  assert(b.portPanelRow.value && b.portPanelRow.value.id === 42,
    `弹层应绑定这一行，实际 ${b.portPanelRow.value && b.portPanelRow.value.id}`);
  assert(lastFetch === "/api/v1/switches/42/port-panel",
    `应请求 /api/v1/switches/42/port-panel，实际 ${lastFetch}`);
});

check("端口弹层全站只有一份（设备状态页没另造一套）", () => {
  const dialogs = HTML.split('v-model="portPanelVisible"').length - 1;
  assert(dialogs === 1, `端口弹层应只有 1 处，实际 ${dialogs}`);
  const opens = HTML.split("openPortPanel(scope.row)").length - 1;
  assert(opens === 2, `openPortPanel 应恰好两处（台账 + 设备状态），实际 ${opens}`);
  assert(statusSeg.indexOf("openPortPanel(scope.row)") !== -1, "设备状态页的端口列没绑 openPortPanel");
});

check("端口列 0 口置灰（用 ports_total，这个接口没有 port_count）", () => {
  assert(statusSeg.indexOf(':disabled="!scope.row.ports_total"') !== -1,
    "端口列没按 0 口置灰");
  // 只认表达式形态：注释里提到这个列名是为了解释为什么不用它
  assert(statusSeg.indexOf("scope.row.port_count") === -1,
    "设备状态接口没有 port_count，模板里不该拿它当判据");
});

check("设备名点击仍然开详情抽屉，且不被整行点击抢走", () => {
  assert(statusSeg.indexOf('@click.stop="openStatusDetail(scope.row)"') !== -1,
    "设备名应仍然 @click.stop 开详情");
});

console.log(`\n通过 ${passed} 项，失败 ${failures.length} 项`);
process.exit(failures.length ? 1 : 0);
