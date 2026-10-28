// 白名单列表「筛选 / 排序 / 分页」逻辑验证（2026-10-26）
//
// 做法：不复制逻辑，**直接加载真实的 app.js**，用最小 Vue 桩把 setup() 跑起来，
// 然后对返回的 ref/computed 做断言。这样测的是线上那份代码，不是一份影子副本。
//
// 桩的关键取舍：
//   computed 每次读都重算（不缓存）。Vue 真身靠依赖追踪做缓存，但对「纯函数式
//   筛选/排序/分页」来说，重算与缓存结果一致，只是慢一点——测试里无所谓，
//   反而省掉了模拟依赖收集的麻烦。
//   watch 用「取快照 + 手动 flush」模拟，只为了验证「条件一变回第一页」。
//
// 跑法：node test_whitelist_list.js

const fs = require("fs");
const path = require("path");

// 2026-10-28：仓库已迁到 Linux，按脚本位置找仓库根，不再写死 Windows 路径。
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
    const chain = {
      use() { return chain; },
      // 2026-10-28：app.js 用它注册端口面板组件（V7 §二十五，两处容器共用）。
      component() { return chain; },
      mount() { return chain; },
    };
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
// setup() 里 `const { ... } = Vue` 依赖上面挂的全局 Vue；用间接 eval 让它走全局作用域。
(0, eval)(src);

if (!capturedOptions || typeof capturedOptions.setup !== "function") {
  console.error("未能捕获 setup()，桩可能与 app.js 结构不符");
  process.exit(2);
}
const bindings = capturedOptions.setup();

// ---------- 断言工具 ----------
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
function eq(actual, expected, msg) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${msg || ""} 期望 ${e}，实际 ${a}`);
}

// ---------- 造数据：137 行 ----------
// 刻意做出：空值、同值、IP 第 4 段跨 9/10（考数值比较）、大小写混合。
function makeRows(n) {
  const rows = [];
  for (let i = 0; i < n; i += 1) {
    rows.push({
      id: n - i,
      mac_address: `AA:BB:CC:00:00:${String((i * 7) % 100).padStart(2, "0")}`,
      // 主机名（2026-10-26 加）。**刻意与 device_name 取不同的值**：两者语义不同
      // （机器自报的名字 vs 运维起的名字），测试里混成一样就看不出「搜索命中的
      // 到底是哪一列」。每 6 行留一个空值，验证空行不参与 `—` 之外的显示。
      hostname: i % 6 === 0 ? "" : `FIN-PC-${i}`,
      device_name: i % 7 === 0 ? "" : `设备${i}`,
      device_type: i % 3 === 0 ? "PC" : "打印机",
      device_model: `M-${i}`,
      location: i % 5 === 0 ? "" : `3F-${i}`,
      department: "研发部",
      owner: `张三${i % 4}`,
      asset_code: `ZC-${i}`,
      remark: i % 9 === 0 ? "临时借用" : "",
      // 终端 IP（2026-10-26 加）。刻意让取值落在 .9 / .10 / .100 三档：
      // 字符串序会排成 .10 < .100 < .9，只有按数值段比才是 .9 < .10 < .100。
      // 每 13 行留一个没有 IP 的，用来验证「空值聚在最前、显示为 —」。
      ip_address: i % 13 === 0 ? "" : `192.127.241.${[9, 10, 100][i % 3]}`,
      ip_source: i % 13 === 0 ? null : (i % 2 === 0 ? "snmp" : "l3_reverse"),
      ip_observed_at: i % 13 === 0 ? null : "2026-10-26T09:22:31Z",
      last_switch_ip: i % 4 === 0 ? "" : `192.127.241.${9 + (i % 3)}`,
      last_switch_port: i % 4 === 0 ? "" : `GE0/0/${i % 40}`,
      status: i % 11 === 0 ? "disabled" : "active",
      source: i % 6 === 0 ? "api" : "manual",
      created_at: "2026-10-26T00:00:00Z",
    });
  }
  return rows;
}
const ROWS = makeRows(137);
bindings.whitelists.value = ROWS;

const s = bindings; // 简写
const pageMacs = () => s.whiteRows.value.map((r) => r.mac_address);
// `whiteRowsSorted` 只在 setup 内部用、没有导出给模板（模板消费的是 whiteRows）。
// 所以这里只走**模板真正读的那条路**：把页长临时放大到一页装下全部，
// 第 1 页的 whiteRows 就等于「全集排序结果」。测的是线上契约，不是内部变量。
function allSorted(extract) {
  const keepSize = s.whitePageSize.value;
  const keepPage = s.whitePage.value;
  s.whitePageSize.value = 1000000;
  s.whitePage.value = 1;
  const out = s.whiteRows.value.map(extract);
  s.whitePageSize.value = keepSize;
  s.whitePage.value = keepPage;
  return out;
}
const allSortedMacs = () => allSorted((r) => r.mac_address);

console.log(`\n[1] 默认状态（${ROWS.length} 行，页长 ${s.whitePageSize.value}）`);
check("默认页长 20、初始不排序，顺序等于后端返回顺序（id 倒序 = 最新在前）", () => {
  eq(s.whitePageSize.value, 20, "默认页长应为 20");
  eq(s.whiteTotal.value, 137, "总数");
  eq(s.whiteMaxPage.value, 7, "总页数 ceil(137/20)");
  eq(s.whiteRows.value.length, 20, "首页行数");
  const all = allSortedMacs();
  eq(all[0], ROWS[0].mac_address, "首行应是后端第一条");
  eq(all[136], ROWS[136].mac_address, "末行应是后端最后一条");
});
check("无限长时取全部", () => {
  s.whitePageSize.value = 200;
  eq(s.whiteRows.value.length, 137, "页长 200 时应装下全部");
  s.whitePageSize.value = 20;
});

console.log("\n[2] 分页与跨页连续序号");
check("第 1 页序号从 1 开始", () => {
  s.whitePage.value = 1;
  eq(s.whiteRowIndex(0), 1, "首页第 1 行");
  eq(s.whiteRowIndex(19), 20, "首页最后一行");
});
check("第 3 页序号从 41 连续，不被页长截断", () => {
  s.whitePage.value = 3;
  eq(s.whiteRows.value.length, 20, "第 3 页应为满页 20 行");
  eq(s.whiteRowIndex(0), 41, "第 3 页第 1 行序号");
  eq(s.whiteRowIndex(19), 60, "第 3 页最后一行序号");
});
check("末页（第 7 页）只有余数 17 行，序号仍连续", () => {
  s.whitePage.value = 7;
  eq(s.whiteRows.value.length, 17, "末页行数 137-120");
  eq(s.whiteRowIndex(0), 121, "末页第 1 行序号");
  eq(s.whiteRowIndex(16), 137, "末页最后一行序号");
});
check("越界页码被夹回最后一页（不渲染空表）", () => {
  s.whitePage.value = 99;
  eq(s.whiteCurrentPage.value, 7, "当前页应夹到 7");
  eq(s.whiteRows.value.length, 17, "应仍有 17 行");
  s.whitePage.value = 1;
});

console.log("\n[3] 关键词查询");
check("MAC 大小写不敏感", () => {
  s.whiteQuery.value = "aa:bb:cc:00:00:0";
  assert(s.whiteTotal.value > 0, "应有命中");
  assert(
    s.whiteFiltered.value.every((r) => r.mac_address.toLowerCase().includes("aa:bb:cc:00:00:0")),
    "结果必须全部命中",
  );
  s.whiteQuery.value = "";
});
check("跨字段命中（设备名 / 位置 / 资产编码 / 备注）", () => {
  const probes = [
    ["ZC-13", "asset_code"],
    ["3F-13", "location"],
    ["临时借用", "remark"],
    ["设备13", "device_name"],
  ];
  probes.forEach(([q]) => {
    s.whiteQuery.value = q;
    assert(s.whiteTotal.value >= 1, `关键词 ${q} 应有命中`);
  });
  s.whiteQuery.value = "";
});
check("主机名可搜，且不与设备名混为一列", () => {
  // `FIN-PC-55` 只出现在 hostname 上（device_name 是「设备55」），
  // 所以这条能单独证明新字段进了搜索集合，而不是靠别的列蹭出结果。
  s.whiteQuery.value = "fin-pc-55";
  eq(s.whiteTotal.value, 1, "应只命中 1 行");
  eq(s.whiteFiltered.value[0].hostname, "FIN-PC-55", "命中的应当是主机名");
  s.whiteQuery.value = "";
});
check("按地址搜：终端 IP 与所在交换机 IP 两列都命中", () => {
  s.whiteQuery.value = "192.127.241.10";
  assert(s.whiteTotal.value > 0, "应能按 IP 查到");
  // 2026-10-26 加终端 IP 之后，一段地址可能命中两列中的任一列，
  // 断言就不能再写「last_switch_ip 必须等于它」——那是加列前的旧语义。
  assert(
    s.whiteFiltered.value.every(
      (r) => String(r.last_switch_ip || "").includes("192.127.241.10")
        || String(r.ip_address || "").includes("192.127.241.10"),
    ),
    "命中必须落在两列地址之一",
  );
  s.whiteQuery.value = "";
});
check("终端 IP 单独可搜（.100 只出现在终端 IP 列，不会靠交换机 IP 蹭到）", () => {
  s.whiteQuery.value = "192.127.241.100";
  const rows = s.whiteFiltered.value;
  assert(rows.length > 0, "应能按终端 IP 查到");
  assert(rows.every((r) => r.ip_address === "192.127.241.100"), "结果必须全部是这个 IP");
  assert(rows.every((r) => r.last_switch_ip !== "192.127.241.100"), "这一档只该由终端 IP 命中");
  s.whiteQuery.value = "";
});
check("无命中时 total=0、maxPage=1、rows 为空且不抛错", () => {
  s.whiteQuery.value = "zzzz-不存在";
  eq(s.whiteTotal.value, 0, "总数");
  eq(s.whiteMaxPage.value, 1, "页数兜底为 1");
  eq(s.whiteRows.value.length, 0, "行数");
  eq(s.whiteRowIndex(0), 1, "序号不至于算出 0 或负数");
  s.whiteQuery.value = "";
});

console.log("\n[4] 条件筛选");
check("状态筛选：只留 disabled", () => {
  s.whiteStatusFilter.value = "disabled";
  const rows = s.whiteFiltered.value;
  assert(rows.length > 0, "应有停用记录");
  assert(rows.every((r) => r.status === "disabled"), "不能混入启用记录");
  eq(rows.length, ROWS.filter((r) => r.status === "disabled").length, "条数应与源数据一致");
  s.whiteStatusFilter.value = "";
});
check("状态筛选把缺省 status 当 active（后端不返回时归为启用）", () => {
  const backup = s.whitelists.value;
  s.whitelists.value = [{ id: 1, mac_address: "aa:bb:cc:dd:ee:01" }];
  s.whiteStatusFilter.value = "active";
  eq(s.whiteFiltered.value.length, 1, "缺省应算启用");
  s.whiteStatusFilter.value = "disabled";
  eq(s.whiteFiltered.value.length, 0, "缺省不算停用");
  s.whiteStatusFilter.value = "";
  s.whitelists.value = backup;
});
check("来源筛选：只留 api", () => {
  s.whiteSourceFilter.value = "api";
  assert(s.whiteFiltered.value.every((r) => r.source === "api"), "来源必须全是 api");
  s.whiteSourceFilter.value = "";
});
check("定位筛选：已定位 / 未定位互补，合计等于总数", () => {
  s.whiteLocatedFilter.value = "located";
  const located = s.whiteTotal.value;
  assert(s.whiteFiltered.value.every((r) => Boolean(r.last_switch_ip)), "已定位的 IP 不能为空");
  s.whiteLocatedFilter.value = "unlocated";
  const unlocated = s.whiteTotal.value;
  assert(s.whiteFiltered.value.every((r) => !r.last_switch_ip), "未定位的 IP 必须为空");
  eq(located + unlocated, ROWS.length, "两类相加应等于全部");
  s.whiteLocatedFilter.value = "";
});
check("多个条件取交集", () => {
  s.whiteStatusFilter.value = "active";
  s.whiteLocatedFilter.value = "located";
  s.whiteQuery.value = "研发";
  assert(
    s.whiteFiltered.value.every((r) => r.status === "active" && r.last_switch_ip && r.department === "研发部"),
    "三个条件必须同时满足",
  );
  s.whiteQuery.value = "";
  s.whiteStatusFilter.value = "";
  s.whiteLocatedFilter.value = "";
});

console.log("\n[5] 排序（作用于全集，不是当前页）");
check("升序：首行 = 全集最小，而不是「前 50 行里最小」", () => {
  try {
    s.onWhiteSortChange({ prop: "asset_code", order: "ascending" });
    const minOfWhole = ROWS.map((r) => r.asset_code)
      .sort((a, b) => String(a).localeCompare(String(b), "zh-CN"))[0];
    const all = allSorted((r) => r.asset_code);
    eq(all.length, 137, "排序不应丢行");
    eq(all[0], minOfWhole, "首项必须是全表最小（说明排的是全集，不是当前页）");
  } finally {
    s.onWhiteSortChange({ prop: "", order: "" });
  }
});
check("降序：与升序完全相反", () => {
  try {
    s.onWhiteSortChange({ prop: "asset_code", order: "ascending" });
    const asc = allSortedMacs();
    s.onWhiteSortChange({ prop: "asset_code", order: "descending" });
    const desc = allSortedMacs();
    eq(desc, asc.slice().reverse(), "降序应是升序的逆序");
  } finally {
    s.onWhiteSortChange({ prop: "", order: "" });
  }
});
check("取消排序（order 为空）回到原始顺序", () => {
  s.onWhiteSortChange({ prop: "", order: "" });
  eq(allSortedMacs(), ROWS.map((r) => r.mac_address), "应回到后端顺序");
});
check("IP 列按数值段比较（.9 在 .10 之前，不出现字符串序错位）", () => {
  const backup = s.whitelists.value;
  try {
    s.whitelists.value = [
      { id: 3, mac_address: "aa:00:00:00:00:03", last_switch_ip: "192.127.241.10" },
      { id: 1, mac_address: "aa:00:00:00:00:01", last_switch_ip: "192.127.241.9" },
      { id: 2, mac_address: "aa:00:00:00:00:02", last_switch_ip: "192.127.241.100" },
      { id: 4, mac_address: "aa:00:00:00:00:04", last_switch_ip: "" },
    ];
    s.onWhiteSortChange({ prop: "last_switch_ip", order: "ascending" });
    eq(
      allSorted((r) => r.last_switch_ip),
      ["", "192.127.241.9", "192.127.241.10", "192.127.241.100"],
      "数值序 + 空值聚在最前（若按字符串比，.10 会排在 .9 前面）",
    );
  } finally {
    s.onWhiteSortChange({ prop: "", order: "" });
    s.whitelists.value = backup;
  }
});
check("状态列：停用聚在前、启用在后", () => {
  try {
    s.onWhiteSortChange({ prop: "status", order: "ascending" });
    const statuses = allSorted((r) => r.status);
    const firstActive = statuses.indexOf("active");
    const lastDisabled = statuses.lastIndexOf("disabled");
    assert(firstActive === -1 || lastDisabled === -1 || lastDisabled < firstActive, "停用应聚在前，启用在后");
  } finally {
    s.onWhiteSortChange({ prop: "", order: "" });
  }
});
check("同值并列时按 id 兜底，顺序确定（重复计算结果一致）", () => {
  const backup = s.whitelists.value;
  try {
    s.whitelists.value = [
      { id: 5, mac_address: "aa:00:00:00:00:05", department: "同值" },
      { id: 2, mac_address: "aa:00:00:00:00:02", department: "同值" },
      { id: 9, mac_address: "aa:00:00:00:00:09", department: "同值" },
      { id: 1, mac_address: "aa:00:00:00:00:01", department: "同值" },
    ];
    s.onWhiteSortChange({ prop: "department", order: "ascending" });
    const once = allSorted((r) => r.id);
    const twice = allSorted((r) => r.id);
    eq(once, twice, "两次计算必须一致（否则每次重算并列项会换位置）");
    eq(once, [1, 2, 5, 9], "并列项应按 id 升序");
  } finally {
    s.onWhiteSortChange({ prop: "", order: "" });
    s.whitelists.value = backup;
  }
});
check("排序后再翻页，第 3 页是全集顺序的延续而非重排", () => {
  try {
    s.onWhiteSortChange({ prop: "asset_code", order: "ascending" });
    // 用 id 而不是 MAC 做比对：造数据里 MAC 只有 100 个取值（137 行会重复），
    // 拿 MAC 判「相邻页不重叠」会在重复值上误报。id 才是唯一键。
    const whole = allSorted((r) => r.id);
    s.whitePage.value = 3;
    const p3 = s.whiteRows.value.map((r) => r.id);
    eq(p3, whole.slice(40, 60), "页长 20 时第 3 页应是全集排序后的第 41-60 位");
    eq(new Set(p3).size, p3.length, "页内不应有重复行");
    s.whitePage.value = 2;
    const p2 = s.whiteRows.value.map((r) => r.id);
    eq(p2, whole.slice(20, 40), "第 2 页应是第 21-40 位");
    assert(!p2.some((id) => p3.includes(id)), "相邻页不应重叠");
  } finally {
    s.whitePage.value = 1;
    s.onWhiteSortChange({ prop: "", order: "" });
  }
});

console.log("\n[6] 条件变更与重置");
check("筛选条件一改就回第一页", () => {
  s.whitePage.value = 3;
  s.whiteQuery.value = "设备1";
  flushWatchers();
  eq(s.whitePage.value, 1, "改关键词后应回第 1 页");
  s.whiteQuery.value = "";
  flushWatchers();
});
check("改页长也回第一页", () => {
  s.whitePage.value = 3;
  s.whitePageSize.value = 100;
  flushWatchers();
  eq(s.whitePage.value, 1, "改页长后应回第 1 页");
  s.whitePageSize.value = 20;
  flushWatchers();
});
check("排序切换回第一页", () => {
  s.whitePage.value = 3;
  s.onWhiteSortChange({ prop: "mac_address", order: "descending" });
  eq(s.whitePage.value, 1, "排序后应回第 1 页");
  s.onWhiteSortChange({ prop: "", order: "" });
});
check("重置：四个条件清空、排序清空、回到第 1 页、全量恢复", () => {
  s.whiteQuery.value = "设备3";
  s.whiteStatusFilter.value = "active";
  s.whiteSourceFilter.value = "api";
  s.whiteLocatedFilter.value = "located";
  s.onWhiteSortChange({ prop: "mac_address", order: "ascending" });
  s.whitePage.value = 2;
  assert(s.whiteFilterActive.value === true, "重置前应判定为「有筛选」");

  s.resetWhiteFilters();

  eq(s.whiteQuery.value, "", "关键词");
  eq(s.whiteStatusFilter.value, "", "状态");
  eq(s.whiteSourceFilter.value, "", "来源");
  eq(s.whiteLocatedFilter.value, "", "定位");
  eq(s.whiteSort.value, { prop: "", order: "" }, "排序");
  eq(s.whitePage.value, 1, "页码");
  eq(s.whiteFilterActive.value, false, "应判定为「无筛选」");
  eq(s.whiteTotal.value, ROWS.length, "应恢复全量");
});
check("无筛选时 whiteFilterActive 为 false；只按定位也算有筛选", () => {
  s.resetWhiteFilters();
  eq(s.whiteFilterActive.value, false, "默认无筛选");
  s.whiteLocatedFilter.value = "located";
  eq(s.whiteFilterActive.value, true, "只按定位筛选也算");
  s.whiteLocatedFilter.value = "";
});
check("只输入空格不算筛选（避免显示「已筛选」却无实际过滤）", () => {
  s.resetWhiteFilters();
  s.whiteQuery.value = "   ";
  eq(s.whiteFilterActive.value, false, "纯空格不算筛选");
  eq(s.whiteTotal.value, ROWS.length, "也不应过滤掉数据");
  s.whiteQuery.value = "";
});
check("筛选结果条数：有筛选才给，且是「筛选后 / 全部」的比例", () => {
  s.resetWhiteFilters();
  const tally = () => (s.whiteFilterActive.value
    ? `筛选出 ${s.whiteTotal.value} / ${s.whitelists.value.length} 条`
    : "不显示");
  eq(tally(), "不显示", "没筛选时不给（否则与分页条的「共 N 条」重复）");
  s.whiteStatusFilter.value = "disabled";
  const expect = ROWS.filter((r) => r.status === "disabled").length;
  eq(tally(), `筛选出 ${expect} / 137 条`, "筛选后应显示比例");
  assert(expect > 0 && expect < 137, "样本应既非全集也非空，才能验证比例两侧");
  s.whiteStatusFilter.value = "";
});

console.log("\n[7] 空数据与边界");
check("列表为空时不崩，分页兜底 1 页", () => {
  const backup = s.whitelists.value;
  s.whitelists.value = [];
  eq(s.whiteTotal.value, 0, "总数");
  eq(s.whiteMaxPage.value, 1, "页数");
  eq(s.whiteRows.value.length, 0, "行数");
  s.whitelists.value = backup;
});
check("页长改大后越界页码自动夹回", () => {
  s.resetWhiteFilters();
  s.whitePage.value = 3;
  s.whitePageSize.value = 200;
  eq(s.whiteCurrentPage.value, 1, "页长 200 时只剩 1 页");
  eq(s.whiteRows.value.length, 137, "应显示全部");
  s.whitePageSize.value = 20;
});
check("重置函数在表格 ref 为空时不抛错（未挂载场景）", () => {
  s.whiteTableRef.value = null;
  s.resetWhiteFilters();
  eq(s.whitePage.value, 1, "页码仍应重置");
});

console.log("\n[8] 终端 IP 列（2026-10-26 加）");
check("IP 列按数值段排序，不是字符串序", () => {
  const backup = s.whitelists.value;
  try {
    s.whitelists.value = [
      { id: 3, mac_address: "aa:00:00:00:00:03", ip_address: "192.127.241.10" },
      { id: 1, mac_address: "aa:00:00:00:00:01", ip_address: "192.127.241.9" },
      { id: 2, mac_address: "aa:00:00:00:00:02", ip_address: "192.127.241.100" },
      { id: 4, mac_address: "aa:00:00:00:00:04", ip_address: "" },
    ];
    s.onWhiteSortChange({ prop: "ip_address", order: "ascending" });
    eq(
      allSorted((r) => r.ip_address),
      ["", "192.127.241.9", "192.127.241.10", "192.127.241.100"],
      "数值序 + 空 IP 聚在最前（字符串序会排成 .10 < .100 < .9）",
    );
    s.onWhiteSortChange({ prop: "ip_address", order: "descending" });
    eq(
      allSorted((r) => r.ip_address).slice(0, 3),
      ["192.127.241.100", "192.127.241.10", "192.127.241.9"],
      "降序应是数值降序，空格仍然垫底",
    );
  } finally {
    s.onWhiteSortChange({ prop: "", order: "" });
    s.whitelists.value = backup;
  }
});
check("没有 IP 的行不参与排序错位：空值一律垫在正序最前", () => {
  const empty = ROWS.filter((r) => !r.ip_address).length;
  assert(empty > 0, "造数据里应有空 IP 的行（否则这条断言没验证到东西）");
  try {
    s.onWhiteSortChange({ prop: "ip_address", order: "ascending" });
    const first = allSorted((r) => r.ip_address).slice(0, empty);
    assert(first.every((v) => !v), `正序前 ${empty} 行应全是空 IP`);
  } finally {
    s.onWhiteSortChange({ prop: "", order: "" });
  }
});
check("悬浮提示说清来源与观测时间（l3_reverse 要能被认出来）", () => {
  const hint = s.ipHint({
    ip_address: "192.127.241.37",
    ip_source: "l3_reverse",
    ip_observed_at: "2026-10-26T09:22:31Z",
  });
  assert(hint.includes("跨交换机 ARP 反查"), `提示里应写明来源，实际：${hint}`);
  assert(/\d{2}-\d{2} \d{2}:\d{2}:\d{2}/.test(hint), `提示里应带观测时间，实际：${hint}`);
  const sameSwitch = s.ipHint({ ip_address: "10.0.0.5", ip_source: "snmp" });
  assert(sameSwitch.includes("同台交换机 ARP"), `snmp 的说法应区别于 l3_reverse，实际：${sameSwitch}`);
});
check("没有 IP 时提示为空串（不显示半截文案）", () => {
  eq(s.ipHint({ ip_address: "", ip_source: null, ip_observed_at: null }), "", "空 IP 行");
  eq(s.ipHint({}), "", "没有 ip_address 字段的行");
  eq(s.ipHint(null), "", "null 也不能抛错");
});

// ---------- 汇总 ----------
console.log(`\n===== 结果：${passed} 通过 / ${failures.length} 失败 =====`);
if (failures.length) {
  failures.forEach((f) => console.log(`  - ${f.name}: ${f.message}`));
  process.exit(1);
}
