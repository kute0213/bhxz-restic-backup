# 架构说明

> 对应版本：v0.1 设计稿
> 相关文档：[执行计划](PLAN.md) · [配置规范](CONFIG.md) · [接口契约](API.md) · [安全约束](SECURITY.md)

---

## 1. 分层

```
┌──────────────────────────────────────────────────────────┐
│  浏览器：Jinja2 首屏 + History API 无刷新 + fetch JSON    │
└───────────────┬──────────────────────────────────────────┘
                │ HTTP
┌───────────────▼──────────────────────────────────────────┐
│  app/web      页面路由（views/partials）+ 模板 + 静态资源 │
│  app/api      仅路由、入参校验、响应封装、鉴权装饰器      │
└───────────────┬──────────────────────────────────────────┘
                │ 函数调用（无跨层 SQL、无跨层拼命令）
┌───────────────▼──────────────────────────────────────────┐
│  app/services 业务编排：备份/保留/校验/恢复/告警/调度      │
└──────┬──────────────────────────────┬────────────────────┘
       │                              │
┌──────▼───────────────┐   ┌──────────▼───────────────────┐
│ app/core  restic 引擎 │   │ app/storage  持久化           │
│ command/runner/parser │   │ config_store / sqlite /       │
│ repository/backup/... │   │ log_store(门面→observability)  │
└──────┬───────────────┘   └───────────────────────────────┘
       │ subprocess（stdout 流式 NDJSON）
┌──────▼───────────────────────────────────────────────────┐
│  restic.exe（Windows，VSS 快照，仓库落本地磁盘）          │
└──────────────────────────────────────────────────────────┘

          ┌─────────────────────────────────────────────┐
          │ app/observability 统一日志（跨层基础设施）   │
          │ levels / record / formatters / context /     │
          │ sinks(Console·File·DuckDB) / manager / logger│
          └─────────────────────────────────────────────┘
```

依赖方向严格单向：`api → services → core/storage`，`web → api`。`core` 不感知 HTTP、不读配置库；`storage` 不拼命令行。

## 2. 各层职责边界

| 层 | 允许做 | 禁止做 |
|---|---|---|
| `app/web` | 渲染模板、返回 HTML 片段、加载静态资源 | 直接调用 restic、直接读写数据库 |
| `app/api` | 解析参数、调用 service、序列化响应 | 写业务判断、拼 restic 命令、直接执行 SQL |
| `app/services` | 编排多步骤流程、状态机、告警判定 | 直接 `subprocess`、直接打开 SQLite 连接 |
| `app/core` | 构造 argv、执行进程、解析输出、错误映射 | 读写业务数据库、依赖 Flask |
| `app/storage` | YAML/SQLite/DuckDB 读写、事务、锁 | 业务规则判断（如"是否该告警"） |
| `app/security` | 鉴权、加密、路径校验 | 组装业务响应 |

## 3. 进程与线程模型

- 单进程：`python cli.py serve` 启动 Flask，并在**同一主进程**内启动 APScheduler（`BackgroundScheduler`）。
- Waitress 默认 **32** 个工作线程（`--threads` / `RB_THREADS`）：日志页 SSE 长连接会各占一个线程，线程过少会出现 `Task queue depth` 告警。
- 线程池 `ThreadPoolExecutor(max_workers=普通并发 + VSS 并发 + 2)` 执行 restic 调用，默认 `2 + 1 + 2`。
- **两级槽位**：`services.gate`（普通，默认 2，1~16）与 `services.vss_gate`（VSS，默认 1，1~16）。备份线程按任务 `backup.read_mode`（`vss` / `normal`，空则取 `restic.default_read_mode`）先取 VSS 槽位再取普通槽位；**VSS 任务同时占用两种槽位**，因此 VSS 实际并发不会超过两者较小值。两者共用一个排队超时（`queue_timeout_minutes`），超时按 `QUEUE_TIMEOUT` 失败。
- 邮件发送在**独立子进程**（`multiprocessing` spawn）中执行 SMTP，主进程只用守护线程等待结果并更新告警发件箱，避免网络等待占住备份线程。
- **实时数据**：`RealtimeHub`（`app/services/realtime.py`）用一个采样线程每秒采集「磁盘容量 / 磁盘 IO / 运行中任务进度与速度」，广播给所有 SSE 订阅者；每个订阅者只有 4 帧小队列（满则丢旧帧）。前端所有页面共享**一条** `/api/stream` 连接，页面切换不会重建连接，浏览器标签关闭才断开。SSE 仍是同步生成器，每条连接仍占用一个 Waitress 工作线程，因此线程数默认 32。
- 每个任务持有 `TaskLock`（内存 `threading.Lock` + `data/temp/locks/<task_id>.lock` 文件锁），防止重复调度与手动触发叠加。
- **ID 策略**：任务、执行计划、保留策略、运行记录、审计与告警发件箱的 ID 全部由 `app/utils/snowflake.py` 生成，数据库不再使用 `AUTOINCREMENT`；旧库由 `sqlite._drop_autoincrement()` 重建主键表，历史行原样保留。
- 日志统一由 `app/observability` 处理：单例 `LoggingManager` 持有一个有界队列（默认 20000 条）与**唯一写线程**，批量分发到 Console / File / DuckDB 三个落点，DuckDB 因此保持单写者。
- 调度器与 Web 共享 service 实例，状态通过 SQLite 持久化，重启后依据 `runs` 表恢复展示，依据 cron 重建任务。

> 调度完全在主进程内：不存在独立的调度进程或 Windows 计划任务。守护手段（NSSM）只负责让主进程存活与崩溃重启，见 `docs/OPERATIONS.md`。

## 3.1 统一日志模块（`app/observability`）

| 文件 | 职责 |
|---|---|
| `levels.py` | `LogLevel` 枚举（DEBUG/INFO/WARN/ERROR）、别名归并与解析，级别比较只有这一处实现 |
| `record.py` | `LogRecord` 字段定义、本地时间生成 `now()`、统一格式 `format_ts()`、DuckDB 行转换 |
| `formatters.py` | `TextFormatter`（控制台/NSSM）与 `JsonFormatter`（文件采集） |
| `context.py` | 不可变 `LogContext`，`Logger.bind()` 派生带 task_id/run_id 的子记录 |
| `sinks.py` | `Sink` 基类 + `ConsoleSink` / `FileSink`（2MB 轮转）/ `DuckDBSink`（建表、写入、查询、统计、导出、清理） |
| `manager.py` | `LoggingManager`：级别过滤、队列、后台写线程、批量分发、`flush/stop`；`subscribe/unsubscribe` 供 SSE 实时推送；全局 `configure/get_manager/shutdown` |
| `logger.py` | `Logger` 门面：`debug/info/warn/error`，`get_logger(module)` |

约定：

- 控制台单行格式固定为 `[2026-12-21 00:39:49] [INFO] [config] [config.reloaded] 配置已重载`；带运行上下文时事件后追加 `[run#123]`；
- **CLI 的所有文本输出都是日志**：交互 shell、`shell -c`、`serve shell` 与 `run-task/check/forget/restore/reload/upgrade/reset-password` 均通过日志模块（模块 `cli`，事件 `cli.command` / `cli.output` / `cli.run.done` 等）输出，不存在裸 `print`；`shell -c ... --json` 关闭控制台落点，JSON 由 `print` 输出并另记一条 `extra.console=false` 的审计副本，保证脚本解析；
- `LoggingManager.enable_console()` 与 `services.log_store.enable_console()` 用于确保控制台落点存在：环境变量 `RB_LOG_CONSOLE=0` 只影响常驻面板，CLI 会主动补上控制台落点；
- 业务代码写日志**只允许**调用 `get_logger(...)` 或既有的 `services.log_store`（门面会转发到同一模块），禁止自行 `print`、自行取时间或用字符串拼级别；
- `app/storage/log_store.py` 只做签名兼容与查询转发，真正的格式化、级别、时间、落点全部在 `app/observability`；
- 查询语义（级别合法值、时间解析、分页上限、统计）在 `app/services/logs_service.py`，接口层只做路由；
- DuckDB 打不开时降级为 Console/File 落点，面板会通过 `meta.db_error` 明确提示原因，而不是显示空白；
- 实时推送：`LoggingManager._dispatch()` 在写落点后把同一批 `LogRecord.to_dict()` 推给所有订阅队列；`GET /api/logs/stream` 用 Flask `stream_with_context` 输出 SSE，首帧 `backlog` 为最近 100 条，随后逐条 `log`，15 秒心跳，生成器退出时自动退订；
- 向上分段加载：DuckDB 查询支持 `before_ts`（`ts < ?`），接口 `GET /api/logs/older` 按当前首条时间取更早一页，前端插入顶部并按高度差回填滚动位置。

## 3.2 配置与数据库自动升级（`app/upgrade.py`）

| 函数 | 职责 |
|---|---|
| `ensure_app_config()` | 递归对比 `default_app_config()` 补缺失键，并同步 config `version` |
| `migrate_task_config()` | 把 v0.4.x 的 `schedule`/`full_backup`/`verify`/`notify` 迁移为 `schedules` + `retention.rules`，并删除旧键 |
| `ensure_task_configs()` | 先迁移结构，再对比 `DEFAULT_TASK` 补缺失键，原子写回，不覆盖已有值 |
| `ensure_database()` | 执行 SQLite 建表/迁移；用 `DuckDBSink.open()` 复用建表与补列逻辑 |
| `run(dry_run)` | 汇总上述步骤并返回摘要（app 缺失键、各任务缺失键、数据库状态） |

`bootstrap.prepare()` 在初始化目录后立刻调用 `upgrade.run()`，因此**所有 CLI 命令与面板启动前都会自动执行一次**；`python cli.py upgrade [--dry-run]` 可单独检查。升级幂等，只补缺失键、不删用户数据。

## 3.3 任务模型与调度（v0.5.0）

- **任务 ID**：`app/utils/snowflake.py`（41 位毫秒 + 10 位 worker + 12 位序列），进程内互斥、时钟回拨钳制、worker 持久化到 `data/config/worker.id`；新建任务留空 ID 即自动生成。
- **执行计划列表** `schedules[]`：每项 `{id, name, enabled, action, cron, timezone, read_data_subset, prune, verify_paths}`；动作包括备份、仓库校验、恢复演练、保留清理。备份动作的增量/全量统一取任务级 `backup.mode`，计划内不再单独选择。
- **保留策略列表** `retention.rules[]`：每项自带 keep_* 规则，并可绑定多个 `{cron, timezone}` 定时任务；`run_after_backup` 控制备份后自动执行。
- **调度键**：`plan:<task_id>:<plan_id>` 与 `retention:<task_id>:<rule_id>:<index>`；`scheduler_service.sync()` 按键比对增删与 reschedule，`next_runs()` 返回计划/策略粒度的下次执行时间。
- **告警**：`alert_service` 只读取全局 `app_config.alerts` 与设置页收件人，不再读取任务内 `notify`。
- **执行详情页**：`/runs/<id>`（页面 + `GET /api/runs/<id>`）展示状态、退出码、进度、关联快照、明细 JSON，并提供该运行的日志入口 `/logs?run_id=`。

## 3.4 交互式 CLI（`app/cli`）

- 入口：`python cli.py shell`（REPL）或 `shell -c "指令"`（单次执行），与面板共用同一套 `Services`，不经过 HTTP。
- 分层：`registry.py`（命令对象、注册表、参数解析）→ `commands/*`（按领域拆分的处理函数）→ `helpers.py`（任务取用、确认、等待运行）→ `output.py`（表格/JSON/键值）。
- 解析：先做内置别名与会话别名展开，再按 1~3 个 token 做最长前缀匹配（支持 `tasks plan add` 这类多词命令）；未知参数与命令给出可用提示而不抛栈。
- 输出即日志：`output.py` 的每一行文本都转成一条 `cli.output` 日志（INFO/WARN/ERROR 随内容），由控制台落点打印统一前缀并同时写入 DuckDB 与 `app.log`；`RB_LOG_CONSOLE=0` 时通过 `LogStore.enable_console()` 补回控制台落点，保证命令输出可见。
- 只读/写入边界：所有写操作都走 `TaskService`、`StorageService` 等既有服务，因此与面板共享校验、原子写、热重载与审计。
- 命令审计：执行前后写入 `cli.command` / `cli.command.done` / `cli.command.failed`（含耗时、失败原因），口令参数脱敏；`--json` 单次模式下审计记录带 `console=false`，只落库不打印。

## 4. 请求处理链路（以"立即备份"为例）

1. `POST /api/tasks/<id>/backup` → 鉴权 → 参数校验。
2. `backup_service.start(task_id, trigger="manual")`：拿锁 → 建 `runs` 记录（`queued`）→ 提交线程池 → 立刻返回 `run_id`。
3. 前端进入任务详情页或执行详情页 `/runs/<id>`，`GET /api/runs/<run_id>` 每 2 秒轮询，渲染进度条。
4. 线程内：探测仓库 → 必要时 init → `restic backup` 流式解析 → 更新 `runs` 进度字段（每 1 秒节流写库）→ 刷新快照缓存 → 结束更新最终状态。
5. 成功后按各保留策略的 `run_after_backup` 异步执行 forget，独立 `runs` 记录。
6. `alert_service.evaluate(run)`：失败/磁盘满 → 入 `alert_outbox` → 邮件线程发送 → 记录结果。

## 5. 状态机

`runs.status`：

```
queued → running → success
                 ├→ partial      （有错误但快照已生成）
                 ├→ failed
                 └→ canceled     （面板取消 / 超时）
```

`tasks_index.enabled`：`true / false`，禁用任务仍保留配置与历史，调度器跳过。

## 6. 错误码映射（`core/errors.py`）

| 场景 | 退出码/特征 | error_code | 处理 |
|---|---|---|---|
| 密码文件错误 | 1 + `wrong password` | `REPO_AUTH` | 不重试，立即告警 |
| 仓库不存在 | 1 + `unable to open config file` | `REPO_MISSING` | 自动 init 后重试一次 |
| 磁盘满 | 1 + `No space left` / WinError 112 | `DISK_FULL` | 立即中止 + 高优先告警 |
| VSS 不可用 | 1 + `failed to create snapshot` | `VSS_FAIL` | 提示检查卷影复制服务/权限 |
| 源路径消失 | 1 + `no such file or directory` | `SOURCE_MISSING` | 告警，标记任务为需关注 |
| 被锁定 | 1 + `repository is already locked` | `REPO_LOCKED` | 保留策略/仓库整理自动 `unlock` 后重试一次；仍失败才告警，提示手动解锁 |
| 超时 | 本地计时 | `TIMEOUT` | 终止进程树 + 告警 |
| 其他 | 非 0 | `RESTIC_FAIL` | 原文写入日志与告警正文 |

## 7. 可用性设计

- 启动自检失败（找不到 restic、目录不可写、非管理员）→ 面板顶部持续红条，备份按钮禁用。
- 配置热重载：`POST /api/system/reload`，或 config_store 检测到 `data/config/tasks` mtime 变化后 3 秒内自动重载。
- 所有写文件（配置、导出）走「临时文件 → `os.replace`」，避免半截文件。
- 备份是唯一会显著占用磁盘的动作，`backup_root` 与 `logs` 应分盘，均在 `app.yaml` 中配置路径。

## 7.1 仓库路径解析

统一备份位置只有一个来源：`app.yaml` 的 `paths.backup_root`。

```
task.repository (null)        →  <backup_root>/<task.id>
task.repository (绝对路径)    →  原样使用（自定义）
task.password_file (null)     →  <passwords_root>/<task.id>.key
```

- 解析发生在 `task_service` 载入配置时，结果（`repository_effective` / `password_file_effective`）写入内存任务对象与 `tasks_index` 缓存。
- `core/command.py` 只接受解析后的绝对路径，不做任何默认值补全，保证「每次命令参数完整明确」。
- 修改 `backup_root` 会重算所有默认模式任务的解析结果，因此必须走影响预览 + 显式 `apply_mode`，并复查 `path_guard`（不与源重叠、不与他任务重复、不为盘符根）。

## 8. 数据一致性

| 数据 | 真实源 | 一致性策略 |
|---|---|---|
| 任务配置 | `data/config/tasks/*.yaml` | 文件为准；`tasks_index` 仅缓存，重建可恢复 |
| 快照列表 | restic 仓库 | `snapshots_cache` 可丢弃，面板可主动刷新 |
| 运行记录 | SQLite `runs` | 进程崩溃后启动时把 `running` 标记为 `interrupted` |
| 日志 | DuckDB | 允许丢失极少量 DEBUG；INFO 以上同步写 |
