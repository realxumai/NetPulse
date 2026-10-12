const { createApp, ref, computed, onMounted } = Vue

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
}

function explain(code) {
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
    const switchForm = ref({ name: "", ip_address: "", model: "", snmp_profile_id: null, ssh_profile_id: null })
    const profileForm = ref({ name: "", version: "v2c", community: "", write_community: "", v3_user: "", auth_protocol: "", auth_key: "", priv_protocol: "", priv_key: "" })
    const sshProfileForm = ref({ name: "", ssh_port: 22, ssh_username: "", password: "" })
    const portForm = ref({ port_ifindex: "", port_name: "", role: "unknown" })
    const whiteForm = ref({ mac_address: "", device_name: "", device_type: "", department: "", owner: "" })
    const wizard = ref({ n: 20, period_sec: 60, w_init: null, value: 8, confirm: false })
    const retire = ref({ open: false, id: null, reason: "" })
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
    const snmpProfileOptions = computed(() => profiles.value.filter((p) => p.kind === "snmp" && p.enabled))
    const sshProfileOptions = computed(() => profiles.value.filter((p) => p.kind === "ssh" && p.enabled))
    // 安全级别由 auth / priv 组合推导，不做输入框，让操作者看见结论。见 §7.6.9.2
    const derivedLevel = computed(() => {
      if (profileForm.value.priv_protocol && !profileForm.value.auth_protocol) return "不合法：priv 需要配 auth"
      if (!profileForm.value.auth_protocol) return "noAuthNoPriv"
      return profileForm.value.priv_protocol ? "authPriv" : "authNoPriv"
    })
    const pageCopy = {
      credentials: { group: "资产", title: "凭证档案", lead: "先在这里建好 SNMP 与 SSH 预设，登记交换机时只需选。口令与 community 加密入库，写入后不再回显。改档案不会自动改设备，要在设备上换完口令后再点「解析到设备」。" },
      switches: { group: "资产", title: "交换机", lead: "只登记华为。填名称和 IP 后各选一个档案。端口自动发现和 MAC 采集要等交换机到场，角色由人工填写。" },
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
        throw new Error(explain(body.message))
      }
      return body
    }

    function go(name) {
      page.value = name
      location.hash = name
      error.value = ""
      refresh()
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

    async function addSwitch() {
      error.value = ""
      try {
        await api("/api/v1/switches", {
          method: "POST",
          body: JSON.stringify({ ...switchForm.value, vendor: "huawei" }),
        })
        switchForm.value = { name: "", ip_address: "", model: "", snmp_profile_id: null, ssh_profile_id: null }
        await refresh()
      } catch (exc) {
        error.value = exc.message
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

    // 服务端给的是内部原因码，界面上翻成人话。
    const probeReasonText = (reason) => {
      const table = {
        snmp_collect_disabled: "SNMP 采集未开启（一期默认关闭）",
        collection_not_ready: "§15.1 尚未通过，不发起设备连接",
      };
      if (table[reason]) return table[reason];
      if (!reason) return "原因未给出";
      return String(reason).startsWith("§") ? String(reason) : "原因：" + reason;
    }

    async function probeMacSource(row) {
      error.value = ""
      notice.value = ""
      try {
        const res = await api("/api/v1/switches/" + row.id + "/probe-mac-source", { method: "POST" })
        const d = res.data
        if (!d.probed) {
          notice.value = "未做探测：" + probeReasonText(d.reason)
        } else if (d.changed) {
          notice.value = "MAC 来源已从「" + probeSourceText(row.mac_source) + "」改为「" + probeSourceText(d.mac_source) + "」"
        } else {
          notice.value = "MAC 来源未变，仍是「" + probeSourceText(d.mac_source) + "」"
        }
        await refresh()
      } catch (exc) {
        error.value = exc.message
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
      })
      refresh()
    })

    return {
      token, username, page, error, notice, busy, loginForm, switches, ports, portSwitchId, whitelists,
      profiles, profileKind, profileForm, sshProfileForm, snmpProfileOptions, sshProfileOptions,
      snmpVersions, authProtocols, privProtocols, derivedLevel,
      devices, events, audits, currentReplicas, switchForm, portForm, whiteForm, wizard, retire,
      passwordDialog, roles, activeSwitches, pageMeta, roleType, login, logout, onUserCommand, changePassword, go,
      addProfile, resolveProfile, deactivateProfile,
      addSwitch, openRetire, retireSwitch, probeMacSource, probeSourceText, fmtTime, loadPorts, addPort, addWhite, toggleWhite, preview,
      confirmReplicas,
    }
  },
}).use(ElementPlus, { locale: ElementPlusLocaleZhCn }).mount("#app")
