> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# carpool_ab_arbiter · 跨城顺风车拼座正交实验分流与爽约超标熔断

Python 3.11 纯标准库后端工程，面向跨城顺风车拼座匹配场景：实现正交分层万分比（10000 bps）半开区间分桶、白名单与熔断优先级仲裁、加盐确定性哈希分流、稳定 Softmax/G-test SRM 样本比例失衡检测、爽约率超标自动回退基线熔断、防泄漏 Welford CUPED 方差缩减及 SQLite WAL 台账落盘。

## 快速运行

```bash
# 运行全部单元测试
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v

# 运行正交分流演进演示与爽约熔断/SRM/CUPED 退化演示
PYTHONPATH=src python3 -m carpool_ab_arbiter.cli demo
PYTHONPATH=src python3 -m carpool_ab_arbiter.cli degraded

# 启动标准库 HTTP API 服务（默认端口 8000，Compose 映射 18516:8000）
PYTHONPATH=src python3 -m carpool_ab_arbiter.server
```

## HTTP API 端点

- `GET /healthz`：存活检查与全局 `global_config_hash` 状态
- `GET /routes`：列出全部注册路由
- `GET /ab/registry/active`：查看正交实验分层配置与当前熔断实验臂
- `POST /ab/registry/publish`：校验半开区间 `[low_bps, high_bps)` 与精确 `10000 bps` 预算并发布层级配置
- `POST /ab/route/assign`：执行优先级仲裁与加盐哈希分流，写入决策台账
- `GET /ab/route/decision`：按 `request_id`（可选 `config_hash`）回查并重领已确认的曝光决定
- `POST /ab/srm/evaluate`：执行卡方 / G-test SRM 检验与零曝光护栏
- `POST /ab/breaker/evaluate`：评估实验臂爽约率并自动熔断回退基线
- `POST /ab/cuped/estimate`：执行前验协变量防泄漏过滤与 Welford CUPED 收益评估
- `GET /ab/ledger/records`：查询 SQLite WAL 分流台账与走廊暴露分布（支持 `request_id` / `corridor` 过滤）
