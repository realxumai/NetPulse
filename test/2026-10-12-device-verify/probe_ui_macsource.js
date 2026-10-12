// 临时探针：用 CDP 驱动无头 Chrome，验证交换机台账页的「MAC 来源」列与「重新探测」按钮。
// 用法: node probe_ui_macsource.js <token>
//
// 只读页面结构 + 点一次按钮，不改设备配置。
const TOKEN = process.argv[2];
const BASE = "http://127.0.0.1:8080";
const DEBUG = "http://127.0.0.1:9222";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function openTab() {
  const res = await fetch(`${DEBUG}/json/new?${encodeURIComponent(BASE + "/")}`, {
    method: "PUT",
  });
  return res.json();
}

function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const pending = new Map();
    let id = 0;
    ws.onopen = () => {
      const send = (method, params = {}) =>
        new Promise((res, rej) => {
          const mid = ++id;
          pending.set(mid, { res, rej });
          ws.send(JSON.stringify({ id: mid, method, params }));
        });
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.id && pending.has(msg.id)) {
          const { res, rej } = pending.get(msg.id);
          pending.delete(msg.id);
          msg.error ? rej(new Error(msg.error.message)) : res(msg.result);
        }
      };
      resolve(send);
    };
    ws.onerror = reject;
  });
}

async function evaluate(send, expr) {
  const out = await send("Runtime.evaluate", {
    expression: expr,
    returnByValue: true,
    awaitPromise: true,
  });
  if (out.exceptionDetails) throw new Error(JSON.stringify(out.exceptionDetails));
  return out.result.value;
}

const results = [];
function step(label, ok, extra = "") {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${extra ? " | " + extra : ""}`);
}

(async () => {
  const tab = await openTab();
  const send = await connect(tab.webSocketDebuggerUrl);
  await send("Page.enable");
  await send("Runtime.enable");

  for (let i = 0; i < 40; i++) {
    const mounted = await evaluate(send, `!!document.querySelector("#app[data-v-app]")`);
    if (mounted) break;
    await sleep(250);
  }

  await evaluate(
    send,
    `sessionStorage.setItem("netpulse_token", ${JSON.stringify(TOKEN)});
     sessionStorage.setItem("netpulse_user", "probe-verify-tmp");`
  );
  await send("Page.reload", { ignoreCache: true });
  await sleep(3500);

  // 切到资产页（交换机台账）
  await evaluate(send, `location.hash = "#switches"`);
  await sleep(2500);

  // 资产页上同时有「凭证档案」和「交换机台账」两张表，必须按表定位，
  // 否则 findIndex 找出来的列号和行对不上。
  const page = JSON.parse(
    await evaluate(
      send,
      `(() => {
         const tables = [...document.querySelectorAll(".el-table")];
         const target = tables.find(t => {
           const hs = [...t.querySelectorAll("thead th")].map(x => x.innerText.trim());
           return hs.some(h => h.includes("厂商")) && hs.some(h => h.includes("IP"));
         });
         if (!target) return JSON.stringify({missing: true, count: tables.length});
         return JSON.stringify({
           missing: false,
           headers: [...target.querySelectorAll("thead th")].map(t => t.innerText.trim()),
           rows: [...target.querySelectorAll("tbody tr")].map(tr =>
             [...tr.querySelectorAll("td")].map(td => td.innerText.trim())),
           buttons: [...target.querySelectorAll("tbody button")].map(b => b.innerText.trim()),
           text: document.body.innerText.slice(0, 1500)
         });
       })()`
    )
  );

  step("找到交换机台账表", !page.missing, `missing=${page.missing}`);
  const headers = page.headers || [];
  const rows = page.rows || [];
  const buttons = page.buttons || [];

  step("Vue 挂载", page.missing === false);
  step("表格已渲染", headers.length > 0, `表头 ${headers.length} 列`);

  const macIdx = headers.findIndex((h) => h.includes("MAC 来源"));
  const hasMacCol = macIdx >= 0;
  step("有「MAC 来源」列", hasMacCol, JSON.stringify(headers));

  const hasProbeBtn = buttons.some((b) => b.includes("重新探测"));
  step("有「重新探测」按钮", hasProbeBtn, JSON.stringify(buttons));

  step("表头没有暴露可编辑的采集路径输入", !(page.text || "").includes("mac_source"));

  if (rows.length) {
    console.log("  台账行：");
    for (const r of rows) console.log("    " + JSON.stringify(r));
    const macCell = rows.map((r) => r[macIdx]);
    step(
      "MAC 来源列显示为「未探测」",
      macCell.some((c) => (c || "").includes("未探测")),
      JSON.stringify(macCell)
    );

    // --- 三级化后的标签：四个取值各自要能独立渲染 ---
    // 只测「有未探测」不够：模板里少写一个 v-else-if 只会让那一行空白，
    // 而集合里正好有那种取值时很容易被漏掉。所以逐个断言。
    const LABEL = {
      unknown: "未探测",
      snmp: "SNMP 标准",
      snmp_l2mam: "SNMP 私有MIB",
      cli: "CLI",
    };
    // 拉一份接口原始值，按行序对齐 DOM 文本
    const api = await evaluate(
      send,
      `fetch("/api/v1/switches", {headers:{Authorization:"Bearer " + sessionStorage.getItem("netpulse_token")}})
         .then(r=>r.json()).then(j=>JSON.stringify(j.data.map(x=>[x.id,x.mac_source])))`
    );
    const pairs = JSON.parse(api);
    console.log("  接口 mac_source：", JSON.stringify(pairs));

    const mismatch = [];
    for (let i = 0; i < Math.min(rows.length, pairs.length); i++) {
      // 单元格是两行：标签 + 探测时间。只比第一行。
      const got = (macCell[i] || "").split("\n")[0].trim();
      const want = LABEL[pairs[i][1]];
      if (got !== want) mismatch.push(`行${i}(id=${pairs[i][0]} ${pairs[i][1]}) 显示"${got}" 期望"${want}"`);
    }
    step(
      "每一行的 MAC 来源标签与接口取值一一对应",
      mismatch.length === 0 && rows.length === pairs.length,
      mismatch.join(" ; ") || `对齐 ${rows.length} 行`
    );

    step("渲染出「SNMP 私有MIB」标签", macCell.some((c) => (c || "").includes("SNMP 私有MIB")), JSON.stringify(macCell.filter(Boolean)));
    step("渲染出「CLI」标签", macCell.some((c) => (c || "").split("\n")[0].trim() === "CLI"), JSON.stringify(macCell.filter(Boolean)));
    step(
      "没有空的 MAC 来源单元格",
      macCell.every((c) => (c || "").trim().length > 0),
      JSON.stringify(macCell)
    );
    step(
      "已探测的行显示格式化后的时间，不是原始 ISO 串",
      macCell.filter((c) => (c || "").includes("\n")).every((c) => !c.includes("T") || !/\d{2}:\d{2}:\d{2}Z/.test(c)),
      JSON.stringify(macCell.filter((c) => (c || "").includes("\n")))
    );
    step(
      "页面不出现原始枚举值 snmp_l2mam（应翻译成人话）",
      !(page.text || "").includes("snmp_l2mam")
    );
  } else {
    step("台账至少有一行", false, "库里应有真机");
  }

  // 点一次「重新探测」：采集开关关着，应给出一条提示而不是红色报错
  await evaluate(
    send,
    `(() => {
       const tables = [...document.querySelectorAll(".el-table")];
       const target = tables.find(t => {
         const hs = [...t.querySelectorAll("thead th")].map(x => x.innerText.trim());
         return hs.some(h => h.includes("厂商"));
       });
       const btn = target &&
         [...target.querySelectorAll("tbody button")].find(b => b.innerText.includes("重新探测"));
       if (btn) btn.click();
       return !!btn;
     })()`
  );
  await sleep(2500);

  const after = JSON.parse(
    await evaluate(
      send,
      `(() => {
         const tables = [...document.querySelectorAll(".el-table")];
         const target = tables.find(t => {
           const hs = [...t.querySelectorAll("thead th")].map(x => x.innerText.trim());
           return hs.some(h => h.includes("厂商")) && hs.some(h => h.includes("IP"));
         });
         return JSON.stringify({
           alerts: [...document.querySelectorAll(".el-alert")].map(a => ({
             text: a.innerText.trim(),
             isError: a.className.includes("el-alert--error")
           })),
           rows: target ? [...target.querySelectorAll("tbody tr")].map(tr =>
             [...tr.querySelectorAll("td")].map(td => td.innerText.trim())) : []
         });
       })()`
    )
  );

  console.log("  点击后提示条：", JSON.stringify(after.alerts));
  step("探测后给出提示条", after.alerts.length > 0, `alerts=${after.alerts.length}`);
  step(
    "提示条说明「未开启」而不是报错，且不暴露内部原因码",
    after.alerts.some((a) => !a.isError && a.text.includes("未开启") && !a.text.includes("snmp_collect_disabled")),
    JSON.stringify(after.alerts.map((a) => a.text).slice(0, 2))
  );
  step(
    "点击后表格未崩",
    after.rows.length > 0 && after.rows[0].length === headers.length,
    `列数 ${after.rows[0] ? after.rows[0].length : 0} vs 表头 ${headers.length}`
  );
  step(
    "点击后 MAC 来源仍为未探测",
    after.rows.some((r) => r.some((c) => (c || "").includes("未探测")))
  );

  const fs = await import("node:fs");
  const shot = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(
    "D:/test/NetPulse/test/2026-10-12-device-verify/ui-mac-source.png",
    Buffer.from(shot.data, "base64")
  );
  console.log("截图已保存 ui-mac-source.png");

  console.log("-".repeat(60));
  console.log(`合计 ${results.length} 项，通过 ${results.filter(Boolean).length} 项`);
  process.exit(results.every(Boolean) ? 0 : 1);
})().catch((e) => {
  console.error("ERROR:", e.message);
  process.exit(2);
});