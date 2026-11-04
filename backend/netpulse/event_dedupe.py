"""`unauthorized` 与它的决策行按小时去重（2026-11-04，V7 §27 补的那一句）。

## 为什么要有这一层

`detection_events` 是「每一轮快照」的写法在整轮时代勉强成立（一轮 90 秒、每台一条），
逐设备轮询之后变成**同一个 MAC 在同一个口上，每台每 150 秒写两行**：
settle 侧一行 `unauthorized`（`collect_store.persist_switch`），判定侧一行
`no_policy` / `uplink_only` / `skipped_protected` / `enforce_held`
（`collect_worker.decision_events` → `persist_decision_events`）。实测近 24 小时
`unauthorized` 51890 行 + 决策侧 53390 行，告警页（`services.list_events`，取最新 200 条）
被同一件事刷满，真变化反而看不见。

**这一层只处理 `unauthorized` 一族**。`offline` / `disappear` / `appear` / `move` /
`mac_flap` 是状态变化，每次出现都要留痕，一律不去重。

## 三条不可回退的时序判据

1. **晚于幂等栅栏**：`persist_switch` 先判 `switches.last_poll_token`，栅栏不过时一行都不写。
   占键必须在那之后——否则一次重复投递就白白吃掉这一小时的那条告警。
2. **占键与写库同生死**：`poll_switch_task` 整个任务只有一次 commit，`LedgerRace`
   与任何异常都会回滚整笔（`celery_app`）。所以**调用方必须在失败路径把本次占的键删掉**
   （`release()`），否则「键占了、行没落库」= 这一小时这条告警永久丢失。
   这与 §27 的降级口径同向：**重复的代价小于漏推**。
3. **Redis 不可用照写**：与 `alert_digest._claim` 完全一致——读不到键就当没去过重。
   不做缓存、不静默跳过。

## 键的形态

`netpulse:evt:unauth:{source}:{switch_id}:{mac}:{slot}`

- `source` 取 `settle` 或 `decision`：**两侧各留一条**，而不是全篇只留一条。
  合成一把键会把判定侧整行吃掉，运维就看不见「为什么这条没发下去」——
  那恰恰是这层最容易出事的地方（`skipped_not_access` / `voice_vlan_present` 这类护栏原因）。
- `slot`：有位置时用 `port_ifindex`；**非终端那一类事件里 `switch_id`/`port_ifindex` 都是
  `NULL`**（`settle_switch` 只带 `reason`），这时用 `reason` 当槽位、`switch_id` 用
  **本轮轮询的那一台**——否则所有非终端事件塌成同一把键，跨台互相吞。
- TTL 3600 秒，与 §27 的 `alert_digest.DEDUPE_TTL_SEC` 同值（"每小时最多报一次同一件事"）。
  键里含 switch 与 port，所以 MAC 换口/换台自然另起一条，**不需要清理任务**。

许可边界：本模块自写，不引用 §1.6 任一产品的实现（SolarWinds 侧的对应物是
`remoteJobErrorSuppressionInterval=1h`，只借「按小时抑制重复」这一条语义，已在 §1.6 留痕）。
"""

from __future__ import annotations

KEY_PREFIX = "netpulse:evt:unauth:"

#: 与 §27 的 `alert_digest.DEDUPE_TTL_SEC` 同值。**两处不共享常量**是因为
#: 一处是外发通道的去重、一处是落库前的去重，生命周期不同；**改 TTL 必须两处一起改**，
#: 这条要写进 CHANGELOG，别让它变成「界面每小时一条、告警每轮一条」那种不一致。
TTL_SEC = 3600

SOURCE_SETTLE = "settle"
SOURCE_DECISION = "decision"


def key_for(source: str, polling_switch_id: int, event: dict) -> str | None:
    """一把事件 → 它的去重键。**返回 None = 这一类不去重。**

    两侧的 `event_type` 形状不同，判据要分开写清楚，不许靠一个 `== "unauthorized"` 通吃：

    - **settle 侧**只有 `unauthorized` 一族进过去重；同一批里混进了别的类型
      （调用方传错也算）一律不去重——**少去重一类是噪声，多去重一类是漏报**。
    - **decision 侧**的行 `event_type` 是**判定原因**（`no_policy` / `uplink_only` /
      `skipped_protected` / `enforce_held` / `skipped_quota` …），由
      `collect_worker.decision_events` 从 `unauthorized` 事件派生，每一行都对应
      「某个未授权 MAC 在某个口上的一次判定」，所以整批按同一把键去重。
      但 `stale_collect_events` / `binding_violation_events` / `drift_events`
      **不属于这一批**，调用方必须在传进来之前把它们分开。
    """
    mac = event.get("mac")
    if not mac:
        return None
    event_type = event.get("event_type")
    if source == SOURCE_SETTLE:
        if event_type != "unauthorized":
            return None
    elif not event_type:
        return None
    switch_id = event.get("switch_id")
    port = event.get("port_ifindex")
    if port is not None and switch_id is not None:
        slot = str(int(port))
    else:
        # 非终端那一类：没有位置，用 reason 当槽位，台用本轮轮询的那一台。
        # decision 侧的 `event_type` 本身就是 reason，两条路落在同一个槽位上。
        slot = str(event.get("reason") or event_type or "unknown")
        switch_id = polling_switch_id
    return f"{KEY_PREFIX}{source}:{int(switch_id)}:{mac}:{slot}"


def _iter_keys(source: str, polling_switch_id: int, events: list[dict]):
    """`(index, key)`；**不去重的行也占位**，所以这里只 yield 有键的。"""
    for index, event in enumerate(events):
        key = key_for(source, polling_switch_id, event)
        if key is not None:
            yield index, key


def filter_events(client, polling_switch_id: int, events: list[dict], *,
                  source: str, ttl_sec: int = TTL_SEC,
                  claims: list[str] | None = None) -> tuple[list[dict], int]:
    """丢掉这一小时内已经写过的那几行，返回 `(保留的事件, 被去重掉的条数)`。

    `claims` 传一个列表进来，本函数把**本次新占的键**追加进去；调用方必须在事务
    回滚时把这些键 `release()` 掉（判据 2）。不传 `claims` 的调用方等于接受
    「回滚会吞掉这一小时的告警」——**只有测试夹具可以这样用**。

    Redis 为 None 或抛异常时**原样返回全部事件**（判据 3）。
    """
    if client is None or not events:
        return list(events), 0
    keys = list(_iter_keys(source, polling_switch_id, events))
    if not keys:
        return list(events), 0
    try:
        pipe = client.pipeline()
        for _, key in keys:
            pipe.set(key, 1, nx=True, ex=int(ttl_sec))
        results = pipe.execute()
    except Exception:                                     # noqa: BLE001
        return list(events), 0
    drop: set[int] = set()
    for (index, key), ok in zip(keys, results):
        if not ok:
            drop.add(index)                # 这一小时内已经写过
        elif claims is not None:
            claims.append(key)
    kept = [event for index, event in enumerate(events) if index not in drop]
    return kept, len(drop)


def release(client, keys: list[str]) -> int:
    """回滚路径把本次占的键删掉，让下一轮重新报。返回删除数（观测用）。"""
    if client is None or not keys:
        return 0
    try:
        return int(client.delete(*keys))
    except Exception:                                     # noqa: BLE001
        return 0
