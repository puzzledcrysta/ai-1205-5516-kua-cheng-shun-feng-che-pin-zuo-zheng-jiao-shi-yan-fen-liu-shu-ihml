# 契约规范 · carpool_ab_arbiter

## 1. SQLite WAL 持久化表

`ArbiterStoreConfig` 在 `PRAGMA journal_mode=WAL` 下维护三张核心表：

1. `exp_layer_configs`：`layer_id`（主键）、`layer_order`、`revision`（乐观锁版本）、`config_hash`、`layer_json`（含 `salt` 与半开分桶区间 `[low_bps, high_bps)`）、`updated_ms`。
2. `breaker_trip_log`：`trip_key`（`layer_id::arm_id`）、`layer_id`、`arm_id`、`tripped`、`noshow_rate`、`sample_count`、`reason`、`config_hash`、`tripped_ms`。
3. `ab_decision_ledger`：`ledger_seq`、`request_id`、`passenger_id`、`corridor`、`config_hash`、`cache_epoch`、`assignments_json`、`created_ms`。

## 2. 仲裁优先级顺序

| 优先级作用域 | 权重 | 说明 |
|---|---:|---|
| `breaker_trip` | `300` | 爽约熔断生效时强制压制实验臂并回退该层基线臂 |
| `passenger` | `200` | 乘客级定向白名单 |
| `corridor` | `100` | 跨城走廊灰度定向 |
| `seat_tier` | `50` | 拼座座位数分层规则 |
| `default` | `10` | 默认加盐 BLAKE2b 万分比哈希分桶 |

## 3. 跨模块配置哈希传播

`carpool_exp_registry` 发布新层级配置或 `noshow_guard_breaker` 触发/恢复熔断后，重新计算 `global_config_hash`，并通过 `CarpoolAbEngine.sync_caches()` 同步失效 `ride_layer_router` 与 `seat_bucket_assigner` 的内存缓存、递增 `cache_epoch`，并由 `carpool_ab_ledger` 落盘审计。
