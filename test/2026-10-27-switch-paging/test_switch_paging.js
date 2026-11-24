// 交换机台账「筛选 / 排序 / 分页」逻辑验证（2026-10-27）
//
// 做法与 test/2026-10-26-w3-3-whitelist-seed/test_whitelist_list.js 一致：
// **不复制逻辑**，直接加载真实的 app.js，用最小 Vue 桩把 setup() 跑起来，
// 再对返回的 ref / computed 做断言。测的是线上那份代码，不是影子副本。
//
// 重点验四件事（都是分页引入后最容易错的地方）：
//   ① 默认页长 20，且总页数按全集算；
//   ② 排序对**全集**生效——降序第一页必须是全表最大的 IP，而不是第 1 页那 20 行里最大的；
//   ③ 筛选条件一变就回第 1 页（否则停在第 5 页看新结果，多半是一片空白）；
//   ④ 页码越界被夹回最后一页（停用一台后 page 可能超过总页数）。
//
// 跑法：node test/2026-10-27-switch-paging/test_switch_paging.js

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
global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ code: 0, data: [] }) });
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

// ---------- 造数据：45 台，IP 故意乱序，含 .9 / .10 / .100 这类字符串序会排错的 ----------
function makeSwitch(i, ip, extra) {
  return Object.assign({
    id: i,
    name: `sw-${String(i).padStart(2, "0")}`,
    ip_address: ip,
    is_active: true,
    is_top: false,
    admission_exempt: false,
    mac_source: "snmp",
    mac_source_checked_at: "2026-10-27T10:00:00",
    last_collect_time: "2026-10-27T10:00:00",
    model: "S5735",
    firmware_version: "V200R022",
    serial_number: `SN${i}`,
    snmp_profile_name: "u1",
    ssh_profile_name: "u1",
    credential_state: "active",
  }, extra || {});
}
const rows = [];
for (let i = 1; i <= 45; i += 1) {
  // 10 段 × 几位数混排：192.127.241.<n> 里 n 从 1 到 45
  rows.push(makeSwitch(i, `192.127.241.${46 - i}`));
}
b.switches.value = rows;

console.log("\n[交换机台账分页]");

check("默认页长 20，总页数按全集算（45 台 → 3 页）", () => {
  assert(b.switchPageSize.value === 20, `页长应为 20，实际 ${b.switchPageSize.value}`);
  assert(b.switchTotal.value === 45, `总数应为 45，实际 ${b.switchTotal.value}`);
  assert(b.switchRows.value.length === 20, `第 1 页应为 20 行，实际 ${b.switchRows.value.length}`);
  b.switchCurrentPage.value = 3;
  assert(b.switchRows.value.length === 5, `第 3 页应为 5 行，实际 ${b.switchRows.value.length}`);
});

check("默认 IP 正序，且全局生效（第 1 页首行是最小 IP）", () => {
  b.switchCurrentPage.value = 1;
  const first = b.switchRows.value[0];
  // 造数据时 i=1..45 对应 IP 尾段 45..1，所以最小 IP 是 .1（i=45 那台）。
  assert(first.ip_address === "192.127.241.1", `首行应为 .1，实际 ${first.ip_address}`);
});

check("IP 按每段数值比，不按字符串（.9 在 .10 之前）", () => {
  const ips = b.switchRows.value.map((r) => r.ip_address);
  const idx9 = ips.indexOf("192.127.241.9");
  const idx10 = ips.indexOf("192.127.241.10");
  assert(idx9 !== -1 && idx10 !== -1, "第 1 页应同时含 .9 与 .10");
  assert(idx9 < idx10, `字符串序会把 .10 排在 .9 前面，实际 .9@${idx9} / .10@${idx10}`);
});

check("降序排序对全集生效：第 1 页首行是全表最大 IP（.46 = 192.127.241.46 不存在，应为 46-1=45）", () => {
  b.onSwitchSortChange({ prop: "ip_address", order: "descending" });
  const first = b.switchRows.value[0];
  // 最大 IP 是 i=1 那台：46-1 = 45
  assert(first.ip_address === "192.127.241.45", `降序首行应为 .45，实际 ${first.ip_address}`);
  // 关键：跨页比较。降序第 2 页的首行必须接在第 1 页末行之后（全序），而不是重新从页内最大开始。
  b.switchCurrentPage.value = 2;
  const second = b.switchRows.value[0];
  const page1Last = rows.map((r) => Number(r.ip_address.split(".")[3])).sort((x, y) => y - x)[19];
  assert(Number(second.ip_address.split(".")[3]) < page1Last,
    `第 2 页首行(${second.ip_address})应小于第 1 页末行(${page1Last})`);
});

check("点在顶层列排序：顶层优先于不做准入，再做准入，最后普通", () => {
  rows[0].is_top = true;              // id 1：顶层
  rows[1].admission_exempt = true;    // id 2：不做准入
  b.onSwitchSortChange({ prop: "is_top", order: "descending" });
  const first = b.switchRows.value[0];
  assert(first.is_top === true, `顶层应排第一，实际 ${first.name}`);
  const second = b.switchRows.value[1];
  assert(second.admission_exempt === true, `不做准入应排第二，实际 ${second.name}`);
});

check("筛选一变就回第 1 页，且总数按筛选后算", () => {
  b.onSwitchSortChange({ prop: "ip_address", order: "ascending" });
  b.switchCurrentPage.value = 3;
  b.switchQuery.value = "sw-0";       // 命中 id 01..09
  flushWatchers();
  assert(b.switchCurrentPage.value === 1, `筛选后应回第 1 页，实际 ${b.switchCurrentPage.value}`);
  assert(b.switchTotal.value === 9, `筛选后总数应为 9，实际 ${b.switchTotal.value}`);
  assert(b.switchRows.value.length === 9, `筛选后应 9 行，实际 ${b.switchRows.value.length}`);
});

check("页码越界被夹回最后一页（不让它渲染成空表）", () => {
  b.switchQuery.value = "";
  flushWatchers();
  b.switchCurrentPage.value = 3;
  b.switchPageSize.value = 50;        // 45 台 → 只剩 1 页
  flushWatchers();
  assert(b.switchCurrentPage.value === 1, `页长改成 50 后应夹回第 1 页，实际 ${b.switchCurrentPage.value}`);
  assert(b.switchRows.value.length === 45, `应一次给出 45 行，实际 ${b.switchRows.value.length}`);
});

check("page-sizes 与白名单页一致（20 / 50 / 100 / 200 / 500）", () => {
  // 2026-11-23：全站列表口径统一，页长上限由 200 放到 500。
  assert(JSON.stringify(b.switchPageSizes) === JSON.stringify([20, 50, 100, 200, 500]),
    `实际 ${JSON.stringify(b.switchPageSizes)}`);
});

// 2026-10-27 同一轮还改了页头与登记按钮的位置，这里把「数据那一半」盯一下：
// 模板里 `<header v-if>` 的判据就是 `pageMeta.heading !== false`，而面包屑用的是 title。
console.log("\n[交换机页页头]");

check("交换机页不渲染粗体标题，但面包屑用的 title 仍在", () => {
  b.page.value = "switches";
  const meta = b.pageMeta.value;
  assert(meta.heading === false, `heading 应为 false，实际 ${meta.heading}`);
  assert(meta.title === "交换机", `title 应保留「交换机」（面包屑），实际 ${meta.title}`);
  assert(meta.lead === "", `lead 应为空，实际 ${JSON.stringify(meta.lead)}`);
});

check("其他页仍然有标题（heading 未标 false）", () => {
  b.page.value = "ports";
  assert(b.pageMeta.value.title === "端口角色", `实际 ${b.pageMeta.value.title}`);
  assert(b.pageMeta.value.heading !== false, "端口角色页不该被隐藏页头");
});

console.log(`\n通过 ${passed} 项，失败 ${failures.length} 项`);
process.exit(failures.length ? 1 : 0);
