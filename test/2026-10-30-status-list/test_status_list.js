// 设备状态页「筛选 / 排序 / 分页」逻辑验证（2026-10-30）
//
// 做法与 test/2026-10-27-switch-paging/test_switch_paging.js 一致：**不复制逻辑**，
// 直接加载真实的 frontend/static/app.js，用最小 Vue 桩把 setup() 跑起来，再对返回的
// ref / computed 断言。测的是线上那份代码。
//
// 重点验六件事：
//   ① 默认页长 20（2026-11-23 全站统一，原为 15），总页数按全集算；
//   ② 排序对**全集**生效（跨页比较），不是「当前页内部排一次」；
//   ③ 设备名 / 管理 IP 是两列各自可排，IP 按每段数值比；
//   ④ 「未采到 / 样本不足」两个方向都沉底——**倒序也不许翻到第一屏**；
//   ⑤ 状态列正序 = 该看的在前，online 在最后；「只看异常」= 设备侧不在线 或 采样过期；
//   ⑥ 条件一变回第 1 页，页码越界被夹回最后一页；
//   ⑦ **设备状态与采样过期是两个维度**（2026-11-04）：同一行可以 `reach_state=online`
//      且 `freshness=stale`，前者不被后者改写；状态下拉只筛设备侧，过期走独立开关。
//      这一条是本次拆维的核心回归——把 `reach_state` 混回 `display_state` 即红。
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
// 2026-11-04：状态列按 `reach_state`（设备侧），采样列按 `freshness`。
// **不再用 `display_state`**——那是混维派生值，采样过期会把在线盖掉。
function stateOf(row) { return row.reach_state; }

// ---------- 造数据 ----------
// 47 台；IP 尾段故意与 id 反向，且含 .9 / .10 这类字符串序会排错的；
// 设备侧 6 种状态轮转；**采样新鲜度独立轮转**（每 5 台一台过期），
// 这样「在线但采样过期」这种行一定存在——它是这次拆维要钉住的形状。
const REACH_STATES = ["online", "snmp_down", "unreachable", "unconfigured", "paused", "never"];
const LABELS = {
  online: "在线", snmp_down: "SNMP 不可达", unreachable: "网络不可达",
  unconfigured: "未配置采集凭证", stale: "采样过期", paused: "人工停采", never: "未采样",
};
const FRESH_LABELS = { fresh: "新鲜", stale: "采样过期", never: "从未采样" };
const rows = [];
for (let i = 1; i <= 47; i += 1) {
  const reach = REACH_STATES[(i - 1) % REACH_STATES.length];
  const isStale = i % 5 === 0 && reach !== "never";
  const freshness = reach === "never" ? "never" : (isStale ? "stale" : "fresh");
  // 兼容字段仍按**旧的互斥链**算，用来证明它确实会混维（与 reach 对比）
  const display = reach === "paused" ? "paused"
    : (reach === "never" ? "never" : (isStale ? "stale" : reach));
  rows.push({
    id: i,
    name: `sw-${String(i).padStart(2, "0")}`,
    ip_address: `10.0.0.${48 - i}`,
    is_active: true,
    state: reach === "paused" || reach === "never" ? null : reach,
    observed_at: reach === "never" ? null : "2026-10-30T10:00:00",
    state_since: "2026-10-30T09:00:00",
    reach_state: reach,
    reach_label: LABELS[reach],
    freshness,
    freshness_label: FRESH_LABELS[freshness],
    age_sec: reach === "never" ? null : (isStale ? 900 : 30),
    display_state: display,
    state_label: LABELS[display],
    note: null,
    icmp_ok: null,
    icmp_rtt_ms: null,
    snmp_ok: null,
    uptime_seconds: reach === "never" ? null : 1000 * i,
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
    paused: reach === "paused",
    paused_info: reach === "paused" ? { paused_at: "2026-10-30T08:00:00", note: "更换" } : null,
  });
}
b.statusData.value = {
  summary: {
    period_sec: 150, stalled: false, load_enabled: true, load_every_rounds: 10,
    fresh_labels: FRESH_LABELS,
    fresh_counts: rows.reduce((acc, r) => {
      acc[r.freshness] = (acc[r.freshness] || 0) + 1; return acc;
    }, {}),
    reach_counts: rows.reduce((acc, r) => {
      acc[r.reach_state] = (acc[r.reach_state] || 0) + 1; return acc;
    }, {}),
  },
  switches: rows,
};

console.log("\n[设备状态列表：分页]");

// 2026-11-23：全站列表口径统一（默认 20、页长上限 500），原来这里是 15 / 30 / 50。
check("默认页长 20，总页数按全集算（47 台 → 3 页）", () => {
  assert(b.statusPageSize.value === 20, `页长应为 20，实际 ${b.statusPageSize.value}`);
  assert(b.statusTotal.value === 47, `总数应为 47，实际 ${b.statusTotal.value}`);
  assert(b.statusRows.value.length === 20, `第 1 页应为 20 行，实际 ${b.statusRows.value.length}`);
  b.statusCurrentPage.value = 3;
  assert(b.statusRows.value.length === 7, `第 3 页应为 7 行，实际 ${b.statusRows.value.length}`);
});

check("page-sizes 为 20 / 50 / 100 / 200 / 500（默认 20）", () => {
  assert(JSON.stringify(b.statusPageSizes) === JSON.stringify([20, 50, 100, 200, 500]),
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
  b.onStatusSortChange({ prop: "reach_state", order: "ascending" });
  const first = b.statusRows.value[0];
  assert(stateOf(first) === "snmp_down", `正序首行应为 snmp_down，实际 ${stateOf(first)}`);
  const all = b.statusRows.value;
  assert(stateOf(all[all.length - 1]) === "online",
    `正序末行应为 online，实际 ${stateOf(all[all.length - 1])}`);
});

check("采样列正序 = 过期最前、新鲜最后", () => {
  b.onStatusSortChange({ prop: "freshness", order: "ascending" });
  const all = b.statusRows.value;
  assert(all[0].freshness === "stale", `采样列正序首行应为 stale，实际 ${all[0].freshness}`);
  assert(all[all.length - 1].freshness === "fresh",
    `采样列正序末行应为 fresh，实际 ${all[all.length - 1].freshness}`);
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

check("状态筛选逐项生效（设备侧，只剩 reach 六态）", () => {
  b.statusQuery.value = "";
  flushWatchers();
  b.statusStateFilter.value = "never";
  flushWatchers();
  const all = b.statusRows.value;
  assert(all.length === 7, `never 应 7 台，实际 ${all.length}`);
  assert(all.every((r) => r.reach_state === "never"), "结果里混进了别的状态");
  // 「采样过期」**不再是状态筛选项**（2026-11-04）：它属于另一个维度，
  // 混进来就等于允许用设备状态的口径去筛采样问题。
  b.statusStateFilter.value = "stale";
  flushWatchers();
  assert(b.statusTotal.value === 0, `「采样过期」不该能当设备状态筛，实际命中 ${b.statusTotal.value}`);
  b.statusStateFilter.value = "";
  flushWatchers();
});

check("「只看采样过期」是独立维度，与设备状态互不影响", () => {
  b.statusPageSize.value = 50;
  b.statusStaleOnly.value = true;
  flushWatchers();
  const all = b.statusRows.value;
  assert(all.length === 8, `采样过期应 8 台，实际 ${all.length}`);
  assert(all.every((r) => r.freshness === "stale"), "结果里混进了非过期行");
  // ★ 核心回归：过期不许改写设备状态。这一组里必须同时存在 online 与 paused
  //   两种 reach——它们都"在线/在册"，只是数据旧了。
  const reachSet = new Set(all.map((r) => r.reach_state));
  assert(reachSet.has("online"), "「在线但采样过期」这种行必须存在，否则这条用例没覆盖到");
  assert(reachSet.has("paused"), "人工停采的台也会有采样过期，两个维度本就不互斥");
  b.statusStaleOnly.value = false;
  flushWatchers();
});

check("设备状态与采样不会互相覆盖（同一行两个字段并存）", () => {
  b.statusPageSize.value = 50;
  b.statusStateFilter.value = "online";
  flushWatchers();
  const online = b.statusRows.value;
  assert(online.length > 0, "应存在在线设备");
  const staleOnline = online.filter((r) => r.freshness === "stale");
  assert(staleOnline.length > 0, "应存在「在线但采样过期」的行");
  const row = staleOnline[0];
  // 两个字段同时成立：状态是 online，采样是 stale，且带得出「多旧」
  assert(row.reach_state === "online" && row.freshness === "stale",
    `同一行应为 online/stale，实际 ${row.reach_state}/${row.freshness}`);
  assert(row.age_sec !== null && row.age_sec > 0, "过期行必须带 age_sec，否则界面写不出「数据 N 分钟前」");
  // 兼容字段此时会被混维成 stale——它还在，但新界面不再拿它画状态列
  assert(row.display_state === "stale", "兼容字段 display_state 应仍是旧链的结果");
  b.statusStateFilter.value = "";
  flushWatchers();
});

check("「只看异常」= 设备侧不在线 或 采样过期（两个维度任一）", () => {
  b.statusPageSize.value = 50;      // 一页看完，才能查全集里出现过哪些状态
  b.statusAbnormalOnly.value = true;
  flushWatchers();
  const all = b.statusRows.value;
  const states = new Set(all.map(stateOf));
  // 47 − 在线 8 − 人工停采 8 = 31；再加上「在线/停采但采样过期」的 3 台 = 34
  assert(all.length === 34, `应剩 34 台，实际 ${all.length}`);
  // **「在线」本身不再是排除条件**（2026-11-04）：拆维后「在线但采样过期」必须留在
  // 异常集合里——数据旧了也是「不知道」。排除的只有「在线 **且** 新鲜」这一类。
  assert(!all.some((r) => r.reach_state === "online" && r.freshness === "fresh"),
    "「在线且新鲜」的行不该出现在「只看异常」里");
  assert(all.some((r) => r.reach_state === "online" && r.freshness === "stale"),
    "「在线但采样过期」应保留在异常里（这正是拆维要保住的信息）");
  assert(!all.some((r) => r.reach_state === "paused" && r.freshness !== "stale"),
    "人工停采且采样新鲜的台不该进异常");
  assert(states.has("never"), "未采样应算异常");
  // 过期只由 freshness 判，不再是某个 reach 态
  assert(all.some((r) => r.freshness === "stale"), "采样过期应算异常");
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
  b.statusStaleOnly.value = false;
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

console.log("\n[设备状态列表：30 秒自动刷新]");

// 这一段测的是 2026-11-04 加的定时刷新。`onMounted` 在上面是桩、定时器不会自己起，
// 所以直接驱动 `statusAutoTick()`；判据 `shouldAutoRefresh()` 单独可测——
// **判据埋在 tick 里就测不到**（同后端 `enforce_dispatch_decision` 的教训）。
//
// **必须是 `checkAsync`**：`check()` 是同步 try/catch，把 `async` 函数塞进去时
// 断言全在第一个 `await` 之后跑，`check` 早就把这条记成 PASS 了——绿得毫无意义。
const realFetch = global.fetch;
// `loadingAt` 是**发请求那一刻**的 `statusLoading` 快照。
// 只看 `await` 之后的终值抓不到「静默刷新也把遮罩打开过」——那时它已经被
// `finally` 复位成 false 了，反向验证里这条假绿过一次。
function stubFetch(payload, ok = true) {
  const calls = [];
  const loadingAt = [];
  global.fetch = async (url) => {
    calls.push(url);
    loadingAt.push(b.statusLoading.value);
    return { ok, status: ok ? 200 : 500, json: async () => payload };
  };
  return { calls, loadingAt };
}
function statusPayload(rowsIn) {
  return {
    code: 0,
    data: {
      switches: rowsIn.map((row) => ({
        ...row,
        availability: { samples: 10, coverage: 0.9, collect_rate: 0.9, d24: 99, d7: 99, d180: null },
      })),
      summary: {},
    },
  };
}
async function checkAsync(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (exc) {
    failures.push(name);
    console.log(`  FAIL  ${name}\n        ${exc && exc.message}`);
  }
}

async function autoRefreshChecks() {
  await checkAsync("判据：只在这三条同时成立时才拉", async () => {
    assert(b.shouldAutoRefresh({ page: "status", hidden: false, busy: false }) === true,
      "状态页 + 前台 + 空闲 应该拉");
    assert(b.shouldAutoRefresh({ page: "switches", hidden: false, busy: false }) === false,
      "别的页面不该拉");
    assert(b.shouldAutoRefresh({ page: "status", hidden: true, busy: false }) === false,
      "标签页在后台不该拉（白烧请求）");
    assert(b.shouldAutoRefresh({ page: "status", hidden: false, busy: true }) === false,
      "上一次还没回来时不该叠加");
  });

  await checkAsync("不在状态页时 statusAutoTick 一个请求都不发", async () => {
    b.page.value = "switches";
    const { calls } = stubFetch(statusPayload([rows[0]]));
    await b.statusAutoTick();
    assert(calls.length === 0, "别的页面也发了请求：" + JSON.stringify(calls));
  });

  await checkAsync("成功刷新：换掉列表、不动 loading 遮罩、记下时刻", async () => {
    b.page.value = "status";
    b.statusData.value = statusPayload([rows[0]]).data;
    b.statusAutoAt.value = null;
    b.statusAutoFailed.value = 3;
    b.statusLoading.value = false;
    const { calls, loadingAt } = stubFetch(statusPayload([rows[0], rows[1]]));
    await b.statusAutoTick();
    assert(calls.some((u) => u.indexOf("/api/v1/status/switches") === 0),
      "没请求状态列表：" + JSON.stringify(calls));
    assert(b.statusData.value.switches.length === 2, "列表没被换成新数据");
    assert(loadingAt.indexOf(true) === -1,
      "静默刷新在发请求时把 loading 打开了——整张表会被遮罩闪一下");
    assert(b.statusLoading.value === false, "静默刷新结束后 loading 没复位");
    assert(b.statusAutoAt.value instanceof Date, "没记下最近成功时刻");
    assert(b.statusAutoFailed.value === 0, "成功一次后连续失败计数要归零");
  });

  await checkAsync("失败刷新：保留上一份数据、失败计数递增、时刻不前进", async () => {
    const keep = b.statusData.value;
    const before = b.statusAutoAt.value;
    b.statusAutoFailed.value = 0;
    stubFetch({ code: 500, message: "boom" }, false);
    // 这条路径故意会 `console.warn`（失败必须可见），测试里把噪音吞掉，
    // **不许顺手把 warn 删掉**——它是「数据停在几点」那句小字的来源之一。
    const realWarn = console.warn;
    console.warn = () => {};
    try {
      await b.statusAutoTick();
    } finally {
      console.warn = realWarn;
    }
    assert(b.statusData.value === keep, "失败时不许把上一份数据清掉");
    assert(b.statusAutoFailed.value === 1, "失败计数没递增");
    assert(b.statusAutoAt.value === before, "失败不该把「最近刷新时刻」往前推");
  });

  await checkAsync("抽屉开着时：只搬实时字段，不冲掉已加载的时间线 / 事件", async () => {
    // **走 `statusAutoTick` 而不是直接调 `syncOpenDetail`**：直接调只能证明
    // 那个函数自己是对的，证不了「定时刷新真的接上了它」——接不上就是抽屉
    // 一直停在打开那一刻（表格说不可达、抽屉说在线）。
    b.page.value = "status";
    // **夹具自检**：挑一台状态不是 online 的。第一版拿 `rows[0]`（恰好是 online），
    // 「不合并」也能通过断言——反向验证时这条假绿过一次，所以这里先钉住前提。
    const live = rows.find((row) => row.reach_state !== "online");
    assert(live && live.reach_state !== "online", "夹具坏了：没有非 online 的行");
    const stale = { ...live, reach_state: "online", reach_label: "在线", freshness: "fresh", age_sec: 5 };
    b.statusDetail.value = {
      ...stale,
      // 详情接口才有的字段：定时刷新不许把它们冲掉
      recent_events: [{ id: 1, text: "已加载的事件" }],
      unreachable_hours: [1, 2, 3],
    };
    b.statusDetailOpen.value = true;
    stubFetch(statusPayload([live]));
    await b.statusAutoTick();
    assert(b.statusDetail.value.reach_state === live.reach_state,
      "抽屉里的状态没跟着列表更新");
    assert(b.statusDetail.value.recent_events.length === 1
      && b.statusDetail.value.recent_events[0].text === "已加载的事件",
      "定时刷新把抽屉的最近事件冲掉了");
    assert(b.statusDetail.value.unreachable_hours.length === 3,
      "定时刷新把抽屉的不可达时段冲掉了");
    b.statusDetailOpen.value = false;
    b.statusDetail.value = null;
  });

  await checkAsync("那句小字：成功说「每 30 秒」，失败必须说清「数据停在几点」", async () => {
    b.statusAutoAt.value = new Date(2026, 10, 4, 14, 32, 10);
    b.statusAutoFailed.value = 0;
    const okText = b.autoRefreshText();
    assert(okText.indexOf("每 30 秒") !== -1, "成功态没说刷新周期：" + okText);
    assert(okText.indexOf("14:32:10") !== -1, "成功态没显示最近刷新时刻：" + okText);
    b.statusAutoFailed.value = 2;
    const badText = b.autoRefreshText();
    assert(badText.indexOf("失败") !== -1, "失败态没提失败：" + badText);
    assert(badText.indexOf("停在 14:32:10") !== -1, "失败态没说数据停在哪：" + badText);
    b.statusAutoAt.value = null;
    assert(b.autoRefreshText() === "", "还没刷新过时不该显示这句");
  });
}

global.fetch = realFetch;

check("模板真的挂了这句小字，且失败态有独立样式", () => {
  assert(statusSeg.indexOf("autoRefreshText()") !== -1, "标题栏没显示最近刷新时刻");
  assert(statusSeg.indexOf("statusAutoFailed > 0") !== -1, "失败态没有区分");
  const CSS = fs.readFileSync(
    path.join(__dirname, "..", "..", "frontend", "static", "app.css"), "utf8");
  assert(CSS.indexOf(".st-auto-hint.warn") !== -1, "失败态没有独立样式");
});

// ---- 2026-12-09：负载读数年龄与数据新鲜度文案 ---------------------------
check("负载读数：超龄/不可达带年龄，旧后端缺字段时退回原样", () => {
  const base = { load_enabled: true, cpu_percent: 6, mem_percent: 49,
                 reach_state: "online", collect_ok: true };
  assert(b.loadText(base) === "6%", `新鲜在线不该带年龄，实际 ${b.loadText(base)}`);

  const stale = { ...base, load_age_sec: 7200, load_stale: true };
  assert(b.loadText(stale).indexOf("2 小时") !== -1,
    `超龄应标年龄，实际 ${b.loadText(stale)}`);
  assert(b.loadRowTitle(stale).indexOf("最后读数") !== -1,
    `逐行 tooltip 应说明最后读数，实际 ${b.loadRowTitle(stale)}`);
  assert(b.memText(stale).indexOf("2 小时") !== -1,
    `内存超龄应标年龄，实际 ${b.memText(stale)}`);

  const down = { ...base, load_age_sec: 30, load_stale: false,
                 reach_state: "unreachable" };
  assert(b.loadText(down).indexOf("30 秒前读数") !== -1,
    `设备不可达时旧值也要标年龄，实际 ${b.loadText(down)}`);

  // 新前端 + 旧后端：没有 load_age_sec / load_stale 时退回原显示
  assert(b.loadText(base) === "6%", "旧后端缺字段时不该报错或加年龄");

  const neverRead = { ...base, load_age_sec: null, load_stale: null };
  assert(b.loadText(neverRead) === "6%", "从未读过不能加超龄样式");

  const nullValue = { ...base, cpu_percent: null, load_age_sec: 600, load_stale: true };
  assert(b.loadText(nullValue) === "未采到", `NULL 值应显示未采到，实际 ${b.loadText(nullValue)}`);
});

check("数据新鲜度：fresh 不再用在线绿（st-online）", () => {
  const items = b.statusFreshRows({
    summary: { fresh_counts: { fresh: 1 }, fresh_labels: { fresh: "新鲜" } },
  });
  assert(items.length === 1 && items[0].cls === "st-fresh",
    `fresh 应使用中性色，实际 ${items[0] && items[0].cls}`);
});

check("CPU/内存超龄值沉底（两个方向都不翻到第一屏）", () => {
  const staleRow = {
    ...rows[0], id: 9001, name: "stale-load", ip_address: "10.0.0.200",
    cpu_percent: 99, mem_percent: 99, load_enabled: true,
    load_observed_at: "2026-10-30T08:00:00", load_age_sec: 7200, load_stale: true,
    reach_state: "online", freshness: "fresh",
  };
  const original = b.statusData.value;
  b.statusData.value = { ...original, switches: [...original.switches, staleRow] };
  b.statusPageSize.value = 100;
  b.onStatusSortChange({ prop: "cpu_percent", order: "descending" });
  let all = b.statusRows.value;
  assert(all[all.length - 1].id === 9001,
    `降序末行应是超龄值，实际 ${all[all.length - 1].name}`);
  b.onStatusSortChange({ prop: "cpu_percent", order: "ascending" });
  all = b.statusRows.value;
  assert(all[all.length - 1].id === 9001,
    `正序末行也应是超龄值，实际 ${all[all.length - 1].name}`);
  b.statusData.value = original;
  b.onStatusSortChange({ prop: "ip_address", order: "ascending" });
});

// 异步那几条必须等完再出结论——先打印「通过 N 项」再让断言失败，等于自欺。
(async () => {
  await autoRefreshChecks();
  console.log(`\n通过 ${passed} 项，失败 ${failures.length} 项`);
  process.exit(failures.length ? 1 : 0);
})();
