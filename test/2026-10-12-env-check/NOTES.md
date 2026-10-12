# 2026-10-12 环境就绪核查

## 验证目的

确认拉取 `117f003` 之后，本机是否具备启动一期骨架的全部条件；起 Redis 并跑通 `backend/tests`。

## 环境

- Windows / Python 3.14.5（`backend/.venv`，48 个锁定依赖）
- 达梦 DM8：容器 `dm8-NetPulse`，宿主端口 5236，数据目录 `dm8/dm8_data`（实例 `DM8_NETPULSE`）
- Redis：容器 `netpulse-redis-1`，宿主端口 6379，镜像 `redis:7-alpine`（服务端 7.4.11）
- 注意：另有容器 `dm8-single` 跑在 30236，挂的是 `D:\test\dm8\dm8_data`（另一个实例，**没有** `NETPULSE` 用户和表）。代码 `make_engine()` 固定连 `127.0.0.1:5236`，连的是 `dm8-NetPulse`。

## 结论

1. Redis 已按 `docker-compose.redis.yml` 启动，`redis-cli ping` 返回 `PONG`；用 `CELERY_BROKER_URL` 默认值 `redis://127.0.0.1:6379/0` 直连 `PING -> True`，`netpulse.celery_app` 的 broker 与 `collect` 队列路由读取正常。
2. 达梦连通，`test_dm` 的 11 项全部能跑（此前是整类 skip）。
3. 全量 `python -m unittest discover -s tests`：**35 项中 34 通过、1 失败**。
4. 失败项 `test_change_own_password_keeps_session_identity` 的根因**不是环境缺失，也不是达梦差异**，而是测试对共享开发库有残留数据的隐含假设：
   - 断言 `select(AuditLog).where(action == "change_password").one()` 要求恰好一行；
   - 而库里已存在 `admin` 的历史行（`id=74`，2026-10-11 由界面上「修改密码」产生，`_wipe()` 只删 `username in (USER, CLIENT)` 的行，删不到它）；
   - 本次测试又写入一行 → 两行 → `MultipleResultsFound`。
   - 属于测试数据隔离缺陷，改法是断言按 `username` 过滤。

## 是否已回写到 V7

否。以上均为本机环境与测试隔离问题，不涉及 V7 的设计或约束，无需回写。测试断言的修复是否提交，见 `CHANGELOG.md` 对应条目。
