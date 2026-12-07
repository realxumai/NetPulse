# trap 事件断流诊断 + `netpulse.sh` 启动陷阱复核（2026-11-29）

> 一句话结论：**现网 trap 链路有三个独立阻塞项：`TRAP_LISTENER_ENABLED=0`、firewalld 未放行
> `4162/udp`、`netpulse-trap-listener` 为 `inactive/disabled`；三项解除即恢复接收端，它只管
> 「起来、在听」，不以「哪台设备能发」为前提——有设备发就能收到，没有就在那监听等着，
> 页面会如实显示「接收端在跑，但一个包都没收到」（这是已知形状，不是故障）。设备侧 `target-host`/`notify-view`
> 与宿主机转发只影响「端到端有没有事件」，属于可选验收（§六 C），不属于恢复。`netpulse.sh` 在普通用户直接
> 运行时读不到 `root:root 600` 的 env，是另一个脚本可用性缺陷，不是 listener 未启动的充分原因。
> 本文把证据链、脚本缺陷与现网恢复顺序分开记录，供宿主机操作时照做。**

---

## 一、现象

- 系统运行很久，最近收不到任何 trap 事件。
- 其余 6 个 unit（api / worker / enforce-worker / maintenance-worker / beat / ops-worker）均 `active running`，唯独 trap 接收端异常。

## 二、证据链（全部只读查证，未改任何东西）

| 事实 | 数据 | 含义 |
|---|---|---|
| 最后一条 trap 事件 | `trap_events` 停在 `2026-11-25 00:37:57 UTC`（北京 11-25 08:37） | 此后 4 天多零事件 |
| 最后一个非零接收计数快照 | `trap_ingest` 心跳 `2026-11-25 00:39:04 UTC`，`packets_seen=326` | 只证明该进程截至此时累计收到 326 包；具体最后收包时刻要相邻快照差值或 `last_trap_at` |
| 心跳停止时刻 | `trap_ingest` 最后一行 `2026-11-26 08:26:24 UTC`（北京 16:26） | 进程之后不再写心跳 |
| 当前进程状态 | `netpulse-trap-listener` = `inactive (dead)` + `disabled` | 接收端没在跑 |
| 端口监听 | UDP 4162 / 162 无监听 | 没有 socket 在收包 |
| 当前 trap 开关 | 运行中 api 进程环境为 `TRAP_LISTENER_ENABLED=0`、`TRAP_LISTEN_PORT=4162` | 即使执行脚本也会被开关检查拒绝 |
| 当前防火墙 | `public` zone 只有 `51820/udp`，没有 `4162/udp` | 当前入站路径确实未放行 |

断流分两段：

1. **11-25 00:39 UTC 之后**：后续 `trap_ingest` 快照的 `packets_seen` 降到 0，说明进程在
   00:39 之后重启过，新进程直到 11-26 08:26 仍在写心跳，但没有再收到 UDP 包。
   `packets_seen` 是**进程内累计值**，不是每分钟增量；仅凭“进程活着但 0 包”不能区分
   firewalld 丢包与设备侧没有发送，必须有 `tcpdump`、设备 `display trapbuffer` 或
   `target-host` 配置证据才能定因。最后一条心跳 `self_loop_guard: degraded`（Redis 当时不可用，
   降级不影响收包）。
2. **11-26 08:26 UTC 之后**：心跳也停了，说明 listener 进程本身退出。

## 三、为什么「纳入统一启停」后还是没起来

`CHANGELOG 2026-11-27 20:08:38` 自己记着：当时 listener 已是 `inactive`/`disabled`、
UDP 4162 未监听。那次提交改的是**脚本、模板、文档**——把 `netpulse-trap-listener` 加进
`SERVICES`、env 模板写 `TRAP_LISTENER_ENABLED=1`，但**没有修改现网 env，也没有在宿主机真正执行
`enable` + `start`**。2026-11-29 只读复核进一步确认现网开关仍为 `0`，因此即使补跑脚本也会在
前置检查被拒绝。仓库口径是「7 个 unit 统一管」，本机实际仍是 6 个在跑、listener 没被拉起。

## 四、`scripts/netpulse.sh` 启动逻辑复核

### 4.1 脚本会启动 trap 接收吗？——会，但有前提

`netpulse.sh` 第 52 行：

```bash
SERVICES=(netpulse-api netpulse-worker netpulse-enforce-worker \
          netpulse-maintenance-worker netpulse-beat netpulse-ops-worker \
          netpulse-trap-listener)
```

`start` / `restart` / `stop` 经 `systemctl_do()` 遍历这个数组（第 365 行
`systemctl "$act" "${SERVICES[@]}"`），`status` 与 `enable` 也分别直接遍历同一数组。
所以 `start` 会把 listener 连同另外 6 个 unit 一起交给 systemd，不是「只起 Web 再单独补 trap」。

例外：`foreground` 分支只是临时 Web 进程，本就不含任何后台服务。

RUNBOOK 的标准启停命令使用 `sudo ./scripts/netpulse.sh ...`；root 执行时不会触发 env 可读性问题。
普通用户直接运行 `./scripts/netpulse.sh precheck/start` 会在 env 检查处失败，这是脚本可用性缺陷，
但不能据此证明 listener 未启动的根因就是 env 属主。

### 4.2 启动前的三道门

1. **`[ -r "$ENV_FILE" ]`**（第 332 行）：`/etc/netpulse.env` 不可读 → `missing=1`，直接退出，
   **根本走不到后面**。
2. **`require_trap_listener_enabled`**（第 337 行，函数第 88–94 行）：`TRAP_LISTENER_ENABLED`
   不是 `1` → 拒绝整个 `start`/`restart`，而不是跳过 trap 只起其他服务。**`--no-check` 只跳过
   依赖容器检查（第 339 行 `NOCHECK` 分支），跳不过 env 可读检查和 trap 开关检查。**
3. **依赖容器**：达梦 / Redis 必须先 `docker compose up -d`，脚本只查不起。

unit 自身（`netpulse-trap-listener.service`）`ExecStartPre` 等达梦 5236 就绪（90 秒）后跑
`python -m netpulse.trap_listener`；`Restart=on-failure`，开关没开时进程干净退出（`return 0`），
`on-failure` 不会对干净退出重启，所以不会有重启风暴。

### 4.3 不归脚本管的两件事

- **防火墙 UDP 4162/162**：unit 注释要求 `scripts/open-trap-firewall.sh <port>`；脚本内部会同时
  写运行时与 `--permanent` 规则。不要手工只执行一次不带 `--permanent` 的 `--add-port`，
  否则重启即失效（11-05 踩过）。`netpulse.sh` 完全不碰防火墙。
- **容器启动**：脚本只查不起。

## 五、独立脚本缺陷：普通用户直接读不到 `root:root 600` 的 env

这一条与 trap 断流分开处理。

| 项 | 2026-11-29 现网实际 | 说明 |
|---|---|---|
| `/etc/netpulse.env` 属主 / 权限 | **`root:root` `600`** | 与 `install_hint` 一致，不是异常属主 |
| unit `User=` | `xumai`（api / worker / beat / trap 全部） | systemd 先以 root 读 env，再降级到 `User=` |
| unit `EnvironmentFile=` | `/etc/netpulse.env` | unit 本身不受文件属主影响 |
| 普通用户直接跑脚本 | `./scripts/netpulse.sh precheck` 报「运行参数文件不可读」并退出 1 | `env_value()` 与 `prereqs()` 直接读文件，没有 sudo 兜底 |

矛盾链条：

1. `env_value()`（第 80–83 行）用当前 shell 用户**直接 `sed` 读** `/etc/netpulse.env`，
   **不套 sudo**。脚本里 `$SUDO` 只用在 `systemctl` / `journalctl`。
2. `prereqs()`（第 332 行）先用 `[ -r "$ENV_FILE" ]` 判断，普通用户因此提前退出。
3. RUNBOOK 的标准命令是 `sudo ./scripts/netpulse.sh ...`，root 执行时能读 env，所以这条缺陷
   **不是 listener 未启动的充分原因**；它影响的是普通用户直接执行 `precheck/start` 的可用性。
4. `install_hint` 要求 env 属主 `root:root 600`（env 内有达梦口令，不放宽组读权限面），因此
   脚本若坚持支持普通用户直接运行，就必须显式处理 sudo 读取，不能靠放宽文件权限解决。

## 六、修复方案

### A.0 恢复接收端（宿主机执行，必须按顺序；与设备侧无关）

> 三个阻塞项：开关 `0`、防火墙未放行、listener `inactive/disabled`。本节只解除这三项，
> **做完就算恢复**——接收端不依赖任何设备配置。端口两处一致即可：`TRAP_LISTEN_PORT` / firewalld 放行
> （宿主机转发是外部链路，归 §六 C）。

```bash
cd /opt/test/NetPulse

# 0. 只读预检：先记录现状，不输出 env 全文
stat -c '%U:%G %a %n' /etc/netpulse.env
systemctl is-active netpulse-trap-listener
systemctl is-enabled netpulse-trap-listener
ss -lunp | grep -E ':(4162|162)[[:space:]]' || true
sudo awk -F= '$1=="TRAP_LISTENER_ENABLED" || $1=="TRAP_LISTEN_PORT" {print}' /etc/netpulse.env
firewall-cmd --get-active-zones
firewall-cmd --zone=public --list-ports

# 1. 显式开启 trap（当前值为 0）；不要 cp 仓库模板覆盖现网 env
sudoedit /etc/netpulse.env
#    确认存在且为：
#    TRAP_LISTENER_ENABLED=1
#    TRAP_LISTEN_PORT=4162

# 2. 放行防火墙 UDP（脚本会同时写运行时与 permanent）
sudo bash scripts/open-trap-firewall.sh 4162
sudo firewall-cmd --zone=public --query-port=4162/udp
sudo firewall-cmd --permanent --zone=public --query-port=4162/udp

# 3. 起依赖容器并等就绪；up -d 返回不代表端口已可连，必须显式等
docker compose -f /opt/test/NetPulse/docker-compose.yml up -d
bash scripts/netpulse-wait-tcp.sh 90 127.0.0.1:5236 127.0.0.1:6379
sudo ./scripts/netpulse.sh precheck

# 4. 设置开机自启并重启：env 已修改，按 RUNBOOK 必须 restart 全部 7 个 unit
sudo ./scripts/netpulse.sh enable
sudo ./scripts/netpulse.sh restart
#    注意：Celery 温关机最长等 420 秒，安排操作窗口，不要 kill -9。

# 5. 基础验收——不需要任何设备参与（journald 普通用户看不到，必须 sudo）
systemctl is-active netpulse-trap-listener     # 期望 active
systemctl is-enabled netpulse-trap-listener    # 期望 enabled
sudo ss -lunp | grep -E ':4162[[:space:]]'     # 期望有监听
sudo journalctl -u netpulse-trap-listener -n 30 --utc -o short-iso --no-pager
#    等价：sudo ./scripts/netpulse.sh logs --service netpulse-trap-listener
#    期望看到两行：「USM 注册：{'local': N, 'device': M}；跳过：…；失败：0」
#                  「trap listener 监听 UDP/4162」
#    ★ 后一行打在 bind 之前（trap_listener.main 先 log 再 asyncio.run(run→start)），
#      绑定失败时它照样会出现——「在听」只认上面 ss 那条，不认这行日志。
#    M 为 0 说明 engineID 没回填（python -m netpulse.engine_id 预演），不算恢复完成。
#    再看 GET /api/v1/trap/stats（或「准入 → trap 事件」页）：隔 ≥ 10 秒读两次，
#    published_at 要推进（启动即发布一次，之后每 10 秒）、reconcile.ok=true。
#    此刻 packets_seen 多半是 0，页面空列表文案是「接收端在跑，但一个包都没收到
#    （查设备侧 trap destination）」——这是正确状态，不是故障。
```

**恢复完成的判据就是上面这几行**：`active` + `enabled` + `ss` 看到在听 + USM 注册 `失败：0` 且 `device` 非 0 + `published_at` 推进。
**`packets_seen=0` 不算未恢复**——它只说明此刻没有设备在发；有设备发时自然会动，端到端验证见 §六 C（可选）。
**`active` 但 `published_at` 不推进 / 页面显示「从未上报」**：是 listener 写不到 Redis，不是 listener 没起——回步骤 3 把 Redis 起好再 `restart`，**不回滚**。

### A.1 决策门（两道，每道都有「不通过往哪走」）

| 门 | 位置 | 通过判据 | 不通过 → |
|---|---|---|---|
| G1 | 步骤 3 之后、`restart` 之前 | `netpulse-wait-tcp.sh` 退 0 且 `netpulse.sh precheck` 退 0 | **不 restart**——此时 6 个 unit 一个都没动过，没有东西需要回滚；按 wait 脚本打印的处置把容器起好再来。env 与防火墙已改但尚未对运行中的服务生效，**不回滚它们** |
| G2 | 步骤 5 基础验收 | 上面「恢复完成的判据」全部成立 | 按下面「回滚触发形状」分：**只有重启循环才回滚** |

**回滚触发形状**（G2 不通过时只认这四种）：

0. `active` 且端口在听，但 `published_at` 不推进 / 页面「从未上报」→ **不回滚**，是 Redis 写不进去：回步骤 3 起容器、等 6379，再 `sudo systemctl restart netpulse-trap-listener`（只这一个 unit）。
1. `active` 且端口在听、只是没事件 → **保留**，恢复已完成；要不要追「设备为什么没发」是 §六 C 的事，不是故障。
2. `failed` 或**重启循环**（`systemctl show netpulse-trap-listener -p NRestarts` 持续增长，或 journal 每 5 秒一条 `Started`/`Failed`，对应 `Restart=on-failure` + `RestartSec=5`）→ 先看 journal 最后一条异常：是 5236 / 6379 连不上 → 回步骤 3，**不回滚**；否则 **回滚 R1–R5**。动之前先把 journal 存一份（`sudo journalctl -u netpulse-trap-listener --utc -o short-iso --no-pager > /tmp/trap-listener-$(date +%s).log`）。
3. `active` 但端口没在听 → 等 10 秒（`PUBLISH_INTERVAL_SEC=10`）再 `sudo ss -lunp` 一次，仍无 → 按形状 2 处理。

**不在本包回滚范围**：其余 6 个 unit 因 `restart` 起不来——env 里只改了 listener 读的那一个键（`system_switches.py` 该项 `restart=["netpulse-trap-listener"]`），它们起不来是别的原因，按 RUNBOOK §7 三段分诊，不要为了「恢复原状」去回滚 trap 这几项。

### A.2 回滚（按项、可验证；顺序固定）

| 项 | 命令 | 回滚后验收 |
|---|---|---|
| R1 止血 | `sudo systemctl stop netpulse-trap-listener` | `systemctl is-active` → `inactive`；`NRestarts` 不再增长 |
| R2 开关 | `sudoedit /etc/netpulse.env` 把 `TRAP_LISTENER_ENABLED` 改回 `0`，然后 `sudo systemctl restart netpulse-trap-listener` | 进程读到 0 后**干净退出**（`return 0`，`on-failure` 不会拉起）→ `inactive`，journal 无 `Failed`。**其余 6 个 unit 不用重启**；只有「系统 → 能力开关」页要等 api 重启才显示新值（它读进程环境）。**不能用 `netpulse.sh restart` 做这一步**——开关为 0 时 `require_trap_listener_enabled` 会拒绝整组 |
| R3 自启 | `sudo systemctl disable netpulse-trap-listener` | `systemctl is-enabled` → `disabled` |
| R4 防火墙 | 先 `firewall-cmd --get-active-zones` 确认步骤 2 实际写进了哪个 zone（脚本自动探测，不一定只有 `public`），再对该 zone：`sudo firewall-cmd --zone=<z> --remove-port=4162/udp` **与** `sudo firewall-cmd --permanent --zone=<z> --remove-port=4162/udp` | 两条 `--query-port=4162/udp` 都回 `no`。步骤 0 已记录此前 `public` 只有 `51820/udp`，所以这一条是回到原状，不是误删 |
| R5 对照 | 重跑步骤 0 的七条预检 | 与步骤 0 的记录逐项一致：env 属主仍是 `root:root 600`、开关 `0`、无 `4162` 监听、listener `inactive`/`disabled`、防火墙回到原样。再按 RUNBOOK §3 四条判据确认其余 6 个 unit 的采集没受影响 |

**回滚时不要做的**：不 `docker compose down`（丢 Redis 运行态，compose 文件注释写明）、不 `kill -9`（留残锁）、不 `cp` 模板覆盖 env、不 `chmod`/改属主 env、不 `deactivate` 任何设备。每次回滚在本文末尾记一行：时间、触发形状、回滚到哪一项（R1–R5）。

### B. 脚本层整改（2026-11-29 已落地，`scripts/netpulse.sh`）

1. **`env_value()` 三态**：新增 `env_load()`（`ENV_LOAD_HOW=direct|sudo`、`ENV_LOAD_WHY=missing_file|unreadable|sudo_denied|read_error`）与
   `ENV_READ_STATE=ok|missing|unreadable`。直接可读就用 `cat`；不可读且非 root 时用 **`sudo -n cat`**
   （`-n` 不能省：`status`/`precheck` 常在非交互终端跑，等口令会挂住）；sudo 失败**显式报错**，不折成空值。
   **值经全局 `ENV_VALUE` 返回，不写成 `$(env_value …)`**——命令替换是子 shell，三态变量会丢（初版就踩了，见 §八）。
2. **`prereqs()` 同步**：env 可读或 sudo 可读才继续；读不到时 `env_unreadable_hint()` 按「文件不存在（给装机命令）」
   与「存在但读不到（给提权重跑命令，并明确不要 chmod）」分两种处置。**`--no-check` 仍只跳过依赖容器那一段**，
   env 与 trap 开关永远检查。
3. **`install_hint` 消歧**：保留 `root:root 600` 并注明 unit 由 PID1 以 root 读入后降权；普通用户直接跑脚本读不到属正常。
4. **`precheck` 区分**：`PREREQ_ENV_PROBLEM=unreadable|trap_off`，前者提示「用 sudo 重跑，不要改权限」，
   后者提示「文件可读，去 `sudoedit` 改键」；两种都不再挂「先起依赖容器」这句（容器没问题时那是假归因）。
5. **反向用例**：`test/2026-11-29-trap-no-events/check_env_value.sh`，14 项全过（可直读 / 不可读但 sudo 可读 /
   sudo 被拒 / 键缺失 / 键=0 / 键=1 / 文件不存在 / `--no-check` 不跳过 / `trap_off` 分支 / 哨兵不泄漏）。
   它 `source` 真脚本（`NETPULSE_SCRIPT_LIB=1` 只加载函数），用假 sudo 模拟提权，不碰真实 `/etc/netpulse.env`。
   已接入 `scripts/run-regression.sh scripts`（`all` 也跑）。
6. 附带修正：`collect_switch_line` 与 `status` 末尾的「开关=1 而这里是 0」只在**确实读到开关=1**时才挂，
   读不到时显示「周期采集：不知道」。

### C. 端到端验收（可选；不属于恢复，依赖设备侧已配好）

> 只在需要证明「设备发了 → 本机解开了 → 落库了」时做。它依赖两样本包管不了的东西：宿主机
> UDP/162 → 本机 4162 的转发（本机内查不到，VM→宿主机→回本 VM 的发夹探测对 vmnat 无应答，
> 2026-11-05 留档）与设备侧 `target-host` + `notify-view`（§21.6 的下发能力，默认关、固件白名单 1/77，
> **是另一份授权，本包只读核、不下发**）。留档里配了的只有 `.26`（`id=111`，2026-11-19 `id=215/216`
> 实证 accepted）与 `.27`（`id=3172`，2026-11-06 `id=4/5`）；2026-11-07 预筛其余设备均未配。
> **不做这一步，接收端照样是恢复状态**——没有设备发时它就在那监听等着。

**C.1 设备侧只读核对**（先按 `trap_events` 最近几行的 `source_ip` 定「哪台在发」，再登那台；不下发任何配置）：

```text
display snmp-agent target-host                        # 目的地址须是宿主机 192.127.32.11
ping 192.127.32.11                                    # 设备到宿主机可达
display current-configuration | include notify-view   # 发 trap 的 usm 用户须有 notify-view
display trapbuffer                                    # 插拔后须出现 linkDown / linkUp
```

任一条不满足 = **设备侧阻塞**，与接收侧无关；要补配置走 §21.6 的 `trap-target` 指令包与它自己的授权。
注意这次 SSH 登录本身会让设备发 VTY 登录/登出 trap（`ignored_type`），会把下面的计数抬高。

**C.2 受控 Trap 的定义**（与 RUNBOOK §5.1 同一口径）：

| 项 | 规定 |
|---|---|
| 来源 | 已授权测试机（`.26` 或 `.27`，按 C.1 定）上一次人工插拔产生的真实 `linkDown` / `linkUp`。选口条件照 2026-11-05 留档：`role='user'`（`uplink` 会落 `suppressed_uplink`）、`mac_count=0`、不在管理 VLAN 成员里。**拔下约 2 秒再插回**，验证快速恢复；2026-11-30 起去抖键含事件类型，`link_down`/`link_up` 不互相合并，同类重复仍按 `DEBOUNCE_SEC=10` 抑制。其他设备不发是设备侧配置问题，不能拿来验收 |
| 不算受控 Trap | `test/2026-10-14-trap-v3-loopback/loopback_v3_trap.py`——它自带接收端、只验 PySNMP 回环，**不经过生产 listener**；USM 按设备 engineID 注册，本机造不出能通过验签的包。VTY 登录/登出也不行——`ignored_type` 只计数不落行 |
| 前置 | C.1 四条全部满足；`sudo tcpdump -ni any udp port 4162` 挂在本机上；**listener 重启后至少等 60 秒**（见「分诊」的 `suppressed_recent_collect`） |
| 观察点 | ① tcpdump 抓到来自该台设备 IP 的包；② `GET /api/v1/trap/stats` 里 `packets_seen` / `decoded_ok` **各增加 ≥ 2**、`rejected = packets_seen − decoded_ok` 的**增量不变**（为 0）、`reconcile.ok=true`、`last_trap_at` 推进；③ `trap_events` 新增 `link_down` / `link_up` 两行，`outcome=accepted`、`switch_id` 等于该台 id、`source_ip` 是设备自己的 IP（2026-11-19 实证 vmnat 不改写源 IP：`source_ip=192.127.241.26`） |
| 正常伴生 | `decoded_ok` 的增量会**大于 2**：一次插拔稳定伴生 **2 条 MSTP `ignored_type`**（2026-11-10 实测，只计数不落行），C.1 的 SSH 登录/登出再加 2 条。所以**不要把 `+2` 当硬断言**，断言的是 `rejected` 增量为 0 与两行 `accepted`。副作用：accepted 的链路事件会写一次 `trap_probe` 请求，该台会被催采一轮（`ENFORCE_MODE=off` 下只采集，不下发） |
| 分诊 | tcpdump 抓不到 → 宿主机转发（`display trapbuffer` 有而本机无包）/ 设备侧没发（`trapbuffer` 无）；抓到但 `rejected` 增量 = 包数 → USM / engineID 注册（`GET /api/v1/trap/stats` 的 `data.published.registration`）；`suppressed_recent_collect` → **只在 listener 启动后 60 秒内可能出现**：`Snapshot` 是进程启动时读一次、没有 `refresh()`（`trap_listener.py` `Snapshot` 注释），`decide()` 拿的 `last_collect_at` 是启动那一刻的值，`now − 它 < 60` 只在启动后一分钟内成立——所以 restart 完**等 60 秒再插拔**；若启动很久后还落这个结局，是意外，记下来单独查；`suppressed_uplink` → 选的口是上联，换口；`suppressed_debounce` → 同来源、同端口、同事件类型在 10 秒内重复；`link_down`/`link_up` 分槽，不会互相合并，若仍命中请核对是否同类连发 |

## 七、遗留提醒

- `self_loop_guard: degraded` 说明 Redis 当时不可用；依赖容器 `restart: "no"` 开机不自起，
  恢复 trap 前应确认 Redis 容器在跑。
- 当前 firewalld `public` zone 没有 `4162/udp`，这是已核实的现实阻塞项；但 11-25～11-26 的
  历史 0 包是否全由它造成，仍需抓包或设备侧证据，不能只凭“进程活着但 0 包”定因。
- 历史上有过 11-12～11-18 整段无数据先例，这条接收链路在本机反复停过；若收口只改脚本或模板、
  不把现网开关改成 `1`、不真正 `enable` + `restart`，还会再断。
- 本轮先修订诊断与处置文档、恢复现网接收端（§八），随后落地 §六 B 的脚本层整改（2026-11-29 晚）；
  **未执行任何 start/stop/restart 之外的变更**——恢复动作见 §八，回滚未触发。
- **顺带发现（不在本包范围，单独立项）**：`trap_listener.Snapshot` 只在进程启动时读一次、没有 `refresh()`，所以长时间运行的 listener 里「刚采过 60 秒不再催采」这条护栏实际上只在启动后一分钟内有效，之后 `last_collect_at` 是陈旧值、护栏等于关着；同理新登记设备 / 改过的端口角色在重启前对 listener 不可见。这是验收判据能成立的前提（restart 后等 60 秒），不是本机断流的原因，但应记入 V7 §3.3 的待办。

## 八、执行记录（2026-11-29 22:50～22:52，按 §六 A.0 落地）

> 用户在自己的终端执行步骤 1/2/4（本会话 sudo 被 `no_new_privs` 禁用）；步骤 3 由会话执行（容器本就在跑，`wait-tcp 5236/6379` 退 0）。**被禁的是本会话提权，不是操作本身**。

| 验收项 | 实测 | 结论 |
|---|---|---|
| `is-active` / `is-enabled` | `active` / `enabled`，`NRestarts=0`，`ActiveEnterTimestamp=22:50:00` | 通过 |
| UDP 监听 | `ss -lunp`：`UNCONN 0.0.0.0:4162` | 通过（以 `ss` 为准，journal 那行在 bind 前打） |
| 开关已生效 | `/proc/<pid>/environ` 读不到（带 `AmbientCapabilities` 的进程 `dumpable=0`，属正常）；改由 journal 「USM 注册」行反证——该行只在 `enabled()` 为真后才执行 | 通过 |
| USM 注册 | `{'local': 2, 'device': 77}；跳过：{}；失败：0`；Redis `registration` 里 `devices_without_engine_id: 0` | 通过 |
| 计数快照 | `published_at` 14:51:01Z → 14:51:21Z 推进；`packets_seen=0 / decoded_ok=0 / rejected=0`（对账 trivially 平） | 通过 |
| 防火墙 | `--query-port` 运行时与 permanent 均 `yes`（第一次查询遇到一次 firewalld dbus 超时，重试即正常） | 通过 |
| 其余 6 个 unit | api / worker / enforce / maintenance / beat / ops **全 `active`** | 通过 |
| 采集未受影响 | Redis `netpulse:collect:due` ZCARD = **77**，inflight 键在 | 通过 |

**结论：§六 A.0 的恢复判据全绿，接收端恢复完成。** `packets_seen=0` 属预期（截至验收时没有设备在发），**未做 §六 C 的端到端验证**——它需要授权测试机插拔配合，与本次恢复无关。若后续仍长期 0 包，按 §六 C 分诊。

## 九、§六 B 脚本层整改记录（2026-11-29 晚）

- 改动文件：`scripts/netpulse.sh`（三态读取、`prereqs` 同步、`precheck` 分处置、`install_hint` 消歧、
  测试钩子 `NETPULSE_SCRIPT_LIB` / `NETPULSE_ENV_FILE`）、`scripts/run-regression.sh`（新增 `scripts` 分组）。
- 反向用例：`test/2026-11-29-trap-no-events/check_env_value.sh`，**14 项全过**（`./scripts/run-regression.sh scripts` → OK）。
- 真机形态复核（以普通用户跑）：`precheck` 输出「读不到（sudo_denied），不是开关没开」并给提权命令，
  `status` 显示「周期采集：不知道」，末尾不再挂「开关=1 而这里是 0」的假归因。
- **没有重启任何 unit、没有改 `/etc/netpulse.env`**：本次只改脚本与文档，运行中的服务仍是 §八 恢复后的状态。
