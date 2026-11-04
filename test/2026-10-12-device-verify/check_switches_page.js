// 复验：正常加载流程下，交换机页的列表确实在。
//
// 上一版脚本有缺陷：在页面还没提交导航时就写 sessionStorage，结果写到了
// about:blank 上，真正的页面读不到 token，于是停在登录页——那是脚本的锅，
// 不是应用的。这版先等 location.origin 变成目标 origin 再写。
const BASE = "http://127.0.0.1:8080";
const DEBUG = "http://127.0.0.1:9222";
const TOKEN = process.argv[2];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const FAILED = [];

function check(label, ok, extra = "") {
  if (!ok) FAILED.push(label);
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${extra ? " | " + extra : ""}`);
}

// 2026-11-04：需要 :8080 前后台 + :9222 CDP 调试端口 + 会话 token。
// 环境不具备时报 SKIP（exit 0），不能报失败——否则回归里永远红一条，
// 红久了没人看，这个脚本守的东西就等于没人守。口径同
// `2026-10-28-port-viz-eval/pp_contract_check.js`。
async function preflight() {
  if (!TOKEN) {
    console.log("SKIP  没给会话 token：node check_switches_page.js <token>");
    console.log("      它验浏览器里的真页面，需要 :8080 前后台 + :9222 CDP 调试端口。");
    process.exit(0);
  }
  try {
    const r = await fetch(`${DEBUG}/json/version`, { signal: AbortSignal.timeout(1500) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
  } catch (e) {
    console.log(`SKIP  ${DEBUG} 没有可用的 CDP 调试端口（${e.message}）`);
    console.log("      起法：google-chrome --headless=new --remote-debugging-port=9222 about:blank");
    process.exit(0);
  }
}

(async () => {
  await preflight();
  const tab = await (await fetch(`${DEBUG}/json/new?${encodeURIComponent(BASE + "/")}`, { method: "PUT" })).json();
  const ws = new WebSocket(tab.webSocketDebuggerUrl);
  const pending = new Map(); let id = 0; const errs = [];
  await new Promise((r) => { ws.onopen = () => r(); });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(m.params.type))
      errs.push(m.params.type + ": " + m.params.args.map((a) => a.value ?? a.description ?? "").join(" "));
    if (m.method === "Runtime.exceptionThrown")
      errs.push("EXC: " + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m.result); pending.delete(m.id); }
  };
  const send = (m, p = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method: m, params: p })); });
  const ev = async (e) => {
    const o = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true });
    if (o.exceptionDetails) return "EXC: " + (o.exceptionDetails.exception?.description || o.exceptionDetails.text);
    return o.result.value;
  };

  await send("Page.enable"); await send("Runtime.enable");
  await send("Page.navigate", { url: BASE + "/" });
  // 等 origin 真的到位再写 sessionStorage，否则写到 about:blank 去了
  for (let i = 0; i < 40; i++) {
    if ((await ev("location.origin")) === BASE) break;
    await sleep(200);
  }
  await ev(`sessionStorage.setItem("netpulse_token", ${JSON.stringify(TOKEN)});
            sessionStorage.setItem("netpulse_user", "l2mam-verify");`);

  // 不加 ignoreCache —— 现在服务发的是 no-cache，浏览器会回源，正好验真实路径。
  // 注意：只改 hash 的导航**不会重新加载文档**，所以这里必须用 reload。
  // 直接 Page.navigate 到 "/#switches" 只会触发片段导航，刚才设进 sessionStorage 的
  // token 根本来不及被应用读到，页面停在登录页——那是脚本的坑，不是应用的问题。
  await send("Page.navigate", { url: BASE + "/" });
  await sleep(500);
  await send("Page.reload", {});
  await sleep(4000);
  await ev(`location.hash = "#switches"`);
  await sleep(2500);

  check("登录态生效（不在登录页）", !(await ev(`document.body.innerText.includes("使用已开通的界面账号")`)));
  check("进入了交换机页", (await ev(`location.hash`)) === "#switches", await ev("location.hash"));

  const info = JSON.parse(await ev(`(()=>{
    const t=[...document.querySelectorAll(".el-table")].find(x=>x.offsetParent!==null);
    if(!t) return JSON.stringify({found:false});
    const heads=[...t.querySelectorAll("thead th")].map(x=>x.innerText.trim()).filter(Boolean);
    const rows=[...t.querySelectorAll("tbody tr")].map(tr=>[...tr.querySelectorAll("td")].map(td=>td.innerText.trim()));
    const card=t.closest(".el-card");
    return JSON.stringify({found:true, heads, rows,
      header: card?.querySelector(".el-card__header")?.innerText.trim()||"",
      hasTools: !!card?.querySelector(".table-tools")});
  })()`));

  check("找到可见的台账表", info.found === true);
  check("表头 10 列齐全（新增探测时间）", (info.heads || []).length === 10, JSON.stringify(info.heads));
  check("探测时间独立成列", (info.heads || []).includes("探测时间"), JSON.stringify(info.heads));
  check("有数据行", (info.rows || []).length > 0, `${(info.rows || []).length} 行`);
  check("表头显示计数", /\d+\s*\/\s*\d+/.test(info.header || ""), info.header);
  check("搜索筛选工具条在", info.hasTools === true);

  const col = (name) => (info.heads || []).indexOf(name);
  const mIdx = col("型号"), sIdx = col("MAC 来源"), pIdx = col("探测时间"), cIdx = col("上次采集");

  // MAC 来源列现在**只放标签**，不该再夹带时间
  const srcCells = (info.rows || []).map((r) => (r[sIdx] || "").trim());
  const labels = srcCells.filter((v) => /^(SNMP 标准|SNMP 私有MIB|CLI|未探测)$/.test(v));
  check("MAC 来源列只有标签，无时间", labels.length === srcCells.length, JSON.stringify(srcCells));

  const probeCells = (info.rows || []).map((r) => (r[pIdx] || "").trim());
  check("探测时间列有值或明确写「未探测」",
    probeCells.every((v) => /^\d{2}-\d{2} \d{2}:\d{2}$/.test(v) || v === "未探测"),
    JSON.stringify(probeCells));
  check("已探测的 8 台都有探测时间", probeCells.filter((v) => /^\d{2}-\d{2}/.test(v)).length === 8);

  const collectCells = (info.rows || []).map((r) => (r[cIdx] || "").trim());
  check("上次采集为空时写明「未采集（一期）」而不是「—」",
    collectCells.every((v) => v === "未采集（一期）"), JSON.stringify([...new Set(collectCells)]));

  const models = (info.rows || []).map((r) => (r[mIdx] || "").trim());
  check("型号列有内容", models.filter((m) => m && m !== "—").length >= 8, JSON.stringify(models));

  const btnIdx = (info.rows || [])[0] ? (info.rows || [])[0].length - 1 : -1;
  const lastCol = (info.rows || []).map((r) => r[btnIdx] || "").join(" ");
  check("操作列有「重新探测」", lastCol.includes("重新探测"));
  check("操作列有「改档案」", lastCol.includes("改档案"));

  const api = JSON.parse(await ev(`fetch("/api/v1/switches",{headers:{Authorization:"Bearer "+sessionStorage.getItem("netpulse_token")}}).then(r=>r.json()).then(j=>JSON.stringify(j.data.map(x=>[x.id,x.model,x.mac_source])))`));
  check("接口确有在册设备", api.length > 0, `${api.length} 台`);
  const domIds = (info.rows || []).map((r) => r[0]);
  check("表格行数与接口一致", domIds.length === api.length, `DOM ${domIds.length} vs API ${api.length}`);

  console.log();
  console.log("控制台报错:");
  if (!errs.length) console.log("  无");
  else [...new Set(errs)].slice(0, 8).forEach((e) => console.log("  - " + String(e).slice(0, 260)));

  console.log();
  console.log(`合计 ${FAILED.length ? "有失败" : "全过"}`);
  process.exit(FAILED.length ? 1 : 0);
})().catch((e) => { console.error("ERROR:", e.message); process.exit(2); });
