// 端口面板契约自检（2026-10-28）。
// 验三件事：模板能编译；`portPanelContractIssue` 对**旧后端**（生产 :8080，缺
// `logical[].members` / `config_backup_at`）报出缺的字段、对**新后端**（:8090）返回空串；
// 六台有聚合口的交换机在旧后端下都能被抓出来，没有聚合口的不误报。
const fs = require('fs')
const path = require('path')
const vm = require('vm')
const http = require('http')

// 2026-11-04：`root` 原写死 `/opt/test/NetPulse`，改成按脚本位置反推，
// 免得仓库搬家后这个脚本又变成「一跑就 ENOENT」的死脚本。
const root = path.resolve(__dirname, '..', '..')
const sandbox = {
  console, setTimeout, clearTimeout, setInterval, clearInterval,
  sessionStorage: { getItem: () => '' },
  localStorage: { getItem: () => '', setItem() {} },
  location: { hash: '' }, history: { replaceState() {} },
  Date, Math, JSON, Number, String, Array, Object, RegExp, Error,
}
sandbox.globalThis = sandbox
sandbox.window = sandbox
sandbox.document = {
  createElement: () => {
    // Vue 的浏览器实体解码要走 `innerHTML` + `children[0].getAttribute('foo')`，
    // 沙箱里给一个只认这一形态的桩。
    const el = {
      _foo: '',
      set innerHTML(v) {
        const m = /foo="([\s\S]*)">/.exec(v)
        el._foo = m ? m[1] : ''
      },
      get children() {
        return [{ getAttribute: () => el._foo.replace(/&quot;/g, '"') }]
      },
      get textContent() { return el._foo },
    }
    return el
  },
}
sandbox.ElementPlus = { install() {} }
sandbox.ElementPlusIconsVue = {}
sandbox.ElementPlusLocaleZhCn = {}
sandbox.vis = { Network: function () {}, DataSet: function () {} }
vm.createContext(sandbox)
vm.runInContext(
  fs.readFileSync(path.join(root, 'frontend/static/vendor/vue.global.prod.js'), 'utf8'),
  sandbox, { filename: 'vue.global.prod.js' },
)
const Vue = sandbox.Vue
Vue.createApp = () => {
  const chain = { use: () => chain, component: () => chain, mount: () => ({}), provide: () => chain }
  return chain
}

let src = fs.readFileSync(path.join(root, 'frontend/static/app.js'), 'utf8')
src += '\n;globalThis.__fns = { portPanelContractIssue };\n'
vm.runInContext(src, sandbox, { filename: 'app.js' })
const f = sandbox.__fns

// 1) 模板能编译
const html = fs.readFileSync(path.join(root, 'frontend/static/index.html'), 'utf8')
const tpl = html.match(/<script type="text\/x-template" id="pp-body">([\s\S]*?)<\/script>/)
if (!tpl) { console.error('没找到 #pp-body'); process.exit(2) }
Vue.compile(tpl[1].trim())
console.log('  PASS  #pp-body 编译通过')

function getJson(url, token) {
  return new Promise((resolve, reject) => {
    http.get(url, { headers: { Authorization: 'Bearer ' + token } }, (res) => {
      let buf = ''
      res.on('data', (d) => { buf += d })
      res.on('end', () => {
        try { resolve(JSON.parse(buf).data) } catch (err) { reject(err) }
      })
    }).on('error', reject)
  })
}

// 联机段要靠两个实例（旧后端 :8080 / 新后端 :8090）与一个会话 token，
// 缺任何一个都只能跑离线段。**不能因此 exit 非零**——否则这个脚本在回归里
// 永远是一条红，红久了就没人看它，它守的契约也就等于没人守（2026-11-04 修）。
const token = process.argv[2]

const AGG = [406, 818, 819, 2894, 2895, 3173]
const PLAIN = [362, 3172]

;(async () => {
  // 合成用例：判据只认「模板真会读且会出错/给假结论」的字段
  const aggItem = (withMembers) => {
    const item = { name: 'Eth-Trunk1', short: 'Eth-Trunk1', kind: 'aggregate', role: 'unknown',
      admin: 'up', oper: 'up', link_type: 'trunk', vlan: null, vlan_known: false,
      allowed_vlans: '177', members: null, mac_count: 0, blocked: false }
    if (!withMembers) delete item.members
    return item
  }
  const base = (logical, extra) => Object.assign({
    switch: { id: 1, name: 'x', ip_address: '1.1.1.1', firmware_version: 'V' },
    collected_at: '2026-10-28T01:35:45Z', stale: true,
    bays: [{ unit: 0, slot: 0, label: '前面板', groups: [{ family: 'ge', label: 'GE', cells: [] }] }],
    logical, stats: { physical: 0, logical: logical.length, up: 0, down: 0, not_polled: 0, blocked: 0, unknown_role: 0, bays: 1 },
  }, extra)
  const synth = [
    ['聚合口 + 字段齐全', base([aggItem(true)], { config_backup_at: '2026-10-28T08:59:30Z' }), ''],
    ['聚合口缺 members', base([aggItem(false)], { config_backup_at: '2026-10-28T08:59:30Z' }), 'logical[].members'],
    ['聚合口缺 config_backup_at', base([aggItem(true)], {}), 'config_backup_at'],
    ['无聚合口、两个键都缺（旧后端）', base([{ name: 'Vlanif10', short: 'Vlanif10', kind: 'svi', role: 'unknown', admin: 'up', oper: 'up', vlan: null, vlan_known: false, allowed_vlans: null, mac_count: 0, blocked: false }], {}), ''],
    ['舱没有 groups（更旧的布局）', Object.assign(base([aggItem(true)], { config_backup_at: 'x' }),
      { bays: [{ unit: 0, slot: 0, label: '前面板', cells: [] }] }), 'bays[].groups'],
  ]
  const synthProblems = []
  for (const [name, panel, expect] of synth) {
    const got = f.portPanelContractIssue(panel)
    const ok = expect === '' ? got === '' : got === expect
    console.log(`  ${ok ? 'PASS' : 'FAIL'}  合成「${name}」→ ${got || '(无问题)'}`)
    if (!ok) synthProblems.push(`${name}：期望 ${expect || '(无问题)'}，实得 ${got || '(无问题)'}`)
  }

  const problems = synthProblems.slice()
  if (!token) {
    // 离线段（模板编译 + 五条合成判据）已经跑完，且它才是「不看现场也能守」的部分。
    console.log('\n  SKIP  联机段：没给 token，跳过 8080/8090 实机契约对照')
    console.log('        （要用：node pp_contract_check.js <会话 token>，且 :8090 第二实例在跑）')
    console.log(`\n离线结果：${synthProblems.length ? `${synthProblems.length} 个问题` : '全部通过'}`)
    process.exit(synthProblems.length ? 1 : 0)
  }
  for (const [label, port, expectIssue] of [['旧后端 :8080', 8080, true], ['新后端 :8090', 8090, false]]) {
    for (const sid of AGG) {
      const panel = await getJson(`http://127.0.0.1:${port}/api/v1/switches/${sid}/port-panel`, token)
      const issue = f.portPanelContractIssue(panel)
      const aggs = panel.logical.filter((i) => i.kind === 'aggregate').length
      if (aggs === 0) problems.push(`${label} ${sid} 没有聚合口，样本不对`)
      if (expectIssue && !issue) problems.push(`${label} ${sid} 有 ${aggs} 个聚合口却没报契约问题`)
      if (!expectIssue && issue) problems.push(`${label} ${sid} 新后端仍报：${issue}`)
      console.log(`  ${label} ${sid} 聚合口 ${aggs} → ${issue || '(无问题)'}`)
    }
    for (const sid of PLAIN) {
      const panel = await getJson(`http://127.0.0.1:${port}/api/v1/switches/${sid}/port-panel`, token)
      const issue = f.portPanelContractIssue(panel)
      if (issue) problems.push(`${label} ${sid}（无聚合口）被误报：${issue}`)
    }
  }
  console.log('问题', problems.length)
  for (const p of problems) console.log('  ✗', p)
  process.exit(problems.length ? 1 : 0)
})()
