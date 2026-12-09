const { createApp, ref, computed, watch, onMounted, onUnmounted, nextTick } = Vue

const messages = {
  login: "用户名或口令不正确",
  vendor: "只接受华为交换机",
  mac_address: "MAC 不正确，或已经在白名单里",
  confirm: "先勾选确认，才会写入副本数",
  wizard: "计划台数或周期不合法，请填正整数",
  bindings: "一期只接受全局白名单",
  status: "状态只能是 active 或 disabled",
  role: "角色不在允许的列表里",
  port: "端口不存在，或编号不对",
  ports: "一次最少 1 个、最多 128 个端口",
  ssh_profile: "这台没有可用的 SSH 档案",
  sysname: "登录后的 sysname 和台账名称不一致，没有读取配置",
  paged: "配置没有读完，出现了分页符，没有写入",
  no_return: "配置末尾没有 return，没有写入",
  no_sysname: "配置里没有 sysname，没有写入",
  no_interface: "配置里没有 interface，没有写入",
  json: "请求正文不是 JSON",
  empty: "配置是空的，没有写入",
  read_failed: "配置没有读完，没有写入",
  backup: "没有这份备份",
  no_top: "还没有顶层交换机。先在交换机页选中并标为顶层。",
  switches: "请选择至少一台、最多 200 台交换机",
  switch: "找不到这台仍在册的华为交换机",
  current_password: "当前口令不正确",
  new_password: "新口令无效，或与当前口令相同",
  confirm_password: "两次输入的新口令不一致",
  device_unreachable: "SNMP 与 SSH 都进不去这台设备",
  // 催采（2026-11-03）：这两条**都不是设备问题**，别让人去查交换机。
  collect_disabled: "采集开关没开（SNMP_COLLECT_ENABLED=0），现在没有采集循环，催采不会生效。",
  redis_unavailable: "Redis 不可用，催采标志写不进去，等 Redis 恢复后再试。",
  ip_range: "IP 范围写法有问题",
  // 解除阻断的拒绝：都**不是**网络故障，别让人去查交换机。
  // 这七条是 `release_service` 全部会抛的码，一条不补齐就会在界面上露出一句英文。
  enforce_off: "阻断执行是关闭的（ENFORCE_MODE=off）。要读设备得先切成 dry_run 或 apply。",
  block_record: "找不到这条阻断记录",
  block_record_result: "这条记录没有成功下发过（result 不是 success），没有可解除的东西",
  block_released: "这条记录已经是已释放状态，不用再解除",
  snapshot: "这条记录没有可用的阻断前快照，比对不了，不能自动解除",
  switch_not_writable: "这台交换机不在可写范围（已停用或不是华为），不会连它",
  port_name: "记录里没有端口名，读不了设备上的这一段配置",
  current_config: "解除不再接受请求体里的配置原文，服务端自己读设备",
  // 拓扑（V7 §二十四）。根不在册时后端给 404 而不是空图——空图会被读成「拓扑坏了」，
  // 和「这台没有邻居」混在一起就分不清了。
  topology_root: "这台交换机不在册（或已停用被删）。换一台再推。",
  // trap 下发（P3，V7 §21.6.4）。**这几条都不是设备故障**，别让人去查交换机。
  config_push_disabled: "配置下发开关没开（CONFIG_PUSH_ENABLED=0）。dry-run 与 apply 都会拒绝，先由运维在 /etc/netpulse.env 打开并重启 API。",
  switch_ids: "先勾选一台交换机。",
  ticket: "找不到这张票据。可能是换了浏览器，或这次只读预演本来就没成功。",
  nothing_to_apply: "这张票里没有一台需要下发（全是 noop 或 refused），没有可执行的命令。",
  fingerprint: "票据和这次的预演结果对不上：换了地址、用户或设备就会被判成另一张票。重新预演一次。",
  in_progress: "这张票正在下发中，等它跑完再看结果。",
  ticket_state: "这张票的状态不允许再下发。",
  dry_run_digest: "缺预演摘要，先点「只读预演」拿到计划再来。",
  ops_enqueue: "入队失败（ops 队列不可用），票已退回 planned，可以重试。",
  // §30.13（2026-11-09）：后端 `config_pack.validate_target()` 把内部字段名当
  // 错误码抛（`ValueError("target_address")` → `ApiError(400, "target_address")`）。
  // 这几个以前没登记，界面就原样印出英文标签，用户完全不知道该做什么。
  target_address: "接收端地址没填或不是合法 IPv4。可在「设备能力自检」页顶部的「trap 接收地址」里设一次，之后会自动预填；临时手填也行，要填本机 NAC 接收 trap 的 IPv4（例如 192.127.32.11）。",
  // §30.14（2026-11-09）：网页设置接收地址的四个错误码。它们都**不是设备故障**，
  // 别让人查交换机或去改 /etc；settings_audit_failed 尤其要说清「地址其实已经生效」。
  settings_confirm: "保存接收地址需要先在弹窗里确认；没有确认就不会写入。",
  receive_address: "接收地址不是可用的 IPv4：要四段 0–255、无前导零，且不能是回环 / 未指定 / 多播 / 广播地址。请填本机 NAC 上设备能到达的那张网卡的 IPv4。",
  settings_write_failed: "接收地址没写进配置文件（目录权限或磁盘问题），设置没有生效。请查看服务端日志。",
  settings_audit_failed: "接收地址已经写入并生效，但审计记录写库失败。请检查数据库与 audit_logs 表，别重复点保存。",
  security_name: "securityname 不合法：只能是 1–64 位字母、数字、点、下划线或连字符，且必须与设备上的 usm-user 一致。",
  ticket_id: "票据编号不合法。关掉对话框重新发起一次只读预演即可。",
  pack: "指令包名称不认识。刷新页面重试；如果一直出现，说明前端与 API 版本不一致。",
  form: "trap 报文形态不合法，本产品只接受 trap（不支持 inform）。",
  risk_confirmation_required: "这个指令包涉及 feature 级开关，它的撤销形态在两代固件上都留残留，必须先勾选风险确认才能读计划。只读预演不会发任何写命令，但计划里可能含写命令，所以这一步仍要你确认。",
  // 一键备份（§30.10）：这几条说的是「这次没开始」，不是设备故障。
  batch_running: "已有一个批量备份正在进行，等它跑完再点。",
  batch_not_found: "找不到这个批次（API 可能重启过），进度已清空。",
  no_online_switch: "当前没有判为在线的交换机，一台都没备份。",
  batch_internal: "备份过程出错（见服务端日志）。",
  // 授权 VLAN 落库（2026-12-02）。两条都**不是设备故障**：一次没写、另一次在跑。
  vlan_init_confirm: "落库请求缺少确认标记（confirm=true），没有写入。关掉弹窗重新预演一次再点落库。",
  authorized_vlan_init_running: "已经有一次授权 VLAN 落库在跑，等它完成再点。重复提交不会写坏数据，但会多出一条汇总审计。",
}

// 把服务端 message 翻成人话。**data 一并传进来**，因为有些错误码光看 code
// 说不出到底哪超了——ip_range 超限时后端带了 {count, limit}，不说清楚的话
// 用户只看到「请求失败」，根本不知道自己填的 /24 是 256 个地址。
//
// 这是**兜底**：正常路径下前端会先分段再提交（BATCH_LIMIT 与后端 SCAN_LIMIT 同值），
// 根本走不到超限。但后端的限制是权威的，两边一旦对不上（改了一边忘了另一边），
// 这条文案就是用户唯一能看懂的东西，所以必须把 count 与 limit 都念出来。
function explain(code, data) {
  if (code === "ip_range" && data && data.count != null && data.limit != null) {
    return "这一段有 " + data.count + " 个地址，单次请求最多 " + data.limit
      + " 个。请改成一次不超过 " + data.limit + " 个地址的写法再提交"
      + "（例如 " + data.limit + " 个以内的区间）。"
  }
  // 台数上限**由后端给**（`config_push.MAX_SWITCHES_PER_TICKET`，本期 1）。
  // 前端不写死这个数：写死之后后端放开批量，界面还在拿旧数字拦人。
  if (code === "too_many_switches" && data && data.limit != null) {
    return (data.next || "一次最多 " + data.limit + " 台。")
  }
  return messages[code] || code || "请求失败"
}

// IPv4 格式校验（段数 4、无前导零、每段 ≤255），对齐后端 `ipaddress.ip_address`。
// §30.14 抽成一处：下发对话框的 trap-target 地址与本页「trap 接收地址」设置卡
// 用的是同一把尺子，别让「网页存下了、走查却说地址非法」这种自相矛盾出现。
// 注意这里只管**格式**：回环 / 多播 / 未指定等「不是接收端」的语义由后端
// `app_settings.normalize_address()` 拒，文案在 `receive_address` 里说全。
function ipv4Valid(value) {
  const parts = String(value == null ? "" : value).trim().split(".")
  return parts.length === 4 && parts.every(
    (part) => /^\d{1,3}$/.test(part) && String(Number(part)) === part && Number(part) <= 255)
}

// ---- 端口面板的共用部分（V7 §二十五）----
//
// 面板在**两个容器**里复用：交换机台账点图标开的弹层，与端口角色页顶部的
// 折叠区（评估 P-2 / 设计决定 D9）。所以渲染体是一个组件，模板只在 `#pp-body`
// 写一份，两处传同一份 `bays[] / logical[]` 契约数据。
//
// 三条视觉语义各占一个通道，**不许合并**：
//   填充 = 状态（up / down / shutdown / 未采集）
//   顶部色条 = 角色（6 类）
//   红描边 = 阻断中
// 角色若也抢填充色，「看图即误读」比看不见更糟（评估 D1）。

const roleNames = {
  uplink: "上联", downlink: "下联", management: "管理端口", user: "用户", phone: "话机", ap: "AP", trusted: "可信", unknown: "未知",
}

function roleText(role) {
  return roleNames[role] || role
}

// 秒 → 人话。横幅写「1080 分钟前」没人能秒懂，写「18 小时前」才用得着。
function ageText(sec) {
  if (sec === null || sec === undefined) return "未知";
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return s + " 秒";
  if (s < 3600) return Math.floor(s / 60) + " 分钟";
  if (s < 86400) {
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return m ? h + " 小时 " + m + " 分钟" : h + " 小时";
  }
  return Math.floor(s / 86400) + " 天 " + Math.floor((s % 86400) / 3600) + " 小时";
}

// 停摆阈值的**来源**（2026-11-03）。只报一个阈值数不够：阈值现在 = `2 × max(P, 实测间隔)`，
// 运维要能判断该改 `P`、该查采集、还是该查 `task_runs`（读不到实测轮长时界面按 `2×P` 判）。
// 字段缺失 = 新前端 + 旧后端（静态文件立刻生效、后端要重启），按 D17 的写法**明说**，
// 不许静默少一句让人以为「阈值就是 300 秒」。
function stallBasisText(f) {
  if (!f) return "";
  if (f.interval_sec === undefined || f.interval_source === undefined) {
    return "（阈值口径来自旧后端：按 2 × P，重启后端服务后改按实测间隔）";
  }
  if (f.interval_source === "fallback") {
    return "（读不到实测轮询耗时，按 2 × P = " + f.period_sec + " 秒判）";
  }
  let inner = f.interval_source === "measured"
    ? "实测单次轮询最长 " + Math.round(f.max_round_sec) + " 秒"
    : "近 " + (f.rounds_sampled || 0) + " 次轮询都比 P 短";
  inner += "，P = " + f.period_sec + " 秒";
  if (f.cap_sec && f.max_round_sec && f.max_round_sec > f.cap_sec) {
    // 夹过上限必须说出来，否则「间隔 1800 秒」会被读成实测值，而它其实是上界。
    inner = "最长一次轮询 " + Math.round(f.max_round_sec) + " 秒已夹在上界 " + f.cap_sec
      + " 秒，P = " + f.period_sec + " 秒";
  }
  return "（2 × 间隔 " + f.interval_sec + " 秒：" + inner + "）";
}

// 后端已把「没采过」压成 null。这里**不许**回落成默认值 up / down：
// 那正是端口角色页 `portStatus` 已经踩过一遍的坑（没采过被画成 up）。
function portPanelCellClass(item) {
  const classes = []
  if (item.admin === null || item.admin === undefined) classes.push("pp-unknown")
  else if (item.admin === "down") classes.push("pp-shutdown")
  else if (item.oper === "up") classes.push("pp-up")
  else classes.push("pp-down")
  if (item.role) classes.push("pp-role-" + item.role)
  if (item.blocked) classes.push("pp-blocked")
  return classes
}

// 逻辑口是胶囊不是格子：顶部色条在圆角上会被吃掉一半，角色只写文字。
function portPanelChipClass(item) {
  const classes = []
  if (item.admin === null || item.admin === undefined) classes.push("pp-unknown")
  else if (item.admin === "down") classes.push("pp-shutdown")
  else if (item.oper === "up") classes.push("pp-up")
  else classes.push("pp-down")
  if (item.blocked) classes.push("pp-blocked")
  return classes
}

function portPanelStatusText(item) {
  if (item.admin === null || item.admin === undefined) return "未采集（接口表没采到，管理态/运行态都不是设备事实）"
  return "管理态 " + item.admin + " · 运行态 " + (item.oper || "unknown")
}

// 只返回「值」，不带 `VLAN` 前缀：详情区已经有 `<b>VLAN</b>` 标签，
// 自带前缀会渲染成「VLANVLAN 未采到」。
function portPanelVlan(item) {
  if (item.allowed_vlans) return "trunk 放行 " + item.allowed_vlans
  if (!item.vlan_known) return "未采到"
  return "access " + item.vlan
}

// 聚合成员的状态。`port_ifindex === null` 是「配置里有这行、端口表里没有」，
// 与「采过但没状态」是两件事，不能都写「未采集」。
function portPanelMemberState(item) {
  if (item.port_ifindex === null) return "端口表里没有这一行"
  if (item.admin === null || item.admin === undefined) return "未采集"
  return "管理态 " + item.admin + " · 运行态 " + (item.oper || "unknown")
}

// 成员胶囊上的短文案：只放得下名字 + 一个状态。
function portPanelMemberText(item) {
  if (item.port_ifindex === null) return item.short + " · 不在端口表"
  if (item.admin === null || item.admin === undefined) return item.short + " · 未采集"
  return item.short + " · " + (item.oper || "unknown")
}

// 详情区的成员清单。`members === null` 是「不知道」，`[]` 是「配置里就是没有」。
function portPanelMembersText(item) {
  if (item.members === null || item.members === undefined) {
    return "读不到（没有这台包含该聚合口的配置备份）"
  }
  if (!item.members.length) return "配置里没有成员口"
  return item.members.map((m) => m.name + "（" + portPanelMemberState(m) + "）").join("、")
}

// 用原生 `title`，不逐格挂 `el-tooltip`：101 格就是 101 个 popover 实例（评估 D6）。
function portPanelTitle(item) {
  const lines = [item.name, portPanelStatusText(item), "角色 " + roleText(item.role)]
  // 成员口的 VLAN 不作数（由聚合口决定），写成「未采到」会让人以为采集漏了。
  if (item.aggregate) lines.push("聚合 " + item.aggregate.name + " 的成员（VLAN 由聚合口决定）")
  else lines.push("VLAN " + portPanelVlan(item))
  if (item.kind === "aggregate" && item.members !== undefined) {
    lines.push("成员 " + portPanelMembersText(item))
  }
  if (item.mac_count) lines.push("MAC " + item.mac_count)
  for (const peer of item.neighbors || []) {
    lines.push("邻居 " + (peer.sys_name || "名字未上报")
      + (peer.switch_id ? "（在册交换机 #" + peer.switch_id + "）" : "（不在册）"))
  }
  if (item.blocked) lines.push("阻断中：有未释放的阻断记录")
  if ((item.flags || []).includes("suspect_cascade")) lines.push("疑似级联：单口 MAC 数超阈值，禁止自动阻断")
  return lines.join("\n")
}

// `collected_at` 带 `Z`（后端 _iso），所以这里减出来是真实时差。
// 缺 `Z` 的时间会被 `Date.parse` 当本地时间，差出一整个时区。
function portPanelAge(value) {
  if (!value) return "从未采集"
  const t = Date.parse(value)
  if (Number.isNaN(t)) return "从未采集"
  return "采集于 " + ageText((Date.now() - t) / 1000) + "前"
}

// 选中态归组件自己：两个容器各选各的，互不影响。
function portPanelSelect(state, item) {
  const same = state.selected && state.selected.port_ifindex === item.port_ifindex
  state.selected = same ? null : item
}

// 舱的口数 = 各家族分组之和。格子在 `groups[].cells[]` 里，舱自己不再存一份总数。
function portPanelBayCount(bay) {
  return (bay.groups || []).reduce((sum, group) => sum + group.cells.length, 0)
}

// 逻辑口分两块渲染：聚合口要和它的成员放在一起看，其余（SVI / 不认识的名字）
// 仍是一排胶囊。**这是显示分组，不是布局计算**——成员清单本身由后端从配置备份读出。
function portPanelAggregates(items) {
  return (items || []).filter((item) => item.kind === "aggregate")
}

function portPanelPlainLogical(items) {
  return (items || []).filter((item) => item.kind !== "aggregate")
}

// 配置备份的时间只说「多久以前」，精确时刻放 `title`：它是 UTC，
// 直接按本地时间显示会与备份列表里那串 ISO 差一个时区。
function portPanelBackupAge(value) {
  const t = Date.parse(value || "")
  if (Number.isNaN(t)) return ""
  return ageText((Date.now() - t) / 1000) + "前"
}

// 契约自检：静态文件一改就生效，后端进程却要重启才换代码，所以「新前端 + 旧后端」
// 是一个会真实出现的状态（2026-10-28 生产实例跑 14:04 的旧后端，缺 `logical[].members`，
// 模板里 `!item.members.length` 抛 TypeError，Vue 把整个组件渲染成 `<!---->`——
// 六个有聚合口的交换机全部显示为空白，且没有任何报错可见）。
// 这里把「缺哪个字段」变成一句话，宁可整块不画也不要画成空白。
// 只查**模板真会读、读不到就出错或给出假结论**的字段：没有聚合口的台缺
// `config_backup_at` 是无害的，报出来会把一张本来正常的面板藏掉。
function portPanelContractIssue(panel) {
  if (!panel) return ""
  const missing = []
  for (const bay of panel.bays || []) {
    if (!Array.isArray(bay.groups)) {
      missing.push("bays[].groups")
      break
    }
  }
  const aggregates = (panel.logical || []).filter((item) => item.kind === "aggregate")
  if (aggregates.length) {
    if (!Object.prototype.hasOwnProperty.call(panel, "config_backup_at")) {
      missing.push("config_backup_at")
    }
    for (const item of aggregates) {
      if (!Object.prototype.hasOwnProperty.call(item, "members")) {
        missing.push("logical[].members")
        break
      }
    }
  }
  return missing.join("、")
}

const PortPanelBody = {
  props: {
    panel: { type: Object, default: null },
    loading: { type: Boolean, default: false },
    error: { type: String, default: "" },
  },
  data() {
    return { selected: null }
  },
  computed: {
    contractIssue() {
      return portPanelContractIssue(this.panel)
    },
  },
  // 换了一台交换机时旧选中必须清掉，否则详情区还挂着上一台的口。
  watch: {
    panel() {
      this.selected = null
    },
  },
  methods: {
    select(item) {
      portPanelSelect(this, item)
    },
    cellClass: portPanelCellClass,
    chipClass: portPanelChipClass,
    statusText: portPanelStatusText,
    vlanText: portPanelVlan,
    titleText: portPanelTitle,
    age: portPanelAge,
    bayCount: portPanelBayCount,
    aggregates: portPanelAggregates,
    plainLogical: portPanelPlainLogical,
    backupAge: portPanelBackupAge,
    memberText: portPanelMemberText,
    membersText: portPanelMembersText,
    roleText,
  },
  template: "#pp-body",
}

createApp({
  setup() {
    const token = ref(sessionStorage.getItem("netpulse_token") || "")
    const username = ref(sessionStorage.getItem("netpulse_user") || "")
    const page = ref((location.hash || "#credentials").slice(1))
    const error = ref("")
    // 非错误的一次性提示，例如「探测未做，原因是采集开关关着」。与 error 分开，
    // 否则「没探测成功」会被渲染成红色报错，而它其实是预期内的状态。
    const notice = ref("")
    const busy = ref(false)
    // 2026-11-05 B4（M-05）：写操作统一走这里。原来各写接口没有互斥也没有
    // loading 态，慢网下双击会发出第二个 POST（后端不是幂等就是 409）。
    // busy 已置位时直接忽略本次点击：排队重放没有意义。
    // 异常在这里统一落 error.value，与各写函数原来的 catch 同语义——
    // 包进来的函数体不再需要自己的 try/catch。
    async function withBusy(fn) {
      if (busy.value) return
      busy.value = true
      try {
        return await fn()
      } catch (exc) {
        error.value = (exc && exc.message) || String(exc)
      } finally {
        busy.value = false
      }
    }
    // **列表页统一分页口径（2026-11-23）**：默认 20 行，最大可选 500 行。
    // 必须是模块级常量而不是模板内联数组：`page-sizes` 每次重渲染传新引用，
    // el-pagination 会把它当新配置重置。**定义必须放在 setup 最前面**——
    // 阻断记录 / trap 的 `ref()` 在 setup 开头就要求值，放到后面会踩 TDZ
    // （`Cannot access 'LIST_DEFAULT_PAGE_SIZE' before initialization`，
    // 表现是整站白屏，2026-11-23 冒烟实测抓到）。
    const listPageSizes = [20, 50, 100, 200, 500]
    const LIST_DEFAULT_PAGE_SIZE = 20
    const loginForm = ref({ username: "", password: "" })
    const switches = ref([])
    const profiles = ref([])
    const profileKind = ref("snmp")
    const ports = ref([])
    const portSwitchId = ref(null)
    const whitelists = ref([])
    const devices = ref([])
    const events = ref([])
    const policies = ref([])
    // 采集新鲜度（N1-5）。**全局状态，不属于某一页**：采集一停，台账 / 事件 /
    // 阻断记录全都是上一轮的快照，每个页面的可信度都受影响，所以它挂页头而不是页内。
    // 后端算 `age_sec` 而不是返回时间让前端去减：浏览器时钟和服务器时钟不是同一个。
    const freshness = ref({})
    // 采集周期 `P` 是「人工确认过的运行值」还是「没人配过、回落默认值」。
    // 横幅上的阈值 = 2 × P，P 若是回落值，那个阈值就是没人确认过的数——
    // 不标出来，运维分不清该改 P 还是该查采集。
    const paramsFallback = computed(() => freshness.value.params_source === "default_fallback")
    // 阻断记录（W1-1）。**只读列表 + 两个动作**（解除、标误判）。
    // 三个筛选值都直接送后端：`released` 是**库里的释放标记**，不是「端口还关着」。
    const blockRecords = ref([])
    // 2026-11-23（列表口径统一）：改服务端分页。`total` 是过滤后的全集条数，
// 不再靠「取回条数撞上限」猜截断（旧 `blockTruncated` 已撤销）。
    const blockFilter = ref({ released: "", switch_id: null, operator_kind: "" })
    const blockTotal = ref(0)
    const blockLoading = ref(false)
    const blockContractError = ref("")
    const blockPage = ref(1)
    const blockPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const blockPageSizes = listPageSizes
    const blockSortOrders = ["ascending", "descending"]
    const blockDefaultSort = { prop: "created_at", order: "descending" }
    const blockSort = ref({ prop: "created_at", order: "descending" })
    // —— 设备能力自检页（§26，2026-11-08）——
    // 判据全部在后端离线算好（读最新配置备份），本页不做任何文本解析；
    // 「可下发」是叠加在残缺/无上的动作角标，不是第四个并列状态。
    const capData = ref({ receive_address: null, backup_stale_days: 7, summary: {} })
    // —— trap 接收地址（§30.14，2026-11-09）——
    // 网页设置 > 环境变量 > 未配置。设置卡要能说清「现在这个值哪来的」，
    // 否则运维改了 /etc/netpulse.env 却发现没变化，会去查一个根本没坏的地方。
    const trapAddr = ref({ address: null, source: "unset", stored_address: null,
      env_address: null, env_conflict: false, warning: null,
      updated_at: null, updated_by: null })
    const trapAddrSupported = ref(true)   // 旧 API 没有这两个端点 → 404/405
    const trapAddrInput = ref("")
    const trapAddrBusy = ref(false)
    const trapAddrError = ref("")
    const trapAddrNotice = ref("")
    const TRAP_ADDR_API = "/api/v1/settings/trap-receive-address"
    const capRows = ref([])
    const capFilter = ref({ trapState: "", isolateState: "", firmware: "", query: "" })
    const capIsolateCheckBusy = ref(false)
    const capIsolateCheckMsg = ref("")
    const capDrawer = ref({ visible: false, row: null, code: "", cap: null, title: "", evidence: {} })
    // —— trap 事件页（V7 §3.2 / §3.4，第 30 张表 trap_events，2026-11-06）——
    // 列表走服务端分页：`trapTotal` 是**过滤后的全集条数**，不是这一页的条数。
    // 健康条与列表是两条接口（/trap/stats 读 Redis 快照，/trap/events 读库），
    // 因为「有没有收到包」与「落了哪些行」本来就是两个事实。
    const trapEvents = ref([])
    const trapTotal = ref(0)
    const trapStats = ref(null)
    const trapPage = ref(1)
    // 页长与排序（2026-11-23 列表口径统一）：默认 20、可选到 500；
    // 排序走服务端（`sort/order`），字段白名单在后端 `trap_events.TRAP_SORT_COLUMNS`。
    const trapPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const trapPageSizes = listPageSizes
    const trapSortOrders = ["ascending", "descending"]
    const trapDefaultSort = { prop: "received_at", order: "descending" }
    const trapSort = ref({ prop: "received_at", order: "descending" })
    const trapFilter = ref({ switch_id: null, event_type: "", hours: 24, include_suppressed: false })
    //: 静默刷新连续失败次数。**必须显示出来**（AGENTS：回落要看得见）——
    //: 静默吞掉会让「列表停在 14:32」与「此刻就是这样」长得一样。
    const trapAutoFailed = ref(0)
    let trapAutoTimer = null
    let trapAutoBusy = false
    const TRAP_AUTO_REFRESH_MS = 30000
    // 拓扑（V7 §二十四，2026-10-28）。`topoData` 是后端契约**原样**：
    // 坐标（格点 x/y）与显示文本（node.label / edge.label）都由后端算好，
    // 导出 vsdx 用的是同一份。前端**不改结构、不改文本**——这里动一下，
    // 页面上的图和导出文件里的图就开始漂，而两边都不会报错。
    const topoRoot = ref(null)
    const topoHops = ref(3)
    const topoData = ref(null)
    const topoLoading = ref(false)
    const topoExporting = ref(false)
    const topoImporting = ref(false)
    const topoCanvas = ref(null)
    // 隐藏的 `<input type="file">`。`setup()` 写法下模板 ref 必须声明并随 return 暴露，
    // 否则 `$refs.topoLayoutFile` 是 undefined，点「导入校准版面」什么都不发生。
    const topoLayoutFile = ref(null)
    // vis 的 Network 实例。**故意不用 ref**：它自带几百个内部字段与事件，
    // 套成响应式只会让 Vue 递归代理整个对象，图一多就卡。
    let topoNetwork = null
    // 设备状态页（V7 §二十六，2026-10-29）。后端算好派生状态与百分比再下发，
    // 前端只做展示：状态文案、覆盖率门槛、「样本不足」都由服务端给，这里不做可用性算术。
    const statusData = ref(null)
    const statusLoading = ref(false)
    // 详情抽屉：一次只看一台。曲线与详情分开取，切换粒度只重取曲线。
    const statusDetail = ref(null)
    const statusDetailLoading = ref(false)
    const statusSeries = ref([])
    const statusGranularity = ref("5m")
    const statusDetailOpen = ref(false)
    // D17 契约自检的报错文本。null = 没做过自检（还没取到数据）。
    const statusContract = ref(null)
    const statusPauseBusy = ref(false)

    // ---- 30 秒自动刷新（2026-11-04）--------------------------------------
    // **原先这一页只在「进页面 / 点刷新列表 / 重登」时拉一次**，`heartbeatText()`
    // 又是拿 `Date.now()` 在渲染那一刻算的、`age_sec` / `freshness` 是服务端在请求时
    // 算好下发的快照——页面开着不动，那一行会一直写着「40 秒前 · 新鲜」，实际早过期了。
    // 数字看着是活的、标签还断言「新鲜」，比单纯显示旧数据更容易误导。
    //
    // 定时器只重读**只读接口**（`/status/switches` + `/collect/freshness`）：
    // 不打设备、不产生轮次，与「请求立即采集」是两件事（后者要过轮次锁，§26.3）。
    const STATUS_AUTO_REFRESH_MS = 30000
    const statusAutoAt = ref(null)      // 最近一次成功刷新的本地时刻
    const statusAutoFailed = ref(0)     // 连续失败次数
    let statusAutoTimer = null
    let statusAutoBusy = false

    // D17（同 D11 的教训）：静态文件即时生效、后端要重启才换代码，
    // 「新前端 + 旧后端」是必然出现的状态。只查模板真会读、读不到就会
    // 报错或给出假结论的键——`availability` 在任何一行都必须带上
    // `samples` 与 `coverage`，缺了宁可整块不画也不能按 0% 或 100% 画。
    function statusContractIssue(data) {
      if (!data || !Array.isArray(data.switches)) return "switches"
      const missing = new Set()
      for (const row of data.switches) {
        if (!Object.prototype.hasOwnProperty.call(row, "state")) missing.add("state")
        if (!Object.prototype.hasOwnProperty.call(row, "observed_at")) missing.add("observed_at")
        // `reach_state` / `freshness` 是 2026-11-04 拆维后的两个正交维度。
        // **缺了必须整块不画**：退回 `display_state` 画状态列正是这次要修的病
        // （采样过期盖掉在线），静默降级等于让旧形状态悄悄回来。
        if (!Object.prototype.hasOwnProperty.call(row, "reach_state")) missing.add("reach_state")
        if (!Object.prototype.hasOwnProperty.call(row, "freshness")) missing.add("freshness")
        const win = row.availability && row.availability["24h"]
        if (!win || !Object.prototype.hasOwnProperty.call(win, "samples")
            || !Object.prototype.hasOwnProperty.call(win, "coverage")
            || !Object.prototype.hasOwnProperty.call(win, "collect_rate")) {
          missing.add("availability.samples / coverage / collect_rate")
        }
        if (row.paused && !(row.paused_info
            && Object.prototype.hasOwnProperty.call(row.paused_info, "paused_at"))) {
          missing.add("paused_info.paused_at")
        }
      }
      return [...missing].join("、")
    }

    function stateClass(display) {
      // 三色 + 灰：红只许出现在「设备确实答不上来」的行上（§26.7 颜色预算）。
      return {
        online: "st-online",
        snmp_down: "st-snmpdown",
        unreachable: "st-unreach",
      }[display] || "st-muted"
    }

    function durationText(iso) {
      // 「持续时长」读 state_since（§26.3）。解析不了就空着，不写 0。
      if (!iso) return ""
      const then = Date.parse(iso)
      if (Number.isNaN(then)) return ""
      let sec = Math.max(0, Math.floor((Date.now() - then) / 1000))
      if (sec < 90) return sec + " 秒"
      if (sec < 5400) return Math.round(sec / 60) + " 分钟"
      if (sec < 129600) return Math.round(sec / 3600) + " 小时"
      return Math.round(sec / 86400) + " 天"
    }

    function uptimeText(seconds) {
      if (seconds === null || seconds === undefined) return "未采到"
      const days = Math.floor(seconds / 86400)
      const hours = Math.floor((seconds % 86400) / 3600)
      return days ? days + " 天 " + hours + " 小时" : hours + " 小时"
    }

    function availText(win) {
      // 服务端已算好 displayable / coverage / availability（D15）。
      if (!win) return "未采样"
      if (win.samples === 0) return "未采样"
      if (!win.displayable) return "样本不足（覆盖率 " + Math.round(win.coverage * 100) + "%）"
      return (win.availability * 100).toFixed(1) + "%"
    }

    // 负载读数的年龄（2026-12-09）。两种情况必须标出来：① 超过服务端阈值
    // （`load_stale`）；② 设备不在线或本轮采集失败，旧值不是当前值。
    // 旧后端没有这些字段时返回空串——D17 不把它们列为必需项（滚动兼容）。
    function loadAgeSuffix(row) {
      if (!row || row.load_age_sec === null || row.load_age_sec === undefined) return ""
      if (row.load_stale !== true && row.reach_state === "online" && row.collect_ok !== false) return ""
      return "（" + ageText(row.load_age_sec) + "前读数）"
    }

    function loadText(row) {
      // 「未启用」与「未采到」是两件事（§26.8），0% 谁都不许写。
      if (!row.load_enabled) return "未启用"
      if (row.cpu_percent === null || row.cpu_percent === undefined) return "未采到"
      return row.cpu_percent + "%" + loadAgeSuffix(row)
    }

    function loadTitle() {
      // 负载不是每轮读的（§26.6 / P4）。不说清间隔，这一列就会被读成「此刻的 CPU」。
      const sum = (statusData.value && statusData.value.summary) || {}
      if (!sum.load_enabled) {
        return "负载采集没有启用（LOAD_POLL_ENABLED=0）：不发 SNMP 读、不写这两列。"
      }
      const every = Number(sum.load_every_rounds) || 1
      const period = Number(sum.period_sec) || 90
      const staleAfter = Number(sum.load_stale_after_sec) || (2 * every * period)
      return "负载每 " + every + " 次轮询读一次（周期 " + period + " 秒 ≈ "
        + Math.round(every * period / 60) + " 分钟）。超过约 "
        + Math.max(1, Math.round(staleAfter / 60)) + " 分钟没读到会标出「N 前读数」并沉底；"
        + "设备不可达时同样标年龄。读到了就写数，没读到写「未采到」，不写 0%。"
    }

    function memText(row) {
      if (!row.load_enabled) return "未启用"
      if (row.mem_percent === null || row.mem_percent === undefined) return "未采到"
      return row.mem_percent + "%" + loadAgeSuffix(row)
    }

    // 逐行 tooltip：全局节奏之外，必须说清“这一台”的最后读数/尝试时间。
    // 旧后端缺 `load_age_sec` 时退回全局说明（滚动兼容）。
    function loadRowTitle(row) {
      const base = loadTitle()
      if (!row || !row.load_enabled) return base
      if (row.load_age_sec === null || row.load_age_sec === undefined) {
        return base + " 这台从未读过负载。"
      }
      const age = ageText(row.load_age_sec)
      if (row.cpu_percent === null && row.mem_percent === null) {
        return base + " 最近一次尝试读取在 " + age + "前，没读到值。"
      }
      return base + " 最后读数在 " + age + "前"
        + (row.load_stale ? "（已超龄，不是当前值）" : "") + "。"
    }

    function heartbeatText(row) {
      if (!row.observed_at) return "从未采样"
      const then = Date.parse(row.observed_at)
      if (Number.isNaN(then)) return row.observed_at
      const sec = Math.max(0, Math.floor((Date.now() - then) / 1000))
      return durationText(row.observed_at) + "前"
    }

    // `silent`（2026-11-04）只给 30 秒自动刷新用：**不置 `statusLoading`**。
    // 置了会让整张表每半分钟被一次 loading 遮罩盖住——用户正看着某一行、
    // 停在第 3 页时画面反复闪，比不刷新更烦。手动刷新仍走加载态：那是用户按下去的，
    // 必须有反馈。
    async function loadStatus(opts) {
      const silent = Boolean(opts && opts.silent)
      if (!silent) statusLoading.value = true
      try {
        const data = (await api("/api/v1/status/switches")).data
        const issue = statusContractIssue(data)
        // **契约自检不过就整块不画**（D17）：宁可一行报错，不要一张假表。
        statusContract.value = issue || null
        statusData.value = data
        // 成功才更新「最近刷新时刻」，失败时它停在最后一次成功上——
        // 界面那句「数据停在 14:32」就是靠这个说真话。
        statusAutoAt.value = new Date()
        statusAutoFailed.value = 0
      } finally {
        if (!silent) statusLoading.value = false
      }
    }

    // **判据单独抽成纯函数**：`tests` 里 `onMounted` 是桩、定时器根本不会起，
    // 判据埋在 `statusAutoTick` 里就测不到（同 `enforce_dispatch_decision` 的教训）。
    // 三条都必要：不在状态页拉它没意义；标签页在后台时拉是纯浪费；
    // 上一次还没回来就跳过——30 秒一次的请求叠起来会在慢网下越积越多。
    function shouldAutoRefresh(state) {
      return state.page === "status" && !state.hidden && !state.busy
    }

    // 抽屉开着的时候，定时刷新换掉的是**列表**那一份，抽屉里还是打开那一刻的快照——
    // 会出现「表格说网络不可达、抽屉说在线」并排给人看。这里只搬**实时字段**；
    // 时间线 / 最近事件 / 曲线各有自己的接口与粒度，不在这里覆盖（会冲掉已加载的桶）。
    const DETAIL_LIVE_KEYS = [
      "reach_state", "reach_label", "state", "state_since",
      "freshness", "freshness_label", "age_sec", "observed_at",
      "icmp_ok", "icmp_rtt_ms", "snmp_ok", "uptime_seconds", "collect_ok",
      "ports_up", "ports_total", "cpu_percent", "mem_percent",
      "load_observed_at", "load_age_sec", "load_stale",
      "availability", "paused", "last_error",
    ]

    function syncOpenDetail() {
      if (!statusDetailOpen.value || !statusDetail.value) return
      const rowsNow = (statusData.value && statusData.value.switches) || []
      const fresh = rowsNow.find((row) => row.id === statusDetail.value.id)
      if (!fresh) return
      const merged = { ...statusDetail.value }
      for (const key of DETAIL_LIVE_KEYS) {
        if (key in fresh) merged[key] = fresh[key]
      }
      statusDetail.value = merged
    }

    async function statusAutoTick() {
      const hidden = typeof document !== "undefined"
        && document.visibilityState === "hidden"
      if (!shouldAutoRefresh({ page: page.value, hidden, busy: statusAutoBusy })) return
      statusAutoBusy = true
      try {
        await loadStatus({ silent: true })
        syncOpenDetail()
        // 横幅一起刷：采集停摆的判断是全局的，列表新、横幅还挂着「停摆 30 分钟」
        // 会让人以为列表也不可信。它自己吞异常，不会把这里带崩。
        await loadFreshness()
      } catch (exc) {
        // **失败必须可见**（AGENTS：回落要看得见）。静默吞掉的话，
        // 「数据停在 14:32」与「此刻就是这样」在界面上长得一模一样。
        statusAutoFailed.value += 1
        if (typeof console !== "undefined") console.warn("status auto refresh failed", exc)
      } finally {
        statusAutoBusy = false
      }
    }

    // 切回前台立刻补一次：后台期间一次都没拉，回来最想看的就是「现在」。
    function onVisibilityChange() {
      if (typeof document === "undefined" || document.visibilityState === "hidden") return
      statusAutoTick()
      // trap 页也补一次：切回前台看到的第一眼不能是旧数据（它自己判页面与页码）。
      trapAutoTick()
    }

    // 标题栏那句小字。**失败时不许只显示「最近 14:32」**——那读起来像「刷新过了」，
    // 实际是「从 14:32 起就没成功过」。
    function autoRefreshText() {
      const at = statusAutoAt.value
      if (!at) return ""
      const pad = (n) => String(n).padStart(2, "0")
      const clock = pad(at.getHours()) + ":" + pad(at.getMinutes()) + ":" + pad(at.getSeconds())
      if (statusAutoFailed.value > 0) {
        return "自动刷新连续失败 " + statusAutoFailed.value + " 次 · 数据停在 " + clock
      }
      return "每 30 秒自动刷新 · 最近 " + clock
    }

    async function openStatusDetail(row) {
      statusDetail.value = row
      statusDetailOpen.value = true
      statusSeries.value = []
      try {
        // 钟点轴按浏览器本地时区聚合（§26.7）。`getTimezoneOffset()` 是 UTC-本地，
        // 东八区给 -480，所以要取负数才是「本地比 UTC 快多少分钟」。
        const offsetMin = -new Date().getTimezoneOffset()
        const detail = (await api("/api/v1/status/switches/" + row.id
          + "?offset_min=" + offsetMin)).data
        // 2026-11-05 B4（M-02）：快速连点两台时，旧请求回包晚会盖掉新台的抽屉。
        // 按 id 比对（成功后 statusDetail.value 换成 detail 对象，row 引用比对会失效）。
        if (statusDetail.value && statusDetail.value.id === row.id) {
          // 详情接口不算 24h/7d/180d 三个窗口（那是列表读侧的活，§26.7），
          // 把点开的这一行已算好的搬过来。**前端不做可用性算术**（D15）。
          detail.availability = row.availability
          statusDetail.value = detail
        }
      } catch (exc) {
        // 详情拿不到不算致命：列表行里已有的字段照样能看，只是少了最近事件
        // 与不可达时段分布。报错但不把已画的清空。
        error.value = exc.message
      }
      // 期间已切到另一台就不加载旧台的时间线（同上判据）。
      if (statusDetail.value && statusDetail.value.id === row.id) {
        await loadStatusSeries(row.id)
      }
    }

    function closeStatusDetail() {
      statusDetailOpen.value = false
      statusDetail.value = null
      statusSeries.value = []
    }

    async function loadStatusSeries(switchId) {
      statusDetailLoading.value = true
      // 2026-11-05 B4（M-02）：记下发起时的设备与粒度，回包时不一致就丢弃。
      // 快速切粒度时，旧粒度的回包会把新粒度的时间线盖回去。
      const granularity = statusGranularity.value
      try {
        // 粒度与窗口绑定（§26.7 时间线）：7 天按 5 分钟、30 天按小时、180 天按天。
        const hours = { "5m": 168, "1h": 720, "1d": 4320 }[granularity] || 168
        const to = new Date().toISOString()
        const from = new Date(Date.now() - hours * 3600 * 1000).toISOString()
        const url = "/api/v1/status/switches/" + switchId + "/series"
          + "?granularity=" + granularity
          + "&from_at=" + encodeURIComponent(from)
          + "&to=" + encodeURIComponent(to)
        const data = (await api(url)).data
        if (statusDetail.value && statusDetail.value.id === switchId
            && statusGranularity.value === granularity) {
          statusSeries.value = data
        }
      } finally {
        statusDetailLoading.value = false
      }
    }

    async function probeStatus(row) {
      error.value = ""
      try {
        const result = (await api("/api/v1/status/switches/" + row.id + "/probe",
                                  { method: "POST" })).data
        notice.value = (row.name || row.ip_address) + "：已按门控刷新（" + (result.state || "?") + "）"
        await loadStatus()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function togglePause(row) {
      // 停采是**唯一**的跨轮开关（§26.4）。停就要写备注：三个月后没人记得
      // 「这台为什么不在采集」；恢复不需要备注。
      const paused = !row.paused
      let note = ""
      if (paused) {
        note = window.prompt("停采备注（设备更换 / 退网原因，会记进审计）：", "") || ""
        if (!note) return
      }
      statusPauseBusy.value = true
      try {
        await api("/api/v1/switches/" + row.id + "/collect-pause", {
          method: "POST",
          body: JSON.stringify({ paused, note: note || null }),
        })
        await loadStatus()
      } catch (exc) {
        error.value = exc.message
      } finally {
        statusPauseBusy.value = false
      }
    }

    // 状态时间线的色块。灰色是「无样本」，必须与三色可区分（§26.7 详情抽屉）。
    function bucketClass(point) {
      if (!point || !point.samples) return "tl-empty"
      const ratio = point.up / point.samples
      if (ratio >= 0.99) return "tl-up"
      if (point.snmp_down && !point.unreachable) return "tl-snmpdown"
      return "tl-down"
    }

    // ---- 设备状态与采样新鲜度是**两个维度**（2026-11-04）------------------
    // 起因：`display_state` 是互斥派生链，「采样过期」会把「在线」整个盖掉。
    // 采集跟不上时（实测 74/77 台逾期、心跳 5~10 分钟前）整屏只剩「采样过期」，
    // 运维读不到「这台到底在不在线」——而这两件事的成因和处置完全不同：
    // 采样过期查采集侧（P / W / 写放大 / 排程），不在线查网络侧。
    // **拆开不等于拿旧数据当现在**：状态列必须并排标出「数据 N 分钟前」。
    const FRESH_FALLBACK_LABELS = { fresh: "新鲜", stale: "采样过期", never: "从未采样" }

    function freshnessLabel(row, data) {
      if (row && row.freshness_label) return row.freshness_label
      const labels = (data && data.summary && data.summary.fresh_labels) || {}
      return labels[row && row.freshness] || FRESH_FALLBACK_LABELS[row && row.freshness] || "未知"
    }

    // 采样列的一句话：过期时带时长，新鲜时不写「0 秒」（那是噪声）。
    function freshnessText(row, data) {
      const label = freshnessLabel(row, data)
      if (!row || row.freshness === "never") return label
      if (row.freshness === "stale") {
        return row.age_sec === null || row.age_sec === undefined
          ? label : label + " " + ageText(row.age_sec)
      }
      return label
    }

    // 状态列旁边那句限定语。**只在过期时出现**：新鲜时「数据 40 秒前」是噪声，
    // 过期时不写就会被读成「此刻在线」。
    function dataAgeText(row) {
      if (!row || row.age_sec === null || row.age_sec === undefined) return ""
      if (row.freshness !== "stale") return ""
      return "数据 " + ageText(row.age_sec) + "前"
    }

    // 汇总条：按固定顺序列派生态。**只列真正出现过的态**——把「0 台未配置」
    // 也画出来，会被读成「有这一栏要关注」（与 §26.7 文案纪律同一条）。
    // 2026-11-04 起按 `reach_state` 统计（设备侧），采样侧另起一行。
    function statusSummaryRows(data) {
      if (!data || !Array.isArray(data.switches)) return []
      // 停摆时汇总条也去饱和（同 D16 的行级规则）：全绿的「在线 72」在停摆期间
      // 会被读成「一切正常」，而那时一行红色与一行绿色都是假的。
      const dim = !!(data.summary && data.summary.stalled)
      const order = ["online", "snmp_down", "unreachable", "unconfigured", "paused", "never"]
      const seen = new Map()
      for (const row of data.switches) {
        const key = row.reach_state
        if (!seen.has(key)) {
          seen.set(key, {
            state: key, label: row.reach_label || key, count: 0,
            cls: dim ? "st-muted" : stateClass(key),
          })
        }
        seen.get(key).count += 1
      }
      return order.filter((key) => seen.has(key)).map((key) => seen.get(key))
    }

    // 采样侧汇总。**与状态行并列而不是合并**：停摆时「77 台在线、77 台采样过期」
    // 才是真话，合成一行就只剩后者。
    function statusFreshRows(data) {
      if (!data || !data.summary || !data.summary.fresh_counts) return []
      const order = ["fresh", "stale", "never"]
      return order.filter((key) => data.summary.fresh_counts[key] > 0).map((key) => ({
        state: key,
        label: (data.summary.fresh_labels || FRESH_FALLBACK_LABELS)[key] || key,
        count: data.summary.fresh_counts[key],
        cls: key === "fresh" ? "st-fresh" : (key === "stale" ? "st-fresh-stale" : "st-muted"),
      }))
    }

    // 告警提示框（§26.8，2026-11-02）。**只列「要人看一眼或动一下」的事实**，
    // 每条都带出处，且都来自服务端算好的字段——前端不做计数、不做可用性算术（D15）。
    //
    // 为什么要有这个框：2026-10-30 那次 fd 泄漏让 **1405 轮 77 台全部采集失败、
    // 静默约 58.8 小时**。原来的停摆横幅只会说「距上次成功采集 X」，它分不清
    // 「beat 没投轮」与「轮子在跑但一台都没采到」，而后者才是有救的那条——
    // 库里 `task_runs.message.counts` 有答案，界面没把它端上来。
    function statusAlerts(data) {
      if (!data || !data.summary) return []
      const summary = data.summary
      const round = summary.last_round
      const sched = summary.schedule
      const out = []
      // 停摆那一行共用的一句话：`age` 相对的是**本轮起始**时刻（库里 `last_collect_time`
      // 就是这么写的，见 `persist_round(now=moment)`），所以一轮跑多久，这个数就至少涨到多久。
      // 不写这句，长轮机器上「距上次成功采集 9 分钟」会被读成「这台 9 分钟没数据」，
      // 而那 9 分钟里有 7 分钟本轮正在跑。
      const stallAge = () => (summary.last_collect_at
        ? "距上次成功采集 " + durationText(summary.last_collect_at)
        : "还从未成功采集过")
      const stallExtra = () => "，阈值 " + (summary.stall_threshold_sec === undefined
        ? "未知" : summary.stall_threshold_sec + " 秒") + stallBasisText(summary)
      // 排程侧（§26.8 的 C）：`due` 早就过了、也没有轮在跑 → **没有人在投轮**。
      // 这一行比时间判据先知道（后者要等 `2 × 间隔`，本机 ~21 分钟），
      // 但两者**不许合成一条**：排程侧看不出「轮子在跑但一台都没采到」（2026-10-30 那次 fd 泄漏）。
      const schedStalled = !!(sched && sched.stalled === true)
      const schedText = () => "排程侧：`due` 已过 "
        + ageText(Math.max(0, Math.round(-(sched.due_in_sec || 0))))
        + "、没有在跑的轮询（派发器 " + sched.watchdog_sec + " 秒一跳，宽限 " + sched.grace_sec + " 秒）"
      if (round === undefined) {
        // 新前端 + 旧后端会真实出现（静态文件立刻生效，后端要重启）。
        // **缺就明说**，不要让它静默变成「一切正常」。
        out.push({ level: "warning", title: "最近一次设备轮询结果没有返回（后端版本过旧）",
                   detail: "本框无法判断「轮子在跑但一台都没采到」这一类故障。请重启后端服务。" })
      } else if (round && round.attempted > 0 && round.success === 0) {
        let detail = round.first_error ? "第一条失败原因：" + round.first_error : ""
        if (summary.stalled) {
          detail += (detail ? " ｜ " : "") + stallAge() + stallExtra()
        }
        if (schedStalled) {
          detail += (detail ? " ｜ " : "") + schedText()
        }
        // 时间解析不了就整段不写，不要留一个「（前）」——`durationText` 空串是合法返回。
        const when = durationText(round.started_at)
        out.push({ level: "error",
                   title: "最近一次轮询" + (when ? "（" + when + "前）" : "") + round.attempted
                     + " 台全部采集失败，一台都没采到",
                   detail: detail })
      } else if (summary.stalled) {
        // 原文案原样保留（§26 D16：停摆单独报一行，不许画成「77 台同时离线」）。
        // 2026-11-04 拆维后补一句：状态列显示的是**停摆前的快照**，不是此刻结论。
        out.push({ level: "error",
                   title: "采集已停摆：" + stallAge() + stallExtra(),
                   detail: "下面各行的「状态」是停摆前最后一次采到的结论（不是此刻），「采样」列全部标过期。"
                     + "这是采集停了，不是这批设备同时掉线。"
                     + (schedStalled ? " " + schedText() + "。"
                       : "「距上次成功采集」是相对**本次轮询起始**算的，一次轮询多久它就至少涨到多久。") })
      } else if (schedStalled) {
        out.push({ level: "error",
                   title: "排程未派发：" + schedText(),
                   detail: "轮子没在转，但数据还没旧到触发停摆阈值（"
                     + summary.stall_threshold_sec + " 秒），所以下面各行暂时不是「采样过期」。"
                     + "先看 netpulse-beat / netpulse-worker 服务与 Redis 的 `netpulse:collect:due`。" })
      }
      // Redis 读不到时排程侧那条判据是**降级**而不是「没事」，按 D17 明说（同端口面板的契约自检）。
      if (sched && sched.available === false) {
        out.push({ level: "warning", title: "排程状态读不到（" + (sched.reason || "未知原因") + "）",
                   detail: "「有没有在投轮」这条判据暂时不可用，停摆只按时间阈值判。"
                     + "这不是采集本身的故障，是这条判据降级了。" })
      }
      if (summary.open_block_records > 0) {
        out.push({ level: "warning",
                   title: summary.open_block_records + " 条阻断记录尚未释放",
                   detail: "端口可能还在设备上关着。请到「准入 → 阻断记录」核对后解除（点一次不等于复原，见 §5.6.2）。" })
      }
      // 异常台数只在**没有停摆**时列：停摆时每一台都过期，逐台计数没有信息量
      // （§26 判据 ③）。2026-11-04 起按 `reach_state`（设备侧）统计，**不再把
      // 「采样过期」算进「不在线」**——那正是这次要拆开的两个维度。
      if (!summary.stalled) {
        const bad = (statusSummaryRows(data) || []).filter((item) =>
          ["snmp_down", "unreachable", "unconfigured", "never"].includes(item.state))
        if (bad.length) {
          out.push({ level: "warning",
                     title: bad.reduce((sum, item) => sum + item.count, 0) + " 台不在线",
                     detail: bad.map((item) => item.label + " " + item.count + " 台").join(" · ")
                       + "。用「只看异常」把它们排到前面；倒班关机属正常，先看「数据新鲜度」列与「最后探测」。" })
        }
        // ★ 采样滞后（2026-11-04）。**这是采集侧的事实，不是设备掉线**：
        // 拆维之前它被折进「77 台采样过期」，读起来像全网故障；现在单独报，
        // 并明确「状态列仍是最后一次采到的结论」。成因在 P / W / 写放大 / 排程。
        const staleCount = (summary.fresh_counts && summary.fresh_counts.stale) || 0
        if (staleCount > 0) {
          out.push({ level: "warning",
                     title: staleCount + " 台采样已过期，设备状态是最后一次采到的结论",
                     detail: "过期阈值 " + (summary.stall_threshold_sec === undefined
                       ? "未知" : summary.stall_threshold_sec + " 秒") + stallBasisText(summary)
                       + "。这不是这些设备掉线：先看排程侧有没有积压（due 逾期 / 在跑几台），"
                       + "再看单次轮询耗时是否被写库拖长。按「采样」列正序可把这些台排在最前。" })
        }
      }
      return out
    }

    // ---- 设备状态：筛选 → 排序 → 分页（2026-10-30）----
    // 这里复用了下方台账段定义的 `compareIpText` / `timeRank`（`const` 在文件
    // 更靠后的位置，但这两个名字只在 computed 被求值时才会读，而 computed 是
    // 惰性的、首次求值发生在 setup 返回之后）——**不要在 setup 体内直接调用
    // 本段任何 computed**，那会撞上暂时性死区。
    // 三步顺序与台账页**完全一致**（见下方台账段 2026-10-27 的记录）：先筛，
    // 再对**过滤后的全集**排序，最后切出当前页。若先切页再排序，排的只是
    // 「这一页内部」的顺序，翻页又重排一次——看上去就是「点表头没反应」。
    const statusQuery = ref("")
    const statusStateFilter = ref("")
    const statusAbnormalOnly = ref(false)
    // 「只看采样过期」（2026-11-04）：拆维之后这是一个**独立的**筛选维度。
    // 原来它混在「只看异常」里，而这两件事该找的人不同（一个查采集、一个查网络）。
    const statusStaleOnly = ref(false)
    // 「异常」= 设备侧不在线，或采样侧过期。两个维度任一异常都算「该看一眼」，
    // 但**筛选维度分开**：状态下拉只列设备侧，过期用独立复选框。
    const STATUS_ABNORMAL_STATES = ["snmp_down", "unreachable", "unconfigured", "never"]
    const statusIsAbnormal = (row) =>
      STATUS_ABNORMAL_STATES.includes(row.reach_state) || row.freshness === "stale"
    // 状态列排序：正序 = 越该看一眼的越靠前，`online` 永远在最后。
    // 这张页不是资产清单，把 77 台在线排第一屏对「要处理什么」没有帮助。
    // 2026-11-04 起按 `reach_state`（不再有 stale 这一档——它属于采样列）。
    const STATUS_STATE_RANK = {
      snmp_down: 0, unreachable: 1, unconfigured: 2, never: 3, paused: 4, online: 5,
    }
    // 采样列排序：过期最前、从未其次、新鲜最后（与状态列同方向）。
    const STATUS_FRESH_RANK = { stale: 0, never: 1, fresh: 2 }
    // 与台账同一组约定：默认 IP 正序、两态（不提供「第三次点击取消排序」）、
    // 常量而非内联字面量（内联每次重渲染都是新引用，Element Plus 会 watch
    // `defaultSort` 把排序弹回去）。
    // 页长默认 20（2026-11-23 从 15 统一过来，原「用户 2026-10-30 指定 15」
    // 随列表口径统一撤销，见 V7 §26.3 / CHANGELOG）。
    const statusDefaultSort = { prop: "ip_address", order: "ascending" }
    const statusSortOrders = ["ascending", "descending"]
    const statusSort = ref({ prop: "ip_address", order: "ascending" })
    const statusPage = ref(1)
    const statusPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const statusPageSizes = listPageSizes

    const statusFiltered = computed(() => {
      const data = statusData.value
      const rows = data && Array.isArray(data.switches) ? data.switches : []
      const q = statusQuery.value.trim().toLowerCase()
      return rows.filter((row) => {
        if (statusStateFilter.value && row.reach_state !== statusStateFilter.value) return false
        if (statusStaleOnly.value && row.freshness !== "stale") return false
        if (statusAbnormalOnly.value && !statusIsAbnormal(row)) return false
        if (!q) return true
        return [row.name, row.ip_address].some((v) => String(v || "").toLowerCase().includes(q))
      })
    })

    // 状态筛选项**从数据里取**（`reach_state` + 服务端下发的 `reach_label`），
    // 不在前端另抄一份文案：与汇总条同一口径——只列真正出现过的态，多列一个
    // 0 台的态会被读成「有这一栏要关注」（§26.7 文案纪律）。
    // 采样过期**不在这里**（2026-11-04）：它是另一个维度，用「只看采样过期」筛。
    const statusStateOptions = computed(() => {
      const data = statusData.value
      if (!data || !Array.isArray(data.switches)) return []
      const labels = new Map()
      for (const row of data.switches) labels.set(row.reach_state, row.reach_label || row.reach_state)
      const order = ["online", "snmp_down", "unreachable", "unconfigured", "paused", "never"]
      return order.filter((key) => labels.has(key)).map((key) => ({ value: key, label: labels.get(key) }))
    })

    const statusNumber = (value) => {
      if (value === null || value === undefined || value === "") return null
      const parsed = Number(value)
      return Number.isNaN(parsed) ? null : parsed
    }
    // 逐列排序键。**`null` 表示「不知道」**（未采到 / 样本不足 / 未启用），由
    // 排序器统一沉底。折成 0 会让「没读到」与「读到了 0%」同序，而那正是
    // §26.7 反复钉住的假结论（这一列是负载两列与可用性三列的共同坑）。
    // 时间列沿用台账的 `timeRank`：解析不了给 0，「从未采样」正序时聚在最前
    // ——它本来就是「最久没消息」的极端，而不是一个需要沉底的未知值。
    const statusSortValue = (row, prop) => {
      if (prop === "name") return String(row.name || "")
      if (prop === "observed_at") return timeRank(row.observed_at)
      if (prop === "uptime_seconds") return statusNumber(row.uptime_seconds)
      if (prop === "ports_up") return statusNumber(row.ports_up)
      // 「未启用」「未采到」「超龄」都不是当前数值（§26.8 / 2026-12-09），一起沉底。
      if (prop === "cpu_percent") {
        return row.load_enabled && row.load_stale !== true ? statusNumber(row.cpu_percent) : null
      }
      if (prop === "mem_percent") {
        return row.load_enabled && row.load_stale !== true ? statusNumber(row.mem_percent) : null
      }
      if (prop === "reach_state") {
        const rank = STATUS_STATE_RANK[row.reach_state]
        // 不认识的态（新后端 + 旧前端）排在已有的态之后，但不沉底到最后：
        // 它是一条真实的行，不是「没有数据」。
        return rank === undefined ? 99 : rank
      }
      if (prop === "freshness") {
        const rank = STATUS_FRESH_RANK[row.freshness]
        return rank === undefined ? 99 : rank
      }
      if (prop.indexOf("availability_") === 0) {
        const win = row.availability && row.availability[prop.slice("availability_".length)]
        // `displayable` 由服务端判（样本 ≥5 且覆盖率 ≥50%，§26.7 判据②），
        // 前端不重算门槛——3 个样本画出来的 100% 是假结论。
        return win && win.displayable ? statusNumber(win.availability) : null
      }
      return null
    }
    const statusRowsSorted = computed(() => {
      const { prop, order } = statusSort.value
      const rows = statusFiltered.value.slice()
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      return rows.sort((a, b) => {
        // 同值按 IP 兜底（与台账按 id 兜底同理）：并列项每次重算的先后若会变，
        // 翻页时看着像行在跳。
        const ipTie = compareIpText(a.ip_address, b.ip_address)
        if (prop === "ip_address") return (dir * ipTie) || (a.id - b.id)
        const va = statusSortValue(a, prop)
        const vb = statusSortValue(b, prop)
        if (va === null || vb === null) {
          if (va === null && vb === null) return ipTie || (a.id - b.id)
          // **不乘 `dir`**：乘了之后倒序会把「没读到」翻到第一屏，等于按
          // 「最差」展示那几台，而它们其实只是没有数据。
          return va === null ? 1 : -1
        }
        if (va === vb) return ipTie || (a.id - b.id)
        return dir * (va < vb ? -1 : 1)
      })
    })
    const statusTotal = computed(() => statusRowsSorted.value.length)
    const statusMaxPage = computed(() => Math.max(1, Math.ceil(statusTotal.value / statusPageSize.value)))
    // 越界页码用夹子拉回最后一页：停采一台或改小页长之后 page 可能超过总页数，
    // 越界那页渲染成空表——看上去像「数据没了」。
    const statusCurrentPage = computed({
      get: () => Math.min(statusPage.value, statusMaxPage.value),
      set: (value) => { statusPage.value = value },
    })
    const statusRows = computed(() => {
      const start = (statusCurrentPage.value - 1) * statusPageSize.value
      return statusRowsSorted.value.slice(start, start + statusPageSize.value)
    })
    function onStatusSortChange(info) {
      statusSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      // 换了排序就回第一页：停在第 7 页看新序的第一批，看不到「最前的那几台」。
      statusPage.value = 1
    }
    // 条件一变就回第一页，理由同台账页：停在第 5 页看新的筛选结果，多半是一片空白。
    watch([statusQuery, statusStateFilter, statusAbnormalOnly, statusStaleOnly, statusPageSize], () => {
      statusPage.value = 1
    })

    // 时间线补灰格。**只补「窗口内」的空桶**：服务端只返回有行的桶，
    // 直接画出来会让「应用整段没跑」看起来像「这段一直在线」——灰色的含义
    // 就是「不知道」，不能省略（D16 同一课）。
    function timelineCells() {
      const step = { "5m": 300, "1h": 3600, "1d": 86400 }[statusGranularity.value] || 300
      const hours = { "5m": 168, "1h": 720, "1d": 4320 }[statusGranularity.value] || 168
      const byBucket = new Map()
      for (const point of statusSeries.value) {
        const at = Date.parse(point.bucket_at)
        if (Number.isNaN(at)) continue
        byBucket.set(Math.floor(at / 1000 / step), point)
      }
      const last = Math.floor(Date.now() / 1000 / step)
      const count = Math.round((hours * 3600) / step)
      const cells = []
      for (let index = last - count + 1; index <= last; index += 1) {
        cells.push({ key: index, point: byBucket.get(index) || null })
      }
      return cells
    }

    function bucketTitle(cell) {
      const point = cell.point
      const step = { "5m": 300, "1h": 3600, "1d": 86400 }[statusGranularity.value] || 300
      const at = new Date(cell.key * step * 1000)
      const label = statusGranularity.value === "1d" ? at.toLocaleDateString() : at.toLocaleString()
      if (!point) return label + " · 无样本（这段时间服务没在采）"
      return label + " · 样本 " + point.samples
        + " · 在线 " + point.online
        + " · SNMP 不可达 " + point.snmp_down
        + " · 网络不可达 " + point.unreachable
    }

    function availTitle(win) {
      if (!win || !win.samples) return "这段时间没有任何样本"
      return "样本 " + win.samples + " · 覆盖率 " + Math.round(win.coverage * 100) + "%"
    }

    function collectRateText(win) {
      // 采集成功率 = SNMP 读成功 / 样本（§26.5 的口径，服务端已算好）。
      if (!win || !win.samples) return "未采样"
      if (!win.displayable || win.collect_rate === null || win.collect_rate === undefined) {
        return "样本不足（覆盖率 " + Math.round(win.coverage * 100) + "%）"
      }
      return (win.collect_rate * 100).toFixed(1) + "%"
    }

    function barStyle(win, kind) {
      const value = kind === "collect"
        ? (win && win.collect_rate)
        : (win && win.availability)
      if (value === null || value === undefined) return { width: "0%" }
      return { width: (Math.max(0, Math.min(1, value)) * 100).toFixed(1) + "%" }
    }

    function histCounts(detail) {
      // 后端给的是 `{counts:[24], days, from_at, to_at, offset_min}`。
      // 裸数组（旧版）在这里返回 `null`——那一格的钟点是 UTC，与本机差 8 小时，
      // 画出来是一张轴错了的图，比不画更糟。
      const hist = detail && detail.unreachable_hours
      return hist && Array.isArray(hist.counts) ? hist.counts : null
    }

    function histWindowText(detail) {
      const hist = detail && detail.unreachable_hours
      if (!hist || !hist.days) return "按本机钟点"
      return `近 ${hist.days} 天 · 按本机钟点`
    }

    function histHeight(value, counts) {
      const max = Math.max.apply(null, (counts || []).concat([1]))
      return { height: Math.round((value / max) * 100) + "%" }
    }

    function eventText(row) {
      // 2026-11-05 B4（M-03）：原来 slice(0,19) 印的是 UTC 字面量，比本地钟点
      // 早 8 小时（东八区）；统一走 fmtTime（本地时区，空值回 "—"），
      // 与同页「最后看到」等列同一口径。
      return fmtTime(row.created_at) + " · " + (row.event_type || "") + (row.detail ? " · " + row.detail : "")
    }

    async function refreshAllStatus() {
      error.value = ""
      try {
        const result = await api("/api/v1/status/refresh", { method: "POST" })
        const data = (result && result.data) || {}
        // 202 = 已请求，不是已开始：采集是单入口（beat 看门狗 + 锚定排程），
        // 这个按钮只置催采标志，当前轮结算后才开下一轮。
        notice.value = data.coalesced
          ? "已有一个待跑的采集请求，当前轮结束后立即开始"
          : "已请求立即采集：到期的设备会立即开始（进度看「最近设备轮询」）"
        await refreshManual()
      } catch (exc) {
        error.value = exc.message
      }
    }

    // 端口面板（V7 §二十五，2026-10-28）。**布局由后端算**：`bays[].groups[].cells[]` 是
    // 一份数据契约，前端只做线性渲染。这里**不再按端口名分段**——9 种前缀、
    // 缩写并存、数字开头、5 舱异形、舱内家族分组的顺序全在后端单测里钉着；
    // 前端重算一遍就是两套布局，将来要导出图片时必然漂成两张图（§24.3 同一教训）。
    const portPanelVisible = ref(false)
    const portPanelRow = ref(null)
    const portPanelLoading = ref(false)
    const portPanelData = ref(null)
    const portPanelError = ref("")
    // 端口角色页的第二个容器（评估 P-2）。与上面那组**分开存**：
    // 台账弹层看的是 A 台，端口角色页可以同时选中 B 台，共用一份会让两边互相覆盖。
    const portsPanelVisible = ref(false)
    const portsPanel = ref(null)
    const portsPanelLoading = ref(false)
    const portsPanelError = ref("")
    // 解除结果。`mark_released` / `released` / `sendable` 三个布尔**分开显示**：
    // 合成一句「已解除」会把 `dry_run` 下「配置已一致但库没动」说成成功。
    const releaseResult = ref(null)
    const releaseVisible = ref(false)
    const policyForm = ref({ name: "", scope_type: "global", action: "alert",
                            switch_id: null, port_ifindex: null, isolate_vlan_id: 3500,
                            // 阶段 2（P5）：两项默认都关，只有隔离动作可填。
                            auto_restore: false, escalate_after: null })
    // 建策略时选的端口。**必须从库里选，不能手打 ifIndex**：
    // 作用域写错等于把策略挂到另一台设备的另一个口上，而那份清单在界面上看不出来。
    const policyPorts = ref([])
    // 审计页（2026-11-23 批次 2）：服务端筛选 + 分页。`total` 是过滤后的全集条数，
    // **缺它时分页不画**（新前端 + 旧后端是真实会出现的状态，D11 同口径）。
    const audits = ref([])
    const auditTotal = ref(0)
    const auditFilter = ref({ actor_kind: "", action: "", target_type: "", since: null, until: null })
    const auditLimit = ref(LIST_DEFAULT_PAGE_SIZE)
    const auditPageSizes = listPageSizes
    const auditOffset = ref(0)
    const auditLoading = ref(false)
    const auditContractError = ref("")
    // 表头排序（2026-11-23）：由服务端排序，字段白名单在后端；默认时间倒序。
    const auditSortOrders = ["ascending", "descending"]
    const auditDefaultSort = { prop: "created_at", order: "descending" }
    const auditSort = ref({ prop: "created_at", order: "descending" })
    // 操作时间线（V7 §8.8，C2）：台账行入口，三类来源用 `source` 区分。
    const timelineVisible = ref(false)
    const timelineRow = ref(null)
    const timelineItems = ref([])
    const timelineWindowStart = ref("")
    const timelineLoading = ref(false)
    const timelineError = ref("")
    // 系统能力开关（V7 §8.9，2026-11-23）：只读清单，服务端算好「生效值 / 默认值 /
    // 联动 / 重启要求」。缺 `items` 整块不画（新前端 + 旧后端是真实会出现的状态）。
    const systemSwitches = ref({ groups: [], items: [], notes: [] })
    const systemSwitchQuery = ref("")
    const systemSwitchesLoading = ref(false)
    const systemSwitchesError = ref("")
    const systemSwitchRows = computed(() => {
      const rows = systemSwitches.value.items || []
      const query = systemSwitchQuery.value.trim().toLowerCase()
      if (!query) return rows
      return rows.filter((item) => [item.key, item.label, item.group,
        item.description, item.effective_text].join(" ").toLowerCase().includes(query))
    })
    // 能力开关表头排序（2026-11-23 列表口径统一）。只读短表（19 项）不分页，
    // 但表头点击要能正/反排：两态、常量引用（同台账约定）。
    const systemSwitchSortOrders = ["ascending", "descending"]
    const systemSwitchSort = ref({ prop: "", order: "" })
    const systemSwitchGroupRank = (row) => {
      const index = (systemSwitches.value.groups || []).indexOf(row.group)
      return index < 0 ? 99 : index
    }
    const systemSwitchSortValue = (row, prop) => {
      // 分组按服务端给的**语义顺序**排（不是字母序）：字母序会把「采集」「准入」
      // 这类有先后意义的分组打乱，读起来像换了张表。
      if (prop === "group") return systemSwitchGroupRank(row)
      if (prop === "restart") return (row.restart || []).join("、")
      if (prop === "coupling") return (row.coupling || []).map((c) => c.key).join("、")
      return String(row[prop] || "")
    }
    const systemSwitchRowsSorted = computed(() => {
      const { prop, order } = systemSwitchSort.value
      const rows = systemSwitchRows.value.slice()
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      return rows.sort((a, b) => {
        const va = systemSwitchSortValue(a, prop)
        const vb = systemSwitchSortValue(b, prop)
        if (typeof va === "number" && typeof vb === "number") return dir * (va - vb)
        return dir * String(va).localeCompare(String(vb), "zh-CN") || 0
      })
    })
    function onSystemSwitchSortChange(info) {
      systemSwitchSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
    }
    const currentReplicas = ref(null)
    // 登记交换机只填名称、IP、型号，再各选一个档案。community 与 SSH 口令不再手填。
    // name 与 model 都可以留空：留空时服务端用设备自报的 sysName / sysDescr 回填。
    const switchForm = ref({ name: "", ip_address: "", model: "", snmp_profile_id: null, ssh_profile_id: null })
    // 批量登记。parsed 是本地算出来的地址数，只为提示用，不参与请求。
    const batchForm = ref({ ip_range: "", snmp_profile_id: null, ssh_profile_id: null, parsed: null })
    const batchResult = ref({ total: 0, registered: 0, skipped: 0, failed: 0, results: [] })
    // 批量登记**中途失败**时说的话。与 probeBatchNotice 同类，但两边不合并——
    // 一次只会跑一条路径，合并只会让文案变长而信息量不变。
    const batchNotice = ref("")
    // 登记对话框。两张表单收进这里，页面上只剩一行入口。
    const registerVisible = ref(false)
    const registerTab = ref("single")
    // 批量结果的明细要不要摊开。**默认摊不开**：两张明细表一放开各 420px，
    // 跑完还常驻会把台账挤到视口之外。折叠不等于丢弃——V7 §4.3.6 的三色与
    // §4.3.7 的逐台可见都靠这两张表满足，所以表原样留着，只是默认不占版面。
    const detailOpen = ref(false)
    // 操作进行中的过程状态：{ text, cur, total }。**跑完就置空**，
    // 所以它在页面上说的是「现在正在干什么」，不是「上一次干成了什么」。
    // 跑完的结论落在台账卡片下方那一行摘要里，两者不混用。
    const progress = ref(null)
    // 台账表高度（像素）。窄屏或算不出来时是 undefined，表格退回自然高度。
    const ledgerTableHeight = ref(undefined)
    // 视口宽度 <= 这个值时不撑满：侧栏会收成顶部横滑条，纵向空间本来就紧张，
    // 再把表格压成固定高度就只剩三四行可看。阈值与 app.css 的媒体查询同一个数。
    const NARROW_WIDTH = 960
    // 算出来的高度低于这个值也放弃，宁可整页滚动也不要一张只露两三行的表。
    const MIN_TABLE_HEIGHT = 240
    const profileForm = ref({ name: "", version: "v2c", community: "", write_community: "", v3_user: "", auth_protocol: "", auth_key: "", priv_protocol: "", priv_key: "" })
    const sshProfileForm = ref({ name: "", ssh_port: 22, ssh_username: "", password: "" })
    // 2026-11-05 B4（L-03）：portForm / addPort 是死代码——模板里没有任何引用，
    // 但它却是唯一会把 `port_ifindex: NaN`（空串 Number() 的结果）发到
    // POST /switches/{id}/ports 的入口。删掉后该接口只剩批量改角色一条路。
    const portFilter = ref("all")
    const selectedPorts = ref([])
    const userRoleOpen = ref(false)
    const orientOpen = ref(false)
    const accessUserOpen = ref(false)
    // 留空 = 全网。逐台放开准入时填一台的编号，避免把没准备好的交换机一起标成 user（V7 §5.2.1）。
    const accessUserSwitchId = ref(null)
    const backupSwitchId = ref(null)
    const backups = ref([])
    // 配置备份服务端分页（2026-11-23）：后端以前默认 limit=50 且前端不传参，
    // 超 50 份会静默截断。现在带 limit/offset/sort，`total` 由服务端给。
    const backupTotal = ref(0)
    const backupLoading = ref(false)
    const backupContractError = ref("")
    const backupPage = ref(1)
    const backupPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const backupPageSizes = listPageSizes
    const backupSortOrders = ["ascending", "descending"]
    const backupDefaultSort = { prop: "created_at", order: "descending" }
    const backupSort = ref({ prop: "created_at", order: "descending" })
    const backupOpen = ref(false)
    const backupText = ref("")
    // 资产属性（型号 / 位置 / 资产编码 / 备注）。2026-10-26 加：
    // 白名单页原来只有设备名/类型/部门/使用人，对不上资产台账。
    // 「所在交换机 IP / 端口」**不在这里**，也不可写——它来自采集台账，
    // 由后端 LEFT JOIN `device_ledger` 现算（`services.list_whitelists`）。
    const whiteForm = ref({
      mac_address: "",
      hostname: "",
      device_name: "",
      device_type: "",
      device_model: "",
      location: "",
      department: "",
      owner: "",
      asset_code: "",
      remark: "",
      authorized_vlan: null,
    })
    const emptyWhiteForm = () => ({
      mac_address: "",
      hostname: "",
      device_name: "",
      device_type: "",
      device_model: "",
      location: "",
      department: "",
      owner: "",
      asset_code: "",
      remark: "",
      authorized_vlan: null,
    })
    // 编辑弹窗。**只装 8 个可改的资产属性**：MAC、状态、位置两项都不放进来，
    // 放进来就等于给「改错键」开了一条后门（后端也会 400）。
    const whiteEdit = ref({})
    const whiteEditVisible = ref(false)
    // 白名单列表的查询条件、排序与分页（2026-10-26）。
    // **一次全量取回、本地筛选 / 排序 / 分页**：几百条时切页和搜索是零延迟，
    // 每敲一个字就回后端查一次反而更慢。做法与台账页（filteredSwitches）一致。
    // 代价是「筛选只作用于已载入的部分」，所以取回条数撞到上限时必须明说
    // （`whiteTruncated`），不能让人以为看到的就是全部。
    const whiteLimit = 5000
    const whiteTruncated = ref(false)
    const whiteQuery = ref("")
    const whiteStatusFilter = ref("")
    const whiteSourceFilter = ref("")
    const whiteLocatedFilter = ref("")
    const whitePage = ref(1)
    // 默认页长 20（2026-10-26 从 50 改为 20）。判据是「一屏一页」：50 行 × 约 40px
    // ≈ 2000px，必然要滚，那样分页就白分了——分页的前提是「这一页能整体看完」。
    const whitePageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const whitePageSizes = listPageSizes
    // 排序键 `{prop, order}` 由表头点击（`@sort-change`）写入，实际排序在
    // app.js 里做（见 `whiteRowsSorted`）。**不能交给 el-table 自己排**：
    // 它只排当前这一页的那几十行，翻页后重新开始，看着像排序没生效。
    const whiteSort = ref({ prop: "", order: "" })
    const whiteSortOrders = ["ascending", "descending"]
    const whiteTableRef = ref(null)
    const whiteAddVisible = ref(false)
    // 授权 VLAN 初始化（2026-11-19 起只读预演；2026-12-02 加落库入口）。
    // 落库与 CLI 共用后端 `apply_position()`，判据完全一致；页面只多一层
    // `confirm` 与二次确认。`whiteVlanRefresh` 必须**同时**进预演与落库请求：
    // 只带进落库会让页面显示「计划写入 0 条」而实际覆盖了已有观测值。
    const whiteVlanPreview = ref(null)
    const whiteVlanPreviewVisible = ref(false)
    const whiteVlanPreviewLoading = ref(false)
    const whiteVlanRefresh = ref(false)
    const whiteVlanApplyLoading = ref(false)
    const whiteVlanCategories = [
      { key: "observed_filled", label: "在线已填" },
      { key: "observed_stale_filled", label: "陈旧已填" },
      { key: "manual_skipped", label: "人工跳过" },
      { key: "no_ledger_or_port", label: "无台账/无位置" },
      { key: "vlan_unknown", label: "VLAN 未知" },
      { key: "non_terminal", label: "非终端" },
      { key: "no_config_evidence", label: "无配置证据" },
      { key: "already_set", label: "已有值跳过" },
    ]
    const wizard = ref({ n: 20, period_sec: 60, w_init: null, value: 8, confirm: false, capacity: null })
    // 手工触发的一轮（计划 2-2）与最近轮次（2-3）。
    const manualRound = ref(null)
    const taskRuns = ref([])
    const retire = ref({ open: false, id: null, reason: "" })
    // 改档案对话框。密钥一律用空串起步 —— 后端只按 body 里真实存在的键更新，
    // 留空不送这个键就是「保持原值」；送空串会被读成「把这个字段清空」。
    const editProfileVisible = ref(false)
    const editProfileRow = ref(null)
    const editProfileKind = ref("snmp")
    // 这里不能写 ref(emptyProfileForm())：emptyProfileForm 是后面才 const 声明的，
    // 在其之前调用会踩 TDZ（Cannot access before initialization），整个 setup 挂掉、
    // 页面一片空白。openEditProfile 里才用 emptyProfileForm()，那时已经初始化好了。
    const editProfileForm = ref({})
    // 改绑对话框
    const rebindVisible = ref(false)
    const rebindRow = ref(null)
    const rebindForm = ref({ snmp_profile_id: null, ssh_profile_id: null })
    // 台账搜索与筛选。数据已经全在前端内存里，纯本地过滤，不走后端。
    const switchQuery = ref("")
    const switchStatusFilter = ref("")
    const switchSourceFilter = ref("")
    const switchStateFilter = ref("")
    // 批量探测的勾选集合。**存整行而不是 id**：结果表要用 name / ip_address 对齐行，
    // 而刷新之后 id 仍然有效、整行会变（Object.is 不同会让 Element Plus 的
    // row-key 选中态跟着丢）。存整行 + row-key="id" 两者兼得。
    const selectedSwitches = ref([])
    const switchTableRef = ref(null)
    const probeBatchRunning = ref(false)
    const probeBatchResult = ref({ total: 0, probed: 0, unchanged: 0, failed: 0, firmware_filled: 0, serial_filled: 0, results: [] })
    // 中途失败时说的话。**不要塞进 error** —— 「跑完了 18 批、最后 1 批失败」
    // 不是操作错误，渲染成红色报错会让人以为整批白跑了。
    const probeBatchNotice = ref("")
    const passwordDialog = ref({ open: false, current_password: "", new_password: "", confirm_password: "", error: "" })
    // 枚举取 PySNMP 与华为 VRP 的交集，见 V7 §7.6.9。PySNMP 的 SHA-2 不在这里。
    const snmpVersions = ["v1", "v2c", "v3"]
    const authProtocols = ["MD5", "SHA"]
    const privProtocols = [
      { value: "DES", label: "DES（不推荐）" },
      { value: "3DES", label: "3DES" },
      { value: "AES-128", label: "AES-128" },
      { value: "AES-192", label: "AES-192" },
      { value: "AES-256", label: "AES-256" },
    ]
    const emptyProfileForm = () => ({ name: "", version: "v2c", community: "", write_community: "", v3_user: "", auth_protocol: "", auth_key: "", priv_protocol: "", priv_key: "" })
    const emptySshProfileForm = () => ({ name: "", ssh_port: 22, ssh_username: "", password: "" })
    const roles = [
      { value: "uplink", label: "上联" },
      { value: "downlink", label: "下联" },
      { value: "management", label: "管理端口" },
      { value: "user", label: "用户" },
      { value: "phone", label: "话机" },
      { value: "ap", label: "AP" },
      { value: "trusted", label: "可信" },
      { value: "unknown", label: "未知" },
    ]
    const activeSwitches = computed(() => switches.value.filter((item) => item.is_active))
    const portSwitches = computed(() => activeSwitches.value.slice().sort((a, b) => {
      const left = String(a.ip_address || "").split(".").map((part) => parseInt(part, 10))
      const right = String(b.ip_address || "").split(".").map((part) => parseInt(part, 10))
      for (let i = 0; i < 4; i += 1) {
        const gap = (left[i] || 0) - (right[i] || 0)
        if (gap) return gap
      }
      return 0
    }))
    const filteredPorts = computed(() => ports.value.filter((row) => {
      // 2026-11-23：上方查询条件（端口名 / 注释 / VLAN）与原有角色筛选叠加。
      const q = portQuery.value.trim().toLowerCase()
      if (q) {
        const hit = [row.port_name, row.description, row.access_vlan]
          .some((v) => String(v || "").toLowerCase().includes(q))
        if (!hit) return false
      }
      if (portFilter.value === "trunk") return row.link_type === "trunk" || row.link_type === "hybrid"
      if (portFilter.value === "unknown") return row.role === "unknown"
      if (portFilter.value === "neighbor") return (row.neighbors || []).length > 0
      return true
    }))
    const suggestedUplinks = computed(() => ports.value.filter((row) => row.suggestion && row.suggestion.role === "uplink" && row.role !== "uplink"))
    const suggestedManagement = computed(() => ports.value.filter((row) => row.suggestion && row.suggestion.role === "management" && row.role !== "management"))
    const plainUserCandidates = computed(() => ports.value.filter((row) => {
      if (row.role !== "unknown") return false
      if (/^MEth\d/i.test(row.port_name || "")) return false
      // 聚合/干道口不进「标为用户」候选（2026-10-26）。这类口一个口压着几十上百个下游
      // MAC（2895 的 Eth-Trunk1 上是 248 个），标成用户等于把它交给阻断判定；
      // 后端 `enforce_plan.is_access_port` 也会拒，但**按钮上就不该给出这个选项**。
      if (/^(Eth-Trunk|Bridge-Aggregation|Ip-Trunk|Vbdif)\d/i.test(row.port_name || "")) return false
      if (row.suggestion && row.suggestion.role === "management") return false
      // **「没写链路类型却学到一堆 MAC」的口也不进候选**（2026-10-26）。
      // 这类口看着最像终端口——不是 trunk、不是聚合口、role 还是 unknown——但它后面
      // 挂着 345 个 MAC（2797 `GE0/0/23`）。标成用户不会真被阻断（下一轮
      // `suspect_cascade` 会挡住），但「一键标用户」把它卷进去，等于把一堆级联疑点
      // 刷成噪音，还让「已标用户」这个数看起来更像覆盖率。
      // 判据用后端的 `suggestion.reason`，不在这里重算阈值：阈值是端口级的
      // （`mac_count_threshold`，办公区可能配 3），前端拿不到。
      if (row.suggestion && row.suggestion.reason === "noconfig") return false
      return row.link_type !== "trunk" && row.link_type !== "hybrid"
    }))
    // 台账过滤。搜名称 / IP / 型号 / 档案名——运维找人时最常按的就是这几样，
    // 档案名要能搜到是因为「哪些设备绑了这个档案」是轮换时最常问的问题。
    const filteredSwitches = computed(() => {
      const q = switchQuery.value.trim().toLowerCase()
      return switches.value.filter((s) => {
        if (switchStatusFilter.value === "active" && !s.is_active) return false
        if (switchStatusFilter.value === "inactive" && s.is_active) return false
        if (switchSourceFilter.value && (s.mac_source || "unknown") !== switchSourceFilter.value) return false
        if (switchStateFilter.value && (s.credential_state || "active") !== switchStateFilter.value) return false
        if (!q) return true
        return [s.name, s.ip_address, s.model, s.snmp_profile_name, s.ssh_profile_name]
          .some((v) => String(v || "").toLowerCase().includes(q))
      })
    })
    // 台账表头排序（2026-10-22）。默认 IP 正序与正/反两态由 el-table 的
    // `default-sort` / `sort-orders` 指定（见 index.html），这里只提供比较键。
    //
    // IP **必须按每段数值比**，不能按字符串：字符串序里 "192.127.241.11" 排在
    // "192.127.241.5" 前面，那样「按 IP 找邻居」这件事就不成立了。段数不同
    //（IPv6 或脏数据）时短的一方补 0，保证比较是全序、不会返回 NaN。
    // 空值按 0 处理（正序时聚在最前），白名单的「所在交换机 IP」也复用这一条。
    const compareIpText = (leftValue, rightValue) => {
      const parse = (value) => String(value || "").split(".").map((p) => Number(p) || 0)
      const left = parse(leftValue)
      const right = parse(rightValue)
      const len = Math.max(left.length, right.length)
      for (let i = 0; i < len; i += 1) {
        const diff = (left[i] || 0) - (right[i] || 0)
        if (diff) return diff
      }
      return 0
    }
    // 时间列排序键：解析不了（未探测 / 未采集 / 空值）一律给 0，正序时聚在最前，
    // 比散落在中间好认。给确定值还避开了 null 与字符串混比的不确定顺序。
    const timeRank = (value) => {
      const t = Date.parse(value || "")
      return Number.isNaN(t) ? 0 : t
    }
    // 「顶层」是两列的合成：顶层 > 不做准入 > 普通。
    const topRank = (row) => (row.is_top ? 2 : 0) + (row.admission_exempt ? 1 : 0)
    const activeRank = (row) => (row.is_active ? 1 : 0)
    // 排序配置必须是**稳定引用**。模板里内联写 `{ prop: 'ip_address' }` / `[...]`
    // 每次重渲染都会生成新对象/数组，而 Element Plus 会 watch `defaultSort`：
    // 引用一变它就把排序状态重置回 IP 正序——表现是「点表头排序后被悄悄弹回去」。
    // 这里只创建一次，模板绑 `:default-sort="switchDefaultSort"`。
    const switchDefaultSort = { prop: "ip_address", order: "ascending" }
    const switchSortOrders = ["ascending", "descending"]
    // ---- 台账：筛选 → 排序 → 分页（2026-10-27）----
    // **排序从 el-table 移到 app.js 了**，与白名单页同一套。原因只有一个：
    // el-table 的本地排序排的是**传给它的那份 data**；分页之后 data 只剩当前页的
    // 20 行，排出来的只是「这一页内部的顺序」，翻一页重新排一次——看上去就是
    // 「点了表头没反应」。所以列上改成 `sortable="custom"`，箭头由 el-table 画，
    // 真正对**全集**排序在这里做，顺序必须是：过滤 → 排完整批 → 切出当前页。
    const switchPage = ref(1)
    // 默认页长 20。判据同一屏一页：50 行 × 约 40px 必然要滚，分页就白分了。
    const switchPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const switchPageSizes = listPageSizes
    // 初始值与 `switchDefaultSort` 保持一致（IP 正序），否则表头箭头指向 IP、
    // 数据却是入库顺序，两边对不上。
    const switchSort = ref({ prop: "ip_address", order: "ascending" })
    // 逐列比较规则。IP 按每段数值比；两个时间列用 timeRank；顶层/状态用合成排名；
    // 其余文本列按码位比、空值当空串（与 2026-10-22 定的「空值正序聚在最前」一致，
    // 这里不趁机换成拼音序）。
    const compareSwitchField = (left, right, prop) => {
      if (prop === "id") return (left.id || 0) - (right.id || 0)
      if (prop === "ip_address") return compareIpText(left.ip_address, right.ip_address)
      if (prop === "is_top") return topRank(left) - topRank(right)
      if (prop === "is_active") return activeRank(left) - activeRank(right)
      if (prop === "mac_source_checked_at") return timeRank(left.mac_source_checked_at) - timeRank(right.mac_source_checked_at)
      if (prop === "last_collect_time") return timeRank(left.last_collect_time) - timeRank(right.last_collect_time)
      const a = String(left[prop] || "")
      const b = String(right[prop] || "")
      if (a < b) return -1
      if (a > b) return 1
      return 0
    }
    const switchRowsSorted = computed(() => {
      const { prop, order } = switchSort.value
      const rows = filteredSwitches.value.slice()
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      // 同值时按 id 兜底：否则并列项每次重算的先后可能变，翻页时看着像行在跳。
      return rows.sort((a, b) => (dir * compareSwitchField(a, b, prop)) || (a.id - b.id))
    })
    const switchTotal = computed(() => switchRowsSorted.value.length)
    const switchMaxPage = computed(() => Math.max(1, Math.ceil(switchTotal.value / switchPageSize.value)))
    // 当前页可写 computed，越界页码用夹子拉回最后一页：停用一台或改小页长之后，
    // page 可能超过总页数，越界那页渲染成空表——看上去像「数据没了」。
    const switchCurrentPage = computed({
      get: () => Math.min(switchPage.value, switchMaxPage.value),
      set: (value) => { switchPage.value = value },
    })
    const switchRows = computed(() => {
      const start = (switchCurrentPage.value - 1) * switchPageSize.value
      return switchRowsSorted.value.slice(start, start + switchPageSize.value)
    })
    function onSwitchSortChange(info) {
      switchSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      // 换了排序就回第一页：停在第 7 页看新序的第一批，看不到「最前的那几台」。
      switchPage.value = 1
    }
    // 条件一变就回第一页，理由同白名单页：停在第 5 页看新的筛选结果，多半是一片空白。
    watch([switchQuery, switchStatusFilter, switchSourceFilter, switchStateFilter, switchPageSize], () => {
      switchPage.value = 1
    })
    // ---- 白名单：筛选 → 排序 → 分页（2026-10-26）----
    // 三步顺序不能换：先筛掉不要的，再对**全集**排序，最后切出当前页。
    // 若先把数据切成 20 行再排序，排出来的只是「这 20 行内部的顺序」，
    // 翻一页又重新排一次——那正是「点表头排序没反应」的经典成因。
    const whiteFiltered = computed(() => {
      const q = whiteQuery.value.trim().toLowerCase()
      return whitelists.value.filter((row) => {
        if (whiteStatusFilter.value && (row.status || "active") !== whiteStatusFilter.value) return false
        if (whiteSourceFilter.value && (row.source || "") !== whiteSourceFilter.value) return false
        // 「定位」= 采集台账能不能指出这台在哪台交换机的哪个口。
        // 空值是答案（`mac_flap` 那类定不下来），不是「未知待补」。
        if (whiteLocatedFilter.value === "located" && !row.last_switch_ip) return false
        if (whiteLocatedFilter.value === "unlocated" && row.last_switch_ip) return false
        if (!q) return true
        return [
          row.mac_address, row.hostname, row.device_name, row.device_type, row.device_model,
          row.location, row.department, row.owner, row.asset_code, row.remark,
          row.ip_address, row.last_switch_ip, row.last_switch_port,
          row.authorized_vlan, row.current_vlan,
        ].some((value) => String(value || "").toLowerCase().includes(q))
      })
    })
    // 逐字段的比较规则。**空值不做特殊处理**：当空串比，正序时自然聚在最前，
    // 比散落在中间好认（与台账页时间列同一条约定）。
    // 时间列取毫秒值比较；空值与解析不了的都当 0（最旧），正序时聚在最前，
    // 与上面「空值当空串」是同一条约定的强化版——`2026-09-01` 这种字符串比
    // 大小碰巧也对，但一旦后端哪天换了格式（带时区/毫秒），字符串序就会错。
    const whiteTimeValue = (value) => {
      const stamp = Date.parse(value || "")
      return Number.isNaN(stamp) ? 0 : stamp
    }
    const compareWhiteField = (left, right, prop) => {
      // 两个 IP 列都按每段数值比（`192.127.241.9` 在 `.10` 前面）。终端 IP 与
      // 交换机 IP 走同一条规则：运维按 IP 找人，字符串序会把 .10 排到 .9 前面。
      if (prop === "ip_address") return compareIpText(left.ip_address, right.ip_address)
      if (prop === "last_switch_ip") return compareIpText(left.last_switch_ip, right.last_switch_ip)
      if (prop === "status") return (left.status === "active" ? 1 : 0) - (right.status === "active" ? 1 : 0)
      // 「最后看到」按时刻比，不按显示文本比：`fmtTime` 只到秒且不带年份，
      // 拿它排序跨年就会乱序。
      if (prop === "last_seen") return whiteTimeValue(left.last_seen) - whiteTimeValue(right.last_seen)
      // VLAN 按数值比，空值当 -1 沉底；字符串序会把 409 排到 3500 前面。
      if (prop === "authorized_vlan" || prop === "current_vlan") {
        const a = left[prop] == null ? -1 : Number(left[prop])
        const b = right[prop] == null ? -1 : Number(right[prop])
        return a - b
      }
      // 中文按拼音比（zh-CN 排序规则）；按码位比出来的顺序在人看来是乱的。
      return String(left[prop] || "").localeCompare(String(right[prop] || ""), "zh-CN")
    }
    const whiteRowsSorted = computed(() => {
      const { prop, order } = whiteSort.value
      const rows = whiteFiltered.value.slice()
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      // 同值时按 id 兜底，保证顺序确定：否则每次重算的并列项可能换位置。
      return rows.sort((a, b) => (dir * compareWhiteField(a, b, prop)) || (a.id - b.id))
    })
    const whiteTotal = computed(() => whiteRowsSorted.value.length)
    const whiteMaxPage = computed(() => Math.max(1, Math.ceil(whiteTotal.value / whitePageSize.value)))
    // 当前页做成可写 computed，用夹子把越界页码拉回最后一页：停用一条记录、
    // 或把页长改小之后，page 可能超过总页数，越界那页会渲染成空表——
    // 看上去像「数据没了」。
    const whiteCurrentPage = computed({
      get: () => Math.min(whitePage.value, whiteMaxPage.value),
      set: (value) => { whitePage.value = value },
    })
    const whiteRows = computed(() => {
      const start = (whiteCurrentPage.value - 1) * whitePageSize.value
      return whiteRowsSorted.value.slice(start, start + whitePageSize.value)
    })
    // 序号列。**跨页连续**（第 2 页从 51 开始），不是每页都从 1 重来。
    const whiteRowIndex = (index) => (whiteCurrentPage.value - 1) * whitePageSize.value + index + 1
    const whiteFilterActive = computed(() => Boolean(
      whiteQuery.value.trim() || whiteStatusFilter.value || whiteSourceFilter.value || whiteLocatedFilter.value,
    ))
    function resetWhiteFilters() {
      whiteQuery.value = ""
      whiteStatusFilter.value = ""
      whiteSourceFilter.value = ""
      whiteLocatedFilter.value = ""
      // 清掉表头箭头。只改 whiteSort 不够：箭头是 el-table 自己的状态，
      // 不清就会显示「按某列降序」而数据其实已回到入库倒序。
      if (whiteTableRef.value) whiteTableRef.value.clearSort()
      whiteSort.value = { prop: "", order: "" }
      whitePage.value = 1
    }
    function onWhiteSortChange(info) {
      whiteSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      whitePage.value = 1
    }
    // 条件一变就回第一页：停在第 5 页看新的筛选结果，多半是一片空白。
    watch([whiteQuery, whiteStatusFilter, whiteSourceFilter, whiteLocatedFilter, whitePageSize], () => {
      whitePage.value = 1
    })
    // ---- 凭证档案：筛选 → 排序 → 分页（2026-11-23 列表口径统一）----
    // 与台账/白名单同一套：对**过滤后的全集**排序再切页，不能交给 el-table 本地排
    // （那只排当前页，翻页重排一次，看起来像「点表头没反应」）。
    const profileQuery = ref("")
    const profileKindFilter = ref("")
    const profileEnabledFilter = ref("")
    const profileDefaultSort = { prop: "name", order: "ascending" }
    const profileSortOrders = ["ascending", "descending"]
    const profileSort = ref({ prop: "name", order: "ascending" })
    const profilePage = ref(1)
    const profilePageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const profilePageSizes = listPageSizes
    const profileFiltered = computed(() => {
      const q = profileQuery.value.trim().toLowerCase()
      return profiles.value.filter((row) => {
        if (profileKindFilter.value && row.kind !== profileKindFilter.value) return false
        if (profileEnabledFilter.value === "on" && !row.enabled) return false
        if (profileEnabledFilter.value === "off" && row.enabled) return false
        if (!q) return true
        return [row.name, row.kind, row.ssh_username, row.security_level]
          .some((v) => String(v || "").toLowerCase().includes(q))
      })
    })
    const compareProfileField = (left, right, prop) => {
      if (prop === "referenced_switches" || prop === "revision") {
        return (Number(left[prop]) || 0) - (Number(right[prop]) || 0)
      }
      if (prop === "enabled") return (left.enabled ? 1 : 0) - (right.enabled ? 1 : 0)
      return String(left[prop] || "").localeCompare(String(right[prop] || ""), "zh-CN")
    }
    const profileRowsSorted = computed(() => {
      const { prop, order } = profileSort.value
      const rows = profileFiltered.value.slice()
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      // 同值按 id 兜底，保证翻页顺序确定。
      return rows.sort((a, b) => (dir * compareProfileField(a, b, prop)) || (a.id - b.id))
    })
    const profileTotal = computed(() => profileRowsSorted.value.length)
    const profileMaxPage = computed(() => Math.max(1, Math.ceil(profileTotal.value / profilePageSize.value)))
    const profileCurrentPage = computed({
      get: () => Math.min(profilePage.value, profileMaxPage.value),
      set: (value) => { profilePage.value = value },
    })
    const profileRows = computed(() => {
      const start = (profileCurrentPage.value - 1) * profilePageSize.value
      return profileRowsSorted.value.slice(start, start + profilePageSize.value)
    })
    function onProfileSortChange(info) {
      profileSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      profilePage.value = 1
    }
    watch([profileQuery, profileKindFilter, profileEnabledFilter, profilePageSize], () => {
      profilePage.value = 1
    })
    // ---- 策略：筛选 → 排序 → 分页（2026-11-23 列表口径统一）----
    const policyQuery = ref("")
    const policySortOrders = ["ascending", "descending"]
    const policySort = ref({ prop: "", order: "" })
    const policyPage = ref(1)
    const policyPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const policyPageSizes = listPageSizes
    const policyFiltered = computed(() => {
      const q = policyQuery.value.trim().toLowerCase()
      if (!q) return policies.value.slice()
      return policies.value.filter((row) => [row.name, row.scope_key, row.action, scopeText(row)]
        .some((v) => String(v || "").toLowerCase().includes(q)))
    })
    const comparePolicyField = (left, right, prop) => {
      if (prop === "scope_text") {
        // 范围列显示的是「全局 / 交换机 <名称> / 端口 …」，按显示文本排才符合直觉。
        return scopeText(left).localeCompare(scopeText(right), "zh-CN")
      }
      if (prop === "isolate_vlan_id") {
        return (Number(left.isolate_vlan_id) || 0) - (Number(right.isolate_vlan_id) || 0)
      }
      if (prop === "enabled") return (left.enabled ? 1 : 0) - (right.enabled ? 1 : 0)
      if (prop === "max_consecutive_false") {
        return (Number(left.max_consecutive_false) || 0) - (Number(right.max_consecutive_false) || 0)
      }
      return String(left[prop] || "").localeCompare(String(right[prop] || ""), "zh-CN")
    }
    const policyRowsSorted = computed(() => {
      const { prop, order } = policySort.value
      const rows = policyFiltered.value.slice()
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      return rows.sort((a, b) => (dir * comparePolicyField(a, b, prop)) || (a.id - b.id))
    })
    const policyTotal = computed(() => policyRowsSorted.value.length)
    const policyMaxPage = computed(() => Math.max(1, Math.ceil(policyTotal.value / policyPageSize.value)))
    const policyCurrentPage = computed({
      get: () => Math.min(policyPage.value, policyMaxPage.value),
      set: (value) => { policyPage.value = value },
    })
    const policyRows = computed(() => {
      const start = (policyCurrentPage.value - 1) * policyPageSize.value
      return policyRowsSorted.value.slice(start, start + policyPageSize.value)
    })
    function onPolicySortChange(info) {
      policySort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      policyPage.value = 1
    }
    watch([policyQuery, policyPageSize], () => { policyPage.value = 1 })
    async function loadPolicies() {
      policies.value = (await api("/api/v1/policies")).data
      // 策略表要把 switch_id 显示成人能读的名称，台账已经在这一页拉过时为同一份。
      if (!switches.value.length) switches.value = (await api("/api/v1/switches")).data
    }
    // ---- 端口角色：筛选 → 排序 → 分页（2026-11-23 列表口径统一）----
    // 单台端口表（先选交换机再出表），数据天然按台分组；分页只管这一台内部的滚动。
    const portQuery = ref("")
    const portSortOrders = ["ascending", "descending"]
    const portDefaultSort = { prop: "port_name", order: "ascending" }
    const portSort = ref({ prop: "port_name", order: "ascending" })
    const portPage = ref(1)
    const portPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const portPageSizes = listPageSizes
    const portRoleRank = (role) => {
      const index = roles.findIndex((item) => item.value === role)
      return index < 0 ? 99 : index
    }
    const comparePortField = (left, right, prop) => {
      if (prop === "port_name") {
        // 自然序：GE0/0/2 要排在 GE0/0/10 前面，字符串序会反过来。
        return String(left.port_name || "").localeCompare(
          String(right.port_name || ""), undefined, { numeric: true })
      }
      if (prop === "role") return portRoleRank(left.role) - portRoleRank(right.role)
      if (prop === "access_vlan") {
        // VLAN 按数值比，空值沉底；字符串序会把 409 排到 3500 前面。
        const a = left.access_vlan == null ? -1 : Number(left.access_vlan)
        const b = right.access_vlan == null ? -1 : Number(right.access_vlan)
        return a - b
      }
      if (prop === "mac_count") return (Number(left.mac_count) || 0) - (Number(right.mac_count) || 0)
      if (prop === "suspect_cascade") {
        return (left.suspect_cascade ? 1 : 0) - (right.suspect_cascade ? 1 : 0)
      }
      return String(left[prop] || "").localeCompare(String(right[prop] || ""), "zh-CN")
    }
    const portRowsSorted = computed(() => {
      const { prop, order } = portSort.value
      const rows = filteredPorts.value.slice()
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      // 同值按 ifIndex 兜底：换页时并列项不能跳。
      return rows.sort((a, b) => (dir * comparePortField(a, b, prop))
        || (Number(a.port_ifindex) - Number(b.port_ifindex)))
    })
    const portTotal = computed(() => portRowsSorted.value.length)
    const portMaxPage = computed(() => Math.max(1, Math.ceil(portTotal.value / portPageSize.value)))
    const portCurrentPage = computed({
      get: () => Math.min(portPage.value, portMaxPage.value),
      set: (value) => { portPage.value = value },
    })
    const portRows = computed(() => {
      const start = (portCurrentPage.value - 1) * portPageSize.value
      return portRowsSorted.value.slice(start, start + portPageSize.value)
    })
    function onPortSortChange(info) {
      portSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      portPage.value = 1
    }
    // 条件一变、换交换机都回第一页：停在第 5 页看新的筛选结果，多半是一片空白。
    watch([portQuery, portFilter, portPageSize], () => { portPage.value = 1 })
    watch(portSwitchId, () => { portPage.value = 1 })
    // ---- 终端台账：服务端分页（2026-11-23 列表口径统一）----
    // 数据无上界（终端会越积越多），所以拉全量再前端切页走不通；
    // 排序与筛选一起送后端，`total` 才是过滤后的全集条数。
    const deviceTotal = ref(0)
    const deviceLoading = ref(false)
    const deviceContractError = ref("")
    const deviceQuery = ref("")
    const deviceStatusFilter = ref("")
    const deviceSwitchFilter = ref(null)
    const devicePage = ref(1)
    const devicePageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const devicePageSizes = listPageSizes
    const deviceSortOrders = ["ascending", "descending"]
    const deviceDefaultSort = { prop: "last_seen", order: "descending" }
    const deviceSort = ref({ prop: "last_seen", order: "descending" })
    async function loadDevices() {
      deviceLoading.value = true
      deviceContractError.value = ""
      const params = new URLSearchParams()
      params.set("limit", String(devicePageSize.value))
      params.set("offset", String((devicePage.value - 1) * devicePageSize.value))
      if (deviceSort.value.prop && deviceSort.value.order) {
        params.set("sort", deviceSort.value.prop)
        params.set("order", deviceSort.value.order)
      }
      if (deviceQuery.value.trim()) params.set("query", deviceQuery.value.trim())
      if (deviceStatusFilter.value) params.set("status", deviceStatusFilter.value)
      if (deviceSwitchFilter.value) params.set("switch_id", String(deviceSwitchFilter.value))
      try {
        const data = (await api("/api/v1/devices?" + params.toString())).data || {}
        // D11 同口径：缺 `items` / `total` 就整块不画。拿数组长度当总数会让
        // 分页永远停在第 1 页、看上去像「只有这些」（新前端 + 旧后端是真实状态）。
        if (!Array.isArray(data.items) || typeof data.total !== "number") {
          deviceContractError.value = "终端台账接口没有返回 items/total（后端可能还没升级），列表与分页不显示。"
          devices.value = []
          deviceTotal.value = 0
          return
        }
        devices.value = data.items
        deviceTotal.value = data.total
        const pages = Math.max(1, Math.ceil(deviceTotal.value / devicePageSize.value))
        if (devicePage.value > pages) devicePage.value = pages
      } catch (exc) {
        error.value = exc.message
      } finally {
        deviceLoading.value = false
      }
    }
    function onDeviceSortChange(info) {
      deviceSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      // 换排序回第一页：停在第 7 页看新序的第一批，看不到「最前的那几条」。
      devicePage.value = 1
      loadDevices()
    }
    function onDevicePage(value) { devicePage.value = value; loadDevices() }
    function onDeviceSize(value) { devicePageSize.value = value; devicePage.value = 1; loadDevices() }
    function applyDeviceFilter() { devicePage.value = 1; loadDevices() }
    // ---- 告警：服务端分页（2026-11-23，口径同终端台账）----
    const eventTotal = ref(0)
    const eventLoading = ref(false)
    const eventContractError = ref("")
    const eventQuery = ref("")
    const eventTypeFilter = ref("")
    const eventSeverityFilter = ref("")
    const eventSwitchFilter = ref(null)
    // 「含未能定位」（2026-11-24）：默认**关闭**，即只看能回答「哪台交换机、哪个口」的
    // 告警。现场近 24h 131527 行里 96% 是 `uplink_only` / `multi_port_same_switch`
    // ——MAC 只在本机非终端口（上联/下联/管理/聚合干道）上被看到，物理上定位不到接入
    // 端口，按时间倒序会把真正能处置的告警整页挤掉（实测 26:1）。勾上才展开那一档。
    const includeUnlocated = ref(false)
    // 时间范围（2026-11-23）：`detection_events` 现场 847 万行且无保留期，
    // 不带时间窗的 COUNT 实测约 10 秒。默认最近 24 小时；「全部时间」显式可选并注明慢。
    const eventHours = ref(24)
    const eventPage = ref(1)
    const eventPageSize = ref(LIST_DEFAULT_PAGE_SIZE)
    const eventPageSizes = listPageSizes
    const eventSortOrders = ["ascending", "descending"]
    const eventDefaultSort = { prop: "created_at", order: "descending" }
    const eventSort = ref({ prop: "created_at", order: "descending" })
    async function loadEvents() {
      eventLoading.value = true
      eventContractError.value = ""
      const params = new URLSearchParams()
      params.set("limit", String(eventPageSize.value))
      params.set("offset", String((eventPage.value - 1) * eventPageSize.value))
      if (eventSort.value.prop && eventSort.value.order) {
        params.set("sort", eventSort.value.prop)
        params.set("order", eventSort.value.order)
      }
      if (eventQuery.value.trim()) params.set("query", eventQuery.value.trim())
      if (eventTypeFilter.value) params.set("event_type", eventTypeFilter.value)
      if (eventSeverityFilter.value) params.set("severity", eventSeverityFilter.value)
      if (eventSwitchFilter.value) params.set("switch_id", String(eventSwitchFilter.value))
      // 默认只取可定位的（`switch_id` 非空）；勾了「含未能定位」就不带这个条件。
      // **两个方向都能表达**：`located=1` / `located=0`，省略 = 不过滤。
      if (!includeUnlocated.value) params.set("located", "1")
      if (eventHours.value > 0) {
        params.set("since", new Date(Date.now() - eventHours.value * 3600 * 1000).toISOString())
      }
      try {
        const data = (await api("/api/v1/events?" + params.toString())).data || {}
        if (!Array.isArray(data.items) || typeof data.total !== "number") {
          eventContractError.value = "告警接口没有返回 items/total（后端可能还没升级），列表与分页不显示。"
          events.value = []
          eventTotal.value = 0
          return
        }
        events.value = data.items
        eventTotal.value = data.total
        const pages = Math.max(1, Math.ceil(eventTotal.value / eventPageSize.value))
        if (eventPage.value > pages) eventPage.value = pages
      } catch (exc) {
        error.value = exc.message
      } finally {
        eventLoading.value = false
      }
    }
    function onEventSortChange(info) {
      eventSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      eventPage.value = 1
      loadEvents()
    }
    function onEventPage(value) { eventPage.value = value; loadEvents() }
    function onEventSize(value) { eventPageSize.value = value; eventPage.value = 1; loadEvents() }
    function applyEventFilter() { eventPage.value = 1; loadEvents() }
    // 空态文案（2026-11-24 P4）：空列表必须回答「为什么空」。
    // `stale` 的横幅在框架层、每页都有（顶部 `.stale-banner`），这里**只补一句指向它**，
    // 不另画红条（会叠两条）；`never_collected` 是顶部横幅唯一没覆盖的态。
    const eventEmptyHint = computed(() => {
      if (freshness.value && freshness.value.stale) {
        return "当前条件下没有告警；采集已停摆（见顶部提示）——空列表不等于没有事件"
      }
      if (freshness.value && freshness.value.never_collected) {
        return "当前条件下没有告警；系统尚未采集过设备，列表为空只表示没有数据来源"
      }
      // 2026-11-24：默认视图只看可定位的（`located=1`）。这一档为空**不等于没有告警**
      // ——96% 的行没有接入端口，必须把出路口写出来，否则又变成「看不出来为什么没有」。
      if (!includeUnlocated.value) {
        return "当前条件下没有可定位的告警；只在上联/干道可见的那批不在默认视图里，可勾选「含未能定位」"
      }
      return "没有符合条件的告警"
    })
    const snmpProfileOptions = computed(() => profiles.value.filter((p) => p.kind === "snmp" && p.enabled))
    const sshProfileOptions = computed(() => profiles.value.filter((p) => p.kind === "ssh" && p.enabled))
    // 进度条百分比。**单段操作（total<=1）不给 0**，否则会显示成「0%」然后突然 100%，
    // 看起来像坏了。直接把当前段当完成度报出去更诚实。
    const progressPercent = computed(() => {
      const p = progress.value
      if (!p || !p.total) return 0
      return Math.min(100, Math.round((p.cur / p.total) * 100))
    })
    // 安全级别由 auth / priv 组合推导，不做输入框，让操作者看见结论。见 §7.6.9.2
    const derivedLevel = computed(() => {
      if (profileForm.value.priv_protocol && !profileForm.value.auth_protocol) return "不合法：priv 需要配 auth"
      if (!profileForm.value.auth_protocol) return "noAuthNoPriv"
      return profileForm.value.priv_protocol ? "authPriv" : "authNoPriv"
    })
    // 页头 h2 的收口口径（2026-11-28 全页排查后统一）：顶栏面包屑已经写了
    // 「组 / 页名」，页内再写一个同名大标题就是重复。凡**卡头标题去掉计数后与 title 同名**
    // 的页面一律 `heading: false`——只收 h2，导语和带计数的卡头都保留：导语是操作提示、
    // 卡头计数是筛选后的命中数，两者仍在提供信息，只有那个大标题是纯重复。
    // 命中 9 页：topology / status / events / trap / policies / blocks /
    // capabilities / audits / system-switches。另有 switches / whitelists 导语为空、整块页头收掉。
    // 名字只是相近的不动：credentials「新建凭证档案」、backups「备份」、devices「终端」、ports「端口」。
    const pageCopy = {
      credentials: { group: "资产", title: "凭证档案", lead: "先在这里建好 SNMP 与 SSH 预设，登记交换机时只需选。口令与 community 加密入库，写入后不再回显。改档案不会自动改设备，要在设备上换完口令后再点「解析到设备」。" },
      // 交换机页**整块页头都不要**（2026-10-27）：先去掉导语，再去掉那个粗体标题。
      // 导语「只登记华为……采集和 LLDP 仍保留」是登记流程说明，按钮、表格各列与对话框
      // 里的提示已经把同一批规则分别说过一遍；标题则只是重复导航里已有的页名。
      // 两个都去掉后页头就是空的，模板用 `heading: false` 把整块 `<header>` 藏起来
      //（只藏 `<h2>` 会留一条 16px 的空行）。
      // **`title` 不能删**：面包屑写的是「{{ group }} / {{ title }}」，删了会变成「资产 / 」。
      switches: { group: "资产", title: "交换机", lead: "", heading: false },
      ports: { group: "资产", title: "端口角色", lead: "只有标成用户的端口以后才可能被阻断。上联是朝上游的口，下联是朝下游交换机的口，两边都不做准入。LLDP 只能看出两边相连，要自己选上联或下联。管理端口按接口名建议。建议不会自己写入。" },
      backups: { group: "资产", title: "配置备份", lead: "备份来自 display current-configuration。同一台配置没变就不会再存一份。读成功的同时会按原文修正链路、access VLAN 和 trunk 放行列表。" },
      // 拓扑页（2026-10-28，V7 §二十四）。**导语只留一句，其余全在页内**：
      // 「图是碎片」这件事必须在选根之后、对着具体的图说，放在页头会被当成套话跳过。
      topology: { group: "资产", title: "拓扑", heading: false, lead: "按 LLDP 邻居推子图，只读：不连设备、不写库。选一台交换机作为根，从它往外推。" },
      // 设备状态页（V7 §二十六，2026-10-29；2026-11-28 去掉导语）。
      // 原先那段导语解释「在线 ≠ 数据是新的」「不可达多为下班关机」，但这些在页内
      // 状态/采样两列、工具条提示、顶部停摆横幅与详情时段分布里已经分别说过；
      // h2 收掉后再留一段没有标题的说明会悬空，所以整段删掉。lead 为空时模板
      // 连 <header> 都不渲染，和交换机 / 白名单页一致；title 保留给面包屑。
      status: { group: "资产", title: "设备状态", heading: false, lead: "" },
      // 白名单页没有导语（2026-10-26 去掉「一期只做全局绑定。状态只有启用和停用。」）。
      // 那两句是阶段说明，不是操作提示：状态只有启用/停用，界面上筛选下拉和标签已经在说；
      // 「一期只做全局绑定」是路线图用词，对操作者没有可执行信息，只会占掉标题右侧一行。
      // **但「全局生效」这条要在动手加白的那一刻说**，所以它挪到了「加入白名单」对话框里——
      // 浏览列表不需要知道，按下「加入」才需要。
      // 页头 h2 也整块收掉（2026-11-28，`heading: false`）：顶栏面包屑已写「准入 / 白名单」，
      // 页内再写一遍同名大标题是重复。和交换机页同理，`heading: false` 藏的是整个 <header>，
      // 不是只藏 h2——只藏 h2 会留一条空行。`title` 必须留着，面包屑要用它。
      // 「加入白名单」按钮随之从页头挪进列表工具条右侧（唯一写入口，空表时也在）。
      whitelists: { group: "准入", title: "白名单", lead: "", heading: false },
      devices: { group: "准入", title: "终端台账", lead: "台账来自采集结算。交换机还没接入时，这里是空的。离线阈值和 miss_rounds 不在这个页面修改。" },
      events: { group: "准入", title: "告警", heading: false, lead: "采集和判定都记在这里。enforce_held 表示动作已经判出，命令没有下发。" },
      // trap 事件页（V7 §3.2 / §3.4，2026-11-06）。导语只说「这页是什么」，
      // 「空列表怎么读」放在页内健康条——那必须对着具体读数说，放页头会被当套话。
      trap: { group: "准入", title: "trap 事件", heading: false, lead: "交换机发来的 trap，落库后的原样记录。这一页只读：不连设备、不催采集。列表为空时先看顶部健康条——「接收端没上报」「一个包没收到」「收到了没解开」是三件不同的事。" },
      policies: { group: "准入", title: "策略", heading: false, lead: "同一范围同时只能有一条启用策略。保存和停用都不连接交换机。动作升级用改动作，不要停用再新建——那会换掉 scope_key，审计上分不清是升级还是换了策略。" },
      blocks: { group: "准入", title: "阻断记录", heading: false, lead: "只有真正下发过的记录才在这里，dry_run 不写库。解除由服务端读设备后比对快照：配置一致才标释放，不一致只给补偿草稿，不发恢复命令。三个布尔分开看——mark_released 是「配置已一致」，released 是「库里真改了」，sendable 是「草稿能不能照抄」。" },
      capabilities: { group: "运维", title: "设备能力自检", heading: false, lead: "能力判据来自每台最新一份配置备份的离线解析，页面加载不连设备；「在线」一列与设备状态页同源，读状态探测样本（样本过期显示「未知」，不拿它冒充失联）。残缺 = 有部分命令但使能不完整（配置维度）；可下发 = 缺的件产品有指令包能补（动作角标，当前只有 trap）。残缺会附成因线索（配置丢失 / 未配置过 / 不可考，按历史备份归因）与修复参考（模板库优先，回退固件命令字典 / 同固件具备设备的真实备份行）——参考恒不可直接执行，下发必须走 dry-run → apply 闸门。抽屉里「去下发」会按缺件预选指令包并预填接收地址；缺件里有补不了的项时角标写「部分可下发」，不会含糊成一句「可下发」。备份超龄只红显时效、不隐藏读数。" },
      audits: { group: "系统", title: "审计", heading: false, lead: "记录谁在什么时候改了登记、白名单和副本数。口令原文不会出现在这里。" },
      wizard: { group: "系统", title: "采集副本", lead: "W_init 按单次 15 秒占位预填，不是建议副本数。建议副本数看下方已测批次返回的现场值，不把某次 Load 实测写死。勾选确认后才写入 COLLECT_REPLICAS。应用不会自己启停容器。" },
      "system-switches": { group: "系统", title: "能力开关", heading: false, lead: "当前生效的系统开关、默认值与联动关系。只读：这一页不改环境变量、不连设备。「未配置」不等于「关」——像 Trap 插拔加速不配时是跟随准入模式。改环境变量后要重启清单里写明的 unit 才生效（P 例外，每轮现读）。" },
    }
    const pageMeta = computed(() => pageCopy[page.value] || pageCopy.credentials)

    function suggestionText(row) {
      // 聚合口先说清它为什么出现在这张表里：它不进「标为用户」候选，
      // 也不作为终端位置（后端 `is_terminal_place` 只看名字就排除它）。
      if (/^(Eth-Trunk|Bridge-Aggregation|Ip-Trunk|Vbdif)\d/i.test(row.port_name || "")) {
        return "聚合口：" + (row.mac_count || 0) + " 个 MAC，不做准入，也不作终端位置"
      }
      const item = row.suggestion
      if (!item) return ""
      if (item.reason === "meth") return "建议管理端口"
      if (item.reason === "interswitch") return "连着 " + (item.peer || "交换机") + "，朝上游标上联，朝下游标下联"
      if (item.reason === "lldp") return "建议上联" + (item.peer ? " · " + item.peer : "")
      if (item.reason === "cascade") return "待确认级联"
      // 「没配置但活着」的口（2026-10-26）。前端这一格是它唯一会现形的地方：
      // 角色列只会写「未确认」，链路列只会写「未写明」，都不刺眼。
      if (item.reason === "noconfig") {
        return "没配链路却学到 " + (row.mac_count || 0) + " 个 MAC"
          + (item.peer ? "（对端 " + item.peer + "）" : "") + "：这根线该不该在"
      }
      return ""
    }

    function onPortSelection(rows) {
      selectedPorts.value = rows
    }

    function roleType(role) {
      if (role === "user") return "warning"
      if (role === "management") return "success"
      if (role === "trusted") return "success"
      if (role === "uplink" || role === "downlink") return ""
      return "info"
    }

    function linkTone(role) {
      if (role === "uplink") return "tag-uplink"
      if (role === "downlink") return "tag-downlink"
      return ""
    }

    // 端口状态（2026-10-26 加，端口角色页的「状态」列）。
    //
    // 为什么要把管理态和运行态压进同一格：**只看 `shutdown` 会漏掉真正麻烦的那一类**。
    // 一个口有下面三种情况，处理办法完全不同：
    //   1. `shutdown`（管理态 down）—— 已经有人关过了，不用再动；
    //   2. `up` + `oper=up` —— 口活着、**而且没配置也活着**，说明网线插着且对端在跑。
    //      2797 的 `GE0/0/23` 就是这一类：`link_type` 空、`access_vlan` 空、345 个 MAC、
    //      LLDP 对端在册。它是「弃用没拔线」还是「漏配的级联」，得靠这一格才看得出来；
    //   3. `up` + `oper=down` —— 没关但链路不通，线可能已经拔了，只是没人 `shutdown`。
    //
    // `last_poll_time` 为空只可能是**采集之前手工建的行**（`set_port_role`），
    // 那种行的 `admin_status` 是模型默认值 `up`，不是设备事实，必须单列出来，
    // 否则「没采过」会被画成「up」，运维照着这个结论去关口就是拿假数据做决定。
    function portStatus(row) {
      if (!row || !row.last_poll_time) {
        return { text: "未采集", type: "info", tip: "接口表还没采到这台，管理态和运行态都不是设备事实" }
      }
      const admin = row.admin_status || "up"
      const oper = row.oper_status || "unknown"
      const tip = "管理态 " + admin + " · 运行态 " + oper
      if (admin === "down") return { text: "shutdown", type: "warning", tip: tip + "（配置里关了这个口）" }
      if (admin === "testing") return { text: "testing", type: "info", tip }
      if (oper === "up") return { text: "up", type: "success", tip }
      return { text: "无链路", type: "info", tip: tip + "（没关，但物理链路不通）" }
    }

    // ---- 端口面板（V7 §二十五）----
    //
    // 渲染体是模块级的 `PortPanelBody`（模板在 `#pp-body`），这里只负责取数。
    // **不另拉 `/ports`**：那个接口服务端口角色表格（含 `suggestion`），两种形状
    // 混用会让两边都改不动（§25.5）。

    async function fetchPortPanel(switchId) {
      return (await api("/api/v1/switches/" + switchId + "/port-panel")).data
    }

    async function openPortPanel(row) {
      portPanelRow.value = row
      portPanelData.value = null
      portPanelError.value = ""
      portPanelVisible.value = true
      portPanelLoading.value = true
      try {
        const data = await fetchPortPanel(row.id)
        // 2026-11-05 B4（M-02）：快速连点两台时旧回包会盖掉新台的弹层（同
        // loadPortsPanel 的判据）；期间又关掉弹层也直接丢弃。
        if (portPanelRow.value === row) portPanelData.value = data
      } catch (exc) {
        if (portPanelRow.value === row) {
          // 弹层里显式说读失败，而不是留一个白框：面板打不开和「这台没有端口」
          // 是两件事，混在一起会让运维去查设备。
          portPanelError.value = (exc && exc.message) || "端口面板读取失败"
        }
      } finally {
        if (portPanelRow.value === row) portPanelLoading.value = false
      }
    }

    // 端口角色页的第二个容器（评估 P-2 / D9）。**同一组件、同一份契约数据**，
    // 只是不共享选中态：两处各选各的口，互不影响。
    async function togglePortsPanel() {
      portsPanelVisible.value = !portsPanelVisible.value
      if (portsPanelVisible.value) await loadPortsPanel()
    }

    async function loadPortsPanel() {
      const switchId = portSwitchId.value
      if (!switchId) {
        portsPanel.value = null
        return
      }
      portsPanelLoading.value = true
      portsPanelError.value = ""
      try {
        const data = await fetchPortPanel(switchId)
        // 期间又换了交换机就丢弃这次结果，否则画的是上一台。
        if (portSwitchId.value === switchId) portsPanel.value = data
      } catch (exc) {
        if (portSwitchId.value === switchId) {
          portsPanelError.value = (exc && exc.message) || "端口面板读取失败"
          portsPanel.value = null
        }
      } finally {
        if (portSwitchId.value === switchId) portsPanelLoading.value = false
      }
    }

    async function api(path, options) {
      const headers = { ...(options && options.headers) }
      if (options && options.body) headers["Content-Type"] = "application/json"
      if (token.value) headers.Authorization = "Bearer " + token.value
      const response = await fetch(path, { ...options, headers })
      const body = await response.json()
      if (!response.ok) {
        if (response.status === 401 && token.value) logout()
        // **FastAPI 自己的错误（404 / 405 / 422）返回的是 `{"detail": ...}`，
        // 没有 `message` 字段。** 早先只看 body.message，这类响应会走成
        // `explain(undefined)` -> "请求失败"，**把「服务是旧进程、接口还不存在」
        // 伪装成了一句毫无线索的提示**——排查时完全看不出方向。
        // 所以先认 detail，再认 message，最后才回落。
        const detail = body && body.detail;
        if (detail !== undefined && detail !== null) {
          const err = new Error(
            typeof detail === "string"
              ? detail
              // 422 的 detail 是对象数组，逐条拼成人话
              : (Array.isArray(detail) ? detail.map((d) => d.msg).join("；") : JSON.stringify(detail))
          );
          err.status = response.status   // §30.14：旧 API 的 404/405 靠它识别
          throw err
        }
        // data 一起传下去：后端把定位信息放在那儿（见 explain 的说明）。
        // 同时在异常上保留服务端原始 code：同一个码在不同上下文含义不同，
        // §30.13 的过渡态要靠它区分「API 还是旧进程」与「真的没填地址」。
        const err = new Error(explain(body && body.message, body && body.data))
        err.code = body && body.message
        // §30.14：404/405 的 `detail` 是字符串，没有 code。设置卡要靠状态码
        // 区分「API 还是旧进程、端点不存在」与「这次请求真的失败了」。
        err.status = response.status
        throw err
      }
      return body
    }

    // 2026-11-05 B4（M-08）：api() 只认 JSON；导出 / 上传走的是原始 fetch，
    // 原来各自拼 Authorization，401 时不走 logout()——会话过期后点导出只会
    // 报「导出失败（401）」而不是跳回登录页。统一在这里带 token + 处理 401。
    async function authFetch(path, options) {
      const headers = { ...(options && options.headers) }
      if (token.value) headers.Authorization = "Bearer " + token.value
      const response = await fetch(path, { ...options, headers })
      if (response.status === 401 && token.value) logout()
      return response
    }

    function go(name) {
      const sameHash = location.hash.slice(1) === name
      page.value = name
      error.value = ""
      if (sameHash) {
        // hash 不变不会触发 hashchange；点当前页仍要能手动刷新一次。
        refresh()
      } else {
        // 由 hashchange 统一驱动 refresh，避免 go + hashchange 并发发两轮请求。
        location.hash = name
      }
    }

    // ---- 交换机页：入口、过程状态、台账高度 ----

    function openRegister(tab) {
      registerTab.value = tab || "single"
      registerVisible.value = true
      // 上一次的结论不该跟着新一次操作留在页面上——那会让「这一次」和
      // 「上一次」混成一句看不懂的话。每次重新发起都从干净状态开始。
      detailOpen.value = false
    }

    function clearBatchSummaries() {
      batchResult.value = { total: 0, registered: 0, skipped: 0, failed: 0, results: [] }
      batchNotice.value = ""
      probeBatchResult.value = { total: 0, probed: 0, unchanged: 0, failed: 0, firmware_filled: 0, serial_filled: 0, results: [] }
      probeBatchNotice.value = ""
      detailOpen.value = false
    }

    // 台账表要占满视口剩下的高度，让整页不滚动、表格内部滚。
    //
    // **为什么在 JS 里量而不写 calc(100vh - 420px)**：错开表上方每一段的高度都会变
    // ——顶部 error 条、过程条、卡片头、筛选行、跑完之后多出来的摘要行，
    // 哪一条出现都会把可用高度挪掉几十像素。写死一个常数就会在这些时候多留
    // 一截空白，或者反过来被挤出视口。
    //
    // **基准必须是视口，不是 .el-main 的底边。** 主区的高度是**内容撑出来的**：
    // 表格还是自然高度时，页面本身就比视口高，`el-main` 的底边落在几千像素之下，
    // 拿它当基准算出来的「可用高度」会比整张表还高——第一版就是这么算出 6777px 的，
    // 页面照旧滚，甚至比改之前更糟。
    //
    // 一律用文档坐标算，页面滚到哪儿都不影响结果。
    function measureLedgerHeight() {
      const main = document.querySelector(".el-main");
      const card = document.querySelector(".sw-ledger");
      const table = card && card.querySelector(".el-table");
      if (!main || !table || window.innerWidth <= NARROW_WIDTH) {
        // 窄屏、还没进这个页面、或列表是空状态（那时渲染的是 el-empty 不是表）：
        // 一律回落到自然高度，整页滚动。
        ledgerTableHeight.value = undefined;
        return;
      }
      // 页面被 v-show 藏起来时量到的是 0×0，算出来的「可用高度」是整个视口。
      // 这时候必须置空——否则切回来之前那一屏会撑着一个离谱的表格高度。
      if (card.getBoundingClientRect().height === 0) {
        ledgerTableHeight.value = undefined;
        return;
      }
      const mainStyle = window.getComputedStyle(main);
      // **表格上沿取视口坐标**（getBoundingClientRect 就是视口坐标）。
      // 这样算出来的是「从表格上沿到视口下沿」这段，顶部那条 56px 的头栏
      // 自然被算在里面。写成 `tableTop - (mainTop + mainPaddingTop)` 是错的：
      // 那等于把主区内容顶当成视口顶，头栏被当它不存在，整页多出 76px，
      // 滚动条一条也没消掉（第一版就这么写的，靠逐个量盒子才找出来）。
      const tableTop = table.getBoundingClientRect().top;

      // 表体、卡片与主区各自的下内边距、边框。表格撑到底时它们仍要留出来，
      // 不然最后一行会贴着卡片边或者被边框切掉半像素。
      // **少算任何一段都会让整页多出一截高度**——第一版就是漏了主区下内边距。
      const body = table.closest(".el-card__body");
      const bodyStyle = body ? window.getComputedStyle(body) : null;
      const bodyPaddingBottom = bodyStyle ? parseFloat(bodyStyle.paddingBottom || "0") : 0;
      const cardStyle = window.getComputedStyle(card);
      const cardBorderBottom = parseFloat(cardStyle.borderBottomWidth || "0");
      const mainPaddingBottom = parseFloat(mainStyle.paddingBottom || "0");

      // 摘要行在表格**下面**，展开时必须给它留位置，否则它会被顶出视口，
      // 而它恰恰是「上一次操作结论」唯一常驻的入口。展开明细时不预留 ——
      // 那时候用户就是要看一屏放不下的东西，让页面滚。
      // getBoundingClientRect 已经含 padding 与 border，只另加 margin。
      let reserved = 0;
      if (!detailOpen.value) {
        const summary = card.querySelector(".sw-summary");
        if (summary) {
          const s = window.getComputedStyle(summary);
          reserved = summary.getBoundingClientRect().height + parseFloat(s.marginTop || "0");
        }
      }

      // 分页条在表格**下面**（2026-10-27）：表格高度是按「撑到视口下沿」算的，
      // 不预留它这一段，分页条就会被顶出视口——而它正是换页的唯一入口。
      let pagerHeight = 0;
      const pager = card.querySelector(".table-pager");
      if (pager) {
        const p = window.getComputedStyle(pager);
        pagerHeight = pager.getBoundingClientRect().height + parseFloat(p.marginTop || "0");
      }

      const available = window.innerHeight - tableTop - reserved - pagerHeight
        - bodyPaddingBottom - cardBorderBottom - mainPaddingBottom;
      ledgerTableHeight.value = available >= MIN_TABLE_HEIGHT ? Math.floor(available) : undefined;
    }

    function scheduleMeasure() {
      nextTick(() => requestAnimationFrame(measureLedgerHeight));
    }

    function onWindowResize() {
      scheduleMeasure();
      // vis-network 的 canvas 尺寸在初始化时取容器像素，窗口变了它不会自己重算。
      // 不 redraw 的表现是：窗口拉大之后图缩在左上角，旁边一片空白。
      if (topoNetwork) topoNetwork.redraw();
    }

    // **ResizeObserver 才是「什么时候要重量」的完整答案。**
    // 可用高度不只随窗口变：顶部 error 条出现、页头那句话折行、
    // 台账从空状态变成有表、摘要行长出来——每一个都会挪动表格的起始位置。
    // 靠手写触发条件（refresh / hashchange / resize）去凑，早晚会漏一项，
    // 漏掉的表现是「页面莫名其妙多出一截滚动条」。
    //
    // 不会死循环：高度算式只取决于表格**上沿**，而上沿与表格自己多高无关，
    // 所以第二次算出来的值与第一次相同，尺寸不再变化，观察器也就不会再触发。
    let ledgerResizeObserver = null
    function observeLedgerLayout() {
      if (ledgerResizeObserver) {
        ledgerResizeObserver.disconnect()
        ledgerResizeObserver = null
      }
      if (typeof ResizeObserver !== "function") return
      const main = document.querySelector(".el-main")
      const card = document.querySelector(".sw-ledger")
      if (!main || !card) return
      ledgerResizeObserver = new ResizeObserver(() => scheduleMeasure())
      ledgerResizeObserver.observe(main)
      ledgerResizeObserver.observe(card)
    }

    async function logout() {
      // 2026-11-05 B2-2：先通知服务端把 `jti` 拉黑，再清本地。
      // **不能用 `api()`**：它的 401 分支会回调 logout()，401 时就是无限递归。
      // 用裸 fetch，且不解析 body；请求失败也要清本地（用户至少在界面上退出）。
      try {
        if (token.value) {
          await fetch('/api/v1/session', {
            method: 'DELETE',
            headers: { Authorization: 'Bearer ' + token.value }
          })
        }
      } catch (ignored) {
        // 断网 / 服务已停：本地状态照常清掉
      }
      token.value = ""
      username.value = ""
      sessionStorage.removeItem("netpulse_token")
      sessionStorage.removeItem("netpulse_user")
      // 画布上的 Network 实例不是 Vue 管的，它自己挂着 DOM 监听与 canvas。
      // 登出后页面还没销毁，不手动拆会留一个空转的画布。
      destroyTopology()
    }

    function onUserCommand(command) {
      if (command === "logout") logout()
      if (command === "password") {
        passwordDialog.value = { open: true, current_password: "", new_password: "", confirm_password: "", error: "" }
      }
    }

    async function changePassword() {
      const form = passwordDialog.value
      form.error = ""
      if (!form.current_password || !form.new_password || !form.confirm_password) {
        form.error = "请填写当前口令、新口令和确认口令"
        return
      }
      if (form.new_password !== form.confirm_password) {
        form.error = explain("confirm_password")
        return
      }
      if (form.new_password === form.current_password) {
        form.error = explain("new_password")
        return
      }
      busy.value = true
      try {
        await api("/api/v1/session/password", {
          method: "PUT",
          body: JSON.stringify({
            current_password: form.current_password,
            new_password: form.new_password,
            confirm_password: form.confirm_password,
          }),
        })
        passwordDialog.value.open = false
        ElementPlus.ElMessage.success("口令已修改")
      } catch (exc) {
        form.error = exc.message
      } finally {
        busy.value = false
      }
    }

    async function login() {
      error.value = ""
      busy.value = true
      try {
        const body = await api("/api/v1/session", {
          method: "POST",
          body: JSON.stringify(loginForm.value),
        })
        token.value = body.token
        username.value = loginForm.value.username
        sessionStorage.setItem("netpulse_token", body.token)
        sessionStorage.setItem("netpulse_user", username.value)
        loginForm.value.password = ""
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    async function refresh() {
      if (!token.value) return
      try {
        // 横幅是全局的，**每一页都要刷**：采集停了，每一页看到的都是上一轮的快照。
        await loadFreshness()
        if (page.value === "credentials" || page.value === "switches") {
          profiles.value = (await api("/api/v1/credential-profiles")).data
        }
        if (page.value === "switches" || page.value === "ports" || page.value === "backups") {
          switches.value = (await api("/api/v1/switches")).data
        }
        if (page.value === "ports" && portSwitchId.value) await loadPorts()
        if (page.value === "backups" && backupSwitchId.value) await loadBackups()
        // 一键备份：进页面就接回最近批次（F5 / 切页回来不丢进度）。
        if (page.value === "backups") await loadBatchCurrent()
        if (page.value === "whitelists") {
          // 固定传上限：取回条数等于上限，就说明后面可能还有，页面要提示
          // 「筛选只作用于已载入部分」——不能默默少显示几万条里的后一半。
          const rows = (await api("/api/v1/whitelists?limit=" + whiteLimit)).data
          whitelists.value = rows
          whiteTruncated.value = rows.length >= whiteLimit
        }
        if (page.value === "devices") {
          // 筛选下拉要能选到在册交换机；没加载过才拉，不重复请求。
          if (!switches.value.length) switches.value = (await api("/api/v1/switches")).data
          await loadDevices()
        }
        if (page.value === "events") {
          if (!switches.value.length) switches.value = (await api("/api/v1/switches")).data
          await loadEvents()
        }
        if (page.value === "policies") await loadPolicies()
        // trap 事件页：设备下拉要能选到在册设备，所以这一页也要交换机清单
        //（与拓扑页同形态：没加载过才拉，不重复请求）。
        if (page.value === "trap") {
          if (!switches.value.length) switches.value = (await api("/api/v1/switches")).data
          await loadTrapStats()
          await loadTrapEvents()
        }
        if (page.value === "blocks") await loadBlockRecords()
        if (page.value === "capabilities") await loadCapabilities()
        if (page.value === "topology") {
          // 下拉要能选到所有在册交换机，所以这一页也要交换机清单。
          if (!switches.value.length) switches.value = (await api("/api/v1/switches")).data
          // 首次进页面自动选根：优先人工标过的顶层交换机，没有就取第一台在册的。
          // **只是给个起点**，不是替用户决定看什么——换根之后不再覆盖他的选择。
          if (!topoRoot.value) {
            const start = switches.value.find((item) => item.is_top && item.is_active)
              || switches.value.find((item) => item.is_active)
            topoRoot.value = start ? start.id : null
          }
          // **每次进页面都重推一次**：LLDP 是上一轮采集的结果，
          // 隔一天回来看到的不该是昨天那张图。
          await loadTopology()
        }
        if (page.value === "status") await loadStatus()
        if (page.value === "audits") await loadAudits()
        if (page.value === "system-switches") await loadSystemSwitches()
        if (page.value === "wizard") {
          currentReplicas.value = (await api("/api/v1/wizard/replicas/current")).data.value
          await preview()
          await loadTaskRuns()
          await refreshManual()
        }
      } catch (exc) {
        error.value = exc.message
      } finally {
        // 每次刷新后都要重量一次：台账可能从「空状态」变成「有表」，
        // 空状态里根本没有 .el-table 节点，高度只能在那之后才算。
        scheduleMeasure()
      }
    }

    async function addProfile() {
      error.value = ""
      const body = profileKind.value === "ssh"
        ? { ...sshProfileForm.value, kind: "ssh", vendor: "huawei" }
        : { ...profileForm.value, kind: "snmp", vendor: "huawei" }
      // v3 下没有写 community 这回事，连空串都不送
      if (body.kind === "snmp" && body.version === "v3") {
        body.community = null
        body.write_community = null
      }
      try {
        await api("/api/v1/credential-profiles", { method: "POST", body: JSON.stringify(body) })
        profileForm.value = emptyProfileForm()
        sshProfileForm.value = emptySshProfileForm()
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function resolveProfile(row) {
      error.value = ""
      const count = row.referenced_switches
      const prompt = count
        ? `把「${row.name}」解析到 ${count} 台交换机？设备侧口令必须已经换完，否则会失联。`
        : `把「${row.name}」解析到设备？当前没有交换机引用它。`
      if (!window.confirm(prompt)) return
      try {
        await api(`/api/v1/credential-profiles/${row.id}/resolve`, { method: "POST" })
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function deactivateProfile(row) {
      error.value = ""
      if (!window.confirm(`停用档案「${row.name}」？`)) return
      try {
        await api(`/api/v1/credential-profiles/${row.id}/deactivate`, {
          method: "POST",
          body: JSON.stringify({ reason: "界面停用" }),
        })
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    // 名称与型号的来源。分开报，不要只报其中一条——那会让人以为另一条也查过了，
    // 与 probeMacSource 里对 MAC 来源 / 型号的处理是同一个道理。
    function describeRegisterResult(d) {
      const parts = []
      if (d.name_from === "sysname") {
        parts.push("名称已取自设备 sysName：" + d.name)
      } else if (d.name_from === "ip_address") {
        parts.push("设备没有报出 sysName，名称暂用 IP：" + d.name)
      } else {
        parts.push("名称按填写的保留：" + d.name)
      }
      if (d.name_truncated) parts.push("名称过长已被截断")
      if (d.model) parts.push("型号：" + d.model)
      if (d.probed) {
        parts.push("MAC 来源：" + probeSourceText(d.mac_source))
      } else {
        parts.push("未做探测：" + probeReasonText(d.probe_reason))
      }
      return parts.join("；")
    }

    async function addSwitch() {
      error.value = ""
      notice.value = ""
      busy.value = true
      try {
        const res = await api("/api/v1/switches", {
          method: "POST",
          body: JSON.stringify({ ...switchForm.value, vendor: "huawei" }),
        })
        notice.value = describeRegisterResult(res.data)
        // **只清名称 / IP / 型号，档案选择与对话框都留着。** 机房批量录像是
        // 连着敲十几台，每台重开一次对话框、每台重选一次档案纯属折磨。
        // 档案不清是有意的——换档案是有后果的动作，不该顺手带进下一台。
        switchForm.value = {
          ...switchForm.value,
          name: "", ip_address: "", model: "",
        }
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    // 批量登记里每一台的结果原因。服务端给的是内部原因码，这里翻成人话。
    const batchReasonText = (reason) => ({
      device_unreachable: "SNMP 与 SSH 都进不去，未登记",
      probe_failed: "探测失败，未登记",
      already_registered: "已在台账里，跳过",
      probe_disabled: "主动探测已关闭（SNMP_PROBE_ENABLED=0），未探测即登记",
      ip_address: "这个 IP 已经在台账里了",
      snmp_profile_id: "SNMP 档案不可用",
      ssh_profile_id: "SSH 档案不可用",
    })[reason] || ("未登记：" + (reason || "原因未给出"))

    // 单次上限。**与后端 netpulse/iprange.py 的 SCAN_LIMIT 保持一致**，
    // 改了后端记得改这里——两边不一致的话，用户会先在这里看到「超了」却不知道
    // 真正的界在哪，或者反过来提交后才吃一个「请求失败」。
    const BATCH_LIMIT = 128;

    // 单次请求愿意挂多久（秒）。**这是分段的真正依据，不是 BATCH_LIMIT。**
    //
    // 后端单台预算是 **60 秒**（mac_probe.BATCH_PROBE_BUDGET）——**2026-10-15 N4 真机实测**
    // （现场 /24 共 254 个地址、带 SSH 档案，test/2026-10-15-onboard-batch-timing/）：
    //   不通的地址中位 **43.532 秒**（最大 44.413，≤ 预算）；
    //   真设备中位 0.4 秒，**只能走 CLI 的 3 台 16.5~24.3 秒**。
    // 预算给小了，批量登记就会把那些设备全判成「进不去」，
    // **而同一台单独登记却完全正常**——两条路径给出相反的结论。
    // （原注释引的「CLI 走完整判据 18.4 秒」是 10-13 已被 V7 §18 证伪的误标样本
    //  ——那批其实是 56813 子树的 SNMP，0.4~0.7 秒；已换成上列实测。）
    //
    // 每段放多少个：公式 floor(BATCH_SECONDS × WORKERS ÷ PER_ADDRESS)。
    // **2026-10-16 拍板选 B：BATCH_SECONDS 45 → 60**（`BATCH_PER_ADDRESS` 保持 60 不动）。
    // 张力的根子是「单台预算(60) > 段预算(45)」：段内地址数 ≤ 工人数(4) 时它们全并行，
    // 段墙钟上界 = 单台预算 60 > 45，公式给的 45 秒保证在 chunk ≤ workers 时恰好失效
    // （N4 实测 85 段没炸只因操作系统约 21 秒就收掉 TCP，最紧余量 0.587 秒）。
    // 改后 chunk = floor(60×4÷60) = 4 = workers，段墙钟上界 = 单台预算 60 = 段预算，
    // **保证在任意网络形态下都成立**。弃选记录：A（PER_ADDRESS 降 45）会让前端假设
    // 低于后端实际预算 60、保证照样破，且实测最坏 44.413 距 45 只剩 0.587 秒；
    // C（压并发）在单台预算 60 > 45 下无法给出 45 保证；D（SSH 连接超时封顶 15 秒）
    // 是差值反推非直接测量、且要真机复测确认不伤 CLI 级设备，窗口已关闭。
    // 全 /24 85 段的实测样本（段墙钟中位 43.568、最大 44.413）是 45 口径下采的，
    // 引用时注明口径。详见 V7 §18 N4 实测段。
    // 宁可多发几次请求，也不要让一次请求挂太久被网关掐断。
    const BATCH_SECONDS = 60;
    const BATCH_PER_ADDRESS = 60;
    const BATCH_WORKERS = 4;
    // 每段最多多少个地址：时间预算算出来的，再被 BATCH_LIMIT 兜住。
    const BATCH_CHUNK = Math.min(
      BATCH_LIMIT,
      Math.max(1, Math.floor((BATCH_SECONDS * BATCH_WORKERS) / BATCH_PER_ADDRESS))
    );

    // 本地按常见写法估一下地址数。**输入时就更新，不做成按钮**——
    // 做成「只看地址数」那种被动按钮，等于没人按，用户会一路点到提交才吃后端的拒绝。
    // 这里的估算只管提示；**真正的拒绝在后端**（iprange.SCAN_LIMIT），本地估错不会放过 256 个地址。
    function previewBatchRange() {
      const text = (batchForm.value.ip_range || "").trim()
      if (!text) {
        batchForm.value.parsed = null
        return
      }
      const segments = text.split(/[,，、;；\s]+/).filter(Boolean)
      let total = 0
      for (const segment of segments) {
        if (segment.includes("-")) {
          const [head, tail] = segment.split("-").map((s) => s.trim())
          const a = ipToInt(head), b = ipToInt(tail)
          total += (a === null || b === null) ? 0 : Math.abs(b - a) + 1
        } else if (segment.includes("/")) {
          const bits = Number(segment.split("/")[1])
          total += Number.isFinite(bits) && bits >= 0 && bits <= 32 ? 2 ** (32 - bits) : 0
        } else {
          total += ipToInt(segment) === null ? 0 : 1
        }
      }
      batchForm.value.parsed = total
    }

    // 超限时把按钮禁掉，并在旁边直接说清超了多少、该怎么拆。
    // **不自动替他拆**——拆成几段、每段哪几个地址，是运维的决定：
    // 机房按 vlan 分、按机柜分还是按堆叠分，只有他知道。
    const batchTooLarge = computed(() => {
      const n = batchForm.value.parsed
      return n != null && n > BATCH_LIMIT
    })

    // 拆法建议。把网段按位对半分，够直白也不越权。
    const batchSplitHint = computed(() => {
      const text = (batchForm.value.ip_range || "").trim()
      const n = batchForm.value.parsed
      if (!batchTooLarge.value || !text) return ""
      const parts = []
      for (const segment of text.split(/[,，、;；\s]+/).filter(Boolean)) {
        const slash = segment.indexOf("/")
        if (slash < 0) { parts.push(segment); continue }
        const base = segment.slice(0, slash)
        const bits = Number(segment.slice(slash + 1))
        if (!Number.isFinite(bits) || bits >= 31) { parts.push(segment); continue }
        const half = bits + 1
        parts.push(base + "/" + half)
        // 192.127.241.0/24 -> 192.127.241.128/24 与 192.127.242.0/24
        const octets = base.split(".")
        const third = Number(octets[2])
        if (octets.length === 4 && Number.isFinite(third) && third < 255) {
          octets[2] = String(third + 1)
          parts.push(octets.join(".") + "/" + half)
        }
      }
      return parts.length > 1 ? "可以拆成：" + parts.join(" + ") : ""
    })

    // 把一段范围拆成若干个**单次挂不久**的请求，自动替用户拆。
    //
    // 为什么要拆而不是把上限抬到 256：一个 `/24` 即使用后端的快路径
    // （单台 8 秒上限、实测不通地址 2.5 秒）也要 256×2.5÷4 ≈ **2.7 分钟**。
    // **单个 HTTP 请求挂那么久必然被浏览器、代理或 uvicorn 掐断**，
    // 而那种超时在界面上只是一句笼统的「请求失败」——服务端其实跑完了，
    // 结论也在，只是没送回来。**抬上限等于把一个能说清楚的问题
    // 换成一个说不清的**（上界按时间算，见 BATCH_SECONDS）。
    //
    // 拆成多段之后还有个额外好处：中途失败只影响已经发出去的那几段，
    // 已登记的结果不会随一次超时一起丢掉。
    //
    // 这里只做**地址层面的机械切分**：把范围展开成点，再按每段容量切成若干段，
    // 每段写成 `a.b.c.d-e.f.g.h` 的闭区间。写成语义化网段（比如 /25）没意义——
    // 后端要的是地址清单，运维要的是结果。
    //
    // **但只有「本来就连续」的一段才能写成闭区间。** 早先这里是无条件写
    // `首-尾`，把用户写的逗号单点列表也合成了区间，后果有两个方向：
    //
    // ① **跨网段**：用户写 `10.51.6.62,192.127.8.2`（2 个地址），
    //    前端发出 `10.51.6.62-192.127.8.2`，后端按区间一算就是
    //    **3058434501 个地址**并整单拒绝。报错里那个数字大得离谱，
    //    而用户明明只写了两个地址——**这个错误信息指向的地方和真正的原因
    //    差了十万八千里**，不查前端就会一直去怀疑自己是不是写错了网段。
    // ② **同网段**：更坏，**它不报错**。用户写 `10.1.1.5,10.1.1.9`，
    //    前端发出 `10.1.1.5-10.1.1.9`，后端老老实实探了 5 个地址。
    //    多出来那 3 个地址若真有设备，**会被登记进台账**——
    //    一次用户没要求的写操作，而且结果表里看不出哪些是用户点名的。
    //
    // ③ **混写**：CIDR 与单点混写时更隐蔽——`10.1.1.0/29,10.1.1.20`
    //    展开成 9 个点，最后一个点与前一个不相邻，早先的写法照样合成一个大区间。
    //
    // 改成「按连续段分组，组间用逗号连」：语义与用户写的完全一致，
    // 常见的邻近地址仍然压成一条区间（`10.1.1.5,10.1.1.6,10.1.1.9` →
    // `10.1.1.5-10.1.1.6,10.1.1.9`），不连续的部分不会被摊成区间。
    function splitRangeIntoBatches(text, limit) {
      const points = []
      for (const segment of text.split(/[,，、;；\s]+/).filter(Boolean)) {
        if (segment.includes("-")) {
          const [head, tail] = segment.split("-").map((s) => s.trim())
          const a = ipToInt(head), b = ipToInt(tail)
          if (a === null || b === null) continue
          const lo = Math.min(a, b), hi = Math.max(a, b)
          // 上限护栏：别让一个 /8 在浏览器里展开成一千多万个数把标签页卡死。
          if (hi - lo + 1 > 4096) return null
          for (let v = lo; v <= hi; v++) points.push(v)
        } else if (segment.includes("/")) {
          const base = segment.slice(0, segment.indexOf("/"))
          const bits = Number(segment.slice(segment.indexOf("/") + 1))
          if (!Number.isFinite(bits) || bits < 0 || bits > 32) continue
          const baseInt = ipToInt(base)
          if (baseInt === null) continue
          const size = 2 ** (32 - bits)
          if (size > 4096) return null
          for (let i = 0; i < size; i++) points.push(baseInt + i)
        } else {
          const v = ipToInt(segment)
          if (v !== null) points.push(v)
        }
      }
      const unique = [...new Set(points)].sort((x, y) => x - y)
      if (!unique.length) return null
      const batches = []
      for (let i = 0; i < unique.length; i += limit) {
        batches.push(chunkToIpText(unique.slice(i, i + limit)))
      }
      return batches
    }

    // 一段（已排序、已去重）地址 -> 提交给后端的写法。
    // **连续的点压成闭区间，不连续的点用逗号原样列出**——理由见上面的注释。
    // 后端 `iprange._split` 按逗号切分，逗号列表本来就是它支持的三种写法之一
    // （V7 §4.3.6），所以这里不需要后端改任何东西。
    function chunkToIpText(chunk) {
      const runs = []
      let start = chunk[0]
      let prev = chunk[0]
      for (let i = 1; i < chunk.length; i++) {
        if (chunk[i] === prev + 1) {
          prev = chunk[i]
          continue
        }
        runs.push([start, prev])
        start = chunk[i]
        prev = chunk[i]
      }
      runs.push([start, prev])
      return runs
        .map(([a, b]) => (a === b ? intToIp(a) : intToIp(a) + "-" + intToIp(b)))
        .join(",")
    }

    function intToIp(value) {
      return [24, 16, 8, 0].map((shift) => (value >>> shift) & 255).join(".")
    }

    // 要拆成几次提交。给界面显示用，免得用户在「256 个地址」和「一次上限 128」
    // 之间自己算一遍才知道要跑几轮。
    const batchBatchCount = computed(() => {
      const n = batchForm.value.parsed
      if (!n) return 1
      return Math.ceil(n / BATCH_CHUNK)
    })

    function ipToInt(text) {
      const parts = String(text || "").split(".")
      if (parts.length !== 4) return null
      let value = 0
      for (const part of parts) {
        if (!/^\d{1,3}$/.test(part)) return null
        const n = Number(part)
        if (n > 255) return null
        value = value * 256 + n
      }
      return value
    }

    async function batchRegister() {
      error.value = ""
      notice.value = ""
      batchResult.value = { total: 0, registered: 0, skipped: 0, failed: 0, results: [] }
      batchNotice.value = ""
      if (!batchForm.value.ip_range) {
        error.value = "先填 IP 范围"
        return
      }
      if (!batchForm.value.snmp_profile_id) {
        error.value = "SNMP 档案必选，它是唯一的采集主路径"
        return
      }
      // 无论多少地址都**按时间预算分段**，而不是只在超过 BATCH_LIMIT 时才拆。
      // 理由见 BATCH_SECONDS：128 台已经要 80 秒，比 nginx 默认超时还长。
      // 之前只在超限时拆，是把「地址数」当成了约束，而真正的约束是**挂多久**。
      previewBatchRange()
      const batches = splitRangeIntoBatches(batchForm.value.ip_range, BATCH_CHUNK)
      if (!batches) {
        error.value = "这一段地址太多，本地拆不开（单段上限 4096 个）。请按机柜或 VLAN 分次填。"
        return
      }
      // 表单收进对话框之后，进度条在对话框外面——不关掉对话框，
      // 页面上的进度条根本看不见，而这趟要跑好几分钟。
      registerVisible.value = false
      busy.value = true
      progress.value = { text: "批量登记 · 正在提交第 1 / " + batches.length + " 段", cur: 0, total: batches.length }
      // 跨请求累计，**不要**每次请求都把 batchResult 清空——清掉的话前几段的
      // 结果就没了，用户看到的是「最后一段的样子」，会以为前几段没跑过。
      const merged = { total: 0, registered: 0, skipped: 0, failed: 0, results: [] }
      // 2026-11-05 B4（M-01）：`i` 声明在 for 里，catch 块根本看不到它——
      // 中途失败时这里读 `i` 直接 ReferenceError，既看不到已完成段数，
      // error.value 又被盖掉。改用循环外的 done 计数。
      let done = 0
      try {
        for (let i = 0; i < batches.length; i++) {
          const body = {
            ip_range: batches[i],
            vendor: "huawei",
            snmp_profile_id: batchForm.value.snmp_profile_id,
          }
          if (batchForm.value.ssh_profile_id) body.ssh_profile_id = batchForm.value.ssh_profile_id
          progress.value = {
            text: "批量登记 · 正在提交第 " + (i + 1) + " / " + batches.length + " 段（" + batches[i] + "）"
              + " · 已登记 " + merged.registered + " · 跳过 " + merged.skipped + " · 未登记 " + merged.failed,
            cur: i + 1,
            total: batches.length,
          }
          const res = await api("/api/v1/switches/batch", { method: "POST", body: JSON.stringify(body) })
          merged.total += res.data.total
          merged.registered += res.data.registered
          merged.skipped += res.data.skipped
          merged.failed += res.data.failed
          merged.results = merged.results.concat(res.data.results)
          batchResult.value = { ...merged }
          done = i + 1
        }
        await refresh()
        // 三条数字各说各的。合成一句「登记失败」会让人以为整段都没成，
        // 而实际上是「大部分成了、几个没成」——这两种情况的处置完全不同。
        // 这句话交给台账下方那一行摘要常驻，不留在顶部的进度条里：
        // 进度条是「现在正在干什么」，结论是「干成了什么」，两件事分开。
      } catch (exc) {
        error.value = exc.message
        // 已经跑完的那几段要留结果，不能因为最后一段失败就显示成「什么都没登记」
        if (merged.total) {
          batchResult.value = { ...merged }
          batchNotice.value = "已完成 " + done + " / " + batches.length + " 段：登记 "
            + merged.registered + "，已存在跳过 " + merged.skipped + "，未登记 "
            + merged.failed + "。剩下的段没跑，重试会跳过已登记的。"
        }
      } finally {
        busy.value = false
        // **过程状态跑完就撤。** 留着的话，过一会儿页面上那行字说的是哪一次
        // 操作已经没人记得了，而它还占着台账上方的位置。
        progress.value = null
        scheduleMeasure()
      }
    }

    function openRetire(row) {
      retire.value = { open: true, id: row.id, reason: "" }
    }

    const probeSourceText = (value) =>
      ({
        unknown: "未探测",
        snmp: "SNMP 标准表（Q-BRIDGE）",
        snmp_l2mam: "SNMP 私有 MIB（hwdbDynFdbTable）",
        cli: "CLI（display mac-address）",
      })[value] || String(value || "未探测")

    // 服务端统一回 UTC 的 ISO 串（带 Z）。直接印出来是 "2026-10-12T09:12:07Z"，
    // 运维看不懂也不好看。这里转成本地时区的「MM-DD HH:mm:ss」，
    // 只到分钟——探测时间是排查依据，秒级没有意义。
    // null / undefined / 空串一律回 '—'，不要显示 "Invalid Date"。
    const fmtTime = (value) => {
      if (!value) return "—"
      const d = new Date(value)
      if (Number.isNaN(d.getTime())) return "—"
      const p = (n) => String(n).padStart(2, "0")
      return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
    }

    // ---- 白名单 IP 列的悬浮提示（2026-10-26）----
    // 提示里说的是**这个 IP 从哪来、什么时候看到的**，取值来自后端
    // `list_whitelists` 一并返回的 `ip_source` / `ip_observed_at`。
    //
    // 为什么要给这层提示：**IP 的可信度不是均质的**。`snmp` 表示 ARP 就采自
    // 这台终端所在的那台交换机，最硬；`l3_reverse` 表示这个 IP 是从别的三层
    // 交换机 ARP 里反查来的（终端在 A 交换机、网关在 B 交换机时只能这么查），
    // 地址可能已经漂给了别人。看到对不上的 IP 时，这是判断「该不该信」的第一条
    // 线索。**放悬浮而不单开一列**：绝大多数行不需要看它，多一列只是挤。
    const ipSourceText = { snmp: "同台交换机 ARP", l3_reverse: "跨交换机 ARP 反查" }
    function ipHint(row) {
      if (!row || !row.ip_address) return ""
      const parts = []
      if (ipSourceText[row.ip_source]) parts.push("来源：" + ipSourceText[row.ip_source])
      if (row.ip_observed_at) parts.push("观测于 " + fmtTime(row.ip_observed_at))
      return parts.join(" · ")
    }

    // ---- 白名单授权 VLAN / 当前 VLAN（2026-11-19）----
    // **两列是两件事**：当前 VLAN 来自 `switch_ports.access_vlan` + 该台
    // `switches.last_backup_time`，只在配置备份刷新；授权 VLAN 是白名单上的
    // 静态属性，隔离 VLAN 恢复时以它为目标。当前值证据超龄必须标出来，
    // 否则「这台现在在 321」会被当成刚核过。
    const vlanSourceText = { manual: "人工设置", observed: "初始化观测", observed_stale: "初始化观测（当时已陈旧）" }
    const whiteVlanCategoryLabel = (key) => {
      const hit = whiteVlanCategories.find((item) => item.key === key)
      return hit ? hit.label : (key || "—")
    }
    const whiteVlanSourceLabel = (key) => (key ? (vlanSourceText[key] || key) : "—")
    function whiteVlanHint(row) {
      if (!row || row.authorized_vlan == null) return "没有授权 VLAN；隔离后不会自动恢复"
      const parts = ["来源：" + (vlanSourceText[row.vlan_source] || row.vlan_source || "未标注")]
      if (row.vlan_initialized_at) parts.push("写入于 " + fmtTime(row.vlan_initialized_at))
      if (row.vlan_observed_at) parts.push("配置证据 " + fmtTime(row.vlan_observed_at))
      return parts.join(" · ")
    }
    function whiteCurrentVlanText(row) {
      if (!row || row.current_vlan == null) return "—"
      if (!row.current_vlan_known) return String(row.current_vlan) + "（无证据）"
      return String(row.current_vlan) + (row.current_vlan_stale ? "（证据超龄）" : "")
    }
    function whiteCurrentVlanHint(row) {
      if (!row || !row.current_vlan_known) return "没有可用的当前位置 VLAN（缺位置、端口行或配置证据）"
      const parts = ["来自该台最近一次配置备份"]
      if (row.current_vlan_observed_at) parts.push("证据于 " + fmtTime(row.current_vlan_observed_at))
      if (row.current_vlan_stale) parts.push("已超过 7 天，建议先备份再判断")
      return parts.join(" · ")
    }
    const whiteVlanPreviewPath = () =>
      "/api/v1/whitelists/vlan-init/preview" + (whiteVlanRefresh.value ? "?refresh_observed=1" : "")
    async function loadWhiteVlanPreview() {
      whiteVlanPreview.value = (await api(whiteVlanPreviewPath())).data
    }
    async function openWhiteVlanPreview() {
      error.value = ""
      // 每次打开都退回「不刷新」：上一轮勾过的选项若被静默带进这一次，
      // 用户会在没注意的情况下同意覆盖已有观测值。要刷新就再勾一次。
      whiteVlanRefresh.value = false
      whiteVlanPreviewLoading.value = true
      try {
        await loadWhiteVlanPreview()
        whiteVlanPreviewVisible.value = true
      } catch (exc) {
        error.value = exc.message
      } finally {
        whiteVlanPreviewLoading.value = false
      }
    }
    // 勾选「刷新已有观测值」要立刻重算计划。不重算的话，用户看到的
    // 「计划写入 N 条」还是按旧参数算的，而落库会按新参数覆盖更多行——
    // 数字与实际动作对不上，正是这个弹窗最不该出的错。
    watch(whiteVlanRefresh, async () => {
      if (!whiteVlanPreviewVisible.value) return
      whiteVlanPreviewLoading.value = true
      try {
        await loadWhiteVlanPreview()
      } catch (exc) {
        error.value = exc.message
      } finally {
        whiteVlanPreviewLoading.value = false
      }
    })
    async function applyWhiteVlan() {
      error.value = ""
      const plan = whiteVlanPreview.value
      if (!plan || !plan.writes) return
      const prompt = "把 " + plan.writes + " 条白名单的当前位置 VLAN 写为授权 VLAN？\n"
        + "人工设置的值不会被覆盖"
        + (whiteVlanRefresh.value ? "；已存在的观测值会被刷新。" : "；已存在的观测值不会被重写。")
      if (!window.confirm(prompt)) return
      whiteVlanApplyLoading.value = true
      try {
        const res = await api("/api/v1/whitelists/vlan-init/apply", {
          method: "POST",
          body: JSON.stringify({ confirm: true, refresh_observed: whiteVlanRefresh.value }),
        })
        notice.value = "授权 VLAN 已落库 " + ((res.data && res.data.written) || 0) + " 条。"
        await loadWhiteVlanPreview()
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        whiteVlanApplyLoading.value = false
      }
    }

    // 探测结论的时效。**超过这个天数就标黄提示该重探**——
    // V7 §十八 明写「固件升级后不会自动重探」，一台设备升级到支持 SNMP 的固件后，
    // mac_source 不会自己翻转，仍会走 CLI。时间是唯一能看出「该重探了」的线索，
    // 之前塞在 MAC 来源格子里看不清，等于白占位置。
    const PROBE_STALE_DAYS = 30;

    const probeAge = (row) => {
      if (!row.mac_source || row.mac_source === "unknown") {
        return { short: "未探测", stale: false, tip: "" };
      }
      const t = Date.parse(row.mac_source_checked_at || "");
      if (Number.isNaN(t)) {
        // 有结论却没有时间戳不该发生（见 §4.3.1「没有结论就没有时间戳」的镜像）。
        // 真出现了就说实话，不要显示成「刚探测过」。
        return { short: "无记录", stale: true, tip: "这条结论没有探测时间记录，建议重新探测一次" };
      }
      const days = Math.floor((Date.now() - t) / 86400000);
      const d = new Date(t);
      const p = (n) => String(n).padStart(2, "0");
      const short = `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
      if (days < PROBE_STALE_DAYS) {
        return { short, stale: false, tip: `探测于 ${days} 天前` };
      }
      return {
        short,
        stale: true,
        tip: `探测于 ${days} 天前，超过 ${PROBE_STALE_DAYS} 天。`
          + `固件升级后不会自动重探，这台可能已经换了一条采集路径——请重新探测。`,
      };
    };

    // 上次采集时间。周期采集默认关，空值要写明原因，不能写成「—」。
    function collectStale(value) {
      if (!value) return false
      const t = Date.parse(value)
      if (Number.isNaN(t)) return false
      return Date.now() - t > 120000
    }

    const eventLabels = {
      unauthorized: "未授权",
      mac_flap: "MAC 漂移",
      offline: "离线",
      enforce_held: "已判定、未投递",
      ip_mac_conflict: "IP 冲突",
      binding_violation: "绑定端口不符",
      collect_stale: "采集过期",
      // 2026-11-25 P1：与「采集过期」互补——stale 要等停摆阈值才亮，
      // 这一条第一次失败就写，`detail` 里有 terminal / reason / 连续失败轮数。
      collect_failed: "采集失败",
      fp_suppress: "连续误判抑制",
      // 2026-11-24：这两种**从来没有位置**（`settlement` 的 `place is None` 分支），
      // 不是「漏记」。单独成档，不跟「未授权」混在一起显示成一堆「—」。
      // 汉字里的原因不猜：`uplink_only` = 只在本机非终端口上看到；`multi_port_same_switch`
      // = 同一台交换机上多个终端口同时出现，无法二选一。
      uplink_only: "未定位（仅上联可见）",
      multi_port_same_switch: "未定位（同台多端口）",
      // 2026-11-24（字段链路 P3）：下发与隔离看护两条链的 12 种事件，
      // 之前只有原始英文串——主链动作在告警页既看不见也筛不出。
      // 文案对齐后端 detail 原文；**不写死原因码**（enforce_skipped 的 reason
      // 有 host_lock_renew_failed 等多种），归因留给「详情」列。
      enforce_dry_run: "预演（未下发）",
      enforce_sent: "已下发阻断",
      enforce_failed: "下发失败",
      enforce_skipped: "本轮跳过（原因见详情）",
      isolate_applied: "已隔离",
      isolate_keep: "保持隔离",
      isolate_manual_wait: "隔离转人工",
      isolate_restore: "已解除隔离",
      isolate_restore_held: "待解除（未下发）",
      isolate_escalate_held: "待升级关断（未下发）",
      isolate_restore_failed: "解除失败",
      isolate_escalate_shutdown: "已升级关断",
    }
    function eventLabel(value) {
      return eventLabels[value] || value || ""
    }
    // 「未能定位」的成因文案（2026-11-24）。位置列原本一律印「—」，而这一档的
    // 「—」不是缺数据，是**物理上没有接入端口**。两者混在一起，运维会以为采集坏了。
    // 判据只看 `detail`（= settlement/判定层写的 reason），**不从 `switch_id` 反推**。
    function unlocatedHint(row) {
      if (!row || row.switch_id) return ""
      if (row.detail === "uplink_only") return "仅上联可见"
      if (row.detail === "multi_port_same_switch") return "同台多端口"
      return ""
    }
    // 「详情」列的可读化（2026-11-24）。`detail` 平时是自由文本（命令串、block_record id），
    // 只有这两个成因码是**纯英文枚举值**，直接印出来对运维没有意义。**只做等值映射**：
    // 不做包含匹配，也不猜其它原因码的语义——`enforce_skipped` 的 reason 有
    // `host_lock_renew_failed` 等多种，翻译它等于替归因。
    const detailLabels = {
      uplink_only: "仅在本机非终端口可见，没有接入端口",
      multi_port_same_switch: "同台交换机上多个终端口同时出现，无法定为单一端口",
    }
    function eventDetail(row) {
      const raw = row && row.detail
      if (!raw) return ""
      return detailLabels[raw] || raw
    }

    // 级别与端口角色：两列一直是英文裸值（`warning` / `uplink`），
    // 与「类型」列翻中文的口径不一致。取值集合见 services 的
    // `PORT_ROLES` 与 detection_events.severity 的写入点。
    const severityLabels = { info: "提示", warning: "警告", critical: "严重" }
    function severityLabel(value) {
      return severityLabels[value] || value || ""
    }
    const portRoleLabels = {
      user: "接入", uplink: "上联", downlink: "下联", trusted: "可信",
      phone: "话机", ap: "无线 AP", management: "管理", unknown: "未知",
    }
    function portRoleLabel(value) {
      return portRoleLabels[value] || value || ""
    }

    function fmtCollect(value) {
      if (!value) return "未采集（周期采集默认关闭）";
      const t = Date.parse(value);
      if (Number.isNaN(t)) return "未采集（周期采集默认关闭）";
      const d = new Date(t);
      const p = (n) => String(n).padStart(2, "0");
      return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
    }

    // 服务端给的是内部原因码，界面上翻成人话。
    const probeReasonText = (reason) => {
      const table = {
        snmp_collect_disabled: "SNMP 采集未开启（一期默认关闭）",
        probe_disabled: "主动探测已关闭（SNMP_PROBE_ENABLED=0）",
        collection_not_ready: "这台还没准备好采集路径，本次没有连设备",
        // 批量重探新增：这一台不是「探不通」，是压根不该探（不存在 / 已停用 / 非华为）。
        // 与单台接口的 404 同一原因码，界面上两种情况处置一致，所以共用一个说法。
        switch: "不在册、已停用或不是华为设备，本次没有探测",
      };
      if (table[reason]) return table[reason];
      if (!reason) return "原因未给出";
      return String(reason).startsWith("§") ? String(reason) : "原因：" + reason;
    }

    async function loadFreshness() {
      // 这条挂了不该让整页报错：横幅是辅助信息，缺了顶多看不见告警，
      // 不该把台账、事件这些主内容一起拖黑。
      try {
        freshness.value = (await api("/api/v1/collect/freshness")).data || {};
      } catch (exc) {
        freshness.value = {};
      }
    }

    // 离线恢复卡的复制。**优先用 execCommand 兜底**：这套界面通常跑在
    // http://内网IP 上，而 `navigator.clipboard` 只在安全上下文（https / localhost）可用——
    // 恰恰是最需要这张卡的内网场景拿不到它。
    async function copyRecovery(row) {
      const text = row && row.recovery ? row.recovery.text : "";
      if (!text) {
        ElementPlus.ElMessage.warning("这条记录没有可复制的恢复命令");
        return;
      }
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(text);
        } else {
          const area = document.createElement("textarea");
          area.value = text;
          area.style.position = "fixed";
          area.style.opacity = "0";
          document.body.appendChild(area);
          area.select();
          document.execCommand("copy");
          document.body.removeChild(area);
        }
        ElementPlus.ElMessage.success("恢复命令已复制");
      } catch (exc) {
        ElementPlus.ElMessage.error("复制失败，请手动选中命令文本");
      }
    }

    async function probeMacSource(row) {
      error.value = ""
      notice.value = ""
      busy.value = true
      try {
        const res = await api("/api/v1/switches/" + row.id + "/probe-mac-source", { method: "POST" })
        const d = res.data
        if (!d.probed) {
          notice.value = "未做探测：" + probeReasonText(d.reason)
        } else {
          // 型号与 MAC 来源是两件独立的事，各报各的。两条都没变就说都没变，
          // 不要只报其中一条——那会让人以为另一条已经查过了。
          const parts = []
          if (d.changed) {
            parts.push("MAC 来源已从「" + probeSourceText(row.mac_source) + "」改为「" + probeSourceText(d.mac_source) + "」")
          } else {
            parts.push("MAC 来源未变，仍是「" + probeSourceText(d.mac_source) + "」")
          }
          if (d.model_changed) {
            parts.push("型号已补全为「" + d.model + "」" + (d.firmware ? "（固件 " + d.firmware + "）" : ""))
          } else if (d.model) {
            parts.push("型号未变，仍是「" + d.model + "」")
          } else {
            parts.push("这台设备没报出型号，保持原值")
          }
          // 序列号与固件同纪律：读不到不覆盖。三种结果分开报，
          // 否则「没读到」和「没变」在界面上长得一模一样。
          if (d.serial_changed) {
            parts.push("序列号已记为「" + d.serial_number + "」")
          } else if (d.serial_number) {
            parts.push("序列号未变，仍是「" + d.serial_number + "」")
          } else {
            parts.push("这台没读出序列号（不提供 ENTITY-MIB 或子树不响应），保持留空")
          }
          // 名称只在还是 IP 兜底值时才会被接管，人工填的不会被设备名顶掉。
          // 不报这一条，看的人会以为「探测不会动名称」。
          if (d.name_changed) {
            parts.push("名称已取自设备 sysName：" + d.name
              + (d.name_truncated ? "（过长已截断）" : ""))
          } else if (d.sys_name) {
            parts.push("名称未变，仍是「" + d.name + "」（设备自报 " + d.sys_name + "，人工填过的不动）")
          }
          notice.value = parts.join("；")
        }
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    // ---- 批量重探（POST /switches/batch-probe）----

    // 单批台数上限。**与后端 services.BATCH_REPROBE_LIMIT 同值**，改了后端记得改这里。
    const PROBE_BATCH_LIMIT = 64;

    // 单次请求愿意挂多久（秒）。**分段依据是时间，不是台数**，理由同 BATCH_SECONDS：
    // 一个 HTTP 请求挂太久必然被浏览器、代理或网关掐断，而那种超时在界面上
    // 只是笼统的「请求失败」——服务端其实跑完了，结论也在，只是没送回来。
    // **2026-10-16 拍板选 B 的同原则一并修**：原值 45 < 单台预算 75，与批量登记
    // 原先的张力同型（chunk=2 < workers=4，段墙钟上界 = 单台预算 75 > 45）。
    // 改后 chunk = floor(75×4÷75) = 4 = workers，段墙钟上界 = 75 = 段预算，保证成立。
    const PROBE_BATCH_SECONDS = 75;
    // 单台最坏预算，**必须与后端 services.BATCH_REPROBE_BUDGET 同值**。
    // 那边给 75 秒：不通设备实测最坏 40.3 秒，走 CLI 的老设备要占掉全部三级；
    // 预算给小了会把「本来探得到」判成不可达，
    // **而这里是写操作，判错会覆盖掉库里已有的正确结论**。
    const PROBE_BATCH_PER_SWITCH = 75;
    // 与后端 services.BATCH_PROBE_WORKERS 同值。
    const PROBE_BATCH_WORKERS = 4;
    const PROBE_BATCH_CHUNK = Math.min(
      PROBE_BATCH_LIMIT,
      Math.max(1, Math.floor((PROBE_BATCH_SECONDS * PROBE_BATCH_WORKERS) / PROBE_BATCH_PER_SWITCH))
    );

    const probeBatchBatchCount = computed(() => {
      const n = selectedSwitches.value.length;
      return n ? Math.ceil(n / PROBE_BATCH_CHUNK) : 0;
    });

    // 停用的设备不许选。**与行内「重新探测」按钮的 v-if="row.is_active" 同一口径**——
    // 能勾选却点不动，是白让人以为选上了。
    function switchSelectable(row) {
      return !!row.is_active;
    }

    function onSwitchSelectionChange(rows) {
      selectedSwitches.value = rows || [];
    }

    function clearSwitchSelection() {
      selectedSwitches.value = [];
      const table = switchTableRef.value;
      if (table && typeof table.clearSelection === "function") table.clearSelection();
    }

    async function batchProbe() {
      error.value = "";
      notice.value = "";
      probeBatchNotice.value = "";
      const ids = selectedSwitches.value.map((row) => row.id);
      if (!ids.length) {
        error.value = "先勾选要探测的交换机";
        return;
      }
      // 确认框要说清两件事：**会真的连设备**，以及**会写回台账**。
      // 批量登记那边的经验是同样的——不确认就点，误触的代价是真打一轮设备。
      if (!window.confirm(
        "对选中的 " + ids.length + " 台重新探测？\n\n"
        + "会真的连设备读一次 sysDescr 与 FDB 表，把 MAC 来源、型号、固件版本写回台账。\n"
        + "一台不通不影响其余，它仍然留在台账里，结论保持原样。"
      )) return;

      probeBatchRunning.value = true;
      // 跨批次累计，**不要**每批都清空——清掉的话界面上只剩最后一批的样子，
      // 会让人以为前面的批次根本没跑过。
      const merged = { total: 0, probed: 0, unchanged: 0, failed: 0, firmware_filled: 0, serial_filled: 0, results: [] };
      // 2026-11-05 B4（M-01b）：catch 里原来拼的是 `probeBatchBatchCount`（computed
      // ref），字符串拼接会印出 "[object Object]"，而且它是「计划总批数」
      // 不是「已完成批数」。改用循环外的 done 计数。
      let done = 0;
      const batches = [];
      for (let i = 0; i < ids.length; i += PROBE_BATCH_CHUNK) {
        batches.push(ids.slice(i, i + PROBE_BATCH_CHUNK));
      }
      // 展开着的明细先收起来：新一批的结果会和上一次的混在同一张表里，
      // 两批的「结果」列混排之后没人分得清哪一行是哪一次探的。
      detailOpen.value = false;
      progress.value = {
        text: "批量探测 · 正在探测第 1 / " + batches.length + " 批（共 " + ids.length + " 台）",
        cur: 0,
        total: batches.length,
      };
      try {
        for (let i = 0; i < batches.length; i++) {
          progress.value = {
            text: "批量探测 · 正在探测第 " + (i + 1) + " / " + batches.length + " 批（本批 "
              + batches[i].length + " 台）· 探测成功 " + merged.probed + " · 失败 " + merged.failed,
            cur: i + 1,
            total: batches.length,
          };
          const res = await api("/api/v1/switches/batch-probe", {
            method: "POST",
            body: JSON.stringify({ switch_ids: batches[i] }),
          });
          const d = res.data;
          merged.total += d.total;
          merged.probed += d.probed;
          merged.unchanged += d.unchanged;
          merged.failed += d.failed;
          merged.firmware_filled += d.firmware_filled;
          // serial_filled 是 2026-10-22 后端才加的字段。后端还没重启时它是 undefined，
          // 直接累加会变成 NaN——那会把整条摘要行打掉。
          merged.serial_filled += d.serial_filled || 0;
          merged.results = merged.results.concat(d.results || []);
          probeBatchResult.value = { ...merged };
          done = i + 1;
        }
        // 三条数字各说各的。合成一句「探测完成」会掩盖「大部分通了、几台没通」。
        probeBatchNotice.value = "探测成功 " + merged.probed + " / " + merged.total
          + "，其中 " + merged.unchanged + " 台各项都没变；"
          + "未探测 " + (merged.total - merged.probed - merged.failed)
          + "，失败 " + merged.failed
          + "。本次补上固件版本 " + merged.firmware_filled + " 台，"
          + "补上序列号 " + merged.serial_filled + " 台。";
        await refresh();
        clearSwitchSelection();
      } catch (exc) {
        error.value = exc.message;
        // 已经跑完的那几批要留结果，不能因为最后一批失败就显示成「什么都没跑」
        if (merged.total) {
          probeBatchResult.value = { ...merged };
          probeBatchNotice.value = "已完成 " + done + " / " + batches.length + " 批：探测成功 "
            + merged.probed + "，失败 " + merged.failed
            + "，补上固件 " + merged.firmware_filled
            + "，补上序列号 " + merged.serial_filled
            + "。剩下的批次没跑，再点一次只会重探还没跑过的那几台。";
        }
      } finally {
        probeBatchRunning.value = false;
        notice.value = "";
        // 与批量登记同一条：过程状态跑完就撤，结论交给摘要行。
        progress.value = null;
        scheduleMeasure();
      }
    }

    // ---- 改档案（PUT /credential-profiles/{id}）----

    // 密钥类字段用 has_* 布尔渲染成占位提示。接口永不回显明文或密文，
    // 所以只能「留空即不改」，不能先看再决定。V7 §7.6.2
    function editProfileHas(flag) {
      const row = editProfileRow.value
      if (!row || !row[flag]) return "未设置"
      return "已设置，留空则保持不变"
    }

    const editProfileName = computed(() => (editProfileRow.value ? editProfileRow.value.name : ""))
    const editProfileRevision = computed(() => (editProfileRow.value ? editProfileRow.value.revision : 0))
    const editProfileRefs = computed(() => (editProfileRow.value ? editProfileRow.value.referenced_switches : 0))

    function openEditProfile(row) {
      error.value = ""
      editProfileRow.value = row
      editProfileKind.value = row.kind
      // 从列表行起步。注意 auth_key / priv_key / password / community 一律留空——
      // 列表接口根本没带这些字段，带过来也是空的，送上去反而会被当成「清空」。
      editProfileForm.value = row.kind === "ssh"
        ? {
            name: row.name,
            ssh_port: row.ssh_port,
            ssh_username: row.ssh_username || "",
            password: "",
          }
        : {
            name: row.name,
            version: row.version || "v2c",
            community: "",
            write_community: "",
            v3_user: row.v3_user || "",
            auth_protocol: row.auth_protocol || "",
            auth_key: "",
            priv_protocol: row.priv_protocol || "",
            priv_key: "",
          }
      editProfileVisible.value = true
    }

    async function saveProfile() {
      error.value = ""
      busy.value = true
      const row = editProfileRow.value
      const form = editProfileForm.value
      try {
        if (editProfileKind.value === "ssh") {
          // 只送用户真的填了的键。password 留空 -> 不送 -> 后端保持原值。
          const body = { name: form.name, ssh_port: Number(form.ssh_port) || 22, ssh_username: form.ssh_username }
          if (form.password) body.password = form.password
          await api("/api/v1/credential-profiles/" + row.id, { method: "PUT", body: JSON.stringify(body) })
        } else {
          const body = { name: form.name, version: form.version }
          if (form.version === "v3") {
            body.v3_user = form.v3_user
            body.auth_protocol = form.auth_protocol
            body.priv_protocol = form.priv_protocol
            if (form.auth_key) body.auth_key = form.auth_key
            if (form.priv_key) body.priv_key = form.priv_key
          } else {
            if (form.community) body.community = form.community
            if (form.write_community) body.write_community = form.write_community
          }
          await api("/api/v1/credential-profiles/" + row.id, { method: "PUT", body: JSON.stringify(body) })
        }
        editProfileVisible.value = false
        notice.value = "档案已保存。**设备侧的口令要先换完，再点「解析到设备」**——反过来做会失联。"
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    // ---- 改绑档案（PUT /switches/{id}/credentials）----

    const rebindName = computed(() => (rebindRow.value ? rebindRow.value.name : ""))

    function openRebind(row) {
      error.value = ""
      rebindRow.value = row
      rebindForm.value = {
        snmp_profile_id: row.snmp_profile_id,
        ssh_profile_id: row.ssh_profile_id,
      }
      rebindVisible.value = true
    }

    async function saveRebind() {
      error.value = ""
      busy.value = true
      try {
        // 后端按 kind 校验档案类型，改错类型会 404；停用的档案会 409。
        // 只送真正选了的键：null 会被当成「不传」，避免误清空。
        const body = {}
        if (rebindForm.value.snmp_profile_id) body.snmp_profile_id = rebindForm.value.snmp_profile_id
        if (rebindForm.value.ssh_profile_id) body.ssh_profile_id = rebindForm.value.ssh_profile_id
        await api("/api/v1/switches/" + rebindRow.value.id + "/credentials", {
          method: "PUT",
          body: JSON.stringify(body),
        })
        rebindVisible.value = false
        notice.value = "「" + rebindName.value + "」的档案已改绑并重新解析。"
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    async function retireSwitch() {
      error.value = ""
      try {
        await api("/api/v1/switches/" + retire.value.id + "/deactivate", {
          method: "POST",
          body: JSON.stringify({ reason: retire.value.reason }),
        })
        retire.value.open = false
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function loadPorts() {
      selectedPorts.value = []
      if (!portSwitchId.value) {
        ports.value = []
        portsPanel.value = null
        return
      }
      // 2026-11-05 B4（M-02）：记下发起时的台号，回包时已换台就丢弃。
      const switchId = portSwitchId.value
      const data = (await api("/api/v1/switches/" + switchId + "/ports")).data
      if (portSwitchId.value !== switchId) return
      ports.value = data
      // 面板开着时要跟着换台/换角色：角色色条与端口表是同一份数据的两种画法，
      // 不刷新就会出现「表里已标上联、图上还是未知」。
      if (portsPanelVisible.value) await loadPortsPanel()
    }

    async function saveRoles(rows, role) {
      if (!portSwitchId.value || !rows.length) return
      error.value = ""
      busy.value = true
      try {
        await api("/api/v1/switches/" + portSwitchId.value + "/port-roles", {
          method: "POST",
          body: JSON.stringify({
            ports: rows.map((row) => ({ port_ifindex: row.port_ifindex, role: role })),
          }),
        })
        userRoleOpen.value = false
        await loadPorts()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    function assignSelected(role) {
      return saveRoles(selectedPorts.value, role)
    }

    function confirmUplinks() {
      return saveRoles(suggestedUplinks.value, "uplink")
    }

    function confirmManagement() {
      return saveRoles(suggestedManagement.value, "management")
    }

    function confirmPlainUsers() {
      return saveRoles(plainUserCandidates.value, "user")
    }

    async function markExempt(exempt) {
      if (!selectedSwitches.value.length) return
      error.value = ""
      notice.value = ""
      busy.value = true
      try {
        const body = await api("/api/v1/switches/mark-admission-exempt", {
          method: "POST",
          body: JSON.stringify({
            switch_ids: selectedSwitches.value.map((row) => row.id),
            admission_exempt: exempt,
          }),
        })
        const data = body.data || {}
        notice.value = (exempt ? "已标为不做准入 " : "已取消不做准入 ") + ((data.updated || []).length) + " 台。"
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    async function markTops(isTop) {
      if (!selectedSwitches.value.length) return
      error.value = ""
      notice.value = ""
      busy.value = true
      try {
        const body = await api("/api/v1/switches/mark-top", {
          method: "POST",
          body: JSON.stringify({
            switch_ids: selectedSwitches.value.map((row) => row.id),
            is_top: isTop,
          }),
        })
        const data = body.data || {}
        notice.value = (isTop ? "已标为顶层 " : "已取消顶层 ") + ((data.updated || []).length) + " 台。"
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    // ---- trap destination 下发（P3，2026-11-07，V7 §21.6.4）----
    //
    // **三个事实分开展示，绝不合成一句「成功」**：
    //   ① `state`         —— 设备接受了这条配置没有（`applied` / `noop` / `refused` / `failed`）
    //   ② `startup_saved` —— 运行配置改了、启动配置**没保存**（本包默认不保存，V7 §21.6.6 第 7 条）
    //   ③ 「有没有包来」  —— **配置下发 ≠ 链路已通**（§21.6.5 那个警告框）
    // 折成一句话的后果是运维以为「点了就通了」，然后去查接收端。
    //
    // 走查 → 预览 → 下发 → 结果，四段之间**没有自动跳转**：预览必须人看过才允许下发，
    // 这是 §21.2 规则 1（第一次必须 dry-run）在界面上的落点。
    const trapPushVisible = ref(false)
    const trapPushStage = ref("form")     // form | preview | sending | done
    const trapPushRow = ref(null)
    const trapPushAddress = ref("")
    // §30.16：securityname 不再默认 `u1`。`u1` 只是文档里的示例，真实设备上
    // 没有这个账号时 dry-run 会直接 `usm_user_missing`——而那一步已经连上设备了。
    // 预填取**交换机台账**的 SNMPv3 用户名（`switches.snmp_v3_user`，轮询在用的那个），
    // 没有才回落到上次用过的值。台账里是 `u2` 就填 `u2`，大小写照抄（VRP 区分大小写）。
    const trapPushUser = ref("")
    const trapPushUserSource = ref("")
    //: 这台设备最新配置备份里出现过的 usm-user（后端 `config_pack.usm_users()`）。
    //: 只作候选，**不是判据**：真值仍由 dry-run 对设备原文逐行核对。
    const trapPushUserCandidates = ref([])
    const trapPushBusy = ref(false)
    const trapPushError = ref("")
    const trapPushPlan = ref(null)
    const trapPushTicket = ref("")
    const trapPushResult = ref(null)
    const trapPushPollLeft = ref(0)
    // 那个勾是「我知道这会改设备运行配置、而且不保存」的唯一落点。
    // **不勾就不发**，别用「默认勾上」换点击次数。
    const trapPushAck = ref(false)
    //: 选包（Phase B，2026-11-09）。**缺省仍是 trap-target**，与后端一致；
    //: 能力页「去下发」会按缺件预选，见 `capGotoTrapPush`。
    const trapPushPack = ref("trap-target")
    //: `snmp-link-trap` 的 feature 级 enable 撤销留残留（B 拍板已接受），
    //: 票据必须显式 `risk_confirmed`——这个勾是它唯一的界面落点。
    const trapPushRisk = ref(false)
    // §30.12：能力自检抽屉对「固件不在白名单」的台只开放只读预演。
    // 这条 flag 是**纯前端护栏**：后端 `config_push` 的闸门一道没动，
    // apply 也在这里提前拦掉，免得预演结果碰巧带 plan 就能点确认。
    const trapPushReadonly = ref(false)
    //: §30.15：`push` = 按缺件去下发；`verify` = 连设备核对（只读预演）。
    //: 两者用同一个对话框，但文案要分开——否则「说好只核对」的地方会冒出
    //: 一个下发确认框，正是这次用户被绕晕的那种体验。
    const trapPushIntent = ref("push")
    //: §30.16：下发完的两件后续事，各自独立——重读设备核对、把运行配置存成启动配置。
    //: 结果只活在这个弹层里，不污染页面上的 `notice` / `error`（弹层一关就该消失）。
    const trapPushVerifyData = ref(null)
    const trapPushVerifyBusy = ref(false)
    const trapPushSaveData = ref(null)
    const trapPushSaveBusy = ref(false)

    const TRAP_PUSH_LAST = "netpulse.trapPush.last"
    // 单台下发 B4 实测 26.46 秒；2 秒一问、60 次 = 2 分钟，够跑完还留了余量。
    const TRAP_PUSH_POLL_MAX = 60
    let trapPushTimer = null

    function trapPushLast() {
      try {
        return JSON.parse(localStorage.getItem(TRAP_PUSH_LAST) || "{}") || {}
      } catch (exc) {
        return {}
      }
    }

    function openTrapPush(row, opts) {
      if (!row) return
      // 上次在 sending 阶段关闭时，轮询的 finally 不会再跑；不复位的话
      // 重开弹层后「只读预演」按钮会永久 loading（§30.27）。
      trapPushBusy.value = false
      trapPushVerifyBusy.value = false
      trapPushSaveBusy.value = false
      const options = opts || {}
      const last = trapPushLast()
      trapPushRow.value = row
      trapPushAddress.value = options.address || last.target_address || ""
      const registered = String(row.snmp_user || row.v3_user || "").trim()
      trapPushUserCandidates.value = (row.trap_users || []).slice()
      if (options.security_name) {
        trapPushUser.value = options.security_name
        trapPushUserSource.value = "调用方指定"
      } else if (registered) {
        trapPushUser.value = registered
        trapPushUserSource.value = "交换机台账的 SNMPv3 用户名"
      } else {
        trapPushUser.value = last.security_name || ""
        trapPushUserSource.value = last.security_name ? "上次使用过的值" : ""
      }
      // 预选包只在调用方明确给出时生效（能力页按缺件算出来），
      // 手动入口维持 trap-target——别让人在不知情的情况下换包。
      trapPushPack.value = options.pack || "trap-target"
      trapPushRisk.value = false
      trapPushReadonly.value = !!options.readonly
      trapPushIntent.value = options.intent || (options.readonly ? "verify" : "push")
      trapPushStage.value = "form"
      trapPushPlan.value = null
      trapPushResult.value = null
      trapPushTicket.value = ""
      trapPushError.value = ""
      trapPushAck.value = false
      trapPushPollLeft.value = 0
      trapPushVerifyData.value = null
      trapPushSaveData.value = null
      trapPushVisible.value = true
    }

    function closeTrapPush() {
      stopTrapPushPoll()
      trapPushVisible.value = false
    }

    function stopTrapPushPoll() {
      if (trapPushTimer) {
        clearTimeout(trapPushTimer)
        trapPushTimer = null
      }
    }

    async function trapPushDryRun() {
      if (!trapPushRow.value) return
      // 需要风险确认的包，没勾就不走查：后端会 400，前端先拦住并说清为什么。
      if (trapPushPack.value === "snmp-link-trap" && !trapPushRisk.value) {
        trapPushError.value = "这个指令包要求显式风险确认（feature 级开关的撤销会留残留），先勾下面的确认框。"
        return
      }
      // §30.13：需要写 target-host 的包先在前端把地址说清楚，别让用户撞一个
      // 只有字段名的 400。判据对齐后端 ipaddress.ip_address（段数 4、无前导零、
      // 每段 ≤255）。snmp-link-trap 不写地址，界面也没有地址框，不检查。
      if (trapPushPack.value === "trap-target") {
        if (!ipv4Valid(trapPushAddress.value)) {
          trapPushError.value = explain("target_address")
          return
        }
      }
      trapPushBusy.value = true
      trapPushError.value = ""
      try {
        const body = await api("/api/v1/ops/trap-target:dry-run", {
          method: "POST",
          body: JSON.stringify({
            switch_ids: [trapPushRow.value.id],
            target_address: trapPushAddress.value.trim(),
            security_name: trapPushUser.value.trim(),
            pack: trapPushPack.value,
            risk_confirmed: !!trapPushRisk.value,
          }),
        })
        const data = body.data || {}
        trapPushPlan.value = data
        trapPushTicket.value = data.ticket_id || ""
        trapPushAck.value = false
        trapPushStage.value = "preview"
        // 记住上一次填的地址与用户：现场是同一台 NAC、同一个 securityname，
        // 每次手打一遍只会打错。**只存这两项**，不存票据与设备。
        try {
          localStorage.setItem(TRAP_PUSH_LAST, JSON.stringify({
            target_address: trapPushAddress.value.trim(),
            security_name: trapPushUser.value.trim(),
          }))
        } catch (exc) { /* 隐私模式写不进去，不影响下发 */ }
      } catch (exc) {
        // §30.13 过渡态：前端读磁盘即时生效、后端要重启。旧 API 的
        // `_normalize_inputs` 对所有包强制校验 IPv4，`snmp-link-trap` 明明
        // 不需要地址、界面也没有地址框，却会回 `target_address`。这时不能把
        // 人话文案「请填接收端地址」给用户——他找不到那个框。直接点明是
        // 旧进程、要重启。新 API 不会返回这个码，重启后此分支自动失效。
        if (trapPushPack.value !== "trap-target" && exc.code === "target_address") {
          trapPushError.value = "选的是 snmp-link-trap 包，它不需要接收端地址；旧版 API 仍在强制校验这个参数。请在宿主机重启 netpulse-api 后再预演（前端已是新版）。"
        } else {
          trapPushError.value = exc.message
        }
      } finally {
        trapPushBusy.value = false
      }
    }

    async function trapPushApply() {
      // §30.16：这里**只**看「有没有勾确认」。旧实现在这里还叠了
      // `trapPushReadonly`，于是从「连设备核对」进来、预演真的算出可下发项时，
      // 按钮是灰的、点也不动，界面还不说为什么——用户当场就卡住了。
      // 真正的闸门不在前端：后端 `request_apply` 要票据状态 `planned`、
      // 指纹一致、`confirm:true`，需要风险确认的包还要求票据里带确认位。
      if (!trapPushPlan.value || !trapPushAck.value) return
      trapPushBusy.value = true
      trapPushError.value = ""
      try {
        await api("/api/v1/ops/trap-target:apply", {
          method: "POST",
          body: JSON.stringify({
            ticket_id: trapPushTicket.value,
            dry_run_digest: trapPushPlan.value.dry_run_digest,
            confirm: true,
          }),
        })
        trapPushStage.value = "sending"
        trapPushPoll(0)
      } catch (exc) {
        trapPushError.value = exc.message
        trapPushBusy.value = false
      }
    }

    // §30.16：下发后重读设备核对。**只读**——它调的是 `:verify`，后端只跑
    // `display` 三条命令。结论按「这张包的目标」判：trap-target 看 target-host
    // 是否指向本机接收地址；snmp-link-trap 看 notify-view / 全局开关 / 链路
    // 通知开关（后者取设备 trap all 的 Current 列，不是离线备份）。
    async function trapPushVerify() {
      if (!trapPushTicket.value) return
      trapPushVerifyBusy.value = true
      trapPushError.value = ""
      try {
        const body = await api("/api/v1/ops/trap-target:verify", {
          method: "POST",
          body: JSON.stringify({ ticket_id: trapPushTicket.value }),
        })
        trapPushVerifyData.value = body.data || {}
      } catch (exc) {
        // §30.16：前端读磁盘即时生效、后端要重启。旧进程上这两个端点还不存在，
        // FastAPI 回的是 `{"detail":"Not Found"}`——不翻译的话红条里只有一句英文。
        trapPushError.value = (exc.status === 404 || exc.status === 405)
          ? "服务端还没加载这个端点（404/405）。前端已是新版，请在宿主机重启 netpulse-api 后再核对。"
          : exc.message
      } finally {
        trapPushVerifyBusy.value = false
      }
    }

    // 这次下发里「设备运行配置上确实有我们要的那份配置」的那一台。
    // `applied` = 这一次写的；`noop` = 设备已就绪，**可能是上一次写成功了、
    // 只是票记错了**（§30.17 的 241.21：写进去了、票记 failed，重试变 noop），
    // 也可能别人刚配过。两种都该让人能保存——`save` 是独立的持久化动作，
    // 判据是「设备上的运行配置要不要落 flash」，与「这一次写没写」无关。
    // 只排除 `refused` / `planned` / `failed`：那三种没有可保存的依据。
    function trapPushSavableItem() {
      const resultItems = (trapPushResult.value && trapPushResult.value.result
        && trapPushResult.value.result.items) || []
      // 还没下发（结果页不存在）时看预演那一份：预演里 `noop` 同样是
      // 「这台就绪、没有要写的动作」，而「运行配置要不要落 flash」问的是同一件事。
      // 没有它，241.21 这种「写过一次、票记失败、重试变 noop」的台就没有保存入口。
      const planItems = (trapPushPlan.value && trapPushPlan.value.items) || []
      const items = resultItems.length ? resultItems : planItems
      return items.find((item) => item.state === "applied" || item.state === "noop") || null
    }

    // 保存区那句话按状态分岔：对 `noop` 说「这次写进去了」是假的。
    function trapPushSaveHint() {
      const target = trapPushSavableItem()
      if (!target) return ""
      if (target.state === "noop") {
        return "这台现在没有要写的动作（设备已就绪）。但「运行配置有没有落 flash」"
          + "这一页说不了——现场就出现过「写成功了、票记失败、设备重启后配置又丢了」。"
          + "要让它重启后仍然生效，让设备执行一次 save 即可"
          + "（只写 flash，不改运行配置；成功与否只认设备回显，另记一条审计）。"
      }
      return "这次已经写进运行配置，但<b>没有保存到启动配置</b>——设备重启后就没了。"
        + "要让它在重启后仍然生效，让设备执行一次 save 即可"
        + "（只写 flash，不改运行配置；成功与否只认设备回显，另记一条审计）。"
    }

    // §30.16：`save` 是独立的写操作（写 flash 的启动配置），必须单独确认。
    async function trapPushSaveStartup() {
      const target = trapPushSavableItem()
      if (!target) return
      const prompt = "把 " + (target.name || target.ip_address)
        + " 当前的运行配置保存为启动配置？\n\n"
        + "这会把设备当前的运行配置（含已生效的 trap 设置）写进 flash，重启后仍然生效。\n"
        + "保存本身不改变运行配置；但它是这台设备的一次持久化写，"
        + "且保存之后再撤销需要手工下发撤销命令。"
      if (!window.confirm(prompt)) return
      trapPushSaveBusy.value = true
      trapPushError.value = ""
      try {
        const body = await api("/api/v1/ops/trap-target:save", {
          method: "POST",
          body: JSON.stringify({
            switch_id: target.switch_id,
            ticket_id: trapPushTicket.value,
            confirm: true,
          }),
        })
        trapPushSaveData.value = body.data || {}
        if (trapPushSaveData.value.saved) {
          // 后端已把票据里的 startup_saved 置真；本地这份快照同步改掉，
          // 于是「重启后会丢」那条警示立刻消失，不用等人刷新页面。
          target.startup_saved = true
        }
      } catch (exc) {
        trapPushError.value = (exc.status === 404 || exc.status === 405)
          ? "服务端还没加载保存端点（404/405）。前端已是新版，请在宿主机重启 netpulse-api 后再保存；运行配置已下发，不受影响。"
          : exc.message
      } finally {
        trapPushSaveBusy.value = false
      }
    }

    // 核对项的一句话说明。**不把 JSON 丢给人看**：`detail` 的结构是给机器
    // 判读用的，这里只挑那一项「期望 vs 实际」。
    function trapPushCheckText(check) {
      const detail = (check && check.detail) || null
      if (!detail) return ""
      if (check.key === "target_host") {
        const has = (detail.target_hosts || []).join("、")
        return "期望 " + (detail.expected || "—") + "；设备现有 "
          + (has || "未配置 target-host")
      }
      if (check.key === "link_feature") {
        const states = detail.states || {}
        const parts = Object.keys(states).map((name) => {
          const state = states[name]
          return name + "=" + (state ? "默认 " + state[0] + " / 当前 " + state[1] : "未读出")
        })
        return parts.join("；") || "固件字典没有本代的链路 trap 名"
      }
      const missing = detail.missing || []
      return missing.length ? "缺：" + missing.join("、") : ""
    }

    // §30.18（2026-11-10 `241.21`）：**「本包不用发命令」不等于「trap 送得到」**。
    // `snmp-link-trap` 不管 target-host（那是 trap-target 的职责），所以预演说
    // 「无需下发」时，设备上可能一条 target-host 都没有——那人去设备上找接收地址
    // 是找不到的，而两份读数又都没错。后端在 `item.warnings` 里把这句话带回来，
    // 这里原样显示，不做二次判断。
    function trapPushWarnings(data) {
      if (!data) return []
      const items = data.items || (data.result && data.result.items) || []
      const lines = []
      items.forEach((item) => {
        ;(item.warnings || []).forEach((text) => {
          const who = item.name || item.ip_address || ""
          lines.push(who ? who + "：" + text : text)
        })
      })
      return lines
    }

    // §30.18：预演被判 `firmware_not_tested`（固件不在本包白名单）时，**这条拒绝
    // 本身就是对的**——没有本代的下发/撤销实测证据。但现场确实有必须写的时候：
    // 例外通道已在后端存在（票据级 `risk_confirmed` + 指纹 + 审计 + apply 两处复核），
    // 过去界面只把 `risk_confirmed` 发给 `snmp-link-trap`，于是 `trap-target` 在
    // 白名单外的固件上**没有入口**（241.21 就卡在这：缺 target-host，却只能看着
    // 「连设备核对」说无需下发）。现在给一个只在被拒之后才出现的确认入口。
    function trapPushNeedsException(plan) {
      // B 例外通道只属于两个 trap 包。隔离 VLAN 不在实测固件上就不下发，
      // 没有「确认风险后创建」这条路——建 VLAN 的撤销证据不能跨包借用。
      if (trapPushPack.value === "isolate-vlan") return false
      const items = (plan && plan.items) || []
      return items.some((item) => item.reason === "firmware_not_tested")
        && !trapPushRisk.value
    }

    async function trapPushRetryException() {
      trapPushRisk.value = true
      await trapPushDryRun()
    }

    function trapPushVerifyTitle(data) {
      if (!data) return ""
      const items = data.items || []
      const bad = items.filter((item) => !item.ok)
      if (data.all_ok) {
        if (trapPushWarnings(data).length) {
          // 三项全过但送不到：不能让人把「通过」读成「已经通了」。
          return "这张票要的核对项此刻都成立（" + data.verified_at
            + "）；但 trap 仍然送不到本机，看下面的警示。"
        }
        return "核对通过：设备此刻的读数与这张票的目标一致（" + data.verified_at + "）。"
      }
      return "核对不符：" + bad.map((item) => item.name || item.ip_address).join("、")
        + " 现在与这张票的目标对不上，看下面逐项读数。"
    }

    function trapPushSaveText() {
      const data = trapPushSaveData.value
      if (!data) return ""
      const who = data.name || data.ip_address
      if (data.saved) {
        // **两种依据必须说出来，别把「回显确认」和「配置复核」拉平**：
        // `V100R006C05` 这代固件保存成功只回
        // `Now saving the current configuration to the slot 0 .`，
        // 一个 `successfully` 都没有（2026-11-10 现场，241.21）。
        if (data.basis === "saved_config") {
          return "已保存启动配置（" + who + "，耗时 " + data.elapsed_sec
            + " 秒）。设备回显里没有成功字样，改用启动配置复核："
            + "启动配置与运行配置的 snmp 段一致。"
        }
        return "已保存启动配置（" + who + "，耗时 " + data.elapsed_sec
          + " 秒）。设备重启后这条配置仍然生效。"
      }
      if (data.reason === "save_unconfirmed") {
        return "没判出保存结果：" + who + " 的回显既没有成功也没有失败字样，"
          + "启动配置与运行配置的 snmp 段也对不上。运行配置不受影响，"
          + "但重启后仍会丢——再点一次保存，或人工在设备上执行 save 后核对。"
      }
      return "保存失败：" + (data.reason || "设备没有回成功字样")
        + "。运行配置不受影响，但重启后仍会丢；请看下面的设备回显。"
    }

    // 轮询票状态。**不做乐观更新**：`applying` 阶段界面上什么都没有，
    // 因为这时候设备那边可能一条命令都还没发。
    async function trapPushPoll(attempt) {
      stopTrapPushPoll()
      const ticket = trapPushTicket.value
      if (!ticket) {
        trapPushBusy.value = false
        return
      }
      trapPushPollLeft.value = Math.max(0, TRAP_PUSH_POLL_MAX - attempt)
      let opState = ""
      try {
        const body = await api("/api/v1/ops/trap-target/tickets/" + encodeURIComponent(ticket))
        const data = body.data || {}
        if (ticket !== trapPushTicket.value) return   // 换了票，丢掉旧回包
        opState = data.op_state || ""
        const result = data.result || null
        if (["applied", "failed", "refused"].includes(opState)) {
          trapPushResult.value = { ...data, result }
          trapPushStage.value = "done"
          trapPushBusy.value = false
          await refresh()
          return
        }
      } catch (exc) {
        // §30.26：单次轮询失败（网络抖动 / 反代 502 / 服务端瞬时 500）原来直接
        // return，stage 永远停在 sending、进度条卡在半途；而设备侧的 ops worker
        // 可能正在正常跑完，人无法判断该等还是该重来。保留 stage 继续按同一
        // 节拍重试，到上限才给「还在跑 + 可手动刷新」的明确出口。
        if (ticket !== trapPushTicket.value) return   // 换了票，别拿旧错误刷屏
        if (attempt + 1 >= TRAP_PUSH_POLL_MAX) {
          trapPushError.value = "轮询连续失败（" + exc.message
            + "）。worker 可能还在跑，稍后点「刷新这张票」。"
          trapPushBusy.value = false
          return
        }
        trapPushError.value = "轮询暂时失败，正在重试：" + exc.message
        trapPushTimer = setTimeout(() => { trapPushPoll(attempt + 1) }, 2000)
        return
      }
      if (attempt + 1 >= TRAP_PUSH_POLL_MAX) {
        // **超时不画成失败**：票还可能是 `applying`，判成失败会诱人再点一次 apply，
        // 而那一次会被 `409 in_progress` 挡住——但人已经慌了。说清「还在跑」。
        trapPushError.value = "两分钟内没等到最终结果（票仍是 " + (opState || "未知")
          + "）。worker 可能还在跑，稍后点「刷新这张票」。"
        trapPushBusy.value = false
        return
      }
      trapPushTimer = setTimeout(() => { trapPushPoll(attempt + 1) }, 2000)
    }

    async function trapPushRefresh() {
      if (!trapPushTicket.value) return
      trapPushBusy.value = true
      trapPushError.value = ""
      trapPushStage.value = "sending"
      trapPushPoll(0)
    }

    // 预览里每台那一句。**`reason` 为空时不许回落成空串**——空着会被读成
    // 「这台没问题」，而 `planned` 恰好是「有待下发的命令」。
    function trapPushItemText(item) {
      const names = { planned: "待下发", noop: "无需下发", refused: "拒绝下发", applied: "已下发", failed: "下发失败" }
      const head = names[item.state] || item.state || "未知"
      return item.reason_text ? head + "：" + item.reason_text : head
    }

    function trapPushSummaryText(plan) {
      if (!plan || !plan.summary) return ""
      const s = plan.summary
      const parts = []
      if (s.planned) parts.push("待下发 " + s.planned)
      if (s.noop) parts.push("无需下发 " + s.noop)
      if (s.refused) parts.push("拒绝 " + s.refused)
      return parts.join(" · ") || "没有可处理的设备"
    }

    function trapPushUndoText(result) {
      const items = (result && result.result && result.result.items) || []
      const lines = []
      items.forEach((item) => {
        (item.undo_commands || []).forEach((cmd) => lines.push(cmd))
      })
      return lines.join("\n")
    }

    // 预览里「将要下发什么」。命令只随 `planned` 下发（`refused` 不带命令，
    // 见后端 `_item` 的理由），所以这里只需要看 `planned` 的。
    function trapPushCommandsText(plan) {
      const items = (plan && plan.items) || []
      const lines = []
      items.forEach((item) => {
        if (item.state !== "planned") return
        ;(item.commands || []).forEach((cmd) => lines.push(cmd))
      })
      return lines.join("\n")
    }

    function trapPushStartupText(result) {
      const items = (result && result.result && result.result.items) || []
      const changed = items.filter((item) => item.state === "applied")
      if (!changed.length) return ""
      if (changed.some((item) => item.startup_saved === false)) {
        return "运行配置已改、启动配置未保存——设备重启后这条 target-host 就没了，需要重新下发。"
      }
      return ""
    }

    async function copyText(text) {
      if (!text) return
      try {
        await navigator.clipboard.writeText(text)
        notice.value = "已复制"
      } catch (exc) {
        // 非 HTTPS 下 clipboard 不可用（本机就是 http）：退回选中提示，别谎报成功。
        error.value = "浏览器不允许直接写剪贴板（非 HTTPS），请手动选中复制。"
      }
    }

    async function markAccessUsers() {
      error.value = ""
      notice.value = ""
      busy.value = true
      try {
        const payload = {}
        if (accessUserSwitchId.value) payload.switch_id = accessUserSwitchId.value
        const body = await api("/api/v1/port-roles/mark-access-users", {
          method: "POST",
          body: JSON.stringify(payload),
        })
        const data = body.data || {}
        const scope = accessUserSwitchId.value ? "交换机 " + accessUserSwitchId.value + " 上" : "全部在册交换机上"
        notice.value = scope + "已把 " + (data.updated || 0) + " 个 access 或未写链路类型的物理口标为用户。"
        accessUserOpen.value = false
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    async function orientLinks() {
      error.value = ""
      notice.value = ""
      busy.value = true
      try {
        const body = await api("/api/v1/port-roles/orient-links", { method: "POST" })
        const data = body.data || {}
        notice.value = "上联 " + (data.uplink || 0) + " 个，下联 " + (data.downlink || 0)
          + " 个。分不清的 " + (data.ambiguous || 0) + " 个口没有改。"
        orientOpen.value = false
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    async function loadBackups() {
      if (!backupSwitchId.value) {
        backups.value = []
        backupTotal.value = 0
        return
      }
      error.value = ""
      backupLoading.value = true
      backupContractError.value = ""
      const params = new URLSearchParams()
      params.set("switch_id", String(backupSwitchId.value))
      params.set("limit", String(backupPageSize.value))
      params.set("offset", String((backupPage.value - 1) * backupPageSize.value))
      if (backupSort.value.prop && backupSort.value.order) {
        params.set("sort", backupSort.value.prop)
        params.set("order", backupSort.value.order)
      }
      try {
        const data = (await api("/api/v1/config-backups?" + params.toString())).data || {}
        // 2026-11-23 起响应是 {items,total}；旧后端回裸数组时整块不画并明说。
        if (!Array.isArray(data.items) || typeof data.total !== "number") {
          backupContractError.value = "配置备份接口没有返回 items/total（后端可能还没升级），列表与分页不显示。"
          backups.value = []
          backupTotal.value = 0
          return
        }
        backups.value = data.items
        backupTotal.value = data.total
        const pages = Math.max(1, Math.ceil(backupTotal.value / backupPageSize.value))
        if (backupPage.value > pages) backupPage.value = pages
      } catch (exc) {
        backups.value = []
        backupTotal.value = 0
        error.value = exc.message
      } finally {
        backupLoading.value = false
      }
    }
    function onBackupSwitchChange() { backupPage.value = 1; loadBackups() }
    function onBackupSortChange(info) {
      backupSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      backupPage.value = 1
      loadBackups()
    }
    function onBackupPage(value) { backupPage.value = value; loadBackups() }
    function onBackupSize(value) { backupPageSize.value = value; backupPage.value = 1; loadBackups() }

    async function backupOne() {
      error.value = ""
      notice.value = ""
      busy.value = true
      try {
        const body = await api("/api/v1/switches/" + backupSwitchId.value + "/config-backup", { method: "POST" })
        const data = body.data || {}
        notice.value = (data.stored ? "已存新备份。" : "配置与上一份相同，没有再存。")
          + " 修正端口 " + (data.ports_updated || 0) + " 个。"
        await loadBackups()
        if (portSwitchId.value === backupSwitchId.value) await loadPorts()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    async function openBackup(row) {
      error.value = ""
      try {
        const body = await api("/api/v1/config-backups/" + row.id)
        backupText.value = (body.data && body.data.content) || ""
        backupOpen.value = true
      } catch (exc) {
        error.value = exc.message
      }
    }

    // —— 配置备份「一键备份」（§30.10，2026-11-09）——
    //
    // 后端 202 返回 batch_id，SSH 全在后台线程里跑；这里每秒拉一次快照。
    // 三个纪律：① 并发上限由后端 clamp 到 1..8，界面写的数只是请求值，不是权威；
    // ② 轮询必须成对注销（onUnmounted 里 stopBatchPoll），且换批次要丢掉旧回包；
    // ③ F5 之后靠 /current 把在跑的批次接回来，进度不因为刷新而消失。
    const BATCH_POLL_MS = 1000
    const batchConcurrency = ref(4)
    const batchTask = ref(null)
    const batchScope = ref(null)
    const batchStarting = ref(false)
    const batchOnlyFailed = ref(false)
    let batchPollTimer = null

    const batchBusy = computed(() => batchStarting.value
      || Boolean(batchTask.value && batchTask.value.state === "running"))
    const batchPercent = computed(() => {
      const task = batchTask.value
      return task && task.total ? Math.round(task.done / task.total * 100) : 0
    })
    // el-progress 的 status 只认 success / exception / warning；进行中传 undefined。
    const batchProgressStatus = computed(() => {
      const task = batchTask.value
      if (!task || task.state !== "finished") return ""
      return task.failed ? "exception" : "success"
    })
    const batchElapsedText = computed(() => ageText(
      (batchTask.value && batchTask.value.elapsed_sec) || 0))
    const batchStatusText = computed(() => {
      const task = batchTask.value
      if (!task) return "尚未开始"
      if (task.state === "running") return "正在备份在线设备 …"
      return "已完成：新存 " + task.stored + " 台，配置未变 " + task.unchanged
        + " 台，失败 " + task.failed + " 台"
    })
    const batchScopeText = computed(() => {
      const scope = (batchTask.value && batchTask.value.scope) || batchScope.value
      if (!scope) return "正在读取当前在线设备 …"
      const ex = scope.excluded || {}
      return "发起时在册 " + scope.in_register + " 台 / 在线 " + scope.online
        + " 台 / 跳过 " + scope.skipped + " 台（失联 " + (ex.offline || 0)
        + "、状态未知 " + (ex.status_unknown || 0)
        + "、采集暂停 " + (ex.paused || 0)
        + "、非华为或已停用 " + (ex.inactive_or_non_huawei || 0)
        + "）。状态样本过期阈值 " + scope.threshold_sec + " 秒。"
    })
    const batchRows = computed(() => {
      const task = batchTask.value
      if (!task) return []
      const items = task.items || []
      return batchOnlyFailed.value
        ? items.filter((item) => item.state === "failed") : items
    })

    function batchStateText(state) {
      return ({ pending: "排队中", running: "读取中", stored: "已存",
        unchanged: "未变", failed: "失败" })[state] || state
    }
    function batchTone(state) {
      if (state === "failed") return "danger"
      if (state === "running") return "warning"
      if (state === "stored") return "success"
      return "info"
    }
    function batchItemText(item) {
      if (item.state === "stored") return "已存新备份（" + (item.size_bytes || 0) + " 字节）"
      if (item.state === "unchanged") return "配置与上一份相同，没有再存"
      if (item.state === "running") return "正在 SSH 读取当前配置 …"
      if (item.state === "pending") return "排队中，等前面的设备读完"
      // 设备类原因复用全局 messages（设备不可达 / sysname 不符 / 没读完 …）。
      const known = messages[item.code]
      if (known) return known
      if (item.message) return "服务端异常：" + item.message
      return item.code || "失败"
    }

    function stopBatchPoll() {
      if (batchPollTimer) {
        clearTimeout(batchPollTimer)
        batchPollTimer = null
      }
    }

    async function batchPoll() {
      stopBatchPoll()
      const id = batchTask.value && batchTask.value.batch_id
      if (!id) return
      try {
        const body = await api("/api/v1/config-backups:batch/" + encodeURIComponent(id))
        // 换了批次就把迟到的旧回包丢掉，别用上一批的进度盖住新批次。
        if (!batchTask.value || batchTask.value.batch_id !== id) return
        batchTask.value = body.data
      } catch (exc) {
        error.value = exc.message
        return   // 不无限重试：错误留在页面上，「刷新进度」按钮可手动恢复
      }
      if (batchTask.value.state === "running") {
        batchPollTimer = setTimeout(batchPoll, BATCH_POLL_MS)
      } else {
        notice.value = batchStatusText.value
        if (backupSwitchId.value) await loadBackups()
      }
    }

    async function loadBatchCurrent() {
      try {
        const body = await api("/api/v1/config-backups:batch/current")
        const data = body.data || {}
        if (data.scope) batchScope.value = data.scope
        if (data.task) {
          batchTask.value = data.task
          if (data.task.state === "running") batchPoll()
          else stopBatchPoll()
        } else {
          // API 重启后内存里的批次会一并消失：清空，别挂一个永远「进行中」的壳。
          batchTask.value = null
          stopBatchPoll()
        }
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function startBatchBackup() {
      error.value = ""
      notice.value = ""
      batchStarting.value = true
      try {
        const body = await api("/api/v1/config-backups:batch", {
          method: "POST",
          body: JSON.stringify({ concurrency: batchConcurrency.value }),
        })
        batchTask.value = body.data
        notice.value = "已开始：本次备份 " + body.data.total + " 台在线设备，并发上限 "
          + body.data.concurrency + " 台。"
        batchPoll()
      } catch (exc) {
        // 409 batch_running 时服务端已有在跑的批次：直接接上去显示它的进度，
        // 不让人对着一句错误再点一次。其它错误照常露出文案。
        await loadBatchCurrent()
        if (!batchTask.value || batchTask.value.state !== "running") {
          error.value = exc.message
        }
      } finally {
        batchStarting.value = false
      }
    }

    function openWhiteAdd() {
      error.value = ""
      whiteForm.value = emptyWhiteForm()
      whiteAddVisible.value = true
    }

    async function addWhite() {
      error.value = ""
      // 2026-11-05 B4（M-05）：慢网下双击会发两个 POST，第二个撞 409。
      // withBusy 互斥 + 按钮加 loading 态。
      await withBusy(async () => {
        await api("/api/v1/whitelists", { method: "POST", body: JSON.stringify(whiteForm.value) })
        whiteForm.value = emptyWhiteForm()
        whiteAddVisible.value = false
        // 清掉筛选 / 排序并回第一页：入库顺序是「新在前」，只有这样
        // 刚加的那条才一定看得见。否则停在某个筛选结果里，加完屏幕没变化，
        // 用户会以为没成功再点一次（然后撞 409）。
        resetWhiteFilters()
        await refresh()
      })
    }

    function openWhiteEdit(row) {
      error.value = ""
      whiteEdit.value = {
        mac_address: row.mac_address,
        hostname: row.hostname || "",
        device_name: row.device_name || "",
        device_type: row.device_type || "",
        device_model: row.device_model || "",
        location: row.location || "",
        department: row.department || "",
        owner: row.owner || "",
        asset_code: row.asset_code || "",
        remark: row.remark || "",
        authorized_vlan: row.authorized_vlan == null ? null : Number(row.authorized_vlan),
        current_vlan: row.current_vlan,
        current_vlan_known: row.current_vlan_known,
        current_vlan_stale: row.current_vlan_stale,
        current_vlan_observed_at: row.current_vlan_observed_at,
      }
      whiteEditVisible.value = true
    }

    async function saveWhiteEdit() {
      error.value = ""
      const form = whiteEdit.value
      // 只发 8 个可改字段。**不要顺手把整行 spread 进来**：行里带着
      // `status` / `last_switch_ip`，后端对这两个键一律 400（改状态走专门入口，
      // 位置是采集观测事实），整行发过去会让「保存」永远失败。
      const body = {
        hostname: form.hostname,
        device_name: form.device_name,
        device_type: form.device_type,
        device_model: form.device_model,
        location: form.location,
        department: form.department,
        owner: form.owner,
        asset_code: form.asset_code,
        remark: form.remark,
        // null 是显式清空；有值必须是整数。后端拒绝字符串数字与 0/4095。
        authorized_vlan: form.authorized_vlan == null ? null : form.authorized_vlan,
      }
      // 2026-11-05 B4（M-05）：同 addWhite，加互斥 + loading。
      await withBusy(async () => {
        await api("/api/v1/whitelists/" + encodeURIComponent(form.mac_address), {
          method: "PATCH",
          body: JSON.stringify(body),
        })
        whiteEditVisible.value = false
        await refresh()
      })
    }

    async function toggleWhite(row) {
      error.value = ""
      const status = row.status === "active" ? "disabled" : "active"
      try {
        await api("/api/v1/whitelists/" + encodeURIComponent(row.mac_address) + "/status", {
          method: "PUT",
          body: JSON.stringify({ status }),
        })
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function loadPolicyPorts(switchId) {
      policyPorts.value = []
      if (!switchId) return
      try {
        policyPorts.value = (await api("/api/v1/switches/" + switchId + "/ports")).data
      } catch (exc) {
        error.value = exc.message
      }
    }

    // 换交换机就把端口清空：留着上一个台的 ifIndex 会静默指向新台的同号端口。
    async function onPolicySwitchChange(value) {
      policyForm.value.port_ifindex = null
      await loadPolicyPorts(value)
    }

    async function savePolicy() {
      error.value = ""
      try {
        // 非隔离策略必须**不带**目标 VLAN（后端 400，不静默忽略）；隔离策略不填时默认 3500。
        const body = { ...policyForm.value }
        if (body.action !== "isolate_vlan") {
          delete body.isolate_vlan_id
          delete body.auto_restore
          delete body.escalate_after
        } else {
          if (!body.isolate_vlan_id) body.isolate_vlan_id = 3500
          // 输入框清空时是空串，后端只认 null / 正整数（空串会 400）。
          const escalate = Number(body.escalate_after)
          body.escalate_after = escalate >= 1 ? escalate : null
          body.auto_restore = !!body.auto_restore
        }
        await api("/api/v1/policies", { method: "POST", body: JSON.stringify(body) })
        policyForm.value = { name: "", scope_type: "global", action: "alert",
                             switch_id: null, port_ifindex: null, isolate_vlan_id: 3500,
                             auto_restore: false, escalate_after: null }
        policyPorts.value = []
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function disablePolicy(row) {
      error.value = ""
      try {
        await api("/api/v1/policies/" + row.id + "/disable", { method: "POST" })
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function changePolicyAction(row, action) {
      // 只改 action：作用域留在原处，`scope_key` 不动，审计能回答「这台何时转阻断」。
      error.value = ""
      if (!action || action === row.action) return
      try {
        await api("/api/v1/policies/" + row.id, {
          method: "PUT",
          body: JSON.stringify({ action }),
        })
        await refresh()
      } catch (exc) {
        error.value = exc.message
        await refresh()
      }
    }

    // ---- 拓扑（V7 §二十四，2026-10-28）----
    //
    // 三条纪律，改这个页面之前先看：
    //
    // 1. **坐标与文本都来自后端**（`nodes[].x/y` 格点、`nodes[].label` / `edges[].label`）。
    //    前端只做「格点 × 像素」。前端自己排一次版的后果不是「差一点」，是
    //    「页面上的图和导出的 vsdx 是两张图」，而且没有任何测试会发现。
    // 2. **不用 vis 的 hierarchical 布局**。它会在初始化时按自己的算法重排 y 与层内 x，
    //    我们下发的坐标就被覆盖了——于是又回到第 1 条的问题。省下的那点「自动好看」
    //    换不来「所见即所得」。
    // 3. **点节点换根 = 重新请求**，前端不做图算法（§24.3 的定案）。

    const topoHopChoices = [1, 2, 3, 4, 5, 6, 7, 8]

    const topoRootName = computed(() => {
      const data = topoData.value
      if (!data) return ""
      return switchNameOf(data.root) || ("#" + data.root)
    })

    // 根节点自己有几条已匹配链路。用来区分「单点图」「长链」「扇面」——
    // 库内实测 47 台是叶子，从叶子推出来的树会被拉成一条链，而这**不是 bug**。
    const topoRootDegree = computed(() => {
      const data = topoData.value
      if (!data) return 0
      return data.edges.filter((edge) => edge.a_switch === data.root || edge.b_switch === data.root).length
    })

    // 预期管理（计划前置-3）。**这不是装饰**：不写清楚，第一版上线当天就会被当成
    // 「拓扑功能坏了」报障——因为「选一台交换机只出来一个点」在任何人眼里都像故障，
    // 而它其实是「这台确实没有已匹配的 LLDP 邻居」。
    const topoAdvice = computed(() => {
      const data = topoData.value
      if (!data) return ""
      const stats = data.stats
      // **按「已匹配的台数」判，不按总节点数**：孤儿也占一个节点，
      // 于是「只有 1 台自己 + 1 个没匹配上的邻居」会被算成 2 个节点，
      // 单点提示就永远不触发——而那正是最需要解释的情形（库内 362/818 就是这样）。
      const matched = stats.nodes - stats.orphans
      if (matched <= 1 && stats.orphans > 0) {
        return "这台在库里没有一条已匹配的 LLDP 链路，旁边那几个虚线节点是它报了、但我们认不出是哪台的邻居。"
          + "先去「端口角色」看这些邻居的名字，对不上台账的要在交换机页补登记。"
      }
      if (matched <= 1) {
        return "这台在库里没有任何 LLDP 邻居，所以只剩它自己一个点。"
          + "换一台有邻居的交换机推，或者先确认这台的采集通不通。"
      }
      if (topoRootDegree.value === 1 && matched > 2) {
        return "这台看起来是接入/叶子层：只有 1 条已匹配链路，图会往一侧拉成一条链，"
          + "而不是放射状。想看全貌，改从核心交换机开始推。"
      }
      if (stats.truncated) {
        return "已按 " + data.hops + " 跳截断，外面还有节点没画出来。把跳数调大可以继续往外推（上限 8 跳）。"
      }
      return ""
    })

    const topoAdviceTone = computed(() => {
      const data = topoData.value
      if (!data) return "info"
      // 全是孤儿 / 只有自己：用 warning。这是「采集覆盖率不足」的证据，
      // 不是报错，但也不该长得像一条普通提示。
      return (data.stats.nodes - data.stats.orphans) <= 1 ? "warning" : "info"
    })

    function destroyTopology() {
      if (topoNetwork) {
        topoNetwork.destroy()
        topoNetwork = null
      }
    }

    function topoNodeColor(node) {
      // 根单独一个色：它是「你以为你在看的中心」，混在其它节点里找不到。
      if (topoData.value && node.switch_id === topoData.value.root) {
        return { background: "#1668dc", border: "#0e4ea6", highlight: { background: "#1668dc", border: "#0e4ea6" } }
      }
      if (node.confidence === "orphan") {
        return { background: "#f2f3f5", border: "#c9cdd4", highlight: { background: "#e5e6eb", border: "#c9cdd4" } }
      }
      // 采集过期的台子用浅黄：节点上的采集时间要能一眼扫到，不能只有悬停才看得见。
      if (node.confidence === "low") {
        return { background: "#fdf6e3", border: "#e8b339", highlight: { background: "#fdf0d5", border: "#e8b339" } }
      }
      return { background: "#ffffff", border: "#1668dc", highlight: { background: "#eef4ff", border: "#1668dc" } }
    }

    function topoNodeTitle(node) {
      const lines = [node.name]
      lines.push("IP：" + (node.ip_address || "—"))
      lines.push("根距离：" + node.hops_from_root + " 跳")
      lines.push("采集时间：" + fmtCollect(node.collected_at))
      if (node.confidence === "orphan") lines.push("未匹配上台账的邻居（虚线），不能作为根")
      else if (node.confidence === "low") lines.push("这台最近一次采集已过期，图上关系可能不是现状")
      return lines.join("\n")
    }

    function topoEdgeTitle(edge) {
      const lines = [edge.label]
      lines.push(edge.tree ? "树边（推到对端时用的那条）" : "冗余链路：双上联或环，不是主链路")
      lines.push("对端上报时间：" + fmtCollect(edge.collected_at))
      if (edge.confidence === "low") lines.push("两端都超过 60 分钟没采到，关系可能已经变了")
      return lines.join("\n")
    }

    function renderTopology() {
      const host = topoCanvas.value
      const data = topoData.value
      if (!host || !data || typeof vis === "undefined") return
      destroyTopology()

      const nodeById = {}
      data.nodes.forEach((node) => { nodeById[node.switch_id] = node })

      // 坐标换算。**只乘，不加**：任何「顺手调一下间距」的偏移都只在页面这侧，
      // 导出的 vsdx 不会跟着变。
      // 有校准基线时（`layout.source === "calibrated"`，V7 §24.2 修订）坐标是
      // **Visio 英寸**，乘 PX_PER_INCH 直接落像素；没有基线时是格点坐标。
      // 分母不同、含义不同，**不许套用同一个系数**——混用会让页面与导出各画一张图。
      const STEP_X = 190
      const STEP_Y = 140
      const PX_PER_INCH = 96
      const calibrated = !!(data.layout && data.layout.source === "calibrated"
        && data.layout.positions)
      function topoPoint(node) {
        if (calibrated) {
          const spot = data.layout.positions[String(node.switch_id)]
          if (spot) return { x: spot[0] * PX_PER_INCH, y: -spot[1] * PX_PER_INCH }  // Visio 的 y 朝上
        }
        return { x: node.x * STEP_X, y: node.y * STEP_Y }
      }

      const nodes = new vis.DataSet(data.nodes.map((node) => ({
        id: node.switch_id,
        label: node.label,
        ...topoPoint(node),
        shape: "box",
        margin: 10,
        widthConstraint: { maximum: 190 },
        font: { size: 13, color: node.confidence === "orphan" ? "#5f6b7a" : "#1d2129", multi: false },
        color: topoNodeColor(node),
        borderWidth: node.confidence === "orphan" ? 1 : 2,
        shapeProperties: { borderDashes: node.confidence === "orphan" ? [4, 3] : false },
        title: topoNodeTitle(node),
      })))

      const edges = new vis.DataSet(data.edges.map((edge, index) => {
        const orphanEdge = (nodeById[edge.b_switch] && nodeById[edge.b_switch].confidence === "orphan")
          || (nodeById[edge.a_switch] && nodeById[edge.a_switch].confidence === "orphan")
        // 注意标签可能退化成 `— ↔ GE0/0/1`（本端口名没采到，见 §24.3）。
        // **线照画**：标签缺了还能看出「这两台连着」，丢边就看不出了。
        return {
          id: "edge-" + index,
          from: edge.a_switch,
          to: edge.b_switch,
          label: edge.label,
          font: { size: 11, color: "#4e5969", strokeWidth: 4, strokeColor: "#fbfcfe", align: "middle" },
          color: {
            color: orphanEdge ? "#c9cdd4" : (edge.tree ? "#1668dc" : "#e37318"),
            highlight: orphanEdge ? "#c9cdd4" : (edge.tree ? "#1668dc" : "#e37318"),
          },
          dashes: orphanEdge,
          width: edge.tree ? 1.6 : 1.2,
          smooth: false,
          title: topoEdgeTitle(edge),
        }
      }))

      topoNetwork = new vis.Network(host, { nodes, edges }, {
        // `physics:false` 是硬要求：下发的坐标就是最终坐标。
        physics: false,
        layout: { hierarchical: { enabled: false } },
        interaction: { hover: true, tooltipDelay: 150, dragNodes: true, dragView: true, zoomView: true },
        edges: { selectionWidth: 2 },
      })

      topoNetwork.on("click", (params) => {
        if (!params.nodes || !params.nodes.length) return
        const id = params.nodes[0]
        const node = nodeById[id]
        if (!node) return
        if (node.confidence === "orphan") {
          // 孤儿本来就是「对端没匹配上台账」，它没有 switch_id 可查，点它换根只会 404。
          notice.value = "「" + node.name + "」是没匹配上台账的邻居，不能作为根继续推。"
          return
        }
        if (id === data.root) return
        topoRoot.value = id
        loadTopology()
      })
    }

    async function loadTopology() {
      error.value = ""
      if (!topoRoot.value) {
        topoData.value = null
        destroyTopology()
        return
      }
      topoLoading.value = true
      let loaded = false
      // 2026-11-05 B4（M-02）：记下发起时的 root/hops，回包时不一致就丢弃。
      // 否则快速切根后，旧子图会把新选的根盖回去。
      const root = topoRoot.value
      const hops = topoHops.value
      try {
        const data = (await api("/api/v1/topology?root=" + root + "&hops=" + hops)).data
        if (topoRoot.value === root && topoHops.value === hops) {
          topoData.value = data
          loaded = true
        }
      } catch (exc) {
        if (topoRoot.value === root && topoHops.value === hops) {
          error.value = exc.message
          topoData.value = null
          destroyTopology()
        }
      } finally {
        // **先关 loading 再画**：画布在 `v-if="topoLoading"` 的另一支上，
        // loading 还是 true 时它根本不在 DOM 里，`topoCanvas` 是 null，
        // 建 Network 会静默失败（图「加载完了但一片空白」）。
        // 已被更新的请求接管时不碰 loading（否则会把新请求的 loading 提前关掉）。
        if (topoRoot.value === root && topoHops.value === hops) topoLoading.value = false
      }
      if (!loaded) return
      await nextTick()
      renderTopology()
    }

    // 回到顶层交换机（人工标过 is_top 的那台）。没有标过就取第一台在册的。
    // 为什么需要：推着推着点到某个接入交换机，想回到全场视角，
    // 在下拉里找「刚才那台核心」比点一下麻烦。
    function resetTopoRoot() {
      const top = switches.value.find((item) => item.is_top && item.is_active)
      const first = top || switches.value.find((item) => item.is_active)
      if (!first) {
        notice.value = "还没有在册的交换机"
        return
      }
      topoRoot.value = first.id
      loadTopology()
    }

    async function exportTopology() {
      const data = topoData.value
      if (!data) return
      error.value = ""
      topoExporting.value = true
      try {
        // **不能走 `api()`**：那个函数假定响应是 JSON，而这里是文件流。
        // 也**不能用 `<a href>` 直链**：导出走会话鉴权，浏览器直链不带 Bearer。
        // 2026-11-05 B4（M-08）：改走 authFetch，401 会统一跳回登录页。
        const url = "/api/v1/topology/export.vsdx?root=" + data.root + "&hops=" + data.hops
        const response = await authFetch(url)
        if (!response.ok) {
          let message = "导出失败（" + response.status + "）"
          try {
            const body = await response.json()
            if (body && body.detail) message = typeof body.detail === "string" ? body.detail : message
            else if (body && body.message) message = explain(body.message, body.data)
          } catch (ignored) {
            // 响应体不是 JSON（例如中间层直接回了 502 页面），保留状态码文案。
          }
          throw new Error(message)
        }
        const blob = await response.blob()
        const name = "topology-" + data.root + "-" + data.hops + ".vsdx"
        const href = URL.createObjectURL(blob)
        const link = document.createElement("a")
        link.href = href
        link.download = name
        document.body.appendChild(link)
        link.click()
        link.remove()
        // 2026-11-05 B4（L-04）：不能 click 后立刻 revoke——Firefox 里下载还没
        // 开始就被断流，文件存下来是 0 字节。延迟 30 秒再收，期间足够浏览器
        // 把流读完。
        setTimeout(() => URL.revokeObjectURL(href), 30000)
        notice.value = "已导出 " + name + "，用 Visio 2013 及以上打开"
      } catch (exc) {
        error.value = exc.message
      } finally {
        topoExporting.value = false
      }
    }

    // 打开文件选择框。**不走模板里的 `$refs`**：`setup()` 返回式写法下 `$refs`
    // 依赖模板 ref 与 return 的对应关系，一个名字写错就是「点了没反应」；
    // 直接持有 ref 对象调用 click() 更直白。
    function pickTopologyLayoutFile() {
      const input = topoLayoutFile.value
      if (input) input.click()
    }

    // 上传人工整理过的 vsdx → 回写版面基线（V7 §24.2 修订）。
    // **整份替换**语义：这份文件就是新版面，没在文件里的台回到算法位置；
    // 想彻底回到自动布局用 DELETE（`clearTopologyLayout`），不是传一个空文件。
    async function importTopologyFile(event) {
      const file = event.target.files && event.target.files[0]
      if (!file) return
      error.value = ""
      // 2026-11-05 B4（B0-5）：后端上限 10MB（httpapi 的 MAX_LAYOUT_BODY_BYTES）。
      // 提前在前端拒：11MB 传上去也是 413，白等一次上传还占带宽。
      if (file.size > 10 * 1024 * 1024) {
        error.value = "文件太大（上限 10MB）：" + (file.size / 1024 / 1024).toFixed(1) + "MB"
        event.target.value = ""
        return
      }
      topoImporting.value = true
      try {
        // 同 `exportTopology`：不能走 `api()`，它见到 options.body 就强设
        // `Content-Type: application/json`；这里发的是 zip 字节。
        // 2026-11-05 B4（M-08）：改走 authFetch，401 统一跳回登录页。
        const response = await authFetch("/api/v1/topology/layout", {
          method: "POST",
          headers: {
            "Content-Type": "application/octet-stream",
          },
          body: file,
        })
        let body = null
        try {
          body = await response.json()
        } catch (ignored) {
          // 非 JSON（例如中间层 502 页面），下面按状态码报。
        }
        if (!response.ok) {
          if (body && body.message) throw new Error(explain(body.message, body.data))
          throw new Error("上传失败（" + response.status + "）")
        }
        const data = (body && body.data) || {}
        const saved = (data.saved || []).length
        const unmatched = data.unmatched || []
        const ignored = data.ignored || []
        let message = "已回写 " + saved + " 台的版面坐标"
        if (unmatched.length) message += "；" + unmatched.length + " 个节点没对上台账：" + unmatched.slice(0, 3).join("、")
        if (ignored.length) message += "；" + ignored.length + " 个形状没有可用坐标"
        notice.value = message
        await loadTopology()  // 立刻重画，让页面位置与校验结果一致
      } catch (exc) {
        error.value = exc.message
      } finally {
        topoImporting.value = false
        event.target.value = ""  // 允许重复选同一个文件
      }
    }

    async function clearTopologyLayout() {
      error.value = ""
      try {
        const data = (await api("/api/v1/topology/layout", { method: "DELETE" })).data
        notice.value = "已清除版面校准（" + data.cleared + " 台），回到自动布局"
        await loadTopology()
      } catch (exc) {
        error.value = exc.message
      }
    }

    // ---- 阻断记录（W1-1）----

    // —— trap 事件页（V7 §3.2 / §3.4）——

    //: 与后端 `trap_events.SUPPRESSED_OUTCOMES` 同一组。**改一处必须改另一处**，
    //: 否则页面上的「被抑制 N」会与列表里实际能勾出来的条数对不上。
    const TRAP_SUPPRESSED = [
      "self_loop_dropped", "suppressed_uplink", "suppressed_recent_collect",
      "suppressed_debounce", "suppressed_queue_full",
    ]

    const trapPublished = computed(() => (trapStats.value && trapStats.value.published) || null)

    function trapCountOf(name) {
      const counts = (trapPublished.value && trapPublished.value.counts) || {}
      return counts[name] || 0
    }

    const trapAcceptedCount = computed(() => trapCountOf("accepted"))
    const trapIgnoredCount = computed(() => trapCountOf("ignored_type"))

    // 非链路事件的**OID 明细**（§30.23）。只有 listener 新版进程才会上报；
    // `null` = 旧版本没这项观测，`{}` = 上报了但一条都没忽略——两者不许同形。
    // 拍平成数组并按条数降序：模板里 `v-for` 不该自己去排序，
    // 而且「最多的那一类」就是排查时第一眼要看的。
    const trapIgnoredByOid = computed(() => {
      const published = trapPublished.value
      if (!published) return []
      const bucket = published.ignored_by_oid
      if (!bucket || typeof bucket !== "object") return []
      return Object.keys(bucket)
        .map((oid) => {
          const item = bucket[oid] || {}
          const sources = item.sources && typeof item.sources === "object" ? item.sources : {}
          const sourceList = Object.keys(sources)
            .map((ip) => ip + "×" + sources[ip])
            .sort()
          return { oid, count: Number(item.count) || 0, sources: sourceList }
        })
        .sort((a, b) => b.count - a.count || a.oid.localeCompare(b.oid))
    })
    // 「有没有上报过这一项」与「上报了但为空」必须分开说，否则旧进程的
    // 「没有数据」会被读成「没有事件」（同 `published === null` 那条纪律）。
    const trapIgnoredByOidReported = computed(() => {
      const published = trapPublished.value
      return !!(published && published.ignored_by_oid !== null
                && published.ignored_by_oid !== undefined)
    })
    const trapSuppressedCount = computed(
      () => TRAP_SUPPRESSED.reduce((sum, name) => sum + trapCountOf(name), 0))

    // 快照超过 60 秒没更新 = 陈旧。60 秒 = listener 的 10 秒上报 × 6：
    // 漏 6 次才算陈旧，偶发一次抖动不报。「停在那儿」与「此刻没有」必须分开。
    const trapStale = computed(() => {
      const published = trapPublished.value
      if (!published || !published.published_at) return false
      const at = Date.parse(published.published_at)
      if (!Number.isFinite(at)) return false
      return Date.now() - at > 60000
    })

    // **空列表的四种读法**，一句都不许省——这一页最怕的就是把「没收到」
    // 写成「设备没发」，那正是 §15.10.1.4 那四轮误判的形状。
    const trapEmptyText = computed(() => {
      const published = trapPublished.value
      if (!published) return "接收端从未上报计数，无法判断设备有没有发 trap"
      if (published.packets_seen === 0) return "接收端在跑，但一个包都没收到（查设备侧 trap destination）"
      if (!published.decoded_ok) return "收到 " + published.packets_seen + " 个包但都没解开（凭据 / engineID）"
      if (published.counts && published.counts.ignored_type > 0) {
        // §30.26：`published.counts` 是 listener **进程启动以来的累计值**，
        // 与 since / switch_id 筛选无关。原来把累计读数说成窗口内的结论，
        // 会把「当前筛选条件下没事件」误报成「这个窗口收到了非链路事件」——
        // 与本项目反复强调的四种空态读法相冲突。说清口径，别替过滤器下结论。
        return "当前筛选条件下没有事件；接收端自启动以来累计忽略过 "
          + published.counts.ignored_type
          + " 条非链路事件（VTY 登录等），它们按 §3.3 不进列表"
      }
      return "这个筛选条件下没有事件"
    })

    function trapEventLabel(row) {
      if (!row || !row.event_type) return "未识别"
      if (row.event_type === "link_up") return "链路 up"
      if (row.event_type === "link_down") return "链路 down"
      // 设备实体故障（§30.24）：同一条 OID 承载光功率/温度/电源等多种告警，
      // 具体是什么只看「原因」列的设备原文——标签只负责分出「这类不是链路变了」。
      if (row.event_type === "entity_fault") return "设备告警"
      if (row.event_type === "entity_resume") return "告警恢复"
      return "其他"
    }

    function trapTone(row) {
      if (!row || row.outcome !== "accepted") return "info"
      if (row.event_type === "link_down") return "danger"
      if (row.event_type === "link_up") return "success"
      if (row.event_type === "entity_fault") return "danger"
      if (row.event_type === "entity_resume") return "success"
      return "info"
    }

    // `admin=2` 是我们自己 shutdown，`admin=1 + oper=2` 才是断链。
    // 只显示「down」会把这两件事合并——那是阻断之后最容易看错的一处。
    function trapPortState(row) {
      const admin = row && row.admin_status
      const oper = row && row.oper_status
      if (admin == null && oper == null) return "—"
      const name = (value) => (value == null ? "?" : (value === 1 ? "up" : (value === 2 ? "down" : String(value))))
      if (admin === 2) return "admin down（阻断）"
      return name(admin) + " / " + name(oper)
    }

    const TRAP_OUTCOME_TEXT = {
      accepted: "已接收",
      suppressed_debounce: "去抖合并",
      suppressed_uplink: "上行口丢弃",
      suppressed_recent_collect: "近 60 秒已采",
      self_loop_dropped: "自激保护",
      suppressed_queue_full: "队列满丢弃",
      undecoded: "未解开",
      ifindex_mismatch: "ifIndex 不一致",
      misconfigured_mibs: "MIB 未装载",
    }

    function trapOutcomeLabel(outcome) {
      return TRAP_OUTCOME_TEXT[outcome] || outcome || "—"
    }

    async function loadTrapStats() {
      const params = new URLSearchParams()
      params.set("hours", String(trapFilter.value.hours || 24))
      try {
        trapStats.value = (await api("/api/v1/trap/stats?" + params.toString())).data
        return true
      } catch (exc) {
        error.value = exc.message
        return false
      }
    }

    async function loadTrapEvents() {
      error.value = ""
      const params = new URLSearchParams()
      params.set("limit", String(trapPageSize.value))
      params.set("offset", String((trapPage.value - 1) * trapPageSize.value))
      if (trapSort.value.prop && trapSort.value.order) {
        params.set("sort", trapSort.value.prop)
        params.set("order", trapSort.value.order)
      }
      if (trapFilter.value.switch_id) params.set("switch_id", String(trapFilter.value.switch_id))
      if (trapFilter.value.event_type) params.set("event_type", trapFilter.value.event_type)
      if (trapFilter.value.include_suppressed) params.set("include_suppressed", "true")
      // `hours=0` = 全部时间，此时**不送 since**（送 1970 与不送等价，但少一个参数少一次误解）。
      if (trapFilter.value.hours > 0) {
        params.set("since", new Date(Date.now() - trapFilter.value.hours * 3600 * 1000).toISOString())
      }
      try {
        const data = (await api("/api/v1/trap/events?" + params.toString())).data || {}
        trapEvents.value = data.items || []
        trapTotal.value = data.total || 0
        // 筛完之后页数变少，当前页会落在空白上（与台账 / 白名单同一个坑）。
        const pages = Math.max(1, Math.ceil(trapTotal.value / trapPageSize.value))
        if (trapPage.value > pages) {
          trapPage.value = pages
          return await loadTrapEvents()
        }
        return true
      } catch (exc) {
        error.value = exc.message
        return false
      }
    }

    function onTrapFilterChange() {
      trapPage.value = 1
      loadTrapStats()
      loadTrapEvents()
    }

    function onTrapSortChange(info) {
      trapSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      trapPage.value = 1
      loadTrapEvents()
    }

    function onTrapPage(value) {
      trapPage.value = value
      loadTrapEvents()
    }

    function onTrapSize(value) {
      trapPageSize.value = value
      trapPage.value = 1
      loadTrapEvents()
    }

    async function trapAutoTick() {
      const hidden = typeof document !== "undefined" && document.visibilityState === "hidden"
      // 只刷第一页：翻页看历史时自动刷新会把列表换掉，正在看的几条会跳走。
      if (page.value !== "trap" || hidden || trapAutoBusy || trapPage.value !== 1) return
      trapAutoBusy = true
      try {
        const okStats = await loadTrapStats()
        const okEvents = await loadTrapEvents()
        // 连续失败要显示（AGENTS：回落要看得见），静默吞掉会让「停在 14:32」
        // 与「此刻就是这样」在界面上长得一模一样。
        trapAutoFailed.value = okStats && okEvents ? 0 : trapAutoFailed.value + 1
      } finally {
        trapAutoBusy = false
      }
    }

    async function loadBlockRecords() {
      error.value = ""
      blockLoading.value = true
      blockContractError.value = ""
      const params = new URLSearchParams()
      // 空串 = 不过滤。**不要送 `released=false` 当「全部」**：
      // 那会把已释放的记录藏起来，而这一页最常见的用法是「昨天关的那台放了没」。
      if (blockFilter.value.released !== "") params.set("released", blockFilter.value.released)
      if (blockFilter.value.switch_id) params.set("switch_id", blockFilter.value.switch_id)
      if (blockFilter.value.operator_kind) params.set("operator_kind", blockFilter.value.operator_kind)
      params.set("limit", String(blockPageSize.value))
      params.set("offset", String((blockPage.value - 1) * blockPageSize.value))
      if (blockSort.value.prop && blockSort.value.order) {
        params.set("sort", blockSort.value.prop)
        params.set("order", blockSort.value.order)
      }
      try {
        const data = (await api("/api/v1/block-records?" + params.toString())).data || {}
        // 响应形状 2026-11-23 起是 {items,total}。旧后端回裸数组——整块不画并明说，
        // 不把「没有 total」伪装成「只有这些」。
        if (!Array.isArray(data.items) || typeof data.total !== "number") {
          blockContractError.value = "阻断记录接口没有返回 items/total（后端可能还没升级），列表与分页不显示。"
          blockRecords.value = []
          blockTotal.value = 0
          return
        }
        blockRecords.value = data.items
        blockTotal.value = data.total
        const pages = Math.max(1, Math.ceil(blockTotal.value / blockPageSize.value))
        if (blockPage.value > pages) blockPage.value = pages
      } catch (exc) {
        error.value = exc.message
      } finally {
        blockLoading.value = false
      }
    }
    function applyBlockFilter() { blockPage.value = 1; loadBlockRecords() }
    function onBlockSortChange(info) {
      blockSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      blockPage.value = 1
      loadBlockRecords()
    }
    function onBlockPage(value) { blockPage.value = value; loadBlockRecords() }
    function onBlockSize(value) { blockPageSize.value = value; blockPage.value = 1; loadBlockRecords() }

    async function loadAudits() {
      auditLoading.value = true
      auditContractError.value = ""
      try {
        const params = new URLSearchParams()
        params.set("limit", String(auditLimit.value))
        params.set("offset", String(auditOffset.value))
        const filter = auditFilter.value
        if (filter.actor_kind) params.set("actor_kind", filter.actor_kind)
        if (filter.action && filter.action.trim()) params.set("action", filter.action.trim())
        if (filter.target_type && filter.target_type.trim()) {
          params.set("target_type", filter.target_type.trim())
        }
        if (auditSort.value.prop && auditSort.value.order) {
          params.set("sort", auditSort.value.prop)
          params.set("order", auditSort.value.order)
        }
        // 选的是本地时间，送出去的必须是 UTC——服务端按 UTC 解释无时区串。
        if (filter.since) params.set("since", new Date(filter.since).toISOString())
        if (filter.until) params.set("until", new Date(filter.until).toISOString())
        const body = await api("/api/v1/audit-logs?" + params.toString())
        const data = body.data || {}
        // D11 同口径：缺 `items` / `total` 就整块不画。新前端 + 旧后端只回数组，
        // 拿 `data.length` 当总数会让分页永远停在第 1 页、看上去像「只有这些」。
        if (!Array.isArray(data.items) || typeof data.total !== "number") {
          auditContractError.value = "审计接口没有返回 items/total（后端可能还没升级），列表与分页不显示。"
          audits.value = []
          auditTotal.value = 0
          return
        }
        audits.value = data.items
        auditTotal.value = data.total
      } catch (exc) {
        error.value = exc.message
      } finally {
        auditLoading.value = false
      }
    }

    function auditPageNumber() {
      return Math.floor(auditOffset.value / auditLimit.value) + 1
    }
    const auditPage = computed(auditPageNumber)

    async function loadSystemSwitches() {
      systemSwitchesLoading.value = true
      systemSwitchesError.value = ""
      try {
        const body = await api("/api/v1/system/switches")
        const data = body.data || {}
        if (!Array.isArray(data.items) || !Array.isArray(data.groups)) {
          systemSwitchesError.value = "开关接口没有返回 items/groups（后端可能还没升级），本页不显示。"
          systemSwitches.value = { groups: [], items: [], notes: [] }
          return
        }
        systemSwitches.value = data
      } catch (exc) {
        systemSwitchesError.value = exc.message
      } finally {
        systemSwitchesLoading.value = false
      }
    }

    function onAuditPage(page) {
      auditOffset.value = Math.max(0, (page - 1) * auditLimit.value)
      loadAudits()
    }

    function onAuditSize(size) {
      auditLimit.value = size
      auditOffset.value = 0
      loadAudits()
    }

    function onAuditSortChange(info) {
      auditSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
      // 换排序回第一页；服务端排序 + 分页，这一跳必须有请求。
      auditOffset.value = 0
      loadAudits()
    }

    function applyAuditFilter() {
      auditOffset.value = 0
      loadAudits()
    }

    const timelineSourceLabel = (source) => (
      { block: "阻断记录", audit: "审计", event: "事件" }[source] || source || "—"
    )

    async function openTimeline(row) {
      timelineVisible.value = true
      timelineRow.value = row
      timelineItems.value = []
      timelineWindowStart.value = ""
      timelineError.value = ""
      timelineLoading.value = true
      try {
        const params = new URLSearchParams()
        params.set("switch_id", String(row.id))
        params.set("limit", "50")
        const body = await api("/api/v1/timeline?" + params.toString())
        const data = body.data || {}
        if (!Array.isArray(data.items)) {
          timelineError.value = "时间线接口没有返回 items（后端可能还没升级）。"
          return
        }
        timelineItems.value = data.items
        timelineWindowStart.value = data.window_start || ""
      } catch (exc) {
        timelineError.value = exc.message
      } finally {
        timelineLoading.value = false
      }
    }

    async function loadCapabilities() {
      error.value = ""
      try {
        const body = await api("/api/v1/switch-capabilities")
        capData.value = body.data || {}
        // §30.26：表格模板裸读 `capabilities.trap_send.state` 等深层属性。后端
        // 降级 / 部分响应（前端读磁盘即时生效、后端要重启，新旧代码并存是真实
        // 出现过的状态）缺一项就会抛 TypeError 打断整段渲染，退回「整页只剩
        // 页头」那个事故形状。在这里补齐四项默认形状，而不是给 13 列各加 v-if。
        const rows = (capData.value && capData.value.rows) || []
        capRows.value = rows.map((row) => {
          const caps = { ...((row && row.capabilities) || {}) }
          for (const code of ["trap_send", "syslog_center", "clock_timezone", "ntp_server", "isolate_vlan"]) {
            if (!caps[code] || typeof caps[code] !== "object") {
              caps[code] = { state: "unknown", summary: "", detail: {}, pushable: false }
            }
          }
          return { ...row, capabilities: caps }
        })
      } catch (exc) {
        error.value = exc.message
      }
      // §30.14：能力页刷新时顺带把设置卡的来源也刷新一次。独立 try/catch
      // 在下面那个函数里——设置端点读不到不该连带把整页标成加载失败。
      await loadTrapAddressSettings()
    }

    // —— trap 接收地址设置卡（§30.14）——
    const trapAddrSourceText = computed(() => {
      if (!trapAddrSupported.value) return "接口不可用"
      const source = (trapAddr.value || {}).source
      if (source === "web") return "网页设置"
      if (source === "env") return "环境变量"
      if (source === "unknown") return "未知（后端版本过旧）"
      return "未配置"
    })

    const trapAddrWarningText = computed(() => {
      const s = trapAddr.value || {}
      const parts = []
      if (s.warning === "stored_invalid") parts.push("网页设置文件里的地址不是合法 IPv4，已忽略，当前按环境变量/未配置判定。")
      if (s.warning === "corrupt") parts.push("设置文件不是合法 JSON，已忽略。")
      if (s.warning === "unreadable") parts.push("设置文件读不到，已忽略。")
      if (s.warning === "env_invalid") parts.push("环境变量 TRAP_RECEIVE_ADDRESS 不是合法 IPv4，已忽略。")
      if (s.env_conflict) parts.push("环境变量里另有一个地址且与网页设置不同；生效的是网页设置。")
      return parts.join(" ")
    })

    async function loadTrapAddressSettings() {
      try {
        const body = await api(TRAP_ADDR_API)
        trapAddr.value = body.data || {}
        trapAddrSupported.value = true
        trapAddrInput.value = (body.data && body.data.address) || ""
      } catch (exc) {
        // 前端读磁盘即时生效、后端必须重启：新前端 + 旧 API 是会真实出现的
        // 状态。404/405 明确说「请重启」，不伪装成「地址没配」。
        if (exc.status === 404 || exc.status === 405) {
          trapAddrSupported.value = false
          // §30.28 E5②：旧 API 兜底读能力页的 `receive_address_source`，不猜。
          // 原来「有 receive_address 就猜 env」——但能力页本来就带来源字段，
          // 猜会把网页设置读成 env。旧后端无该字段时标「未知（后端版本过旧）」。
          const cap = capData.value || {}
          const src = cap.receive_address_source
          trapAddr.value = {
            address: cap.receive_address || null,
            source: src === "web" ? "web" : src === "env" ? "env" : "unknown",
          }
          return
        }
        trapAddrError.value = exc.message
      }
    }

    async function saveTrapAddress(clearing) {
      if (trapAddrBusy.value || !trapAddrSupported.value) return
      trapAddrError.value = ""
      trapAddrNotice.value = ""
      const value = clearing ? "" : trapAddrInput.value.trim()
      if (!clearing && !ipv4Valid(value)) {
        trapAddrError.value = explain("receive_address")
        return
      }
      const prompt = clearing
        ? "清除网页设置的接收地址？清除后回落到环境变量 TRAP_RECEIVE_ADDRESS；若 env 也没配，trap「具备」会退回「指向未核」的降级判定。本次不碰任何设备配置。"
        : "把 trap 接收地址设为 " + value + "？保存后立即生效（不用重启），会改变能力自检的 target-host 指向判定，并预填 trap-target 下发命令的接收端地址；填错会把 trap 发到别的主机。本次不改任何设备配置。"
      if (!window.confirm(prompt)) return
      trapAddrBusy.value = true
      try {
        await api(TRAP_ADDR_API, {
          method: "POST",
          body: JSON.stringify({ address: value, confirm: true }),
        })
        trapAddrNotice.value = clearing
          ? "已清除网页设置，现按环境变量 / 未配置判定。"
          : "已保存 " + value + "，无需重启，已立即生效。"
      } catch (exc) {
        trapAddrError.value = exc.message
      } finally {
        trapAddrBusy.value = false
        // 无论成败都重读真实状态：审计写失败时地址其实已经生效，
        // 不能让页面停在「没改」的旧值上。loadCapabilities() 内部已经会
        // 拉一次设置端点，这里不再重复 GET（§30.27）。
        await loadCapabilities()
      }
    }

    function clearTrapAddress() {
      return saveTrapAddress(true)
    }

    // 汇总条读的数（在册/在线/超龄/可下发/trap 四态）。**必须来自端点 summary**，
    // 别在模板里逐行现算：一处漏定义整页就渲染不出来（2026-11-09 事故——
    // `capSummary` 只在模板里用、setup 里没定义，`summary.total` 抛
    // TypeError，渲染在汇总条那行中断，页面只剩页头导语）。
    const capSummary = computed(() => (capData.value && capData.value.summary) || {})

    const capFirmwares = computed(() => {
      const set = new Set(capRows.value.map((row) => row.firmware).filter(Boolean))
      return Array.from(set).sort()
    })

    const capRowsFiltered = computed(() => capRows.value.filter((row) => {
      const f = capFilter.value
      const cap = row.capabilities && row.capabilities.trap_send
      if (f.trapState === "pushable" && !(cap && cap.pushable)) return false
      if (f.trapState && f.trapState !== "pushable" && (!cap || cap.state !== f.trapState)) return false
      const isolate = row.capabilities && row.capabilities.isolate_vlan
      if (f.isolateState === "pushable" && !(isolate && isolate.pushable)) return false
      if (f.isolateState && f.isolateState !== "pushable"
          && (!isolate || isolate.state !== f.isolateState)) return false
      if (f.firmware && row.firmware !== f.firmware) return false
      if (f.query) {
        const q = f.query.toLowerCase()
        if (!(row.name || "").toLowerCase().includes(q) && !(row.ip_address || "").includes(q)) return false
      }
      return true
    }))
    // 能力自检表头排序（2026-11-23 列表口径统一）。只读短表不分页；
    // 排序对**过滤后的全集**做，与台账同一套两态约定。
    const capSortOrders = ["ascending", "descending"]
    const capSort = ref({ prop: "", order: "" })
    const capSortValue = (row, prop) => {
      if (prop === "name") return String(row.name || "")
      if (prop === "firmware") return String(row.firmware || "")
      // 在线 > 失联 > 未知：沿用列表里三态的语义顺序，不按字母排。
      if (prop === "online") return row.online ? 2 : (row.status_fresh ? 1 : 0)
      if (prop === "backup_at") return timeRank(row.backup_at)
      return ""
    }
    const capRowsView = computed(() => {
      const rows = capRowsFiltered.value.slice()
      const { prop, order } = capSort.value
      if (!prop || !order) return rows
      const dir = order === "descending" ? -1 : 1
      return rows.sort((a, b) => {
        const va = capSortValue(a, prop)
        const vb = capSortValue(b, prop)
        if (typeof va === "number" && typeof vb === "number") return dir * (va - vb)
        return (dir * String(va).localeCompare(String(vb), "zh-CN")) || 0
      })
    })
    function onCapSortChange(info) {
      capSort.value = { prop: (info && info.prop) || "", order: (info && info.order) || "" }
    }

    // §30.15（2026-11-09）：IFNET 已**降级为「离线未证实」**，不再进缺件清单，
    // 所以 summary 里通常不会再出现这四个字。这里保留 replace 只为兼容旧 API
    // （未重启的后端仍把 IFNET 塞进 missing 并算进 summary）——过渡期不该让
    // 用户看到「缺 IFNET 开关」这种已被否证的表述。
    function capStateLabel(cap) {
      if (!cap) return "—"
      if (cap.state === "no_backup") return "无备份"
      return (cap.summary || "—").replace("IFNET 开关", "IFNET 开关（未证实）")
    }

    // 离线证据覆盖不到的项（后端 `detail.unverified`）。**与缺件严格分开**：
    // 缺件影响状态、会给下发角标；未证实项只做标注，不驱动任何下发。
    // 兼容旧 API：老版本把 IFNET 塞在 `missing` 里，仍要能提示出来。
    function capIfnetUnverified(cap) {
      const detail = (cap && cap.detail) || {}
      const unverified = detail.unverified || []
      if (unverified.some((item) => String(item).indexOf("IFNET") >= 0)) return true
      const missing = detail.missing || []
      return missing.some(
        (item) => typeof item === "string" && item.indexOf("IFNET 开关") >= 0)
    }

    //: §30.15 过渡态：旧 API 仍把 IFNET 算缺件（没有 `unverified` 字段）。
    //: 前端读磁盘即时生效、后端要重启，这个窗口里页面会出现「离线证据覆盖不到，
    //: 不是缺件」+「可下发」并排——正是本次要消灭的那类矛盾。与其装作没有，
    //: 不如直说是旧进程，并让用户以核对读数为准。
    function capLegacyIfnetJudge(cap) {
      const detail = (cap && cap.detail) || {}
      if (detail.unverified !== undefined) return false
      const missing = detail.missing || []
      return missing.some(
        (item) => typeof item === "string" && item.indexOf("IFNET 开关") >= 0)
    }

    const _capDetailLabels = {
      target_hosts: "target-host 实际指向",
      notify_view: "notify-view（视图名）",
      view_covers_trap: "视图覆盖链路 OID",
      global_switch: "全局 trap 开关（配置行）",
      // 这一列读的是「配置里有没有显式行」，不是设备开关的 Current 列。
      ifnet_feature_on: "配置里有 IFNET 显式开启行（≠ 设备开关）",
      feature_lines: "feature 开关行",
      missing: "缺的件（影响状态）",
      // §30.15：与 missing 分开列，避免被读成「缺件」。
      unverified: "离线未证实（不算缺件）",
      receive_address: "NetPulse 接收地址",
      receive_address_configured: "接收地址已配置",
      loghost_ips: "loghost 目的 IP",
      source_line_only: "仅有通道行未指 IP",
      timezone: "时区行读数",
      ntp_servers: "NTP 服务器",
      vlan_id: "隔离 VLAN ID",
      vlans: "配置里的 VLAN 集合",
      svi_lines: "占用该 VLAN 的 SVI",
      carried_by: "承载该 VLAN 的 trunk/hybrid",
      source: "判据来源",
      checked_at: "当场核对时刻",
      check_kind: "当场核对结果",
      check_error: "核对错误 / 冲突",
      previous_state: "核对前的离线结论",
      firmware: "固件",
    }
    function capDetailLabel(key) {
      return _capDetailLabels[key] || key
    }

    // —— 残缺归因 + 修复参考（2026-11-08 第二轮拍板）——
    // 归因只是**线索不是定论**：历史备份自己也停更了，「从未出现」只是
    // 「现有留档里从未出现」，所以 unknown 之外也要带上这层限定。
    const _CAP_CAUSE_TEXT = {
      lost: "疑似配置丢失：历史备份里判出过「具备」",
      never: "未配置过：现有历史备份里从未判出过「具备」",
      unknown: "历史不可考：没有更早的备份可以比对",
    }
    function capCauseText(cause) {
      return _CAP_CAUSE_TEXT[cause] || cause
    }

    // 修复参考的来源说明。三种来源都**不可直接执行**（executable=false）：
    // 字典是代际默认值，备份行是别的设备/别的时点的真实行，照抄前都要核实。
    function capRemSourceText(rem) {
      if (!rem) return ""
      if (rem.source === "config_templates") return "配置模板库"
      if (rem.source === "firmware_dictionary") {
        return rem.profiled ? "固件命令字典（代际默认值，未逐固件写验证）"
                            : "固件字典未收录该固件的命令记录（不许按同系外推）"
      }
      if (rem.source === "backup_history") return "本机更早的备份（丢失前原值）"
      if (rem.source === "peer_backup") {
        return "同固件设备「" + rem.reference_switch + "」的备份"
      }
      return rem.source
    }

    function openCapDrawer(row, code) {
      const cap = row.capabilities && row.capabilities[code]
      if (!cap) return
      capDrawer.value = {
        visible: true,
        row,
        code,
        cap,
        title: (row.name || row.switch_id) + " · " +
          ({ trap_send: "trap 发送", syslog_center: "syslog 中心",
             clock_timezone: "时区", ntp_server: "NTP 校时",
             isolate_vlan: "隔离 VLAN" }[code] || code),
        // 抽屉给全量证据（receive_address 帮运维核对指向）。
        // **嵌套对象不进证据表**：`push`（缺件 → 指令包的映射）在下面有专门的
        // 结构化区块，原样塞进 descriptions 会渲染成一串 JSON（2026-11-09 实测）。
        evidence: Object.fromEntries(
          Object.entries(cap.detail || {}).filter(
            ([, v]) => v === null || typeof v !== "object" || Array.isArray(v))),
      }
    }

    // ---- 可下发 → 下发入口（Phase B，2026-11-09）----
    //
    // 「可下发」不是一个好看的角标，它是一条路：点了必须能到**这台设备**的
    // 下发对话框，而且包要按缺件选好。三条纪律：
    //   ① 只预选**固件白名单内**的包（后端 `push_route` 已按 `PACKS` 算好）；
    //   ② 两个包都缺时先 `snmp-link-trap`（`.26` 实证：缺 notify-view 时
    //      pack 1 直接 refused），完成后让人回来再跑下一个包；
    //   ③ 补不了的项（`uncovered`）必须写在按钮旁边，不能让人以为点完就齐了。
    function capPushRoute(cap) {
      const detail = (cap && cap.detail) || {}
      return detail.push || { packs: [], order: [], uncovered: [] }
    }

    //: `full` = 缺的件全都能补；`partial` = 只能补一部分（角标要写「部分」）。
    function capPushScope(cap) {
      const route = capPushRoute(cap)
      if (!route.order || !route.order.length) return "none"
      return (route.uncovered && route.uncovered.length) ? "partial" : "full"
    }

    function capPushPackName(id) {
      return {
        "snmp-link-trap": "snmp-link-trap（补 notify-view / 全局开关 / IFNET 开关）",
        "trap-target": "trap-target（补 target-host）",
        "isolate-vlan": "isolate-vlan（创建本机隔离 VLAN，不碰端口）",
      }[id] || id
    }

    // 抽屉里两个入口，语义必须分开（§30.15）：
    //   `capGotoTrapPush()`      —— 按缺件预选包，去下发；
    //   `capGotoTrapPush(true)`  —— 连设备核对，只读预演，一条写命令都不发。
    // 核对统一用 `snmp-link-trap`：只有它的 plan 会读 `display snmp-agent trap
    // all` 并解析 IFNET 段的 Current 列（`trap-target` 根本不碰这份读数）。
    // 旧代码在不可下发时预选 `trap-target`，白名单外的固件会先吃
    // `firmware_not_tested` —— 嘴上说「核对」，实际什么都没读到。
    function capGotoTrapPush(verifyOnly) {
      const drawer = capDrawer.value
      if (!drawer || !drawer.row) return
      const route = capPushRoute(drawer.cap)
      const canPush = !!(route.order && route.order.length)
      const verify = verifyOnly === true || !canPush
      const row = switches.value.find((item) => item.id === drawer.row.switch_id) || {
        id: drawer.row.switch_id,
        name: drawer.row.name,
        ip_address: drawer.row.ip_address,
      }
      // §30.16：安全名预填要带上**能力行**里的台账值与备份候选——`switches`
      // 里那一行是另一份序列化（`v3_user`），能力行给的是同一个字段加上
      // `trap_users`。两处都带上，谁先到用谁，不让人对着空的 `u1` 猜。
      const capRow = drawer.row || {}
      openTrapPush({
        ...row,
        snmp_user: row.snmp_user || row.v3_user || capRow.snmp_user || null,
        trap_users: (capRow.trap_users && capRow.trap_users.length)
          ? capRow.trap_users : (row.trap_users || []),
      }, {
        pack: verify ? "snmp-link-trap" : route.order[0],
        address: (capData.value && capData.value.receive_address) || "",
        readonly: verify,
        intent: verify ? "verify" : "push",
      })
    }

    function capGotoIsolatePush(row) {
      if (!row) return
      // 能力行用的是 `switch_id`，而下发对话框按 `id` 取设备（`trapPushDryRun`
      // 直接发 `[trapPushRow.value.id]`）。这里必须归一，否则后端只回一个
      // `switch_ids` 的 400，看起来像没选设备。
      const target = switches.value.find((item) => item.id === row.switch_id) || {
        id: row.switch_id,
        name: row.name,
        ip_address: row.ip_address,
      }
      openTrapPush(target, {
        pack: "isolate-vlan",
        readonly: false,
        intent: "push",
      })
    }

    // P2（2026-11-19）：当场核对只发一条 display vlan（不走完整 dry-run），
    // 也不计采集轮次。结论只回填这一行；失败保留离线读数但状态写「无法核对」。
    async function checkIsolateVlan(row) {
      if (!row || capIsolateCheckBusy.value) return
      capIsolateCheckBusy.value = true
      capIsolateCheckMsg.value = ""
      try {
        const body = await api(
          "/api/v1/switches/" + row.switch_id + "/isolate-vlan:check",
          { method: "POST", body: JSON.stringify({ vlan_id: 3500 }) })
        const next = body.data && body.data.capability
        if (!next) throw new Error("响应缺少 capability")
        const prev = row.capabilities && row.capabilities.isolate_vlan
        row.capabilities = { ...(row.capabilities || {}), isolate_vlan: next }
        const summary = capData.value && capData.value.summary
        if (summary && summary.isolate_vlan && prev) {
          if (summary.isolate_vlan[prev.state] > 0) summary.isolate_vlan[prev.state] -= 1
          summary.isolate_vlan[next.state] = (summary.isolate_vlan[next.state] || 0) + 1
          if (prev.pushable !== next.pushable) {
            summary.isolate_pushable = Math.max(
              0, (summary.isolate_pushable || 0) + (next.pushable ? 1 : -1))
          }
        }
        if (capDrawer.value.visible && capDrawer.value.row
            && capDrawer.value.row.switch_id === row.switch_id) {
          capDrawer.value.cap = next
          capDrawer.value.evidence = Object.fromEntries(
            Object.entries(next.detail || {}).filter(
              ([, v]) => v === null || typeof v !== "object" || Array.isArray(v)))
        }
        capIsolateCheckMsg.value = next.state === "unknown"
          ? "当场核对没有得出结论：" + (next.detail.check_error || "未知原因") + "。离线读数仍保留，但没有被这次核对证实。"
          : "当场核对完成：" + next.summary + "。"
      } catch (exc) {
        capIsolateCheckMsg.value = "当场核对失败：" + exc.message
      } finally {
        capIsolateCheckBusy.value = false
      }
    }

    async function releaseBlock(row) {
      error.value = ""
      notice.value = ""
      // **先说清会做什么再动手**：解除要开一次 SSH 读设备，`off` 模式下还会 409。
      const prompt = "解除记录 " + row.id + "（" + (row.switch_name || row.switch_id) + " / "
        + row.port_name + "）？\n\n服务端会从设备读当前端口配置，与阻断前的快照比对："
        + "一致才标已释放；不一致只给补偿草稿，不会自动下发恢复命令。"
      if (!window.confirm(prompt)) return
      // 2026-11-05 B4（M-05）：补互斥：确认框期间点另一条也能并发两个 SSH 读设备。
      if (busy.value) return
      busy.value = true
      try {
        const body = await api("/api/v1/block-records/" + row.id + "/release", { method: "POST" })
        releaseResult.value = body.data || {}
        releaseVisible.value = true
        await loadBlockRecords()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
      }
    }

    async function flagFalsePositive(row) {
      error.value = ""
      notice.value = ""
      const prompt = "把记录 " + row.id + " 标成误判？\n\n"
        + "这只是给人看的标记：连续误判达到阈值会把端口降级成「只告警」，"
        + "策略动作不会被改，设备也不会被碰。"
      if (!window.confirm(prompt)) return
      // 2026-11-05 B4（M-05）：原来没有任何互斥与 loading，慢网双击会标两次。
      await withBusy(async () => {
        const body = await api("/api/v1/block-records/" + row.id + "/false-positive", { method: "POST" })
        const data = body.data || {}
        notice.value = data.suppressed
          ? "已标误判，连续 " + data.streak + " 次，该端口已降级为只告警。"
          : "已标误判，连续 " + (data.streak || 0) + " 次。"
        await loadBlockRecords()
      })
    }

    // 阶段 2：把 `manual_wait` 复位成 `isolated`（2026-11-19 P5）。
    // **只改看护状态**，不解除、不连设备——解除仍走 `releaseBlock`（要读设备比对）。
    async function resetIsolateWatch(row) {
      error.value = ""
      notice.value = ""
      const prompt = "把记录 " + row.id + "（" + (row.switch_name || row.switch_id) + " / "
        + row.port_name + "）的隔离看护复位成「自动」？\n\n"
        + "只清看护状态与连续计数，不改设备、不解除阻断。"
      if (!window.confirm(prompt)) return
      await withBusy(async () => {
        await api("/api/v1/block-records/" + row.id + "/watch/reset", { method: "POST" })
        notice.value = "已复位：阶段 2 会重新按白名单 / 升级阈值处理该端口。"
        await loadBlockRecords()
      })
    }

    // 策略作用域的人话。库里存的是 `global` / `switch` / `port`，
    // 直接显示英文会让「这台交换机上那条策略到底管多大范围」看不出来。
    function scopeText(row) {
      if (!row) return ""
      if (row.scope_type === "global") return "全局"
      if (row.scope_type === "switch") return "交换机 " + (switchNameOf(row.switch_id) || row.switch_id)
      return "端口 " + (switchNameOf(row.switch_id) || row.switch_id) + " / " + (row.port_ifindex || "?")
    }

    function switchNameOf(switchId) {
      const hit = switches.value.find((item) => item.id === switchId)
      return hit ? hit.name : ""
    }

    // 解除结果的摘要行。**三个布尔各说一件事**，不合并成一句「成功」。
    function releaseSummary(data) {
      if (!data) return ""
      const mode = data.mode === "apply" ? "apply" : "dry_run"
      const parts = []
      parts.push(data.mark_released ? "配置已与快照一致" : "配置仍与快照不同")
      parts.push(data.released ? "已标为释放" : "库未改动")
      if (!data.mark_released) {
        parts.push(data.sendable ? "补偿命令可照抄下发" : "补偿命令不可直接下发（未实测）")
      }
      return "[" + mode + " · 来源 " + (data.source === "device" ? "设备读回" : data.source) + "] "
        + parts.join("；")
    }

    // 解除接口回的 `reason` 是**判定结论**，不是错误码——但英文同样不该出现在界面上。
    const RELEASE_REASONS = {
      config_match: "配置与快照逐项一致，可以标为已释放",
      config_match_dry_run: "配置与快照一致，但当前是 dry_run：库没有改动",
      config_differs: "配置与快照不同，只给补偿草稿，不发恢复命令",
      device_unreachable: "设备连不上，没有读到配置（不代表端口已恢复）",
      device_read_empty: "设备读回的端口配置是空的，按读失败处理",
    }
    // 快照里有、但**没有实测补偿**的字段。它们一出现就 `sendable=false`。
    const RELEASE_UNTESTED = {
      link_type: "链路类型",
      access_vlan: "access VLAN",
      native_vlan: "PVID",
      voice_vlan: "voice VLAN",
    }

    function releaseReasonText(reason) {
      if (!reason) return ""
      return RELEASE_REASONS[reason] || reason
    }

    function releaseUntestedText(data) {
      const list = (data && data.untested) || []
      return list.map((key) => RELEASE_UNTESTED[key] || key).join("、")
    }

    function releaseStepsText(data) {
      if (!data || !data.steps || !data.steps.length) return ""
      return data.steps
        .map((step, index) => (index + 1) + ". " + step.commands.join(" / ")
          + (step.read_back ? "（读回 " + step.read_back + "）" : ""))
        .join("\n")
    }

    async function preview() {
      try {
        const body = await api("/api/v1/wizard/replicas?n=" + wizard.value.n + "&period_sec=" + wizard.value.period_sec)
        wizard.value.w_init = body.w_init
        wizard.value.capacity = body.capacity || null
        if (!wizard.value.confirm) wizard.value.value = body.w_init
      } catch (exc) {
        // @change 直接绑了 preview，没有外层 catch；不接住就是静默的未处理拒绝。
        error.value = exc.message || "预演失败"
      }
    }

    async function confirmReplicas() {
      error.value = ""
      try {
        await api("/api/v1/wizard/replicas", {
          method: "POST",
          body: JSON.stringify({
            n: wizard.value.n,
            period_sec: wizard.value.period_sec,
            value: wizard.value.value,
            confirm: wizard.value.confirm === true,
          }),
        })
        wizard.value.confirm = false
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function loadTaskRuns() {
      // 轮次记录是**只读**的收尾数据，拉不到就让页面空着，不打断别的卡片。
      try {
        taskRuns.value = (await api("/api/v1/task-runs?limit=20")).data || []
      } catch (exc) {
        taskRuns.value = []
      }
    }

    async function refreshManual() {
      // 现在返回的是**排程快照**（due/inflight/urge/heartbeat），不是某一轮的手工进度。
      try {
        manualRound.value = (await api("/api/v1/collect/round")).data || null
      } catch (exc) {
        manualRound.value = null
      }
      return manualRound.value
    }

    async function startManualRound() {
      error.value = ""
      notice.value = ""
      try {
        const body = await api("/api/v1/collect/round", { method: "POST", body: "{}" })
        const data = (body && body.data) || {}
        notice.value = data.coalesced
          ? "已有一个待跑的采集请求，当前轮结束后立即开始"
          : "已请求立即采集：当前轮结束后开始"
        await refreshManual()
        await loadTaskRuns()
      } catch (exc) {
        error.value = exc.message
      }
    }

    function manualProgressText() {
      const state = manualRound.value
      if (!state) return "排程状态不可用（Redis 未连接），是否在采请看「最近设备轮询」。"
      if (state.inflight) return "还有设备在轮询；下一轮在各自结束后自动排定。"
      if (state.urge) return "已请求立即采集，等正在跑的轮询结束/下一跳就开始。"
      const due = state.due_in_sec
      if (due === null || due === undefined) return "下一轮时间未排定（服务刚启动时 10 秒内会开始）。"
      if (due <= 0) return "下一轮随时开始（已到点）。"
      return "下一轮约 " + Math.ceil(due) + " 秒后开始。"
    }

    function rowSeconds(row) {
      const message = (row && row.message) || {}
      const value = message.poll_length_sec != null ? message.poll_length_sec : message.duration_sec
      return value != null ? value + "s" : "-"
    }

    function runCountsText(row) {
      // 逐设备轮询（2026-11-03）：一行一次，没有 counts；显示终态与侧列跳过数。
      if (row && row.task_name === "collect_switch") {
        const message = (row && row.message) || {}
        const parts = [message.terminal || "-"]
        if (message.side_skipped && message.side_skipped.length) {
          parts.push("侧列跳过 " + message.side_skipped.length)
        }
        return parts.join(" / ")
      }
      const counts = (row.message && row.message.counts) || {}
      const parts = []
      for (const key of ["success", "failure", "timeout", "drop", "circuit"]) {
        if (counts[key]) parts.push(key + " " + counts[key])
      }
      return parts.length ? parts.join(" / ") : "-"
    }

    onMounted(() => {
      window.addEventListener("hashchange", () => {
        page.value = (location.hash || "#credentials").slice(1)
        refresh()
        scheduleMeasure()
      })
      window.addEventListener("resize", onWindowResize)
      // 30 秒自动刷新（2026-11-04）。**注册与注销必须成对**：这个 setup 会一直活着，
      // 定时器漏在 unMounted 外面就会在别的页面上继续偷偷拉接口。
      document.addEventListener("visibilitychange", onVisibilityChange)
      statusAutoTimer = setInterval(statusAutoTick, STATUS_AUTO_REFRESH_MS)
      // trap 事件页的 30 秒静默刷新。**同一个理由**：`received_at` 是服务端算好的
      // 时刻，页面开着不动再久也不会自己变旧，只有重拉才会多出新事件。
      trapAutoTimer = setInterval(trapAutoTick, TRAP_AUTO_REFRESH_MS)
      refresh()
      // 台账卡片要等 refresh 把数据填进来才在 DOM 里成型，
      // 所以观察器得在 refresh 之后再挂一次。
      nextTick(() => nextTick(() => {
        observeLedgerLayout()
        scheduleMeasure()
      }))
    })

    // 高度是量出来的，页面切走时必须把监听摘掉——同一个 setup 会一直活着，
    // 监听留着会在别的页面上反复量一个不存在的表格。
    onUnmounted(() => {
      window.removeEventListener("resize", onWindowResize)
      document.removeEventListener("visibilitychange", onVisibilityChange)
      // 票据轮询必须在卸载时停掉：否则关掉标签页前那一次 setTimeout 醒来，
      // 还会拿着旧票据打服务端。一键备份的批次轮询同理。
      stopTrapPushPoll()
      stopBatchPoll()
      if (statusAutoTimer) {
        clearInterval(statusAutoTimer)
        statusAutoTimer = null
      }
      if (trapAutoTimer) {
        clearInterval(trapAutoTimer)
        trapAutoTimer = null
      }
      if (ledgerResizeObserver) ledgerResizeObserver.disconnect()
    })

    return {
      token, username, page, error, notice, busy, loginForm, switches, ports, portSwitchId, whitelists,
      // 端口面板（V7 §二十五）
      portPanelVisible, portPanelRow, portPanelLoading, portPanelData, portPanelError, openPortPanel,
      portsPanelVisible, portsPanel, portsPanelLoading, portsPanelError, togglePortsPanel,
      portFilter, filteredPorts, selectedPorts, suggestedUplinks, suggestedManagement, plainUserCandidates, userRoleOpen,
      // 端口角色列表：查询 / 排序 / 分页（2026-11-23 列表口径统一）
      portQuery, portRows, portTotal, portCurrentPage, portPageSize, portPageSizes,
      onPortSortChange, portDefaultSort, portSortOrders,
      onPortSelection, assignSelected, confirmUplinks, confirmManagement, confirmPlainUsers, orientLinks, orientOpen,
      markAccessUsers, accessUserOpen, accessUserSwitchId, roleText, suggestionText,
      backupSwitchId, backups, backupOpen, backupText, loadBackups, backupOne, openBackup,
      // 配置备份：服务端分页与排序（2026-11-23 列表口径统一）
      backupTotal, backupLoading, backupContractError, backupPage, backupPageSize, backupPageSizes,
      backupSortOrders, backupDefaultSort, onBackupSwitchChange, onBackupSortChange,
      onBackupPage, onBackupSize,
      // 配置备份「一键备份」（§30.10）：模板引用的每个名字都要在这里导出，
      // 少一个 Vue 就会在渲染那一行抛 TypeError，整页只剩页头导语。
      batchConcurrency, batchTask, batchStarting, batchBusy, batchOnlyFailed,
      batchScopeText, batchStatusText, batchPercent, batchProgressStatus,
      batchElapsedText, batchRows, batchStateText, batchTone, batchItemText,
      startBatchBackup, loadBatchCurrent,
      profiles, profileKind, profileForm, sshProfileForm, snmpProfileOptions, sshProfileOptions,
      // 凭证档案列表：筛选 / 排序 / 分页（2026-11-23 列表口径统一）
      profileQuery, profileKindFilter, profileEnabledFilter, profileRows, profileTotal,
      profileCurrentPage, profilePageSize, profilePageSizes,
      onProfileSortChange, profileDefaultSort, profileSortOrders,
      snmpVersions, authProtocols, privProtocols, derivedLevel,
      devices, events, policies, policyForm, policyPorts, onPolicySwitchChange,
      // 终端台账 / 告警：服务端分页（2026-11-23 列表口径统一）
      deviceTotal, deviceLoading, deviceContractError, deviceQuery, deviceStatusFilter,
      deviceSwitchFilter, devicePage, devicePageSize, devicePageSizes, deviceSortOrders,
      deviceDefaultSort,
      loadDevices, onDeviceSortChange, onDevicePage, onDeviceSize, applyDeviceFilter,
      eventTotal, eventLoading, eventContractError, eventQuery, eventTypeFilter,
      eventSeverityFilter, eventSwitchFilter, eventHours, eventPage, eventPageSize,
      eventPageSizes, includeUnlocated,
      eventSortOrders, eventDefaultSort, eventEmptyHint,
      loadEvents, onEventSortChange, onEventPage, onEventSize, applyEventFilter,
      // 策略列表：筛选 / 排序 / 分页（2026-11-23 列表口径统一）
      policyQuery, policyRows, policyTotal, policyCurrentPage, policyPageSize, policyPageSizes,
      onPolicySortChange, policySortOrders, loadPolicies,
      audits, currentReplicas, switchForm, whiteForm, wizard, retire,
      systemSwitches, systemSwitchQuery, systemSwitchRows, systemSwitchesLoading,
      systemSwitchesError, loadSystemSwitches,
      // 能力开关表头排序（2026-11-23 列表口径统一）
      systemSwitchRowsSorted, onSystemSwitchSortChange, systemSwitchSortOrders,
      // 设备能力自检页（§26，2026-11-08）
      capData, capRows, capRowsView, capFirmwares, capSummary, capFilter, capDrawer,
      // 能力自检表头排序（2026-11-23 列表口径统一）
      capSortOrders, onCapSortChange,
      capIsolateCheckBusy, capIsolateCheckMsg, checkIsolateVlan, capGotoIsolatePush,
      loadCapabilities, capStateLabel, capDetailLabel, openCapDrawer,
      // §30.14：设置卡的 ref / computed / 动作**全部要从 setup 导出**，
      // 模板里用了却没导出会抛 TypeError 把整页渲染打断（capSummary 事故）。
      trapAddr, trapAddrSupported, trapAddrInput, trapAddrBusy, trapAddrError,
      trapAddrNotice, trapAddrSourceText, trapAddrWarningText,
      loadTrapAddressSettings, saveTrapAddress, clearTrapAddress,
      capCauseText, capRemSourceText, capIfnetUnverified, capLegacyIfnetJudge,
      whiteEdit, whiteEditVisible, openWhiteEdit, saveWhiteEdit,
      // 白名单查询条件 / 排序 / 分页（2026-10-26）
      whiteQuery, whiteStatusFilter, whiteSourceFilter, whiteLocatedFilter,
      whitePage, whitePageSize, whitePageSizes, whiteCurrentPage, whiteMaxPage,
      whiteSort, whiteSortOrders, whiteTableRef, whiteRows, whiteTotal, whiteRowIndex,
      whiteFilterActive, whiteFiltered, whiteTruncated, whiteAddVisible, openWhiteAdd,
      resetWhiteFilters, onWhiteSortChange, ipHint,
      whiteVlanPreview, whiteVlanPreviewVisible, whiteVlanPreviewLoading, whiteVlanCategories,
      whiteVlanRefresh, whiteVlanApplyLoading, applyWhiteVlan,
      whiteVlanCategoryLabel, whiteVlanSourceLabel,
      whiteVlanHint, whiteCurrentVlanText, whiteCurrentVlanHint, openWhiteVlanPreview,
      manualRound, taskRuns, startManualRound, manualProgressText, runCountsText, rowSeconds,
      // 批量登记
      batchForm, batchResult, batchNotice, batchRegister, batchReasonText, previewBatchRange,
      batchTooLarge, batchSplitHint, batchBatchCount, BATCH_LIMIT, BATCH_CHUNK, BATCH_SECONDS,
      // 登记对话框、过程状态、台账高度
      registerVisible, registerTab, openRegister, detailOpen, clearBatchSummaries,
      progress, progressPercent, ledgerTableHeight,
      passwordDialog, roles, activeSwitches, portSwitches, pageMeta, roleType, linkTone, portStatus, login, logout, onUserCommand, changePassword, go,
      addProfile, resolveProfile, deactivateProfile,
      // 改档案
      editProfileVisible, editProfileRow, editProfileKind, editProfileForm,
      editProfileName, editProfileRevision, editProfileRefs, editProfileHas,
      openEditProfile, saveProfile,
      // 改绑档案
      rebindVisible, rebindRow, rebindForm, rebindName, openRebind, saveRebind,
      // 台账搜索与筛选
      filteredSwitches, switchQuery, switchStatusFilter, switchSourceFilter, switchStateFilter,
      // 台账分页与排序（默认每页 20 行、IP 正序；排序在 app.js 里对全集做，见 switchRowsSorted）
      switchRows, switchTotal, switchCurrentPage, switchPageSize, switchPageSizes,
      onSwitchSortChange, switchDefaultSort, switchSortOrders,
      // 批量重探
      selectedSwitches, switchTableRef, switchSelectable, onSwitchSelectionChange, clearSwitchSelection, markTops, markExempt,
      probeBatchRunning, probeBatchResult, probeBatchNotice, probeBatchBatchCount, batchProbe,
      PROBE_BATCH_CHUNK, PROBE_BATCH_SECONDS,
      // 阻断记录（W1-1）
      blockRecords, blockFilter, loadBlockRecords, releaseBlock, flagFalsePositive,
      // 阻断记录：服务端分页 / 排序（2026-11-23 列表口径统一；旧 blockTruncated 已撤销）
      blockTotal, blockLoading, blockContractError, blockPage, blockPageSize, blockPageSizes,
      blockSortOrders, blockDefaultSort, onBlockSortChange, onBlockPage, onBlockSize,
      applyBlockFilter,
      resetIsolateWatch,
      // 审计筛选/分页与操作时间线（2026-11-23 批次 2，V7 §8.8）
      auditTotal, auditFilter, auditLimit, auditOffset, auditLoading, auditContractError,
      auditPageSizes, loadAudits, auditPage, onAuditPage, onAuditSize, applyAuditFilter,
      // 审计表头排序（2026-11-23，服务端排序）
      auditSortOrders, auditDefaultSort, auditSort, onAuditSortChange,
      timelineVisible, timelineRow, timelineItems, timelineWindowStart, timelineLoading,
      timelineError, openTimeline, timelineSourceLabel,
      // trap destination 下发（P3，V7 §21.6.4）
      trapPushVisible, trapPushStage, trapPushRow, trapPushAddress, trapPushUser,
      trapPushBusy, trapPushError, trapPushPlan, trapPushTicket, trapPushResult,
      trapPushPollLeft, trapPushAck, trapPushReadonly, trapPushIntent, openTrapPush, closeTrapPush, trapPushDryRun,
      trapPushPack, trapPushRisk, capPushRoute, capPushScope, capPushPackName,
      capGotoTrapPush,
      trapPushApply, trapPushRefresh, trapPushItemText, trapPushSummaryText,
      trapPushUndoText, trapPushStartupText, trapPushCommandsText, copyText,
      // §30.16：下发后的二次核对 + 保存启动配置（模板引用必须在这里导出，
      // 漏一个就是整页只剩页头导语，见 `test_ui_templates.py`）。
      trapPushUserSource, trapPushUserCandidates,
      trapPushVerifyData, trapPushVerifyBusy, trapPushSaveData, trapPushSaveBusy,
      trapPushVerify, trapPushSaveStartup, trapPushCheckText, trapPushVerifyTitle,
      trapPushSaveText, trapPushSavableItem, trapPushSaveHint, trapPushWarnings,
      trapPushNeedsException, trapPushRetryException,
      // trap 事件页
      trapEvents, trapTotal, trapStats, trapPage, trapPageSize, trapFilter, trapAutoFailed,
      // trap 事件：页长与表头排序（2026-11-23，服务端排序）
      trapPageSizes, trapSortOrders, trapDefaultSort, trapSort,
      onTrapSortChange, onTrapPage, onTrapSize,
      trapPublished, trapAcceptedCount, trapIgnoredCount, trapSuppressedCount, trapStale,
      trapIgnoredByOid, trapIgnoredByOidReported,
      trapEmptyText, trapEventLabel, trapTone, trapPortState, trapOutcomeLabel,
      loadTrapEvents, loadTrapStats, onTrapFilterChange,
      // 离线恢复卡（N1-4）与采集新鲜度横幅（N1-5）
      freshness, ageText, stallBasisText, copyRecovery, paramsFallback,
      releaseVisible, releaseResult, releaseSummary, releaseStepsText,
      releaseReasonText, releaseUntestedText,
      scopeText, switchNameOf,
      // 拓扑（V7 §二十四）：root/hops 选择、契约数据、画布、导出
      topoRoot, topoHops, topoData, topoLoading, topoExporting, topoCanvas,
      topoImporting, topoLayoutFile, pickTopologyLayoutFile, importTopologyFile,
      clearTopologyLayout,
      topoHopChoices, topoRootName, topoRootDegree, topoAdvice, topoAdviceTone,
      loadTopology, exportTopology, resetTopoRoot,
      // 设备状态（V7 §二十六）
      statusData, statusLoading, statusDetail, statusDetailLoading,
      statusSeries, statusGranularity, statusContract, statusPauseBusy,
      statusDetailOpen, closeStatusDetail,
      // 30 秒自动刷新（2026-11-04）：`statusAutoAt` 给模板显示「最近刷新时刻」，
      // `statusAutoFailed` 是连续失败计数；`statusAutoTick` / `shouldAutoRefresh`
      // 导出是为了让 `test/2026-10-30-status-list` 能直接驱动与断言
      // （那里的 `onMounted` 是桩，定时器不会自己起）。
      statusAutoAt, statusAutoFailed, statusAutoTick, shouldAutoRefresh, autoRefreshText,
      syncOpenDetail,
      loadStatus, openStatusDetail, loadStatusSeries, probeStatus, togglePause,
      stateClass, durationText, uptimeText, availText, loadText, memText, loadTitle, loadRowTitle,
      heartbeatText, bucketClass, statusSummaryRows, statusFreshRows, statusAlerts,
      timelineCells, bucketTitle,
      availTitle, collectRateText, barStyle, histCounts, histWindowText, histHeight, eventText, refreshAllStatus,
      // 两个正交维度（2026-11-04）：状态列按 reach_state，采样列按 freshness
      freshnessLabel, freshnessText, dataAgeText,
      // 设备状态的筛 / 排 / 页（2026-10-30）
      statusQuery, statusStateFilter, statusAbnormalOnly, statusStaleOnly,
      statusStateOptions, statusFiltered,
      statusDefaultSort, statusSortOrders, statusRows, statusTotal, statusPageSizes,
      statusPageSize, statusCurrentPage, onStatusSortChange,
      // 探测时效与采集时间
      probeAge, fmtCollect, collectStale, eventLabel, severityLabel, portRoleLabel,
      unlocatedHint, eventDetail,
      savePolicy, disablePolicy, changePolicyAction,
      addSwitch, openRetire, retireSwitch, probeMacSource, probeSourceText, probeReasonText, fmtTime, loadPorts, addWhite, toggleWhite, preview,
      confirmReplicas,
    }
  },
}).component("port-panel-body", PortPanelBody)
  .use(ElementPlus, { locale: ElementPlusLocaleZhCn })
  .mount("#app")
