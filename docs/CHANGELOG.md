# 更新日志

本文件记录本系统的所有重要变更，格式参考 Keep a Changelog，版本号遵循语义化版本。

## [Unreleased]

### Planned
- 远程仓库支持（SFTP / S3）与连接测试
- 快照文件级浏览与单文件恢复向导
- 备份容量趋势图与周报（DuckDB 聚合）
- 多操作员账号体系（当前明确不做）

---

## [0.9.4] - 2026-12-26

### Changed
- **重写 `update.py` 一键更新脚本**：
  - 镜像注册表统一为 `DIRECT_PROVIDERS` / `_PREFIX_PROXIES` / `_HOST_MIRRORS` 三类入口，展开为带 `{repo}` / `{branch}` 占位符的模板，共 39 个镜像并发测速（单镜像 2 秒、整体 ≤ 2 秒）。
  - 去掉「先查 commit SHA 再下载固定版本」与「失败回退 main/master」两段逻辑：始终下载分支最新归档，请求带 `Cache-Control: no-cache`，只用测速最快的合法 ZIP 镜像下载一次。
  - 失败后不再切换镜像 / 分支，而是**完全重新执行整轮流程**（重新测速 + 重新下载），默认无限重试并线性退避（2s 起、封顶 15s）；测速结果全为 0 或非 ZIP 时自动重测，最多 3 轮。
  - 依赖安装升级为 `uv` → `python -m pip` → `ensurepip` 自举三级兜底，兼容 `uv run python update.py` 与无 pip 的精简虚拟环境。
  - 新增项目标记校验（`cli.py` / `requirements.txt` / `app/settings.py`），压缩包缺少标记文件直接判为无效包；进度显示改为自动选择 B/KB/MB/GB 单位。
  - 保留并强化 `data/`、`.uploads/` 等运行期数据的覆盖与清理双重保护，仍支持 `--dry-run`（预演只跑一轮）、`--no-pip`、`--quiet` / `RB_UPDATE_QUIET=1`，成功结果继续写入 `data/logs/update.log`。

---

## [0.9.3] - 2026-12-23

### Fixed
- **备份后清理偶发 `REPO_LOCKED`**：保留策略（`forget`）和仓库整理（`prune`）命中仓库锁时，先自动执行一次 `restic unlock`（不带 `--remove-all`，只清理残留锁，不会删除仍在运行进程的锁），等待 2 秒后重试一次；只有重试仍失败才标记失败并告警。日志新增 `retention.unlock_attempt` / `retention.unlock_done` / `retention.unlock_failed` 事件。

---

## [0.9.2] - 2026-12-23

### Changed
- **移除所有「输入实例 / 任务 ID」二次验证**：删除任务、恢复、unlock、删除仓库不再要求手动输入任务 ID 或请求体带 `confirm_task_id`，改为前端弹窗一次点击确认。
- 危险操作的安全保障保留在服务端：登录鉴权、参数校验、删除仓库的路径越界检查（必须位于统一备份根目录下，或为自定义仓库模式）、审计留痕。

### Removed
- 前端 `confirmDialog` 的 `requireText` 机制与恢复页的「二次确认：输入任务 ID」表单块。
- 后端 `DELETE /api/tasks/<id>`、`POST /api/tasks/<id>/repo/unlock`、`DELETE /api/tasks/<id>/repo`、`POST /api/tasks/<id>/restore` 的 `confirm_task_id` / `?confirm=` 校验。

---

## [0.9.1] - 2026-12-23

### Fixed
- **保留策略执行后快照列表不更新**：`forget` 成功后立即从仓库重新同步 `snapshots_cache`，面板的备份/快照列表会同步删除已清理的快照，不再出现「仓库已删、面板还在」。
- 快照列表接口增加 **60 秒节流自动同步**：缓存过期时自动执行一次 `restic snapshots`，外部执行的 forget 最迟 60 秒内也会反映到面板；同步失败只记录时间、不阻塞列表。
- 快照详情缓存未命中时会先同步仓库再查询，避免刚创建/刚删除的快照出现误报 404。

---

## [0.9.0] - 2026-12-21

### Added
- **实时监控**：新增 `RealtimeHub` 统一采样线程与 SSE 通道 `/api/stream`（另有 `/api/stream/now` 一次性快照），每秒推送：
  - 数据盘 / 备份盘容量与使用率；
  - 系统磁盘读写速度与各物理磁盘明细（`psutil`，缺失时降级为不可用）；
  - 运行中任务的进度、处理字节、实时速度与剩余时间（按 `bytes_done` 差分计算）。
- 仪表盘新增「存储」「磁盘读写」「运行中任务」三块实时卡片，首帧立即渲染。
- `requirements.txt` 新增 `psutil>=5.9`（可选依赖，缺失不影响其它功能）。

### Changed
- **全部轮询改为 SSE**：仪表盘、任务详情、执行详情、恢复页原先的 `setInterval` 轮询全部移除；前端所有页面共享**一条** `/api/stream` 连接（页面切换不重建），断线指数退避重连，全部断开后自动关闭连接释放服务端线程。
- 静态表格不再定时刷新，改由 SSE 帧的 `changed` 事件驱动（限频 5 秒），减少无效请求。
- **响应式与空白修复**：`.split` / `.form-grid` 固定两列（消除宽屏 auto-fit 产生的空列）、1100px 与 720px 断点单列、窄屏表格横向滚动、内容区最大宽度 1480px → 1720px，统计卡与表单间距随屏幕收缩。

---

## [0.8.0] - 2026-12-21

### Added
- **备份数据读取模式**：全局 `restic.default_read_mode`（`vss` / `normal`，默认 `vss`）+ 任务级 `backup.read_mode` 覆盖；VSS 与普通读取在任务表单、设置页、CLI 均可配置。
- **普通 / VSS 双并发上限**：`app.max_concurrent_tasks`（默认 2）与 `app.vss_max_concurrent_tasks`（默认 1），均可在设置页、CLI 与 API 修改并立即生效。VSS 备份会**同时占用一个 VSS 槽位和一个普通槽位**。
- **邮件发送独立进程**：告警邮件与测试邮件改为 `multiprocessing` 子进程发送 SMTP，主进程只用守护线程记录结果并更新告警发件箱，不再占用备份线程池。

### Changed
- **cron 统一可视化编辑**：任务计划行与保留策略的定时全部改为「设置时间 / 添加定时」按钮打开同一个可视化弹窗，移除快速预设下拉与单独的手动 cron 输入框（弹窗内仍可手动填写表达式）。
- **UI 紧凑化**：设置页「系统」改为整行卡片，过滤栏改为弹性换行，表单去掉末项多余间距与代码块过高留白，减少各板块无用空白。
- **Waitress 默认线程数 16 → 32**，缓解日志页 SSE 长连接占满工作线程导致的 `Task queue depth` 告警。

---

## [0.7.0] - 2026-12-21

### Changed
- **ID 全面改为雪花算法**：`runs` / `audit_log` / `alert_outbox` 主键去掉 `AUTOINCREMENT`，改由 `snowflake.next_id()` 显式生成；执行计划与保留策略的 ID 由「截断 10 位」改为完整雪花 ID。
  - 旧库升级时 `sqlite._drop_autoincrement()` 自动重建主键表，历史行（旧小整数 ID）原样保留，日志里的历史 `run_id` 引用不断；
  - 代码中不再有「自增 / 雪花」双分支，所有新数据只有雪花 ID 一种来源。
- **VSS 绝不多线程**：新增固定上限为 1 的 `vss_gate`。带 `--use-fs-snapshot` 的备份先取 VSS 独占槽位，再取通用并发槽位；非 VSS 操作只受 `max_concurrent_tasks` 限制。

### Added
- **排队超时可配置**：`app.queue_timeout_minutes`（默认 15 分钟，1~1440），任务级 `queue_timeout_minutes` 可单独覆盖；等待超过上限时运行标记为失败 `QUEUE_TIMEOUT` 并写日志/告警。设置页「系统 → 排队超时」与 `settings set system.queue_timeout_minutes` 均可修改。
- 任务表单新增「排队超时（分钟）」；任务详情展示排队超时来源（任务自定义 / 跟随全局）。
- `status` 命令新增「VSS 槽位」与「排队超时」显示。

---

## [0.6.4] - 2026-12-21

### Changed
- **所有 CLI 输出统一为日志**：交互 shell、`shell -c`、`serve shell` 以及 `run-task` / `check` / `forget` / `restore` / `reload` / `upgrade` / `reset-password` 的文本输出全部改走 `app/observability`，不再有裸 `print`。
  - 统一头部：`[2026-12-21 00:39:49] [INFO] [cli] [cli.output] 内容`（`[时间] [级别] [模块] [事件] 内容`）；
  - 输出同时落 DuckDB 与 `app.log`，可用 `logs tail` / `logs query` / 日志面板检索；
  - `--json` 单次模式保持纯净：关闭控制台落点，JSON 原样打印，仅留一条 `extra.console=false` 的审计副本。
- **最大并发备份数默认改为 1**（避免多个任务同时触发 VSS 冲突），仍可在设置页「系统 → 最大并发备份数」调整为 1~16，保存后立即生效。

### Added
- `LoggingManager.enable_console()` / `LogStore.enable_console()`：确保控制台落点存在，`RB_LOG_CONSOLE=0` 也不会让 CLI 命令输出消失。

---

## [0.6.3] - 2026-12-20

### Added
- **CLI 命令审计日志**：每次命令执行都会写入日志，包含完整命令、返回结果、耗时与失败原因；未知命令同样记录。
  - 事件：`cli.command`（执行）、`cli.command.done`（完成 + 结果）、`cli.command.failed`（失败/未知命令）；
  - 模块固定为 `cli`，可用 `logs query --q cli` 或日志面板按模块筛选；
  - `--password` 等口令参数自动脱敏为 `******`；
  - 审计记录标记 `extra.console=false`，在 `serve shell` 模式下不会与控制台输出重复打印。

---

## [0.6.2] - 2026-12-20

### Added
- **最大并发备份数可视化配置**：设置页「系统 → 最大并发备份数」（1~16）保存后立即生效；同步更新并发闸门与线程池，正在执行的备份不受影响。CLI 也支持 `settings set system.max_concurrent_tasks 4`。
- `status` 命令新增「并发备份 n/上限」显示。

### Changed
- **移除交互式提示符 `rb>`**：直接输入命令即可，输出与 MCSM 下发命令更干净；历史、补全、日志重绘保持不变。

---

## [0.6.1] - 2026-12-20

### Added
- **`python cli.py serve shell`**：面板与交互式控制台同进程运行。面板在后台线程常驻，前台保留完整 shell，日志继续输出到控制台，MCSM 等面板可直接向 stdin 下发命令。
- 控制台日志钩子：终端环境下日志输出后自动重绘当前输入行，不再覆盖正在输入的内容；MCSM 管道场景原样输出。

### Changed
- 组合模式下 `exit` 会同时停止面板；若 stdin 被关闭（如以 `DEVNULL` 启动），面板保持常驻直至进程被终止，避免守护进程误判退出。

---

## [0.6.0] - 2026-12-20

### Added
- **交互式 CLI 控制台**（`python cli.py shell`）：从终端读取指令，支持别名展开、Tab 补全、历史记录与单次执行 `-c`；命令按领域拆分为会话/任务/执行/仓库/运行/日志/系统七个模块。
- 覆盖 60+ 条命令：任务与计划/保留策略增删改查、备份/校验/清理/恢复/演练、快照浏览与差异、运行记录、日志查询/导出/跟随、状态/自检/设置/升级/密码/审计/存储迁移预演。
- `--json` 支持任意命令输出单帧 JSON；`--yes` 跳过确认；cron 参数可不加引号自动合并 5 段。
- 新增 [CLI 手册](CLI.md)，逐条说明用法、参数与示例。

### Changed
- `LogStore.start()` / `Services.start()` 支持 `console` 参数；控制台模式下关闭日志控制台落点，异步日志只写文件与 DuckDB，终端不再被日志打断。

---

## [0.5.2] - 2026-12-20

### Added
- **统一 cron 可视化编辑器弹窗**：任务计划与保留策略的 cron 都可通过同一弹窗编辑，支持「每天多个时间 / 每 N 小时 / 每 N 分钟 / 每周 / 每月 / 自定义」，实时预览生成的 cron 与可读描述，非法输入直接禁用确定。

### Changed
- **计划动作不再自由选择增量/全量**：「备份」动作统一按任务的 `backup.mode` 执行，计划内移除 `mode` 字段；旧配置中的 `full_backup` 动作自动归一为「备份」。
- 任务详情页的执行计划改为显示「增量/全量（任务配置）」。

### Fixed
- **修复 SSE 在 Waitress 下的报错**：移除响应头中的 hop-by-hop `Connection: keep-alive`（PEP 3333 禁止 WSGI 应用设置），并提高默认工作线程数到 16（`cli.py serve --threads` 可调），避免日志长连接占满线程导致 `Task queue depth` 告警。
- **整理面板布局与响应式**：顶栏改为可换行自适应、统一内容区留白与最大宽度、卡片头部/弹窗支持换行与滚动、计划编辑行改为弹性换行（不再固定 6 列导致溢出）、日志行与表格在窄屏自适应或横向滚动，修复多处重叠与超宽留白。

---

## [0.5.1] - 2026-12-20

### Fixed
- **修复任务面板 `加载失败：Cannot read properties of undefined (reading 'cron')`**：面板升级后浏览器仍复用旧版 `tasks.js`（旧代码读取已移除的 `task.schedule.cron`）。现在静态资源统一返回 `Cache-Control: no-cache, must-revalidate`（`SEND_FILE_MAX_AGE_DEFAULT=0`），HTML 返回 `no-store`，升级后无需手动强刷；同时对计划列表做了空值防护。

---

## [0.5.0] - 2026-12-20

### Added
- **任务执行计划列表**：每个任务可自由添加多条计划，每条独立配置动作（备份 / 全量备份 / 仓库校验 / 恢复演练 / 保留清理）、cron、时区、增量或全量模式、抽样比例、是否 prune、演练关键文件；任务不再只有单一 `schedule`。
- **保留策略列表**：每条策略自成一套 keep_* 规则，可绑定**多个定时任务**（多个 cron），也可仅通过 `run_after_backup` 在备份成功后执行；`action=forget` 的计划会遍历执行所有启用的策略。
- **任务 ID 改为雪花算法**：新增独立模块 `app/utils/snowflake.py`（41 位时间 + 10 位 worker + 12 位序列，互斥锁、时钟回拨钳制、worker 落盘），新建任务留空 ID 即自动生成，永不重复。
- **任务执行详情页** `/runs/<id>`：展示状态、触发方式、退出码、耗时、进度、数据量、快照 ID、关联快照列表与完整明细 JSON，并提供该运行的日志入口。
- 任务详情页新增「执行计划」「保留策略」两块，展示每条计划/策略的 cron、可读描述、状态与下次执行时间。

### Changed
- **告警统一到设置页**：任务配置移除 `notify`，收件人、最低级别、成功通知、冷却全部由全局告警配置控制；设置页新增「备份成功也发送汇总邮件」。
- 设置页告警支持 `on_success` 全局开关，`alert_service` 只读取全局配置。
- 任务表单重写为动态计划/策略编辑器，提供 cron 快速预设与实时可读描述。
- 计划粒度调度键改为 `plan:<task>:<plan>` 与 `retention:<task>:<rule>:<index>`，`next_runs` 按计划/策略返回。

### Fixed
- **修复日志页初始化报错** `Cannot read properties of null (reading 'addEventListener')`：面板片段路由统一加 `Cache-Control: no-store`，避免浏览器复用旧模板；日志页对缺失节点做降级提示，并支持通过 `/logs?run_id=&task_id=` 预填过滤条件。

---

## [0.4.0] - 2026-12-20

### Added
- **每任务独立选择增量 / 全量备份**：任务新增 `backup.mode`（`incremental` 默认 / `full`），计划触发与「立即备份」都按该任务配置执行；`full_backup` 的周基线仍可叠加使用。
- **更自由的备份时间**：计划控件新增「每天多个时间」（`0 3,15 * * *`）、「每 N 小时」（`0 */6 * * *`）、「每 N 分钟」（`*/15 * * * *`）三种模式，并与 cron 双向回显，原有每天/每周/每月/自定义全部保留。
- **日志面板改为 SSE 实时流**：`GET /api/logs/stream` 首帧下发最近 100 条（含级别统计与总数），随后逐条推送新日志；滚动到顶部自动通过 `GET /api/logs/older?before=<时间>` 向上分段加载，保持滚动位置；贴底时自动跟随，离开页面立即断开。
- **全部列表分段加载**：`/api/tasks`、`/api/tasks/<id>/snapshots` 支持 `page/page_size`（省略参数时仍返回全量，兼容旧调用），任务列表、快照页、任务详情的运行记录与快照都改为「加载更多」。
- **自动升级模块** `app/upgrade.py`：自动检查并补齐 `app.yaml` 与任务 YAML 的缺失键、初始化/迁移 SQLite 与 DuckDB、确保目录存在；`bootstrap.prepare()` 与 `python cli.py upgrade [--dry-run]` 都会执行，因此所有 CLI 命令与面板启动前都会先过一遍。
- 恢复新增 `strip_components` 选项（面板/接口/CLI 均暴露）：默认把快照拍平到目标目录，不再出现 `C/Users/...` 之类源路径前缀。

### Fixed
- **修复恢复备份带出源路径前缀的问题**：restic 默认按绝对路径还原，现在先恢复到 `data/temp/restore-stage-*`，再按快照 `paths` 计算源根并合并进目标目录（`overwrite` 语义保持不变），最后清理暂存目录；需要原结构时可选关闭。
- 备份完成后先刷新快照缓存再标记运行成功，消除「运行成功但快照列表仍为空」的竞态。
- 计划控件布局由固定 5 列改为自动换行，新增的「多个时间 / 间隔」输入不再挤压错位。

### Changed
- `cli.py` 新增 `upgrade` 命令；`restore` 增加 `--keep-structure`；`run-task` 不传 `--full` 时按任务的 `backup.mode` 决定。
- `GET /api/tasks/<id>/backup` 不再强制增量，改为遵循 `backup.mode`。

---

## [0.3.1] - 2026-12-20

### Added
- 新增 `app/observability` 统一日志模块（级别 / 时间 / 格式 / 上下文 / 落点 / 管理器 / Logger 七个文件各司其职）：
  - `LogLevel` 统一级别与别名（WARNING/ERR/FATAL 归并），级别比较只有一处实现；
  - `LogRecord` 集中定义时间与字段，`format_ts()` 统一输出 `YYYY-MM-DD HH:MM:SS`；
  - 三个落点：控制台（NSSM/MCSM 可收集）、文本文件 `data/logs/app.log`（2MB 轮转）、DuckDB；
  - `LoggingManager` 单例：有界队列 + 唯一写线程 + 批量分发，保持 DuckDB 单写者；
  - `get_logger(module).bind(task_id, run_id)` 供新代码使用，旧 `services.log_store` 自动转发。
- 新增 `app/services/logs_service.py`：日志过滤参数校验、分页上限、级别统计（facets）、导出与尾随。
- 前端拆分 `static/js/modules/`：`dom / format / toast / modal / cron / logs`，`ui.js` 变为统一出口；`api.js` 增加 `getWithMeta`。
- 日志页新增：自动刷新（3 秒）、级别统计、运行 ID 过滤、`连续查询错误提示`；路由支持视图卸载清理定时器。

### Fixed
- 修复日志页「查询失败却显示空白」：DuckDB 查询异常不再被吞掉，改为通过 `meta.db_error` 回传并在页面告警。
- 修复日志时间显示带 `T` 与时区后缀的问题，统一为本地 `YYYY-MM-DD HH:MM:SS`。
- 修复 `logs` 表清理返回值不准确（现在返回实际删除条数）。
- DuckDB 无法打开时降级为控制台/文件落点，面板可启动并提示原因。

---

## [0.3.0] - 2026-12-20

### Changed
- **面板整体换肤**：由深色改为「白色 + 深灰」设计语言 —— 白色内容区、深灰侧边栏、深灰主操作按钮、MCSM 风格卡片与胶囊状态；新增弹窗进入动画与浅色滚动条。
- **登录页重做**：居中弹窗式布局，**只需输入管理员密码**（账号固定 `admin`），失败自动聚焦并提示；接口 `/api/auth/login` 的 `username` 变为可选。

### Added
- 任务配置新增 12 项可调控件并全部接入 restic：
  - `host`：按任务覆盖 `--host`；
  - `backup.compression`：`auto/max/off`；
  - `backup.one_file_system`、`backup.exclude_caches`；
  - `backup.exclude_larger`（`--exclude-larger-than`）；
  - `backup.exclude_if_present`（可多个标记文件）；
  - `backup.read_concurrency`（0 = restic 默认）；
  - `backup.skip_if_unchanged`；
  - `retention.keep_last`、`keep_hourly`、`keep_yearly`、`keep_within`；
  - `verify.check_enabled`（关闭结构校验计划）；
  - `notify.on_success`（成功也发汇总邮件）。
- 任务表单新增「备份参数」卡片；保留策略、校验、告警区块补齐新字段；任务详情页展示快照主机、备份参数摘要与完整保留规则。

### Docs
- `docs/CONFIG.md` 更新任务样例与字段表；`docs/API.md` 登录请求体改为 `{password}`；`docs/README.md`、`docs/SECURITY.md`、`docs/VERIFICATION.md` 同步「只输密码」。

---

## [0.2.1] - 2026-12-20

### Added
- `update.py`：一键更新脚本（纯标准库，Windows / macOS / Linux 通用，不依赖 git）：
  - 官方 + codeload + 20 余个代理镜像并发测速（单镜像 2 秒、整体 ≤ 2 秒），自动选最快可用源；
  - 先取分支最新 commit SHA，再下载不可变归档，避免镜像/CDN 缓存导致「更新后反而退回旧版本」；
  - 合并覆盖最新源码，随后以新版清单为准自动删除 GitHub 上已删除的文件与目录；
  - **`data/` 整棵目录在覆盖与删除两个环节都被强制跳过**（连同 `.git`、虚拟环境、`.env*`、`start.*`、`.uploads`），杜绝误删运行期数据与备份仓库；
  - `--dry-run` 预演、`--branch` 指定分支、`--no-pip` 跳过依赖安装、`--quiet` 静默；结果追加写入 `data/logs/update.log`。

### Docs
- `docs/README.md` 新增「3.9 升级到新版本」；`docs/OPERATIONS.md` §7 拆为「一键更新 / 手工升级」。

---

## [0.2.0] - 2026-12-20

### Added
- 可运行代码，落地 v0.1 文档中的全部设计：
  - `app/core`：`command.py` 全参数显式构建 restic 命令；`runner.py` 流式读取、超时/取消、进程树终止；`parser.py` 解析 `backup/snapshots/check/forget` 的 NDJSON 与数组输出；`errors.py` 退出码与磁盘满/VSS/锁/密码等错误映射。
  - `app/storage`：`config_store` YAML 原子写与 mtime 热重载；`sqlite` + `dao` 提供任务索引、运行记录、快照缓存、设置、告警发件箱、审计；`log_store` 为 DuckDB 单写线程批量入库与查询/导出。
  - `app/services`：任务校验与路径解析（默认仓库 `<backup_root>/<task_id>`）、备份编排（init → backup → 统计 → 触发保留）、保留策略（forget + 可选 prune）、校验（check / restore-test）、恢复、告警（冷却、重试、发件箱）、邮件、主进程内 APScheduler 调度、统一备份位置迁移。
  - `app/api`：认证、任务、运行、快照、恢复、校验、日志、设置、系统九组 JSON 接口与统一错误结构。
  - `app/web`：Jinja2 首屏 + `/partials/*` 片段 + History API 无刷新路由，MCSM 风格深色面板（总览、任务、任务向导、任务详情、快照、恢复、校验、日志、设置）。
  - `app/security`：PBKDF2 单管理员密码、会话与登录限流、Fernet 加密 SMTP 口令、路径重叠与盘符根校验、密码文件自动生成与权限收紧。
  - `cli.py`：`serve / run-task / check / forget / restore / reload / reset-password`。
- 首次启动自动生成 `data/config/app.yaml`、SQLite 表结构、`data/cache/secret.key` 与默认管理员密码哈希。
- 启动自检：restic 可用性与版本、管理员权限、数据目录、残留 `running` 运行标记为 `interrupted`。

### Fixed
- 修正 cron 星期编号：标准 crontab `0/7=周日` 与 APScheduler `0=周一` 的差异，避免周计划错位一天。
- `forget --json` 按「分组 + remove 数组」解析，正确统计被删除快照。
- 同一任务的备份、清理、校验、恢复统一使用同一把任务锁，避免 restic 仓库锁冲突导致 `REPO_LOCKED`。

### Notes
- 未建立自动化测试目录，正确性由 `docs/VERIFICATION.md` 实机验收保障；开发期已用真实 restic 0.19 验证备份、全量基线、check、restore-test、恢复与保留策略。

---

## [0.1.0] - 2026-12-20

### Added
- 设计文档体系落定：
  - `docs/PLAN.md` 执行计划（目标、边界、已确认决策、目录结构、关键流程、实施阶段与验收标准、风险对策）
  - `docs/ARCHITECTURE.md` 分层架构、进程与线程模型、请求链路、运行状态机、restic 错误码映射、数据一致性策略
  - `docs/CONFIG.md` 应用配置与任务配置全字段规范、校验与热重载规则、cron 与界面计划映射
  - `docs/API.md` 认证、任务、运行记录、日志、快照、恢复、校验、设置、系统、片段路由全量接口契约
  - `docs/SECURITY.md` 源数据只读、路径防护、认证、密钥保护、命令执行安全、审计硬约束
  - `docs/OPERATIONS.md` 常驻部署（NSSM）、日常操作、告警规则、故障处理、容量规划、灾备要点
  - `docs/VERIFICATION.md` Windows 首次并行验证清单（含源目录零改动的 SHA256 证明流程）
  - `docs/README.md` 安装 restic、初始化仓库、配置任务、常驻服务、首次并行验证
- 关键设计决策：
  - 备份引擎使用 restic，Python 仅编排；Windows 强制 `--use-fs-snapshot`
  - 「增量快照 + 定期全量」通过 `full` 标签基线 + `--keep-tag full` 实现
  - 任务配置以 `data/config/tasks/*.yaml` 为唯一真实源，SQLite 只存运行时元数据，DuckDB 存结构化日志
  - 仅内置调度（APScheduler），面板进程常驻；仓库仅支持本地磁盘
  - 前端 Jinja2 模板 + JSON API，History API 实现无刷新切页

### Changed
- 调度方案确认为**主进程内定时**：APScheduler 运行在 Flask 主进程，不另起调度进程，也不再保留「用 Windows 计划任务拉起 `cli.py run-task`」的降级方案（已从 README 与运维手册删除）。
- 常驻部署文档只保留一种方式：NSSM 守护主进程，仅负责存活与崩溃重启，不承担定时职责；删除「开机启动快捷方式」备选。
- 备份位置改为**统一备份位置**（`paths.backup_root`）：任务 `repository` 可留空，默认落到 `<backup_root>/<task_id>`；`password_file` 留空默认 `<passwords_root>/<task_id>.key`；解析后的绝对路径写入 `repository_effective`，命令层只接受解析结果。
- 修改统一备份位置新增影响预览与两种处理方式（仅影响新建任务 / 全部跟随并迁移），并要求目标盘空间校验。
- `paths.repos_root` 重命名为 `paths.backup_root`，全部示例路径（`D:/backup/repos/<id>`）改为 `D:/backup/<id>`。

### Notes
- 本版本仅交付文档，`app/` 代码目录尚未创建，按 `PLAN.md` 的 P0–P6 阶段实施。
- 未建立自动化测试目录，正确性由 `docs/VERIFICATION.md` 的实机验收清单保障。
