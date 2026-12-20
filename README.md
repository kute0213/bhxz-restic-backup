# Windows 服务器增量备份系统

restic 引擎 + Python 编排 + Flask 管理面板。增量去重备份、VSS 热备份、定时全量基线、保留策略、校验与恢复演练、失败邮件告警、MCSM 风格可视化面板。

**当前版本：v0.2.0（代码已实现，可在 Windows 上按 [验证清单](docs/VERIFICATION.md) 验收）。**

## 快速导航

| 文档 | 说明 |
|---|---|
| [docs/README.md](docs/README.md) | 主文档：安装 restic、初始化仓库、配置任务、常驻服务、首次并行验证 |
| [docs/PLAN.md](docs/PLAN.md) | 执行计划：目标、已确认决策、目录结构、关键流程、实施阶段与验收标准 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层架构、线程模型、状态机、错误码映射 |
| [docs/CONFIG.md](docs/CONFIG.md) | 应用配置与任务配置全字段规范 |
| [docs/API.md](docs/API.md) | 接口契约与页面路由 |
| [docs/SECURITY.md](docs/SECURITY.md) | 源只读、路径防护、密钥与审计硬约束 |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | 常驻部署、告警规则、故障处理、灾备 |
| [docs/VERIFICATION.md](docs/VERIFICATION.md) | Windows 首次并行验证与故障演练清单 |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | 更新日志 |

## 一句话安装

```powershell
winget install --id restic.restic -e
pip install -r requirements.txt
python cli.py serve     # http://127.0.0.1:8000  admin / admin1324
```

## 核心约定

- 任务配置唯一真实源：`data/config/tasks/*.yaml`，热重载生效；
- 统一备份位置：全局设一个 `backup_root`，新建任务默认把仓库放在 `<backup_root>/<任务ID>`，任务也可自定义目录；
- 元数据 SQLite（`data/db`），结构化日志 DuckDB（`data/logs`），仓库密码默认 `data/passwords`，临时与导出在 `data/temp`、`data/exports`；
- 调度由面板主进程内的 APScheduler 承担（不另起进程、不用 Windows 计划任务），守护进程用 NSSM 保证存活；
- 备份链路对源目录只读，验收阶段用 SHA256 清单证明零改动。

## 代码结构

```
app/
├── api/        # /api/* 路由与错误处理（auth/tasks/runs/snapshots/restore/verify/logs/settings/system）
├── web/        # Jinja2 页面 + /partials/* 片段 + static（css / js / views）
├── core/       # restic 命令构建、进程执行、NDJSON 解析、错误码映射
├── services/   # 任务、备份、保留、校验、恢复、告警、邮件、调度、存储位置
├── storage/    # config_store(YAML) / sqlite(dao) / log_store(DuckDB)
├── security/   # 单密码认证、Fernet 加密、路径防护
└── utils/      # 时间、字节、cron、任务锁
cli.py          # serve / run-task / check / forget / restore / reload / reset-password
```

## 常用命令

```powershell
python cli.py serve                    # 启动面板 + 主进程内调度
python cli.py run-task prod-web        # 手动触发一次备份（排障用）
python cli.py check prod-web --subset 5%
python cli.py restore prod-web latest D:\restore\prod-web
python cli.py forget prod-web          # 手动执行保留策略
python cli.py reset-password           # 本地重置管理员密码
```
