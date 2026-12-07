# 架构与核心设计 · carpool_ab_arbiter · 跨城顺风车拼座正交实验分流与爽约超标熔断

- **运行栈**：Python 3.11 标准库（CLI + HTTP JSON API + SQLite WAL）
- **核心机制**：通过半开区间 `[low_bps, high_bps)` 与精确 `10000 bps` 校验管理正交实验层，结合优先级排序无关仲裁、独立加盐 BLAKE2b 分桶、最大偏置稳定 Softmax/G-test SRM 检测、爽约超标自动熔断回退基线、严格先验防泄漏 Welford CUPED 收益估算及 `global_config_hash` 跨模块缓存失效与 WAL 落账。
- **业务场景**：跨城顺风车拼座定价与绕路匹配实验流量分发，防止流量污染、样本比例失衡及爽约率超标带来的体验风险。

## 子系统与模块边界

| 子系统 | 核心职责 | 核心源码 | 单元测试 |
| --- | --- | --- | --- |
| `carpool_exp_registry` | 正交层万分比预算校验、半开桶边界校验、SQLite WAL 乐观锁与全局配置哈希 | `src/carpool_ab_arbiter/carpool_exp_registry/contracts.py` `src/carpool_ab_arbiter/carpool_exp_registry/registry_dao.py` `src/carpool_ab_arbiter/carpool_exp_registry/service.py` | `tests/test_carpool_exp_registry.py` |
| `noshow_guard_breaker` | 爽约率护栏监测、自动熔断回退基线臂并更新 SQLite WAL 熔断状态与配置哈希 | `src/carpool_ab_arbiter/noshow_guard_breaker/contracts.py` `src/carpool_ab_arbiter/noshow_guard_breaker/breaker_state.py` `src/carpool_ab_arbiter/noshow_guard_breaker/service.py` | `tests/test_noshow_guard_breaker.py` |
| `ride_layer_router` | 正交层指令生成、熔断与白名单确定性优先级仲裁及配置哈希路由缓存 | `src/carpool_ab_arbiter/ride_layer_router/contracts.py` `src/carpool_ab_arbiter/ride_layer_router/layer_arbiter.py` `src/carpool_ab_arbiter/ride_layer_router/service.py` | `tests/test_ride_layer_router.py` |
| `seat_bucket_assigner` | 跨城走廊独立加盐 BLAKE2b 万分比映射、半开分桶匹配与熔断兜底分流 | `src/carpool_ab_arbiter/seat_bucket_assigner/contracts.py` `src/carpool_ab_arbiter/seat_bucket_assigner/salted_hasher.py` `src/carpool_ab_arbiter/seat_bucket_assigner/service.py` | `tests/test_seat_bucket_assigner.py` |
| `carpool_srm_detector` | 稳定 Softmax/LogSumExp 权重归一化、卡方与 G-test SRM 检测及零曝光守护 | `src/carpool_ab_arbiter/carpool_srm_detector/contracts.py` `src/carpool_ab_arbiter/carpool_srm_detector/srm_statistics.py` `src/carpool_ab_arbiter/carpool_srm_detector/service.py` | `tests/test_carpool_srm_detector.py` |
| `fare_cuped_estimator` | 严格先验协变量防泄漏过滤、Welford 方差/协方差 CUPED 缩减与零曝光臂保护 | `src/carpool_ab_arbiter/fare_cuped_estimator/contracts.py` `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py` `src/carpool_ab_arbiter/fare_cuped_estimator/service.py` | `tests/test_fare_cuped_estimator.py` |
| `carpool_ab_ledger` | 分流决策与熔断回退记录 SQLite WAL 持久化、走廊分布统计与原子 JSON 导出 | `src/carpool_ab_arbiter/carpool_ab_ledger/contracts.py` `src/carpool_ab_arbiter/carpool_ab_ledger/ledger_writer.py` `src/carpool_ab_arbiter/carpool_ab_ledger/service.py` | `tests/test_carpool_ab_ledger.py` |

## 关键工程约束与不变量

| 约束编号 | 边界场景与工程实现 | 实现位置 | 回归测试 |
| --- | --- | --- | --- |
| INV-01 | `ride_layer_router`：乘客白名单、走廊定向与爽约熔断规则同层冲突：按 `(-scope_rank, rule_id, target_arm)` 确定性仲裁，熔断优先级高于白名单 | `src/carpool_ab_arbiter/ride_layer_router/layer_arbiter.py:22` | `tests/test_ride_layer_router.py::TestRideLayerRouter::test_override_precedence_order_invariant` |
| INV-02 | `carpool_exp_registry`：实验桶边界值 `5000` 同时落入 `[0, 5000]` 与 `[5000, 10000]` 或区间留空：强制校验半开区间 `[low_bps, high_bps)` 连续无重叠，发现重叠或间隙即抛 `BucketBoundaryError` | `src/carpool_ab_arbiter/carpool_exp_registry/registry_dao.py:23` | `tests/test_carpool_exp_registry.py::TestCarpoolExpRegistry::test_half_open_bucket_boundary_overlap_and_gap_rejected` |
| INV-03 | `carpool_exp_registry`：调整实验臂配额后总流量不等于 `10000 bps` 造成流量黑洞：强制全层 `sum(high_bps - low_bps) == 10000`，不足或溢出即抛 `AllocationBudgetError` | `src/carpool_ab_arbiter/carpool_exp_registry/registry_dao.py:23` | `tests/test_carpool_exp_registry.py::TestCarpoolExpRegistry::test_layer_allocation_must_equal_10000_bps` |
| INV-04 | `carpool_srm_detector`：实验臂 logit 权重跨 `±500` 极端区间导致概率归一化溢出：最大值平移 `x - max(logits)` 并配合 `math.fsum`，与 60 位 Decimal 参考误差 `<1e-6` | `src/carpool_ab_arbiter/carpool_srm_detector/srm_statistics.py:10` | `tests/test_carpool_srm_detector.py::TestCarpoolSrmDetector::test_extreme_logits_softmax_matches_decimal_parity` |
| INV-05 | `fare_cuped_estimator`：跨城车费带 `1e5` 大偏置或分前历史车费协变量恒定零方差：Welford 单趟协方差归约并将 `var_x <= 1e-12` 时 `theta` 安全置 `0.0` | `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py:9` | `tests/test_fare_cuped_estimator.py::TestFareCupedEstimator::test_welford_1e5_offset_and_constant_covariate` |
| INV-06 | `fare_cuped_estimator`：分流之后产生的行程特征或车费作为 CUPED 协变量传入：严格剔除 `covariate_ts >= assign_ts` 的样本并累加 `leakage_rejected_count` | `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py:53` | `tests/test_fare_cuped_estimator.py::TestFareCupedEstimator::test_rejects_post_assignment_covariate_leakage` |
| INV-07 | `fare_cuped_estimator`：熔断或冷启窗口下对照组/实验组某臂曝光量为 `0`：显式识别零曝光臂返回 `ZERO_EXPOSURE_ARM` 并置 `zero_div_guarded=True` | `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py:79` | `tests/test_fare_cuped_estimator.py::TestFareCupedEstimator::test_zero_exposure_arm_guarded` |
| INV-08 | `ride_layer_router`：实验层改配或爽约熔断触发后下游路由与分桶缓存仍返回旧分流：`global_config_hash` 变化同步清空 `ride_layer_router` 与 `seat_bucket_assigner` 缓存并落入 `carpool_ab_ledger` | `src/carpool_ab_arbiter/ride_layer_router/service.py:23` | `tests/test_ride_layer_router.py::TestRideLayerRouter::test_config_hash_change_invalidates_router_cache` |
| INV-09 | `carpool_ab_ledger`：同一订单并发重试或重放读取重复计曝光：以 `(request_id, config_hash)` 唯一键幂等落账，命中既有记录直接返回且 `exposure_created=False` | `src/carpool_ab_arbiter/carpool_ab_ledger/ledger_writer.py` | `tests/test_exposure_decision_audit.py::TestExposureDecisionAudit::test_concurrent_retries_do_not_double_count_exposure` |
| INV-10 | `carpool_ab_ledger`：首次分流刚算出、尚未落账即遇熔断：落账事务内读取当前熔断臂并在提交时裁定，命中新熔断臂的决定改判到基线并记 `ADJUDICATED_TO_BASELINE`，未命中熔断臂的旧决定照常保留 | `src/carpool_ab_arbiter/carpool_ab_ledger/ledger_writer.py` | `tests/test_exposure_decision_audit.py::TestExposureDecisionAudit::test_uncommitted_decision_adjudicated_when_trip_races_commit` |
| INV-11 | `seat_bucket_assigner`：熔断压制了乘客/走廊规则指向的臂时实际落到基线，却因基线本身未被熔断而不计回退：`LayerDirective.breaker_fallback` 标记熔断赢家，分桶强制记 `BREAKER_TRIPPED_OVERRIDE_TO_BASELINE` 与 `was_tripped_fallback=True` | `src/carpool_ab_arbiter/ride_layer_router/layer_arbiter.py` `src/carpool_ab_arbiter/seat_bucket_assigner/salted_hasher.py` | `tests/test_exposure_decision_audit.py::TestExposureDecisionAudit::test_passenger_and_corridor_conflict_baseline_booked_as_fallback` |
| INV-12 | `seat_bucket_assigner`：规则更新后旧归因对新单失效，即便新单仍分进同一实验臂：分桶缓存键纳入命中规则签名，更新规则即清缓存递增 `cache_epoch`，台账按单记录 `winning_rule_id` | `src/carpool_ab_arbiter/seat_bucket_assigner/service.py` | `tests/test_exposure_decision_audit.py::TestExposureDecisionAudit::test_rule_update_reattributes_even_when_arm_is_unchanged` |
| INV-13 | `CarpoolAbEngine`：已确认决定在熔断后仍需可重领：`GET /ab/route/decision` 与 `replay_decision` 按订单回查原决定并原样返回，不再按最新熔断状态重判；新接订单则按当前 `global_config_hash` 重新分流且不进停用臂 | `src/carpool_ab_arbiter/__init__.py` | `tests/test_exposure_decision_audit.py::TestExposureDecisionAudit::test_confirmed_decision_replayable_after_trip` |
