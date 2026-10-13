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
          notice.value = parts.join("；")
        }
        await refresh()
      } catch (exc) {
        error.value = exc.message
      } finally {
        busy.value = false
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
      // 改档案
      editProfileVisible, editProfileRow, editProfileKind, editProfileForm,
      editProfileName, editProfileRevision, editProfileRefs, editProfileHas,
      openEditProfile, saveProfile,
      // 改绑档案
      rebindVisible, rebindRow, rebindForm, rebindName, openRebind, saveRebind,
      // 台账搜索与筛选
      filteredSwitches, switchQuery, switchStatusFilter, switchSourceFilter, switchStateFilter,
      // 探测时效与采集时间
      probeAge, fmtCollect,
      addSwitch, openRetire, retireSwitch, probeMacSource, probeSourceText, fmtTime, loadPorts, addPort, addWhite, toggleWhite, preview,
      confirmReplicas,
    }
  },
}).use(ElementPlus, { locale: ElementPlusLocaleZhCn }).mount("#app")
