# 契约规范 · carpool_ab_arbiter

## 1. SQLite WAL 持久化表

`ArbiterStoreConfig` 在 `PRAGMA journal_mode=WAL` 下维护三张核心表：

1. `exp_layer_configs`：`layer_id`（主键）、`layer_order`、`revision`（乐观锁版本）、`config_hash`、`layer_json`（含 `salt` 与半开分桶区间 `[low_bps, high_bps)`）、`updated_ms`。
2. `breaker_trip_log`：`trip_key`（`layer_id::arm_id`）、`layer_id`、`arm_id`、`tripped`、`noshow_rate`、`sample_count`、`reason`、`config_hash`、`tripped_ms`。
3. `ab_decision_ledger`：`ledger_seq`、`request_id`、`passenger_id`、`corridor`、`config_hash`、`cache_epoch`、`assignments_json`、`created_ms`，以及曝光决定审计列 `decision_status`（`CONFIRMED` / `ADJUDICATED_TO_BASELINE` / `ADJUDICATED_ORIGINAL_UPHELD`）、`computed_ms`（决定算出时刻）、`adjudication`（裁定原因）。`(request_id, config_hash)` 唯一，保证同单同版本不重复计曝光。

## 2. 曝光决定生命周期

| 阶段 | 说明 |
|---|---|
| 计算 | 生成路由计划与加盐分桶结果，`computed_ms` 记录算出时刻，`winning_rule_id` 记录本单命中的规则 |
| 提交 | 落账事务内读取当前熔断状态与 `global_config_hash` 后裁定：命中新熔断臂则改判基线并记 `ADJUDICATED_TO_BASELINE`，否则保留原决定 |
| 确认 | 写入 `CONFIRMED` 记录；同单同版本重试/重放直接返回既有记录，不新增曝光 |
| 重领 | 已确认决定通过 `GET /ab/route/decision?request_id=...` 原样取回，熔断后仍可重领；新接订单按当前版本重新分流且不进停用臂 |

## 3. 仲裁优先级顺序

| 优先级作用域 | 权重 | 说明 |
|---|---:|---|
| `breaker_trip` | `300` | 爽约熔断生效时强制压制实验臂并回退该层基线臂 |
| `passenger` | `200` | 乘客级定向白名单 |
| `corridor` | `100` | 跨城走廊灰度定向 |
| `seat_tier` | `50` | 拼座座位数分层规则 |
| `default` | `10` | 默认加盐 BLAKE2b 万分比哈希分桶 |

## 4. 跨模块配置哈希传播

`carpool_exp_registry` 发布新层级配置或 `noshow_guard_breaker` 触发/恢复熔断后，重新计算 `global_config_hash`，并通过 `CarpoolAbEngine.sync_caches()` 同步失效 `ride_layer_router` 与 `seat_bucket_assigner` 的内存缓存、递增 `cache_epoch`，并由 `carpool_ab_ledger` 落盘审计。
