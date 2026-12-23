# Windows 服务器增量备份系统 — 执行计划

> 版本：v0.2（代码已实现）
> 更新日期：2026-12-20
> 状态：P0–P6 全部落地，Windows 实机验收见 [首次并行验证清单](VERIFICATION.md)

---

## 1. 目标与边界

### 1.1 目标

在 Windows Server 上提供一套「restic 引擎 + Python 调度/编排 + Web 管理面板」的备份系统：

- **增量备份**：由 restic 的内容寻址去重实现，每日增量快照；
- **定期全量**：以带 `full` 标签的基线快照实现，保留策略强制保底；
- **源档零破坏**：备份链路只有读操作，代码层禁止任何针对源路径的删除/移动/重命名；
- **VSS 热备份**：所有 `backup` 命令强制 `--use-fs-snapshot`，避免打开中的文件被跳过；
- **可运维**：结构化日志、失败邮件告警、校验（check + 恢复演练）、一键恢复。

### 1.2 系统做什么 / 不做什么

| 做 | 不做（明确排除） |
|---|---|
| 调用 restic CLI，解析 `--json` 输出 | 自研增量、去重、压缩、加密算法 |
| 任务配置以 YAML 文件为唯一真实源 | 把任务配置写进数据库后与文件双写 |
| 进程内 APScheduler 定时调度 | 依赖 Windows 计划任务触发（不采用） |
| 本地磁盘仓库 | SFTP / S3 / REST 远程仓库（不采用） |
| 单管理员密码进入面板 | 多用户、角色、注册、找回密码流程 |
| 备份/校验/恢复/告警编排 | 文件级版本浏览器、在线编辑还原内容 |

---

## 2. 已确认决策

| 项 | 决策 |
|---|---|
| 项目位置 | 直接位于 `/workspace` 根目录，不再套一层子目录 |
| 本轮交付 | **先文档**（本轮），代码按文档在后续轮次实施 |
| 任务配置 | 文件存储：`data/config/tasks/<task_id>.yaml` |
| 应用配置 | `data/config/app.yaml` |
| 元数据 | SQLite：`data/db/` |
| 日志 | DuckDB：`data/logs/` |
| 调度 | **主进程内调度**：APScheduler 运行在 Flask 主进程，任务注册/下次执行时间/排队/并发均为主进程内存态；不另起调度进程，不使用 Windows 计划任务 |
| 仓库位置 | **统一备份位置**：全局 `backup_root`，任务默认落到 `<backup_root>/<task_id>`；任务可自定义覆盖。仅支持本地磁盘 |
| 前端 | **Jinja2 模板 + JSON API**，页面切换使用 History API 无刷新，不整页重载 |
| 自动化测试 | 不建立测试目录；正确性通过 `docs/VERIFICATION.md` 的实机验证清单保证 |
| 管理员 | 用户名 `admin`，初始密码 `admin1324`（首登强制可改，PBKDF2 入库） |

---

## 3. 最终目录结构

```
/workspace
├── app/                          # 应用代码（严格分层）
│   ├── __init__.py               # create_app 工厂：装配蓝图/日志/调度/数据库
│   ├── bootstrap.py              # 启动自检：restic 是否存在、版本、管理员权限、目录就绪
│   ├── settings.py               # 常量：路径根、默认值、版本号
│   ├── api/                      # 只做路由 + 入参校验 + 响应封装
│   │   ├── __init__.py           # 蓝图注册与统一错误处理
│   │   ├── auth_api.py
│   │   ├── tasks_api.py
│   │   ├── runs_api.py
│   │   ├── snapshots_api.py
│   │   ├── restore_api.py
│   │   ├── verify_api.py
│   │   ├── logs_api.py
│   │   ├── settings_api.py
│   │   └── system_api.py
│   ├── web/                      # 页面层（Jinja2 + 静态资源）
│   │   ├── views.py              # 页面路由：首次进入渲染完整模板
│   │   ├── partials.py           # 片段路由：面板内切换返回 HTML 片段
│   │   ├── templates/
│   │   │   ├── base.html
│   │   │   ├── login.html
│   │   │   └── pages/            # dashboard / tasks / task_detail / task_form / snapshots / restore / verify / logs / settings
│   │   └── static/
│   │       ├── css/              # tokens.css / base.css / components.css / pages.css
│   │       └── js/               # router.js / api.js / ui.js / views/*.js
│   ├── core/                     # restic 引擎（唯一允许拼装 CLI 的层）
│   │   ├── command.py            # 参数构建器（全参数显式，无隐含默认）
│   │   ├── runner.py             # subprocess 封装：流式读取、超时、取消、退出码
│   │   ├── parser.py             # NDJSON 解析：status / summary / error
│   │   ├── repository.py         # init / cat config / unlock / stats / snapshots / ls
│   │   ├── backup.py
│   │   ├── forget.py
│   │   ├── check.py
│   │   ├── restore.py
│   │   └── errors.py             # 退出码 → 中文错误语义、磁盘满识别
│   ├── services/                 # 业务编排
│   │   ├── task_service.py       # 任务 CRUD、校验、热重载、启停
│   │   ├── backup_service.py     # 单次备份全生命周期
│   │   ├── retention_service.py  # forget + prune（与备份解耦）
│   │   ├── verify_service.py     # check + restore-test
│   │   ├── restore_service.py    # 显式目标目录 / 默认临时目录
│   │   ├── alert_service.py      # 告警判定、冷却、去重、发件箱
│   │   ├── mailer.py             # SMTP 发送（TLS/SSL/重试）
│   │   └── scheduler_service.py  # APScheduler 注册/对齐/下次运行时间
│   ├── storage/
│   │   ├── config_store.py       # YAML 读写、原子写、文件锁、mtime 热重载
│   │   ├── sqlite.py             # 连接、建表、迁移
│   │   ├── models.py             # 表定义与行对象
│   │   ├── dao.py                # 数据访问
│   │   └── log_store.py          # DuckDB 写入队列与查询
│   ├── security/
│   │   ├── auth.py               # 单密码登录、会话、登录限流
│   │   ├── crypto.py             # SMTP 口令加密（Fernet）
│   │   └── path_guard.py         # 绝对路径校验、越界防护、恢复目标校验
│   └── utils/
│       ├── __init__.py
│       ├── timeutil.py
│       ├── bytefmt.py
│       ├── cronutil.py           # "每天 03:00" ↔ cron 互转
│       └── proclock.py           # 任务级互斥锁、全局并发闸门
├── data/                         # 运行时数据（严格子目录分类）
│   ├── config/
│   │   ├── app.yaml
│   │   └── tasks/*.yaml
│   ├── db/                       # SQLite 文件
│   ├── logs/                     # DuckDB 文件
│   ├── repos/<task_id>/          # restic 仓库默认落点（backup_root 未改时的示例值）
│   ├── passwords/<task_id>.key   # 自动生成的仓库密码文件（默认位置）
│   ├── temp/                     # 恢复/演练临时目录（用完即删）
│   ├── exports/                  # 日志导出、清单导出
│   └── cache/                    # 快照列表缓存等可重建数据
├── cli.py                        # serve / run-task / reload / restore / check / forget
├── docs/                         # 全部文档
├── requirements.txt
└── .env.example
```

> `data/` 内不放代码；`app/` 内不写死任何绝对路径；程序自身路径由 `settings.py` 基于 `data/` 根派生，备份仓库统一由 `paths.backup_root` 决定（默认 `data/repos`，生产建议改为独立数据盘）。

---

## 4. 关键流程

### 4.1 备份生命周期（`backup_service.run`）

1. 取任务级互斥锁；按任务 `backup.read_mode` 决定读取方式：VSS 备份先取「VSS 槽位（默认上限 1）」再取「普通槽位（默认上限 2）」，非 VSS 只取普通槽位；未拿到则排队（状态 `queued`），超过 `queue_timeout_minutes` 以 `QUEUE_TIMEOUT` 失败。
2. 解析路径：`repository` 为空取 `<backup_root>/<task_id>`，`password_file` 为空取 `<passwords_root>/<task_id>.key`，得到 `repository_effective` / `password_file_effective`。
3. 校验任务配置：源路径存在且为绝对路径、仓库不与源重叠、密码文件可写、时间合法、磁盘水位达标。
4. 仓库探测：`restic -r <repo_effective> --password-file <pf_effective> cat config`；
   - 不存在 → `restic init`（记录事件 `repo_initialized`）；
   - 存在但密码错误 → 立即失败并告警（不重试，避免锁死）。
5. 写运行记录 `runs`（`status=running`），DuckDB 记 `backup.start`。
6. 执行 `restic backup`（全参数显式，见 4.6），流式解析 NDJSON：
   - `status` 行 → 更新进度（百分比、已处理文件数/字节）；
   - `summary` 行 → 落库 `snapshot_id / files_new / files_changed / files_unmodified / data_added / total_bytes_processed / total_duration`；
   - 错误行 → 归类（权限 / VSS / 磁盘满 / 路径不存在）。
7. 更新 `runs`（`status=success|failed|partial`、退出码、错误摘要、耗时），写 DuckDB `backup.finish`。
8. **备份成功后**才异步触发保留策略（`retention_service`）；其失败只产生告警，不改写备份结果。
9. 释放锁。触发告警判定（失败/磁盘满/部分失败）。

> 关键约束：第 4~6 步对 `source_paths` 只有读取行为；`exclude` 仅影响 restic 读取范围。

### 4.2 定期全量（基线快照）

- 每个任务可选配置 `full_backup.cron`（默认每周日），触发时在备份命令上追加 `--tag full`。
- 保留策略永远带 `--keep-tag full`，保证基线不被日常增量清理掉。
- 面板中「全量基线」与「增量」以不同标签区分展示，可在快照列表筛选。

### 4.3 保留策略（`retention_service`）

```
restic forget --keep-daily N --keep-weekly N --keep-monthly N --keep-tag full
              [--prune]（受 auto_prune 开关控制）
```
- `forget` 只删快照引用，失败不影响备份；`prune` 单独记录为 `prune` 类型运行记录。
- 清理前把待删快照 ID 写审计表，便于事后追查。

### 4.4 校验

| 类型 | 命令 | 触发 |
|---|---|---|
| 结构校验 | `restic check` | `verify.check_cron`，默认每周六 05:00 |
| 抽样读校验 | `restic check --read-data-subset=5%` | 同结构校验，按月切换为全量读 |
| 恢复演练 | `restic restore latest --target data/temp/verify-<uuid>`，校验 `verify_paths` 存在后删除临时目录 | `verify.restore_test_cron`，默认每月 1 日 |
| 仓库自检 | `restic stats --mode raw-data` | 面板「校验中心」手动触发 |

### 4.5 恢复

- API 必须显式传 `snapshot_id`（或 `latest`）与 `target_dir`；不传目标时落到 `data/temp/restore-<uuid>`。
- `path_guard` 拒绝：目标为盘符根、目标与任一源目录重叠、目标位于仓库内部。
- 恢复前一次点击确认（不再要求手动输入任务 ID），完成后返回落盘路径与文件数；临时目录恢复后可选「校验并清理」。

### 4.6 restic 命令规范（全部显式）

| 场景 | 命令 |
|---|---|
| 探测仓库 | `restic -r <repo> --password-file <pf> cat config` |
| 初始化 | `restic -r <repo> --password-file <pf> init` |
| 备份 | `restic -r <repo> --password-file <pf> --json backup <path...> --use-fs-snapshot --host <host> --tag <tag...> --exclude <pat...> [--one-file-system] [--exclude-caches] [--exclude-larger-than 50M] [--exclude-if-present <name>] [--read-concurrency N] [--skip-if-unchanged] --compression auto --verbose=2` |
| 全量基线 | 同上，额外 `--tag full` |
| 列出快照 | `restic -r <repo> --password-file <pf> --json snapshots --host <host>` |
| 统计 | `restic -r <repo> --password-file <pf> --json stats --mode restore-size` |
| 保留 | `restic -r <repo> --password-file <pf> --json forget [--keep-last N] [--keep-hourly N] --keep-daily N --keep-weekly N --keep-monthly N [--keep-yearly N] [--keep-within 30d] --keep-tag full` |
| 清理数据 | `restic -r <repo> --password-file <pf> prune` |
| 校验 | `restic -r <repo> --password-file <pf> --json check [--read-data-subset=5%]` |
| 恢复 | `restic -r <repo> --password-file <pf> restore <snapshot_id> --target <abs_dir> --verify` |
| 解锁 | 手动：`restic -r <repo> --password-file <pf> unlock --remove-all`；保留策略/整理遇锁自动：`unlock`（仅清残留锁）后重试一次 |

约定：所有命令由 `core/command.py` 返回 `list[str]`，禁止在 service 层手工拼接；`--host` 固定为配置的主机名，便于跨机区分。

---

## 5. 数据模型

### 5.1 SQLite（`data/db/app.db`）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `tasks_index` | id, name, enabled, repository, config_hash, config_mtime, updated_at | 文件配置的索引缓存，不存业务真值 |
| `runs` | id, task_id, kind(backup/full/forget/prune/check/restore_test/restore), status, started_at, finished_at, exit_code, snapshot_id, files_new, files_changed, files_unmodified, data_added, total_bytes_processed, duration_ms, error_code, error_message | 每次执行一条 |
| `snapshots_cache` | task_id, snapshot_id, short_id, time, hostname, tags, paths, size_bytes, file_count | 面板加速展示，可由 restic 重建 |
| `settings` | key, value, updated_at | SMTP、告警阈值、管理员密码哈希、主机名等 |
| `alert_outbox` | id, level, task_id, run_id, subject, body, recipients, status, attempts, created_at, sent_at | 告警发件箱与重试 |
| `audit_log` | id, actor, action, target, detail_json, ip, created_at | 配置变更、恢复、删除快照等敏感操作 |

### 5.2 DuckDB（`data/logs/app.duckdb`）

```sql
CREATE TABLE logs (
  ts        TIMESTAMP NOT NULL,
  level     VARCHAR NOT NULL,   -- DEBUG/INFO/WARN/ERROR
  module    VARCHAR NOT NULL,   -- backup/restore/verify/scheduler/web
  task_id   VARCHAR,
  run_id    BIGINT,
  event     VARCHAR NOT NULL,   -- backup.start / restic.stderr / alert.sent ...
  message   TEXT NOT NULL,
  extra     JSON
);
```
- 单写者：Flask 与 APScheduler 同进程，日志经内存队列由独立写线程批量入库，避免并发写冲突。
- 查询支持：时间范围、级别、任务、事件、关键字、分页、导出 CSV 到 `data/exports/`。

---

## 6. 前端方案（MCSM 设计语言 + 无刷新）

### 6.1 设计语言

- 白色 + 深灰：内容区 `#ffffff` / `#f3f4f6`，侧边栏深灰 `#24262b`，分隔线 `#e4e6e9`；
- 主色：深灰 `#262a30`（主按钮/主操作，文字反白），成功 `#18794e`，危险 `#bf2c2c`，警告 `#9a5b00`，信息 `#2158c7`；
- 圆角 6~8px、1px 细边框、极轻阴影，不用大投影与玻璃拟态；
- 数字与路径一律等宽字体，表格行高紧凑，状态用胶囊标签表达；
- 左侧固定导航（图标 + 文字）+ 顶部状态条（restic 版本、仓库健康、运行中任务数、磁盘剩余）。

### 6.2 无刷新导航

1. 首次访问任意 URL → Flask 渲染 `base.html` + 对应页面模板（可直接分享链接、刷新不 404）。
2. 面板内点击导航 → `history.pushState` 更新地址栏 → `fetch('/partials/<view>')` 取 HTML 片段替换主容器 → 执行该视图的 JS 初始化。
3. 数据一律走 `/api/*`（JSON）；片段只提供结构与样式钩子，不内联数据。
4. `popstate` 监听浏览器前进/后退；视图切换时清理定时器与事件监听，避免内存泄漏。

### 6.3 页面清单

| 路由 | 页面 | 主要功能 |
|---|---|---|
| `/login` | 登录 | 单密码进入，限流提示 |
| `/` | 总览 | 任务健康、最近运行、下次执行、告警横幅、磁盘水位 |
| `/tasks` | 任务列表 | 卡片/表格、启用开关、立即备份、删除 |
| `/tasks/new`、`/tasks/<id>/edit` | 任务向导 | 分步：基本信息（含仓库位置：默认/自定义）→ 源路径 → 排除 → 计划 → 保留 → 校验 → 确认 |
| `/tasks/<id>` | 任务详情 | 快照时间线、运行历史、实时进度、日志尾随 |
| `/snapshots` | 快照浏览 | 按任务/标签/时间过滤，查看快照内文件树 |
| `/restore` | 恢复 | 选快照 → 选目标 → 点击确认 → 进度 |
| `/verify` | 校验中心 | check 结果、恢复演练记录、手动触发 |
| `/logs` | 日志中心 | 多条件筛选、分页、导出 |
| `/settings` | 设置 | 统一备份位置、告警邮箱、SMTP、主机名、并发、保留默认值、修改管理员密码 |

---

## 7. 实施阶段与验收标准

| 阶段 | 内容 | 验收标准 | 状态 |
|---|---|---|---|
| P0 骨架 | 目录、settings、日志器、启动自检、SQLite/DuckDB 初始化 | `python cli.py serve` 起得来；启动自检能报出 restic 版本与权限状态 | 已完成 |
| P1 配置层 | config_store（读写/原子写/锁/热重载）、任务模型校验、路径防护 | 非法 YAML/相对路径/不存在源路径均被拒绝且错误可读；热重载不重启进程生效 | 已完成 |
| P2 引擎层 | command/runner/parser/errors + 仓库探测与 init | 命令参数与 §4.6 逐项一致；JSON 进度与 summary 正确落库；磁盘满可识别 | 已完成 |
| P3 业务层 | 备份、全量基线、保留、校验、恢复、告警、调度 | 备份成功后自动对齐下次执行时间；清理失败不影响备份；告警冷却生效 | 已完成 |
| P4 API | 全部 `/api/*` + 统一错误结构 + 登录鉴权 | 未登录访问 API 返回 401；危险操作需确认参数 | 已完成 |
| P5 前端 | 全部页面 + 无刷新路由 + 实时进度 | 切换页面地址栏变化且不整页刷新；刷新任意子路由不 404 | 已完成 |
| P6 收尾 | README/CHANGELOG 更新、验证清单、常驻服务说明 | 按 `docs/VERIFICATION.md` 能在 Windows 上走通全流程 | 已完成（实机验收待执行） |

---

## 8. 风险与对策

| 风险 | 对策 |
|---|---|
| DuckDB 多进程写冲突 | 只允许单进程运行（内置调度前提）；CLI 与面板同时操作时走文件锁并快速失败 |
| VSS 需要管理员权限 | 启动自检检测权限，非管理员直接在面板顶部红条告警，并禁止在非管理员态执行备份 |
| 长任务阻塞 Web | restic 调用全部在线程池执行，超时可配置；进度通过轮询 API 获取 |
| 磁盘写满 | 备份前估算剩余空间（源大小 × 系数 + 仓库现有体积），不足则拒绝执行并告警；运行中捕获磁盘满错误立即中止 |
| 密码文件泄露 | 自动生成 32 字节随机密码；Windows 用 `icacls` 仅授予运行账户；面板只展示路径不展示内容 |
| 误恢复覆盖线上目录 | 目标目录不得与源目录重叠，禁止盘符根；前端点击确认；恢复动作写审计 |
| 配置热重载写坏文件 | 写入使用临时文件 + 原子替换；重载校验失败保留旧配置并返回具体错误 |
| 同一任务并发跑两份 | 任务级文件锁 + 内存锁双重保障，冲突时排队而非并发 |

---

## 9. 后续可选增强（不在本次范围）

- 远程仓库（SFTP/S3）与连接测试；
- 快照文件级增量浏览与单文件恢复向导；
- 备份报表周报（DuckDB 聚合）与容量趋势图；
- 多操作员账号体系（当前明确不做）。
