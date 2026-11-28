// 白名单页 DOM 结构校验（2026-10-26）
//
// 背景：白名单页原先在**页头 h2** 和**卡片标题栏**各写了一遍「白名单」，
// 一屏两个同名标题。2026-10-26 删卡头、按钮挂页头右侧；2026-11-28 用户要求
// 面包屑已是「准入 / 白名单」，页内不再重复大标题 ⇒ 页头整块收掉（heading: false），
// 按钮挪进列表工具条右端。这类改动动的是嵌套结构，最容易犯的错是漏删一个
// </template> 或 </el-card>，或者按钮挪走后 `openWhiteAdd` 没有绑定处（点了没反应）。
//
// 这个脚本不启浏览器，只做三件事：
//   1. 标签闭合：全文件按栈配对，报出未闭合 / 多闭合的位置。
//   2. 重复标题：白名单 section 内不得再出现卡片标题栏，且「白名单」纯文本
//      只应出现在页头 h2（由 pageMeta 渲染）之外的地方一次都不该有。
//   3. 动作绑定：`openWhiteAdd` 在模板里恰好绑定一次，且位于白名单 section 的
//      查询工具条内（2026-11-28 起，不再是 .page-head）。
//
// 跑法：node check_page_structure.js

const fs = require("fs");
const path = require("path");

// 2026-10-28：路径原写死 `D:/test/NetPulse`，仓库迁到 Linux 后脚本直接 ENOENT。
// 改成按脚本位置反推仓库根，与 backend 测试同一口径（见 CHANGELOG 10-28 08:30:57）。
const HTML = path.join(__dirname, "..", "..", "frontend", "static", "index.html");
const src = fs.readFileSync(HTML, "utf8");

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
const lines = stripped.split("\n");

const VOID = new Set(["br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"]);
const TAG_RE = /<(\/?)([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^>"'])*?)(\/?)>/g;

function lineOf(index) {
  return stripped.slice(0, index).split("\n").length;
}

console.log("\n[1] 标签闭合");
let stack = [];
let mismatch = null;
let m;
while ((m = TAG_RE.exec(stripped)) !== null) {
  const [raw, closing, rawName, attrs, selfClose] = m;
  const name = rawName.toLowerCase();
  if (VOID.has(name) || selfClose === "/") continue;
  // <template #header> 这类无值属性不影响配对
  if (!closing) {
    stack.push({ name, line: lineOf(m.index), raw });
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

// ---------- 定位白名单 section ----------
const secStart = src.indexOf('<section v-show="page === \'whitelists\'"');
const secEnd = src.indexOf("</section>", secStart);
const section = secStart >= 0 ? src.slice(secStart, secEnd) : "";
// 页头提取必须属性容错：2026-10-27 给 <header> 加了 v-if 后，按字面串
// '<header class="page-head">' 找会拿到空串，页头相关的断言全部假失败。
const headTag = src.match(/<header\b[^>]*class="page-head"[^>]*>/);
const pageHeadStart = headTag ? headTag.index : -1;
const pageHeadEnd = src.indexOf("</header>", pageHeadStart);
const pageHead = pageHeadStart >= 0 ? src.slice(pageHeadStart, pageHeadEnd) : "";

console.log("\n[2] 标题不再重复");
check("白名单 section 存在", () => assert(section.length > 0, "没找到白名单 section"));
check("白名单卡片没有标题栏（#header 已删）", () => {
  assert(!section.includes("#header"), "白名单 section 里还有 #header，卡头没删干净");
  assert(!section.includes("card-head"), "还引用着已删除的 .card-head 类");
});
check("「白名单」不再作为卡片标题文字出现", () => {
  assert(!/<template #header>\s*<span>白名单<\/span>/.test(src), "卡头仍写着「白名单」");
});
check("页头 h2 仍是白名单页的标题来源", () => {
  assert(pageHead.includes("{{ pageMeta.title }}"), "页头标题不是 pageMeta.title");
});

console.log("\n[3] 终端 IP 列（2026-10-26 加）");
check("IP 列存在、列名是「IP 地址」（不与「所在交换机 IP」混名）", () => {
  assert(/prop="ip_address"\s+label="IP 地址"/.test(section), "没找到 prop=ip_address / label=IP 地址 的列");
  const ipCol = section.indexOf('prop="ip_address"');
  const switchIpCol = section.indexOf('prop="last_switch_ip"');
  assert(ipCol >= 0 && switchIpCol > ipCol, "终端 IP 应排在「所在交换机 IP」之前");
  const macCol = section.indexOf('prop="mac_address"');
  assert(macCol >= 0 && ipCol > macCol, "终端 IP 应紧跟在 MAC 之后（「这台是谁 + 它叫什么地址」是一件事）");
});
check("定位两列的列名是「所在交换机 IP」「所在端口」（2026-10-26 由「最近…」改）", () => {
  assert(/prop="last_switch_ip"\s+label="所在交换机 IP"/.test(section),
    "last_switch_ip 的列名不是「所在交换机 IP」");
  assert(/prop="last_switch_port"\s+label="所在端口"/.test(section),
    "last_switch_port 的列名不是「所在端口」");
  // 这两个字段取的是 device_ledger.current_switch_id / current_port_name，即**当前**
  // 定位结果、每轮采集覆盖。留「最近」会让人以为系统里还存着历史轨迹（并没有）。
  assert(!/label="最近交换机 IP"/.test(section), "还残留旧列名「最近交换机 IP」");
  assert(!/label="最近端口"/.test(section), "还残留旧列名「最近端口」");
});
check("IP 列可排序，且悬浮提示走 ipHint", () => {
  const start = section.indexOf('prop="ip_address"');
  const block = section.slice(start, section.indexOf("</el-table-column>", start));
  assert(block.includes('sortable="custom"'), "IP 列没接 sortable=custom，点表头不会对全集排序");
  assert(block.includes(':sort-orders="whiteSortOrders"'), "缺 sort-orders，会出现第三人「取消」态");
  assert(block.includes('ipHint(scope.row)'), "悬浮提示没绑 ipHint，来源与观测时间看不到");
  assert(block.includes("|| '—'"), "空 IP 应显示破折号而不是空白单元格");
});
check("查询提示里列出 IP", () => {
  const tools = section.slice(section.indexOf("table-tools"), section.indexOf('prop="mac_address"'));
  assert(tools.includes("搜 MAC / IP"), "搜索框提示里没有 IP，运维不知道能按地址搜");
});
check("查询提示里列出主机名", () => {
  const tools = section.slice(section.indexOf("table-tools"), section.indexOf('prop="mac_address"'));
  assert(tools.includes("主机名"), "搜索框提示里没有主机名；加了这个字段却不说能搜，等于白加");
});

console.log("\n[3b] 主机名列（2026-10-26 加）");
check("主机名列存在，且排在 IP 与设备名之间", () => {
  assert(/prop="hostname"\s+label="主机名"/.test(section), "没找到 prop=hostname / label=主机名 的列");
  const hostCol = section.indexOf('prop="hostname"');
  const nameCol = section.indexOf('prop="device_name"');
  const ipCol = section.indexOf('prop="ip_address"');
  assert(ipCol >= 0 && hostCol > ipCol, "主机名应排在终端 IP 之后");
  assert(nameCol > hostCol, "主机名应紧邻设备名之前（机器名 → 我们管它叫什么）");
});
check("主机名列可排序，长值省略不撑破列宽", () => {
  const start = section.indexOf('prop="hostname"');
  const block = section.slice(start, section.indexOf("</el-table-column>", start));
  assert(block.includes('sortable="custom"'), "主机名列没接 sortable=custom，点表头不会对全集排序");
  // 空值**故意不加破折号**：这是人工字段，和设备名 / 型号 / 位置一样留白。
  // `—` 是给采集观测列用的（IP / 交换机 IP / 端口），那里空白会被读成"没采到"。
  assert(block.includes("show-overflow-tooltip"), "长主机名会撑破列宽，缺省略号");
});
check("创建与编辑表单都有主机名输入框", () => {
  assert(/v-model="whiteForm\.hostname"/.test(src), "创建弹窗缺主机名输入框");
  assert(/v-model="whiteEdit\.hostname"/.test(src), "编辑弹窗缺主机名输入框");
});

console.log("\n[4] 动作绑定");
check("openWhiteAdd 在模板中恰好绑定一次", () => {
  const hits = src.match(/@click="openWhiteAdd"/g) || [];
  assert(hits.length === 1, `找到 ${hits.length} 处 @click="openWhiteAdd"，应为 1 处`);
});
check("「加入白名单」按钮在白名单页工具条右端，不在页头", () => {
  assert(section.includes('@click="openWhiteAdd"'), "按钮不在白名单 section 里");
  assert(!pageHead.includes('@click="openWhiteAdd"'), "按钮还留在页头，页头已收掉，会点不到");
  const toolsStart = section.indexOf('class="table-tools"');
  const btnIdx = section.indexOf('@click="openWhiteAdd"');
  assert(toolsStart >= 0 && btnIdx > toolsStart, "按钮不在查询工具条内");
  // 必须在工具条内、且在筛选条件之后（margin-left:auto 才能顶到右端）。
  assert(/class="white-add"/.test(section), "按钮缺少 .white-add 类，靠右样式会不生效");
  const tallyIdx = section.indexOf("filter-tally");
  assert(btnIdx > tallyIdx, "按钮应排在筛选条件（含筛选计数）之后");
});
check("空表时仍有入库入口（工具条在 el-empty 外面）", () => {
  assert(/<el-empty v-if="!whitelists\.length"/.test(section), "空表提示不见了");
  const emptyIdx = section.indexOf("<el-empty");
  const tableIdx = section.indexOf("whiteRows");
  assert(emptyIdx >= 0 && tableIdx > emptyIdx, "空表提示应在表格之前");
  // 2026-11-28：按钮既然挪进工具条，工具条就必须在空状态之外，否则空表时
  // 一条都加不进去——这正是「el-empty 只替换表格区」真正的含义。
  const btnIdx = section.indexOf('@click="openWhiteAdd"');
  assert(btnIdx < emptyIdx, "按钮所在的工具条被塞进 v-else，空表时没有入库入口");
});

console.log(`\n===== 结果：${passed} 通过 / ${failures.length} 失败 =====`);
if (failures.length) {
  failures.forEach((f) => console.log(`  - ${f.name}: ${f.message}`));
  process.exit(1);
}
