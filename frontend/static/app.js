const { createApp, ref, computed, onMounted, onUnmounted, nextTick } = Vue

const messages = {
  login: "用户名或口令不正确",
  vendor: "只接受华为交换机",
  mac_address: "MAC 不正确，或已经在白名单里",
  confirm: "先勾选确认，才会写入副本数",
  bindings: "一期只接受全局白名单",
  status: "状态只能是 active 或 disabled",
  role: "角色不在允许的列表里",
  switch: "找不到这台仍在册的华为交换机",
  current_password: "当前口令不正确",
  new_password: "新口令无效，或与当前口令相同",
  confirm_password: "两次输入的新口令不一致",
  device_unreachable: "SNMP 与 SSH 都进不去这台设备",
  ip_range: "IP 范围写法有问题",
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
  return messages[code] || code || "请求失败"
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
    const loginForm = ref({ username: "", password: "" })
    const switches = ref([])
    const profiles = ref([])
    const profileKind = ref("snmp")
    const ports = ref([])
    const portSwitchId = ref(null)
    const whitelists = ref([])
    const devices = ref([])
    const events = ref([])
    const audits = ref([])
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
    const portForm = ref({ port_ifindex: "", port_name: "", role: "unknown" })
    const whiteForm = ref({ mac_address: "", device_name: "", device_type: "", department: "", owner: "" })
    const wizard = ref({ n: 20, period_sec: 60, w_init: null, value: 8, confirm: false })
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
    const probeBatchResult = ref({ total: 0, probed: 0, unchanged: 0, failed: 0, firmware_filled: 0, results: [] })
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
      { value: "user", label: "user 接入" },
      { value: "uplink", label: "uplink 上联" },
      { value: "trusted", label: "trusted" },
      { value: "phone", label: "phone" },
      { value: "ap", label: "ap" },
      { value: "unknown", label: "unknown 只告警" },
    ]
    const activeSwitches = computed(() => switches.value.filter((item) => item.is_active))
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
    const pageCopy = {
      credentials: { group: "资产", title: "凭证档案", lead: "先在这里建好 SNMP 与 SSH 预设，登记交换机时只需选。口令与 community 加密入库，写入后不再回显。改档案不会自动改设备，要在设备上换完口令后再点「解析到设备」。" },
      switches: { group: "资产", title: "交换机", lead: "只登记华为。填 IP 后各选一个档案，名称与型号留空则由设备自报的 sysName / sysDescr 补全。登记前会先探测一次，进不去的设备不会进台账。端口自动发现和 MAC 采集要等交换机到场，角色由人工填写。" },
      ports: { group: "资产", title: "端口角色", lead: "只有 role=user 的端口以后才可能被阻断。unknown、上联、话机和 AP 保持只告警。链路类型和 VLAN 由采集回写，这里不能改。" },
      whitelists: { group: "准入", title: "白名单", lead: "一期只做全局绑定。状态只有启用和停用。" },
      devices: { group: "准入", title: "终端台账", lead: "台账来自采集结算。交换机还没接入时，这里是空的。离线阈值和 miss_rounds 不在这个页面修改。" },
      events: { group: "准入", title: "告警", lead: "一期只记告警。这个页面没有阻断、隔离 VLAN 或解除阻断。" },
      audits: { group: "系统", title: "审计", lead: "记录谁在什么时候改了登记、白名单和副本数。口令原文不会出现在这里。" },
      wizard: { group: "系统", title: "采集副本", lead: "按单次 15 秒占位预填。这不是 T_snmp，也不是建议 W。默认 20 台 / 60 秒的初值是 8。勾选确认后才写入 COLLECT_REPLICAS。应用不会自己启停容器。" },
    }
    const pageMeta = computed(() => pageCopy[page.value] || pageCopy.credentials)

    function roleType(role) {
      if (role === "user") return "warning"
      if (role === "trusted") return "success"
      if (role === "uplink") return "primary"
      return "info"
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
          throw new Error(
            typeof detail === "string"
              ? detail
              // 422 的 detail 是对象数组，逐条拼成人话
              : (Array.isArray(detail) ? detail.map((d) => d.msg).join("；") : JSON.stringify(detail))
          );
        }
        // data 一起传下去：后端把定位信息放在那儿（见 explain 的说明）
        throw new Error(explain(body && body.message, body && body.data))
      }
      return body
    }

    function go(name) {
      page.value = name
      location.hash = name
      error.value = ""
      refresh()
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
      probeBatchResult.value = { total: 0, probed: 0, unchanged: 0, failed: 0, firmware_filled: 0, results: [] }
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

      const available = window.innerHeight - tableTop - reserved
        - bodyPaddingBottom - cardBorderBottom - mainPaddingBottom;
      ledgerTableHeight.value = available >= MIN_TABLE_HEIGHT ? Math.floor(available) : undefined;
    }

    function scheduleMeasure() {
      nextTick(() => requestAnimationFrame(measureLedgerHeight));
    }

    function onWindowResize() {
      scheduleMeasure();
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

    function logout() {
      token.value = ""
      username.value = ""
      sessionStorage.removeItem("netpulse_token")
      sessionStorage.removeItem("netpulse_user")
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
        if (page.value === "credentials" || page.value === "switches") {
          profiles.value = (await api("/api/v1/credential-profiles")).data
        }
        if (page.value === "switches" || page.value === "ports") {
          switches.value = (await api("/api/v1/switches")).data
        }
        if (page.value === "ports" && portSwitchId.value) await loadPorts()
        if (page.value === "whitelists") whitelists.value = (await api("/api/v1/whitelists")).data
        if (page.value === "devices") devices.value = (await api("/api/v1/devices")).data
        if (page.value === "events") events.value = (await api("/api/v1/events")).data
        if (page.value === "audits") audits.value = (await api("/api/v1/audit-logs")).data
        if (page.value === "wizard") {
          currentReplicas.value = (await api("/api/v1/wizard/replicas/current")).data.value
          await preview()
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
          batchNotice.value = "已完成 " + (i + 1) + " / " + batches.length + " 段：登记 "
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

    // 上次采集时间。一期恒为空（SNMP_COLLECT_ENABLED 默认关、walk 拒绝连设备），
    // 所以空值不能写成「—」：看的人会以为采集坏了。写清楚是设计如此。
    // 有值时超过 2 个采集周期就标黄——AGENTS.md 的健康度判据，见 §2.1。
    function fmtCollect(value) {
      if (!value) return "未采集（一期）";
      const t = Date.parse(value);
      if (Number.isNaN(t)) return "未采集（一期）";
      const d = new Date(t);
      const p = (n) => String(n).padStart(2, "0");
      return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
    }

    // 服务端给的是内部原因码，界面上翻成人话。
    const probeReasonText = (reason) => {
      const table = {
        snmp_collect_disabled: "SNMP 采集未开启（一期默认关闭）",
        probe_disabled: "主动探测已关闭（SNMP_PROBE_ENABLED=0）",
        collection_not_ready: "§15.1 尚未通过，不发起设备连接",
        // 批量重探新增：这一台不是「探不通」，是压根不该探（不存在 / 已停用 / 非华为）。
        // 与单台接口的 404 同一原因码，界面上两种情况处置一致，所以共用一个说法。
        switch: "不在册、已停用或不是华为设备，本次没有探测",
      };
      if (table[reason]) return table[reason];
      if (!reason) return "原因未给出";
      return String(reason).startsWith("§") ? String(reason) : "原因：" + reason;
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
      const merged = { total: 0, probed: 0, unchanged: 0, failed: 0, firmware_filled: 0, results: [] };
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
          merged.results = merged.results.concat(d.results || []);
          probeBatchResult.value = { ...merged };
        }
        // 三条数字各说各的。合成一句「探测完成」会掩盖「大部分通了、几台没通」。
        probeBatchNotice.value = "探测成功 " + merged.probed + " / " + merged.total
          + "，其中 " + merged.unchanged + " 台各项都没变；"
          + "未探测 " + (merged.total - merged.probed - merged.failed)
          + "，失败 " + merged.failed
          + "。本次补上固件版本 " + merged.firmware_filled + " 台。";
        await refresh();
        clearSwitchSelection();
      } catch (exc) {
        error.value = exc.message;
        // 已经跑完的那几批要留结果，不能因为最后一批失败就显示成「什么都没跑」
        if (merged.total) {
          probeBatchResult.value = { ...merged };
          probeBatchNotice.value = "已完成 " + probeBatchBatchCount + " 批里的前几批：探测成功 "
            + merged.probed + "，失败 " + merged.failed
            + "，补上固件 " + merged.firmware_filled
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
      if (!portSwitchId.value) {
        ports.value = []
        return
      }
      ports.value = (await api("/api/v1/switches/" + portSwitchId.value + "/ports")).data
    }

    async function addPort() {
      error.value = ""
      try {
        await api("/api/v1/switches/" + portSwitchId.value + "/ports", {
          method: "POST",
          body: JSON.stringify({
            port_ifindex: Number(portForm.value.port_ifindex),
            port_name: portForm.value.port_name,
            role: portForm.value.role,
          }),
        })
        await loadPorts()
      } catch (exc) {
        error.value = exc.message
      }
    }

    async function addWhite() {
      error.value = ""
      try {
        await api("/api/v1/whitelists", { method: "POST", body: JSON.stringify(whiteForm.value) })
        whiteForm.value = { mac_address: "", device_name: "", device_type: "", department: "", owner: "" }
        await refresh()
      } catch (exc) {
        error.value = exc.message
      }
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

    async function preview() {
      const body = await api("/api/v1/wizard/replicas?n=" + wizard.value.n + "&period_sec=" + wizard.value.period_sec)
      wizard.value.w_init = body.w_init
      if (!wizard.value.confirm) wizard.value.value = body.w_init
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

    onMounted(() => {
      window.addEventListener("hashchange", () => {
        page.value = (location.hash || "#credentials").slice(1)
        refresh()
        scheduleMeasure()
      })
      window.addEventListener("resize", onWindowResize)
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
      if (ledgerResizeObserver) ledgerResizeObserver.disconnect()
    })

    return {
      token, username, page, error, notice, busy, loginForm, switches, ports, portSwitchId, whitelists,
      profiles, profileKind, profileForm, sshProfileForm, snmpProfileOptions, sshProfileOptions,
      snmpVersions, authProtocols, privProtocols, derivedLevel,
      devices, events, audits, currentReplicas, switchForm, portForm, whiteForm, wizard, retire,
      // 批量登记
      batchForm, batchResult, batchNotice, batchRegister, batchReasonText, previewBatchRange,
      batchTooLarge, batchSplitHint, batchBatchCount, BATCH_LIMIT, BATCH_CHUNK, BATCH_SECONDS,
      // 登记对话框、过程状态、台账高度
      registerVisible, registerTab, openRegister, detailOpen, clearBatchSummaries,
      progress, progressPercent, ledgerTableHeight,
      passwordDialog, roles, activeSwitches, pageMeta, roleType, login, logout, onUserCommand, changePassword, go,
      addProfile, resolveProfile, deactivateProfile,
      // 改档案
      editProfileVisible, editProfileRow, editProfileKind, editProfileForm,
      editProfileName, editProfileRevision, editProfileRefs, editProfileHas,
      openEditProfile, saveProfile,
      // 改绑档案
      rebindVisible, rebindRow, rebindForm, rebindName, openRebind, saveRebind,
      // 台账搜索与筛选
      filteredSwitches, switchQuery, switchStatusFilter, switchSourceFilter, switchStateFilter,
      // 批量重探
      selectedSwitches, switchTableRef, switchSelectable, onSwitchSelectionChange, clearSwitchSelection,
      probeBatchRunning, probeBatchResult, probeBatchNotice, probeBatchBatchCount, batchProbe,
      PROBE_BATCH_CHUNK, PROBE_BATCH_SECONDS,
      // 探测时效与采集时间
      probeAge, fmtCollect,
      addSwitch, openRetire, retireSwitch, probeMacSource, probeSourceText, fmtTime, loadPorts, addPort, addWhite, toggleWhite, preview,
      confirmReplicas,
    }
  },
}).use(ElementPlus, { locale: ElementPlusLocaleZhCn }).mount("#app")
