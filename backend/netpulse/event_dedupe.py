"""`unauthorized` 与它的决策行按小时去重（2026-11-04，V7 §27 补的那一句）。

## 为什么要有这一层

`detection_events` 是「每一轮快照」的写法在整轮时代勉强成立（一轮 90 秒、每台一条），
逐设备轮询之后变成**同一个 MAC 在同一个口上，每台每 150 秒写两行**：
settle 侧一行 `unauthorized`（`collect_store.persist_switch`），判定侧一行
`no_policy` / `uplink_only` / `skipped_protected` / `enforce_held`
（`collect_worker.decision_events` → `persist_decision_events`）。实测近 24 小时
`unauthorized` 51890 行 + 决策侧 53390 行，告警页（`services.page_events`，取最新 200 条）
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
- `slot`：有位置时用 `port_ifindex`，`switch_id` 用事件自带的那一台。
- **无位置时 `switch_id` 段固定写 `0`、`slot` 用 `reason`**（`settle_switch` 只带 `reason`，
  那类事件的 `switch_id`/`port_ifindex` 都是 `NULL`）。这一段 2026-11-24 改过口径，
  与旧版相反：旧版把 `switch_id` 填成**本轮轮询的那一台**，理由是「否则所有台塌成同一把键、
  跨台互相吞」；实际数据证明那个理由是错的——同一个未授权 MAC 在 N 台上做逐设备轮询，
  每台都会产出**业务字段完全相同**的一行（`switch_id` 从未落库、`detail` 都是
  `uplink_only`），聚合掉的那些行在告警页上与留下的那一行**不可区分**，运维看到的信息量
  没有任何损失（实测：462 个 `(source, mac)` 平均摊在 15.8 台上，最大 47 台；
  24 小时 125321 条无位置行里 96% 是这条倍数链放大的）。代价只有一条，明码记在这里：
  「这个 MAC 在上联口被看到」这件事，**N 台里只在 6 小时内报一次**，不再逐台报。
- TTL 双档：**有位置**键 3600 秒，与 §27 的 `alert_digest.DEDUPE_TTL_SEC` 同值
  （"每小时最多报一次同一件事"）；**无位置**键 21600 秒（6 小时）——那一类本来就是
  「上联口可见、定位不到接入口」的持续性状态，按小时重报没有信息增量。
  键里含 switch 与 port，所以 MAC 换口/换台自然另起一条，**不需要清理任务**。

许可边界：本模块自写，不引用 §1.6 任一产品的实现（SolarWinds 侧的对应物是
`remoteJobErrorSuppressionInterval=1h`，只借「按小时抑制重复」这一条语义，已在 §1.6 留痕）。
"""

from __future__ import annotations

KEY_PREFIX = "netpulse:evt:unauth:"

#: **有位置**键的 TTL，与 §27 的 `alert_digest.DEDUPE_TTL_SEC` 同值。**两处不共享常量**
#: 是因为一处是外发通道的去重、一处是落库前的去重，生命周期不同；**改这个值必须两处一起改**，
#: 这条要写进 CHANGELOG，别让它变成「界面每小时一条、告警每轮一条」那种不一致。
TTL_SEC = 3600

#: **无位置**键的 TTL（6 小时）。有位置键仍与 `alert_digest.DEDUPE_TTL_SEC` 同值 3600；
#: 无位置键走这个更长的一档，理由见模块 docstring「键的形态」最后一节。
#: 它**不参与**上面那条「两处一起改」的约定——外发通道没有这一档。
TTL_UNLOCATED_SEC = 21600

#: 无位置事件在键里占的台号段。**固定 0**，不再用本轮轮询的那一台。
UNLOCATED_SLOT = 0

SOURCE_SETTLE = "settle"
SOURCE_DECISION = "decision"


def _terms(source: str, polling_switch_id: int,
           event: dict) -> tuple[str, int] | None:
    """一把事件 → `(去重键, TTL 秒)`。**返回 None = 这一类不去重。**

    「有没有位置」**只在这里判一次**，`key_for` 与 `_iter_keys` 都走这一条判据——
    两份判据走散就会出现「键取一套、TTL 取另一套」。

    两侧的 `event_type` 形状不同，判据要分开写清楚，不许靠一个 `== "unauthorized"` 通吃：

    - **settle 侧**只有 `unauthorized` 一族进过去重；同一批里混进了别的类型
      （调用方传错也算）一律不去重——**少去重一类是噪声，多去重一类是漏报**。
    - **decision 侧**的行 `event_type` 是**判定原因**（`no_policy` / `uplink_only` /
      `skipped_protected` / `enforce_held` / `skipped_quota` …），由
      `collect_worker.decision_events` 从 `unauthorized` 事件派生，每一行都对应
      「某个未授权 MAC 在某个口上的一次判定」，所以整批按同一把键去重。
      但 `stale_collect_events` / `binding_violation_events` / `drift_events`
      **不属于这一批**，调用方必须在传进来之前把它们分开。

    `polling_switch_id` 保留形参是为了不动 5 个调用点的签名，**不再参与拼键**：
    无位置事件的台号段固定 `UNLOCATED_SLOT`（理由见模块 docstring）。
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
        return (f"{KEY_PREFIX}{source}:{int(switch_id)}:{mac}:{str(int(port))}",
                TTL_SEC)
    # 非终端那一类：没有位置，用 reason 当槽位、台号段固定 0。
    # decision 侧的 `event_type` 本身就是 reason，两条路落在同一个槽位上。
    slot = str(event.get("reason") or event_type or "unknown")
    return (f"{KEY_PREFIX}{source}:{UNLOCATED_SLOT}:{mac}:{slot}",
            TTL_UNLOCATED_SEC)


def key_for(source: str, polling_switch_id: int, event: dict) -> str | None:
    """一把事件 → 它的去重键。**返回 None = 这一类不去重。**（TTL 用 `_terms` 拿）"""
    terms = _terms(source, polling_switch_id, event)
    return terms[0] if terms else None


def _iter_keys(source: str, polling_switch_id: int, events: list[dict]):
    """`(index, key, ttl)`；**不去重的行也占位**，所以这里只 yield 有键的。

    每条键带**自己的** TTL：同一批里可能既有有位置事件（3600）又有无位置事件（21600）。
    """
    for index, event in enumerate(events):
        terms = _terms(source, polling_switch_id, event)
        if terms is not None:
            yield index, terms[0], terms[1]


def filter_events(client, polling_switch_id: int, events: list[dict], *,
                  source: str, ttl_sec: int | None = None,
                  claims: list[str] | None = None) -> tuple[list[dict], int]:
    """丢掉**各自 TTL 窗口内**已经写过的那几行，返回 `(保留的事件, 被去重掉的条数)`。

    `ttl_sec` 缺省 `None` = 按每条键自己的 TTL（有位置 3600 / 无位置 21600）；
    传了值就**覆盖全部键**（观测/压测用，生产调用点没有一个传它）。

    `claims` 传一个列表进来，本函数把**本次新占的键**追加进去；调用方必须在事务
    回滚时把这些键 `release()` 掉（判据 2）。不传 `claims` 的调用方等于接受
    「回滚会吞掉这一档窗口内的告警」——**只有测试夹具可以这样用**。

    Redis 为 None 或抛异常时**原样返回全部事件**（判据 3）。
    """
    if client is None or not events:
        return list(events), 0
    keys = list(_iter_keys(source, polling_switch_id, events))
    if not keys:
        return list(events), 0
    try:
        pipe = client.pipeline()
        for _, key, ttl in keys:
            pipe.set(key, 1, nx=True,
                     ex=int(ttl if ttl_sec is None else ttl_sec))
        results = pipe.execute()
    except Exception:                                     # noqa: BLE001
        return list(events), 0
    drop: set[int] = set()
    for (index, key, _ttl), ok in zip(keys, results):
        if not ok:
            drop.add(index)                # 这一档窗口内已经写过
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
