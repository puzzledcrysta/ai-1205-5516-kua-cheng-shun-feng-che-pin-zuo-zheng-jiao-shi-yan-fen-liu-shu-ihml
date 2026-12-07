# 系统设计文档 · 跨城顺风车拼座正交实验分流与爽约超标熔断（`carpool_ab_arbiter`）

## 1. 系统定位与架构概览

- **领域**：AI/ML - 搜索与推荐
- **核心机制**：通过半开区间 `[low_bps, high_bps)` 与精确 `10000 bps` 校验管理正交实验层，结合优先级排序无关仲裁、独立加盐 BLAKE2b 分桶、最大偏置稳定 Softmax/G-test SRM 检测、爽约超标自动熔断回退基线、严格先验防泄漏 Welford CUPED 收益估算及 `global_config_hash` 跨模块缓存失效与 WAL 落账。
- **使用场景**：跨城顺风车拼座定价与绕路匹配实验流量分发，防止流量污染、样本比例失衡及爽约率超标带来的体验风险。
- **业务对象与输出**：对象：跨城顺风车拼座匹配请求与正交分层分桶配置版本；结果：零流量污染分流决策单与 SRM/爽约率超标自动熔断记录
- **运行与存储基线**：零第三方运行时依赖；持久化采用本地 SQLite WAL 事务与原子 JSON 快照写入，支持只读目录挂载下自动回退临时运行目录。

## 2. 子系统职责与模块边界

各功能子系统采用物理子包隔离，仅通过公开契约（`contracts.py` / `service.py` / `__init__.py`）交互，模块依赖保持严格有向无环图（DAG）。

| 子系统 | 核心职责 | 调用入口 | 关键源码 | 对应测试 |
| --- | --- | --- | --- | --- |
| `carpool_exp_registry` | 正交层万分比预算校验、半开桶边界校验、SQLite WAL 乐观锁与全局配置哈希 | 模块门面 `service.py` | `src/carpool_ab_arbiter/carpool_exp_registry/contracts.py` `src/carpool_ab_arbiter/carpool_exp_registry/registry_dao.py` `src/carpool_ab_arbiter/carpool_exp_registry/service.py` | `tests/test_carpool_exp_registry.py` |
| `noshow_guard_breaker` | 爽约率护栏监测、自动熔断回退基线臂并更新 SQLite WAL 熔断状态与配置哈希 | 模块门面 `service.py` | `src/carpool_ab_arbiter/noshow_guard_breaker/contracts.py` `src/carpool_ab_arbiter/noshow_guard_breaker/breaker_state.py` `src/carpool_ab_arbiter/noshow_guard_breaker/service.py` | `tests/test_noshow_guard_breaker.py` |
| `ride_layer_router` | 正交层指令生成、熔断与白名单确定性优先级仲裁及配置哈希路由缓存 | 模块门面 `service.py` | `src/carpool_ab_arbiter/ride_layer_router/contracts.py` `src/carpool_ab_arbiter/ride_layer_router/layer_arbiter.py` `src/carpool_ab_arbiter/ride_layer_router/service.py` | `tests/test_ride_layer_router.py` |
| `seat_bucket_assigner` | 跨城走廊独立加盐 BLAKE2b 万分比映射、半开分桶匹配与熔断兜底分流 | 模块门面 `service.py` | `src/carpool_ab_arbiter/seat_bucket_assigner/contracts.py` `src/carpool_ab_arbiter/seat_bucket_assigner/salted_hasher.py` `src/carpool_ab_arbiter/seat_bucket_assigner/service.py` | `tests/test_seat_bucket_assigner.py` |
| `carpool_srm_detector` | 稳定 Softmax/LogSumExp 权重归一化、卡方与 G-test SRM 检测及零曝光守护 | 模块门面 `service.py` | `src/carpool_ab_arbiter/carpool_srm_detector/contracts.py` `src/carpool_ab_arbiter/carpool_srm_detector/srm_statistics.py` `src/carpool_ab_arbiter/carpool_srm_detector/service.py` | `tests/test_carpool_srm_detector.py` |
| `fare_cuped_estimator` | 严格先验协变量防泄漏过滤、Welford 方差/协方差 CUPED 缩减与零曝光臂保护 | 模块门面 `service.py` | `src/carpool_ab_arbiter/fare_cuped_estimator/contracts.py` `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py` `src/carpool_ab_arbiter/fare_cuped_estimator/service.py` | `tests/test_fare_cuped_estimator.py` |
| `carpool_ab_ledger` | 分流决策与熔断回退记录 SQLite WAL 持久化、走廊分布统计与原子 JSON 导出 | 模块门面 `service.py` | `src/carpool_ab_arbiter/carpool_ab_ledger/contracts.py` `src/carpool_ab_arbiter/carpool_ab_ledger/ledger_writer.py` `src/carpool_ab_arbiter/carpool_ab_ledger/service.py` | `tests/test_carpool_ab_ledger.py` |

## 3. 边界条件与可靠性设计

下表汇总系统在数值计算、时间窗口、并发版本、数据隔离及状态同步等关键边界上的工程保护策略：

| 边界场景 | 异常风险与背景 | 工程实现方案 | 代码位置 | 验证测试 |
| --- | --- | --- | --- | --- |
| 规则优先级冲突仲裁 (`ride_layer_router`) | 乘客白名单、走廊定向与爽约熔断规则同层冲突；常见误区：按输入列表顺序覆盖，调换规则顺序即改变最终命中臂 | 按 `(-scope_rank, rule_id, target_arm)` 确定性仲裁，熔断优先级高于白名单 | `src/carpool_ab_arbiter/ride_layer_router/layer_arbiter.py:22` | `tests/test_ride_layer_router.py::TestRideLayerRouter::test_override_precedence_order_invariant` |
| 半开时间与数值区间边界 (`carpool_exp_registry`) | 实验桶边界值 `5000` 同时落入 `[0, 5000]` 与 `[5000, 10000]` 或区间留空；常见误区：使用闭区间判断或未检查连续无隙覆盖 | 强制校验半开区间 `[low_bps, high_bps)` 连续无重叠，发现重叠或间隙即抛 `BucketBoundaryError` | `src/carpool_ab_arbiter/carpool_exp_registry/registry_dao.py:23` | `tests/test_carpool_exp_registry.py::TestCarpoolExpRegistry::test_half_open_bucket_boundary_overlap_and_gap_rejected` |
| 离散配额舍入守恒分配 (`carpool_exp_registry`) | 调整实验臂配额后总流量不等于 `10000 bps` 造成流量黑洞；常见误区：仅校验单臂合法性而忽略层内配额总和 | 强制全层 `sum(high_bps - low_bps) == 10000`，不足或溢出即抛 `AllocationBudgetError` | `src/carpool_ab_arbiter/carpool_exp_registry/registry_dao.py:23` | `tests/test_carpool_exp_registry.py::TestCarpoolExpRegistry::test_layer_allocation_must_equal_10000_bps` |
| 极端得分数值溢出稳定性 (`carpool_srm_detector`) | 实验臂 logit 权重跨 `±500` 极端区间导致概率归一化溢出；常见误区：直接计算 `math.exp(x)` 触发 `OverflowError` 或全零 NaN | 最大值平移 `x - max(logits)` 并配合 `math.fsum`，与 60 位 Decimal 参考误差 `<1e-6` | `src/carpool_ab_arbiter/carpool_srm_detector/srm_statistics.py:10` | `tests/test_carpool_srm_detector.py::TestCarpoolSrmDetector::test_extreme_logits_softmax_matches_decimal_parity` |
| 单趟方差归约与零方差保护 (`fare_cuped_estimator`) | 跨城车费带 `1e5` 大偏置或分前历史车费协变量恒定零方差；常见误区：朴素 `E[XY]-E[X]E[Y]` 相消出错，或零方差除以 `var(X)` 抛零除异常 | Welford 单趟协方差归约并将 `var_x <= 1e-12` 时 `theta` 安全置 `0.0` | `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py:9` | `tests/test_fare_cuped_estimator.py::TestFareCupedEstimator::test_welford_1e5_offset_and_constant_covariate` |
| 时序防穿越与折外隔离 (`fare_cuped_estimator`) | 分流之后产生的行程特征或车费作为 CUPED 协变量传入；常见误区：不核对协变量时间戳与分流时刻关系，引入因果泄漏偏差 | 严格剔除 `covariate_ts >= assign_ts` 的样本并累加 `leakage_rejected_count` | `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py:53` | `tests/test_fare_cuped_estimator.py::TestFareCupedEstimator::test_rejects_post_assignment_covariate_leakage` |
| 空集与零正样本安全评测 (`fare_cuped_estimator`) | 熔断或冷启窗口下对照组/实验组某臂曝光量为 `0`；常见误区：直接计算均值差或相对提升触发 `ZeroDivisionError` | 显式识别零曝光臂返回 `ZERO_EXPOSURE_ARM` 并置 `zero_div_guarded=True` | `src/carpool_ab_arbiter/fare_cuped_estimator/cuped_math.py:79` | `tests/test_fare_cuped_estimator.py::TestFareCupedEstimator::test_zero_exposure_arm_guarded` |
| 版本与参数变更缓存自动失效 (`ride_layer_router`) | 实验层改配或爽约熔断触发后下游路由与分桶缓存仍返回旧分流；常见误区：缓存未绑定 `global_config_hash` 导致熔断未能实时生效 | `global_config_hash` 变化同步清空 `ride_layer_router` 与 `seat_bucket_assigner` 缓存并落入 `carpool_ab_ledger` | `src/carpool_ab_arbiter/ride_layer_router/service.py:23` | `tests/test_ride_layer_router.py::TestRideLayerRouter::test_config_hash_change_invalidates_router_cache` |

## 4. 核心不变式与一致性约束

- **版本与缓存一致性**：每次策略、词典、特征契约或权限配置发生发布或回滚，均生成确定性配置指纹并同步失效关联子系统缓存。
- **并发写原子性**：所有状态切换均在 SQLite WAL 事务内执行版本校验与原子落盘，过期提交直接拒绝并保留错误码。
- **数值与边界稳定性**：概率归一化、方差归约与空集指标计算均经过极端值保护，确保无 `NaN` / `Inf` 或除零异常。

## 5. 运行边界与非目标范围

- 本系统定位为单机离线自足的检索/推荐核心引擎（CLI + 标准库 HTTP 服务），不依赖外部消息队列、分布式向量库或第三方 Python 运行时包。
- 持久化状态默认写入本地 SQLite WAL 数据库与原子 JSON 快照文件；容器部署支持纯标准库跨架构（`arm64` / `amd64`）无网运行。
