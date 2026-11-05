// 拓扑页结构校验（2026-10-28，V7 §二十四）
//
// 这个脚本不启浏览器，只检查「改坏了没有」——拓扑页有一批**静默失败**的坑，
// 而它们全都不会抛异常、也不会在控制台报错：
//
//   1. vendor 里少了 vis-network → 页面白屏一片，`vis` 未定义只在点击时才炸。
//   2. 脚本顺序颠倒（app.js 在 vis 之前）→ 同上。
//   3. 前端自己算坐标 → 页面与导出的 vsdx 是两张图，两边都不报错。
//   4. `v-if` / `v-show` 用错 → 画布容器高度 0，图「渲染成功但看不见」。
//   5. 模板里引用了 setup 没返回的名字 → 整块 section 渲染失败，只有一片空白。
//
// 跑法：node check_topology_page.js
//
// 2026-10-30：`ROOT` 原先写死 `D:/test/NetPulse`（Windows 时代），仓库迁到 Linux
// 之后这个脚本一跑就 ENOENT——**校验脚本自己坏了，而它报的错与页面无关**。
// 改成从脚本位置回溯两级取仓库根，两个平台都成立。

const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const HTML = path.join(ROOT, "frontend/static/index.html");
const JS = path.join(ROOT, "frontend/static/app.js");
const CSS = path.join(ROOT, "frontend/static/app.css");
const VENDOR = path.join(ROOT, "frontend/static/vendor/vis-network.min.js");

const src = fs.readFileSync(HTML, "utf8");
const js = fs.readFileSync(JS, "utf8");
const css = fs.readFileSync(CSS, "utf8");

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

// 注释里出现的标签字样不算结构，先剥掉再配对。
const stripped = src.replace(/<!--[\s\S]*?-->/g, (m) => " ".repeat(m.length));
const VOID = new Set(["br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"]);
const TAG_RE = /<(\/?)([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^>"'])*?)(\/?)>/g;
const lineOf = (index) => stripped.slice(0, index).split("\n").length;

console.log("\n[1] 标签闭合");
let stack = [];
let mismatch = null;
let m;
while ((m = TAG_RE.exec(stripped)) !== null) {
  const [raw, closing, rawName, attrs, selfClose] = m;
  const name = rawName.toLowerCase();
  if (VOID.has(name) || selfClose === "/") continue;
  if (!closing) {
    stack.push({ name, line: lineOf(m.index) });
  } else {
    const top = stack.pop();
    if (!top) {
      mismatch = mismatch || `第 ${lineOf(m.index)} 行出现多余的 </${name}>`;
      break;
    }
    if (top.name !== name) {
      mismatch = mismatch || `第 ${top.line} 行的 <${top.name}> 被第 ${lineOf(m.index)} 行的 </${name}> 关闭`;
      break;
    }
  }
}
check("所有标签成对闭合", () => {
  assert(!mismatch, mismatch);
  assert(stack.length === 0, `还有 ${stack.length} 个标签未关闭：` + stack.map((s) => `<${s.name}>@${s.line}`).join("、"));
});

console.log("\n[2] 依赖与脚本加载");
check("vendor 里有 vis-network 的 UMD 包（少它就是白屏一片）", () => {
  assert(fs.existsSync(VENDOR), "frontend/static/vendor/vis-network.min.js 不存在");
  const size = fs.statSync(VENDOR).size;
  assert(size > 500000, `文件只有 ${size} 字节，像是拉了个空壳或 .cjs 映射`);
});
check("UMD 包是 10.1.4 且自包含", () => {
  const head = fs.readFileSync(VENDOR, "utf8").slice(0, 400);
  assert(head.includes("@version 10.1.4"), "头注里没有 @version 10.1.4，锁的版本对不上");
  // 主入口 vis-network.cjs 声明了 6 个 peerDependencies，无构建前端引它会报
  // `hammerjs is not defined`。standalone 包不允许出现对 hammer 的外部依赖。
  const tail = fs.readFileSync(VENDOR, "utf8").slice(-400);
  assert(!/require\(["']hammerjs["']\)/.test(tail), "引到了非 standalone 的入口（依赖 hammerjs）");
});
check("vis-network 在 app.js 之前加载", () => {
  const visIdx = src.indexOf('/vendor/vis-network.min.js');
  const appIdx = src.indexOf('/app.js');
  assert(visIdx > 0, "index.html 里没有引用 /vendor/vis-network.min.js");
  assert(appIdx > visIdx, "app.js 排在 vis-network 之前，初始化时 vis 还没定义");
});
check("npm 侧锁了 tgz（离线可复现）", () => {
  const tgz = path.join(ROOT, "vendor/npm/vis-network-10.1.4.tgz");
  assert(fs.existsSync(tgz), "vendor/npm 里没有 vis-network-10.1.4.tgz");
});

console.log("\n[3] 页面入口");
check("拓扑 section 存在", () => {
  assert(src.includes('v-show="page === \'topology\'"'), "没找到 topology 的 section");
});
check("左侧快捷导航与分组菜单都有「拓扑」", () => {
  assert(/href="#topology"/.test(src), "快捷导航里没有拓扑");
  assert(/<el-menu-item index="topology">/.test(src), "分组菜单里没有拓扑");
});
check("app.js 里有 pageCopy.topology（否则面包屑会显示「资产 / 」）", () => {
  assert(/topology:\s*\{\s*group:\s*"资产",\s*title:\s*"拓扑"/.test(js), "pageCopy 缺 topology 条目");
});

// 定位 section（模板里引用到的名字，必须都在 setup 的 return 里）
const secStart = src.indexOf('<section v-show="page === \'topology\'"');
const secEnd = src.indexOf("</section>", secStart);
const section = secStart >= 0 ? src.slice(secStart, secEnd) : "";

console.log("\n[4] 模板引用 ↔ setup 返回（对不上就是「整块空白」）");
const bound = new Set();
const BIND_RE = /(?:v-model|v-if|v-else-if|v-show|:[\w-]+|@[\w.-]+)="([^"]+)"/g;
let b;
while ((b = BIND_RE.exec(section)) !== null) {
  const expr = b[1];
  const NAME_RE = /[A-Za-z_$][\w$]*/g;
  let n;
  while ((n = NAME_RE.exec(expr)) !== null) bound.add(n[0]);
}
// 模板里的字面量与内置名，不算 setup 的返回
const LITERALS = new Set([
  "true", "false", "null", "undefined", "page", "topology", "width", "px", "item", "n",
  "switch_id", "name", "ip_address", "stats", "nodes", "edges", "hops", "root", "type", "info",
  "warning", "label", "value", "id", "length", "startsWith", "String", "row", "scope", "index",
  "tree_edges", "redundant_edges", "orphans", "max_hops_reached", "truncated", "generated_at",
  // 契约字段名（`topoData.layout.source` 这类插值里的属性名也会被朴素扫描器当成标识符）
  "layout", "source", "calibrated", "positions",
]);

const RETURN_BLOCK = js.slice(js.lastIndexOf("return {"), js.lastIndexOf("},"));
check("模板引用的名字都能在 setup 的 return 里找到", () => {
  const missing = [...bound].filter((name) => !LITERALS.has(name) && !RETURN_BLOCK.includes(name));
  // `{{ }}` 插值不在 BIND_RE 里，单独扫一遍
  const INTERP_RE = /\{\{([^}]+)\}\}/g;
  let t;
  const interpolation = [];
  while ((t = INTERP_RE.exec(section)) !== null) interpolation.push(t[1]);
  interpolation.forEach((expr) => {
    const NAME_RE = /[A-Za-z_$][\w$]*/g;
    let n;
    while ((n = NAME_RE.exec(expr)) !== null) {
      if (LITERALS.has(n[0])) continue;
      if (RETURN_BLOCK.includes(n[0])) continue;
      if (missing.includes(n[0])) continue;
      missing.push(n[0]);
    }
  });
  assert(missing.length === 0, "模板引用了 setup 没返回的名字：" + missing.join("、"));
});

console.log("\n[5] 「共用坐标」不许被前端改掉");
check("节点坐标来自后端（x/y × 步长），不是前端排版", () => {
  assert(/x:\s*node\.x\s*\*\s*STEP_X/.test(js), "节点 x 不是由 node.x 换算来的");
  assert(/y:\s*node\.y\s*\*\s*STEP_Y/.test(js), "节点 y 不是由 node.y 换算来的");
});
check("没有启用 vis 的 hierarchical 布局（会用它的坐标覆盖后端下发的）", () => {
  const topo = js.slice(js.indexOf("function renderTopology"), js.indexOf("async function loadTopology"));
  assert(/hierarchical:\s*\{\s*enabled:\s*false\s*\}/.test(topo), "没显式关掉 hierarchical，坐标会被重排");
  assert(/physics:\s*false/.test(topo), "physics 没关，节点会被力学拉走");
});
check("文本直接用后端的 label，不在前端拼接", () => {
  const topo = js.slice(js.indexOf("function renderTopology"), js.indexOf("async function loadTopology"));
  assert(/label:\s*node\.label/.test(topo), "节点文本不是 node.label");
  assert(/label:\s*edge\.label/.test(topo), "边文本不是 edge.label");
  assert(!/a_port\s*\+\s*["']\s*↔/.test(topo), "前端自己拼了边文本（退化规则会两边各维护一份）");
});

console.log("\n[6] 导出与画布");
check("导出走 fetch + Bearer，不是 <a href> 直链", () => {
  assert(/api\/v1\/topology\/export\.vsdx\?root=/.test(js), "找不到导出地址");
  // 2026-11-05 复核修正：B4（M-08）把 token 注入收口进 `authFetch` 之后，
  // 原断言匹配的内联 `Authorization: "Bearer " + token.value` 写法已经不存在，
  // 于是**行为没坏、断言先红**。现在钉两件事：导出确实走 `authFetch`；
  // `authFetch` 确实注入 Bearer。注释先剥掉再断言（同 [8] 的教训）。
  const fn = js.slice(js.indexOf("async function exportTopology"),
                      js.indexOf("async function importTopologyFile"));
  const code = fn.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/\s\/\/[^\n]*$/gm, "");
  assert(/await authFetch\(url\)/.test(code), "导出没走 authFetch（直链或裸 fetch 会 401）");
  assert(/Authorization = "Bearer " \+ token\.value/.test(js), "authFetch 没注入 Bearer（会话 401）");
  assert(!/<a[^>]+href="[^"]*export\.vsdx/.test(code), "导出退回了 <a href> 直链");
});
check("画布容器有硬高度（高度为 0 时图「渲染成功但看不见」）", () => {
  assert(/\.topo-canvas\s*\{[^}]*height:\s*\d+px/.test(css), ".topo-canvas 没有固定 height");
});
check("画布用 v-else 挂在 loading 之后、且 loading 先关再画", () => {
  const load = js.slice(js.indexOf("async function loadTopology"), js.indexOf("function resetTopoRoot"));
  const loadingOff = load.indexOf("topoLoading.value = false");
  const renderCall = load.indexOf("renderTopology()");
  assert(loadingOff > 0 && renderCall > 0, "loadTopology 里没关 loading 或没调 renderTopology");
  assert(loadingOff < renderCall, "先渲染后关 loading：画布那时还没进 DOM，会画在 null 上");
});

console.log("\n[7] 预期管理（计划前置-3，不写清楚上线当天必被报障）");
check("页面上说明了「这是子图，不是全网平面图」", () => {
  assert(/不是全网平面图/.test(section), "页内没有「子图 / 全网」的说明");
});
check("有随数据变化的提示（空图 / 全是孤儿 / 长链 / 截断）", () => {
  assert(/const topoAdvice = computed/.test(js), "没有 topoAdvice");
  assert(/stats\.orphans/.test(js), "提示没区分孤儿");
  assert(/matched <= 1/.test(js), "提示没按「已匹配台数」判单点图（孤儿会把它算成 2 台）");
  assert(/truncated/.test(js), "提示没说跳数截断");
});
check("提示挂在画布上方，不是下方", () => {
  const adviceIdx = section.indexOf("topoAdvice");
  const canvasIdx = section.indexOf("topoCanvas");
  assert(adviceIdx > 0 && canvasIdx > adviceIdx, "提示在画布之后：先看到图再看到解释，第一反应已经是「坏了」");
});

console.log("\n[8] 版面校准（V7 §24.2 修订，2026-10-30）");
check("校准坐标走独立换算（英寸 → 像素），不与格点系数混用", () => {
  const topo = js.slice(js.indexOf("function renderTopology"), js.indexOf("async function loadTopology"));
  assert(/PX_PER_INCH/.test(topo), "没有英寸 → 像素系数");
  assert(/data\.layout\.source === "calibrated"/.test(topo), "没有按 layout.source 分支");
  assert(/topoPoint\(node\)/.test(topo), "节点坐标没有统一走 topoPoint()");
  // Visio 的 y 朝上、页面的 y 朝下：漏掉取负会把整张图上下翻过来。
  assert(/-\s*spot\[1\]\s*\*\s*PX_PER_INCH/.test(topo), "校准坐标没对 y 取负（图会上下颠倒）");
});
check("上传走 fetch + Bearer + 原始字节（不能走 api()，它会强设 JSON Content-Type）", () => {
  const fn = js.slice(js.indexOf("async function importTopologyFile"), js.indexOf("async function clearTopologyLayout"));
  // 先剥注释再断言：函数头那段注释里就写着「不能走 api()」，
  // 直接在原文上匹配 `api(` 会命中注释本身（2026-10-30 实测踩过）。
  const code = fn.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/\s\/\/[^\n]*$/gm, "");
  assert(/method:\s*"POST"/.test(code), "上传不是 POST");
  assert(/api\/v1\/topology\/layout/.test(code), "找不到上传地址");
  // 同上（2026-11-05 复核修正）：Bearer 由 `authFetch` 统一注入，这里钉通道与注入点。
  assert(/await authFetch\(/.test(code), "上传没走 authFetch（401 不会跳登录页）");
  assert(/Authorization = "Bearer " \+ token\.value/.test(js), "authFetch 没注入 Bearer（会话 401）");
  assert(/body:\s*file/.test(code), "上传体不是文件字节");
  assert(!/\bapi\(/.test(code), "上传走了 api()：它会设 Content-Type: application/json");
});
check("工具条有「导入校准版面」按钮与隐藏 file input，且 ref 已登记", () => {
  assert(/导入校准版面/.test(section), "工具条没有导入按钮");
  assert(/type="file"/.test(section) && /accept="\.vsdx"/.test(section), "没有 .vsdx 的 file input");
  assert(/ref="topoLayoutFile"/.test(section), "file input 没有 ref");
  assert(/pickTopologyLayoutFile/.test(section), "按钮没绑定 pickTopologyLayoutFile");
  const RET = js.slice(js.lastIndexOf("return {"));
  assert(/topoLayoutFile/.test(RET), "topoLayoutFile 没在 setup 的 return 里（ref 绑不上）");
  assert(/pickTopologyLayoutFile/.test(RET), "pickTopologyLayoutFile 没返回，按钮点了不响应");
  assert(/importTopologyFile/.test(RET), "importTopologyFile 没返回，change 事件不响应");
});
check("清除校准只在有基线时出现（空按钮会让人以为「本来就没校准」是个动作）", () => {
  assert(/v-if="topoData && topoData\.layout"/.test(section), "清除按钮没按 layout 存在与否控制");
});
check("图例显示当前版面来源（校准 / 自动）", () => {
  assert(/人工校准/.test(section) && /自动布局/.test(section), "图例没区分版面来源");
});

console.log("\n[9] 换根与孤儿");
check("点节点换根 = 重新请求（不做前端图算法）", () => {
  const topo = js.slice(js.indexOf("function renderTopology"), js.indexOf("async function loadTopology"));
  assert(/topoNetwork\.on\("click"/.test(topo), "没绑 click");
  assert(/topoRoot\.value = id[\s\S]{0,80}loadTopology\(\)/.test(topo), "换根后没重新请求");
});
check("孤儿节点不能被当作根（它没有 switch_id 可查，会 404）", () => {
  const topo = js.slice(js.indexOf("function renderTopology"), js.indexOf("async function loadTopology"));
  assert(/confidence === "orphan"[\s\S]{0,200}return/.test(topo), "点孤儿没有拦，会带着负数 id 去请求");
});

console.log(`\n===== 结果：${passed} 通过 / ${failures.length} 失败 =====`);
if (failures.length) {
  failures.forEach((f) => console.log(`  - ${f.name}: ${f.message}`));
  process.exit(1);
}
