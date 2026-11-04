// 验证「探测时间超期标黄」。配合 _stale_fixture.py 使用：
//   1. _stale_fixture.py            把 406 的探测时间改成 40 天前
//   2. node check_stale_probe.js    断言那一行出现标黄与 tooltip
//   3. _stale_fixture.py restore    还原
const BASE = "http://127.0.0.1:8080";
const DEBUG = "http://127.0.0.1:9222";
const TOKEN = process.argv[2];
const TARGET_NAME = process.argv[3] || "孝感工控网汇聚";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const FAILED = [];
const check = (l, ok, x = "") => { if (!ok) FAILED.push(l); console.log(`${ok ? "PASS" : "FAIL"} ${l}${x ? " | " + x : ""}`); };

// 2026-11-04：这个脚本验的是**浏览器里的真页面**，要 :8080 前后台 + :9222 CDP 调试端口
// + 一个会话 token，缺一样都跑不了。环境不具备时不能算失败——否则它在回归里永远是
// 一条红（`ERROR: fetch failed` / exit=2），红久了就没人看，它守的东西等于没人守。
// 口径与 `2026-10-28-port-viz-eval/pp_contract_check.js` 统一：
//   环境不具备 → SKIP（exit 0）；断言失败 → exit 1；真跑挂了 → exit 2。
async function preflight() {
  if (!TOKEN) {
    console.log("SKIP  没给会话 token：node check_stale_probe.js <token> [设备名]");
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
  const pending = new Map(); let id = 0;
  await new Promise((r) => { ws.onopen = () => r(); });
  ws.onmessage = (ev) => { const m = JSON.parse(ev.data); if (m.id && pending.has(m.id)) { pending.get(m.id)(m.result); pending.delete(m.id); } };
  const send = (m, p = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method: m, params: p })); });
  const ev = async (e) => (await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true })).result?.value;

  await send("Page.enable"); await send("Runtime.enable");
  await send("Page.navigate", { url: BASE + "/" });
  for (let i = 0; i < 40; i++) { if ((await ev("location.origin")) === BASE) break; await sleep(200); }
  await ev(`sessionStorage.setItem("netpulse_token", ${JSON.stringify(TOKEN)});
            sessionStorage.setItem("netpulse_user", "l2mam-verify");`);
  await send("Page.reload", {});
  await sleep(4000);
  await ev(`location.hash = "#switches"`);
  await sleep(2500);

  const r = JSON.parse(await ev(`(()=>{
    const t=[...document.querySelectorAll(".el-table")].find(x=>x.offsetParent!==null);
    const heads=[...t.querySelectorAll("thead th")].map(x=>x.innerText.trim()).filter(Boolean);
    const pIdx=heads.indexOf("探测时间");
    const rows=[...t.querySelectorAll("tbody tr")].map(tr=>{
      const td=[...tr.querySelectorAll("td")];
      const cell=td[pIdx];
      const stale=cell?.querySelector(".stale-mark");
      return {name:td[0].innerText.trim(), probe:cell?.innerText.trim(),
              stale:!!stale, cls:stale?stale.className:"",
              marker:stale?stale.getAttribute("aria-describedby")||"":""};
    });
    return JSON.stringify({heads, rows});
  })()`));

  const target = (r.rows || []).find((x) => x.name === TARGET_NAME);
  check("找到目标行", !!target, TARGET_NAME);
  check("该行探测时间已标黄", target && target.stale === true, target && JSON.stringify(target));
  check("标黄用了 .stale-mark 类", target && target.cls.includes("stale-mark"), target && target.cls);
  check("其余 7 行未标黄",
    (r.rows || []).filter((x) => x.name !== TARGET_NAME).every((x) => !x.stale),
    JSON.stringify((r.rows || []).map((x) => x.name + ":" + (x.stale ? "STALE" : "ok"))));

  // 悬停取 tooltip 文案
  const tip = await ev(`(()=>{
     const t=[...document.querySelectorAll(".el-table")].find(x=>x.offsetParent!==null);
     const m=t.querySelector(".stale-mark");
     if(!m) return "(无标黄元素)";
     m.dispatchEvent(new MouseEvent("mouseenter",{bubbles:true}));
     m.dispatchEvent(new MouseEvent("mouseover",{bubbles:true}));
     return new Promise(res=>setTimeout(()=>{
       const tips=[...document.querySelectorAll(".el-popper")].map(p=>p.innerText.trim()).filter(Boolean);
       res(JSON.stringify(tips));
     },900));
  })()`);
  const tips = JSON.parse(tip || "[]");
  const hit = tips.find((x) => x.includes("重新探测"));
  check("悬停出现「该重探」的提示", !!hit, JSON.stringify(tips).slice(0, 220));
  check("提示说明固件升级不会自动重探", (hit || "").includes("固件升级"), hit || "");

  console.log();
  console.log(FAILED.length ? `有 ${FAILED.length} 项失败` : "全部通过");
  process.exit(FAILED.length ? 1 : 0);
})().catch((e) => { console.error("ERROR:", e.message); process.exit(2); });
