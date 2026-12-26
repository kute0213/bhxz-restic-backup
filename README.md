# Windows 服务器增量备份系统

restic 引擎 + Python 编排 + Flask 管理面板。增量去重备份、VSS 热备份、定时全量基线、保留策略、校验与恢复演练、失败邮件告警、MCSM 风格可视化面板。

**当前版本：v0.9.4（代码已实现，可在 Windows 上按 [验证清单](docs/VERIFICATION.md) 验收）。**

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
| [docs/CLI.md](docs/CLI.md) | 交互式 CLI 手册：全部命令、参数、别名与示例 |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | 更新日志 |
| [docs/TECH_DEBT.md](docs/TECH_DEBT.md) | 技术债说明：现存妥协、风险、还债路线图（大白话版） |

## 一句话安装

```powershell
winget install --id restic.restic -e
pip install -r requirements.txt
python cli.py serve     # http://127.0.0.1:8000  登录只需密码：admin1324
python cli.py shell     # 交互式命令行控制台（Tab 补全，输出即日志、带统一前缀）
python cli.py serve shell   # 面板 + 控制台同进程（MCSM 可下发命令，日志照常输出）
```

## 核心约定

- 面板为**白色 + 深灰**设计语言：白色内容区 + 深灰侧栏，MCSM 风格卡片与居中弹窗；登录页只需输入管理员密码；
- 任务配置唯一真实源：`data/config/tasks/*.yaml`，热重载生效；
- 任务 ID 由**雪花算法**自动生成（`app/utils/snowflake.py`，41+10+12 位，进程内单调、worker 落盘），创建后不可修改；执行计划、保留策略、运行记录、审计与告警发件箱同样使用雪花 ID，数据库不再有自增主键；
- 每个任务有**执行计划列表**：可自由添加多条计划，各自配置动作（备份 / 仓库校验 / 恢复演练 / 保留清理）、cron、时区与参数；备份动作的增量/全量由任务级 `backup.mode` 决定；
- 所有 cron 输入都使用**统一可视化编辑器弹窗**（每天多个时间 / 每 N 小时 / 每 N 分钟 / 每周 / 每月 / 自定义），实时预览表达式；
- 保留策略同样是列表：每条策略独立配置 keep_* 规则，并可绑定**多个定时任务**或仅在备份成功后执行；
- 告警（收件人、最低级别、成功通知、冷却）统一在**设置页**配置，任务里不再单独设置；
- 统一备份位置：全局设一个 `backup_root`，新建任务默认把仓库放在 `<backup_root>/<任务ID>`，任务也可自定义目录；
- 每次运行都有独立的**执行详情页**（`/runs/<id>`）：状态、退出码、进度、快照、明细 JSON 与该运行日志入口；
- 元数据 SQLite（`data/db`），结构化日志 DuckDB（`data/logs`），仓库密码默认 `data/passwords`，临时与导出在 `data/temp`、`data/exports`；
- 日志面板走 **SSE 实时推送**（首帧 100 条，滚到顶部向上加载更早），任务/快照/运行记录统一分段加载；
- **实时监控**：磁盘容量、磁盘读写速度、运行中任务速度通过 `/api/stream` 每秒推送，前端全站共享一条 SSE 连接，无轮询；
- **CLI 的所有输出都是日志**：统一头部 `[2026-12-21 00:39:49] [INFO] [cli] [cli.output] 内容`，同时写入 DuckDB 与 `app.log`，可用 `logs tail` 回看；`--json` 单次模式保持纯净；
- **普通并发默认 2、VSS 并发默认 1**：设置页「系统」可分别调 1~16，保存后立即生效；
- **备份数据读取模式可选**：全局默认（VSS / 非 VSS）+ 任务级覆盖；VSS 备份同时占用一个 VSS 槽位和一个普通槽位；
- **排队超时可配置**：全局 `queue_timeout_minutes`（默认 15 分钟）+ 任务级覆盖，超时运行标记 `QUEUE_TIMEOUT`；
- **残留锁自动化解**：保留策略（`forget`）与仓库整理（`prune`）遇到 `REPO_LOCKED` 时，先等待 2 秒并执行 `restic unlock`（仅清残留锁，不带 `--remove-all`），再重试一次；仍失败才标记失败并告警；
- 调度由面板主进程内的 APScheduler 承担（不另起进程、不用 Windows 计划任务），守护进程用 NSSM 保证存活；
- 备份链路对源目录只读，验收阶段用 SHA256 清单证明零改动。

## 代码结构

```
app/
├── api/        # /api/* 路由与错误处理（auth/tasks/runs/snapshots/restore/verify/logs/settings/system）
├── web/        # Jinja2 页面 + /partials/* 片段 + static（css / js / js/modules）
├── core/       # restic 命令构建、进程执行、NDJSON 解析、错误码映射
├── services/   # 任务、备份、保留、校验、恢复、告警、邮件、调度、存储位置、日志查询
├── observability/  # 统一日志：级别/时间/格式/上下文/落点(控制台·文件·DuckDB)/管理器/Logger
├── storage/    # config_store(YAML) / sqlite(dao) / log_store(日志门面)
├── security/   # 单密码认证、Fernet 加密、路径防护
├── utils/      # 时间、字节、cron、任务锁、雪花 ID（snowflake.py）
├── cli/        # 交互式命令控制台（registry / output / shell / commands）
└── upgrade.py  # 自动升级：补配置缺省键、迁移旧任务结构、迁移数据库（cli.py 每个命令运行前执行）
cli.py          # serve / run-task / check / forget / restore / reload / upgrade / reset-password
update.py       # 一键更新：下载最新源码合并覆盖（data/ 强保护）+ 清理过时文件
```

前端 JS 同样分层：`views/*` 只写页面逻辑，通用能力拆在 `js/modules/`（`dom` 查询、`format` 格式化、`toast` 提示、`modal` 弹窗、`cron` 计划、`logs` 日志渲染），`ui.js` 仅做统一出口。

## 常用命令

```powershell
python cli.py serve                    # 启动面板 + 主进程内调度
python cli.py serve shell              # 面板与交互式控制台同进程（日志继续输出，适合 MCSM）
python cli.py shell                    # 进入交互式控制台（推荐）
python cli.py shell -c "status"        # 单次执行一条指令
python cli.py shell -c "tasks list --json" --json
python cli.py run-task prod-web        # 手动触发一次备份（按任务 backup.mode；加 --full 强制全量）
python cli.py check prod-web --subset 5%
python cli.py restore prod-web latest D:\restore\prod-web          # 默认拍平目录
python cli.py restore prod-web latest D:\restore\prod-web --keep-structure  # 保留 restic 原结构
python cli.py forget prod-web          # 手动执行保留策略
python cli.py upgrade --dry-run        # 检查配置/数据库是否需要补键与迁移
python cli.py reset-password           # 本地重置管理员密码
```

> 所有命令在运行前都会自动执行一次 `upgrade`（幂等，只补缺失键），见 [配置规范 §6](docs/CONFIG.md)。

## 更新

服务器上直接跑一键更新脚本（纯标准库，无需 git，无需停服务）：

```powershell
python update.py --dry-run     # 预演：只打印将覆盖 / 将删除的文件
python update.py               # 正式更新
python cli.py upgrade          # 自动补齐配置缺省键并迁移数据库（幂等，重启也会自动执行）
nssm restart ResticBackup      # 重启面板进程使新代码生效
```

- **`data/` 整棵目录绝不覆盖、绝不删除**（SQLite、DuckDB 日志、restic 仓库、仓库密码、会话密钥都在其中）；
- 代码文件按 GitHub 最新源码合并覆盖，并自动删除新版已删除的多余文件；
- 39 个镜像并发测速（整体 ≤ 2 秒），只用最快的合法 ZIP 下载；失败不切换镜像/分支，而是整轮重新测速 + 重新下载，默认无限重试（2s 起线性退避）；镜像全为 0 速度或返回非 ZIP 时自动重测，最多 3 轮；
- 依赖安装 `uv` → `pip` → `ensurepip` 三级兜底，兼容 `uv run python update.py` 与无 pip 的精简虚拟环境；
- 保护名单另含 `.git`、虚拟环境、`.env*`、`start.*`、`.uploads`；结果写入 `data/logs/update.log`；
- 常用参数：`--dry-run`（预演只跑一轮）、`--branch dev`、`--no-pip`、`--quiet`（或 `RB_UPDATE_QUIET=1`）。细节见 [运维手册 §7](docs/OPERATIONS.md)。
