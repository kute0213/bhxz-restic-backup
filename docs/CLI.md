# 交互式 CLI 手册

`app/cli/` 提供一套**交互式命令控制台**：在终端里输入指令，解析（含别名展开）后直接执行，
不经过 HTTP、不依赖浏览器，适合服务器巡检、排障与批量运维。

```bat
python cli.py shell                 :: 进入交互模式
python cli.py shell -c "status"     :: 只执行一条指令
python cli.py shell -c "tasks list --json" --json
python cli.py serve shell           :: 面板 + 控制台同进程（MCSM 推荐）
```

### 面板 + 控制台同进程：`python cli.py serve shell`

- Waitress 面板在后台线程常驻，默认地址 `http://127.0.0.1:8000`，调度器、告警、SSE 与 `serve` 完全一致；
- 前台保留完整交互式 shell，**日志继续输出到控制台**（MCSM 可直接采集），同时仍写入 DuckDB 与 `app.log`；
- 面板可由 Agent 通过 HTTP API 管理，运维人员/Agent 也可向 stdin 写入命令（如 `status`、`backup ...`），两者互不阻塞；
- `exit` 或 `Ctrl+D` 会同时停止面板与进程；若 stdin 被关闭（例如以 `DEVNULL` 启动），面板会继续常驻，直到进程被终止；
- 终端环境下日志输出后会自动重绘当前输入行；MCSM 的管道输出不做 ANSI 重绘，原样打印。
- 常用参数与 `serve` 相同：`--host`、`--port`、`--threads`。

- 交互模式**不显示提示符**，直接输入命令即可；支持 `Tab` 补全命令、上下键历史（保存在 `data/cache/shell_history`）。
- `--json` 可加在任意指令后，输出单帧机器可读 JSON，适合脚本/监控采集。
- `--yes`（或 `-y`）跳过危险操作确认；非交互环境必须显式给出。
- 指令不区分大小写；`#` 开头的行视为注释。

## 1. 日志与控制台

控制台的**每一行输出都是一条日志**，统一经过 `app/observability`，格式固定为：

```
[2026-12-21 00:39:49] [INFO] [cli] [cli.output] 版本 0.6.4
[2026-12-21 00:39:49] [INFO] [cli] [cli.command] 执行命令：version
[2026-12-21 00:39:49] [INFO] [app] [app.started] 服务启动：restic=0.19.0，管理员权限=是，数据目录=...
```

- 字段顺序：`[时间] [级别] [模块] [事件] 内容`，有运行上下文时事件后追加 `[run#<id>]`；
- 因此命令输出、命令审计、服务启动提示都会出现在同一套日志里，`logs tail` / `logs query` / 日志面板可直接检索；
- 文本、表格、KV 逐行成日志（事件 `cli.output`），级别随内容变化：正常 INFO、告警 WARN、失败 ERROR；
- `--json` 单次模式例外：为保证脚本可解析，JSON 直接打印原始内容，控制台日志落点关闭，仅留一条 `extra.console=false` 的审计副本。

| 启动方式 | 控制台日志 | 适用场景 |
|---|---|---|
| `python cli.py shell` | 开启（输出即日志，同时写 DuckDB 与 `app.log`） | 纯交互运维，可回看全部输出 |
| `python cli.py serve shell` | 开启，与控制台输出一致（终端会自动重绘输入行） | MCSM 托管、Agent 管理，日志需被采集 |
| `python cli.py shell -c "..." --json` | 关闭，stdout 只有 JSON | 脚本 / 监控采集 |

`RB_LOG_CONSOLE=0` 只影响常驻面板的控制台输出；CLI 会自动补齐控制台落点，保证命令输出可见。

### 命令审计日志

每条命令都会自动写入日志（模块 `cli`），包括命令原文、返回结果、耗时与失败原因：

| 事件 | 级别 | 内容 |
|---|---|---|
| `cli.command` | INFO | `执行命令：<命令>` |
| `cli.command.done` | INFO | `命令完成：<命令>｜耗时 <n> ms` |
| `cli.command.failed` | WARN/ERROR | 失败或未知命令 + 提示 + 耗时 |

单次命令（`run-task` / `check` / `forget` / `restore` / `reload` / `upgrade` / `reset-password`）同样经过日志模块：

| 事件 | 内容 |
|---|---|
| `cli.data_dir` | 数据目录 |
| `cli.run.status` / `cli.run.done` | 运行状态变化与最终结果（快照、文件数、数据量） |
| `cli.check.done` / `cli.forget.done` / `cli.restore.done` | 校验、清理、恢复结果 |
| `cli.reload` / `cli.upgrade` | 配置重载与自动升级摘要 |
| `cli.password` | 管理员密码重置结果（不含明文） |

- `--password` 等口令参数在落日志前自动替换为 `******`；
- 查询示例：`logs query --q cli --size 20`、`logs tail --q 命令完成`、`logs stats --q cli`。

## 2. 命令总览

### 会话

| 命令 | 说明 |
|---|---|
| `help [命令]` | 查看全部命令或单个命令用法（别名 `?`） |
| `commands` | 只列出命令名 |
| `version` | 版本与数据目录 |
| `clear` | 清屏 |
| `history [-n 30]` | 查看历史 |
| `alias [名称 展开内容]` | 查看/设置会话别名 |
| `unalias <名称>` | 删除别名 |
| `exit` | 退出（别名 `quit`） |

内置快捷别名：`ls` → `tasks list`，`ll` → `tasks list --size 50`，`show` → `tasks show`，
`bk` → `backup`，`st` → `status`，`log` → `logs tail`，`snap` → `snapshots list`，`?` → `help`，`q` → `exit`。

### 任务

| 命令 | 说明 |
|---|---|
| `tasks list [--page] [--size] [--enabled\|--disabled]` | 任务列表 |
| `tasks show <任务ID>` | 完整配置 + 计划 + 策略 |
| `tasks create --name 名称 --source 路径...` | 新建任务（默认附带一条 03:00 每日备份计划） |
| `tasks update <任务ID> [参数]` | 修改字段，未给出的保持不变 |
| `tasks delete <任务ID> [--yes]` | 删除任务配置（不删仓库） |
| `tasks enable\|disable <任务ID>` | 启用/停用调度 |
| `tasks validate <任务ID>` | 校验配置并打印解析后的仓库/密码路径 |
| `tasks reload` | 强制重载配置并同步调度 |
| `tasks export <任务ID> [--output 路径]` | 导出 YAML（`.json` 结尾则导出 JSON） |
| `tasks plans <任务ID>` | 列出执行计划 |
| `tasks plan add <任务ID> --cron ... [参数]` | 添加计划 |
| `tasks plan update <任务ID> --plan 计划ID [参数]` | 修改计划 |
| `tasks plan delete <任务ID> --plan 计划ID` | 删除计划 |
| `tasks plan enable\|disable <任务ID> --plan 计划ID` | 启停计划 |
| `tasks rules <任务ID>` | 列出保留策略 |
| `tasks rule add <任务ID> [参数]` | 添加策略 |
| `tasks rule update <任务ID> --rule 策略ID [参数]` | 修改策略 |
| `tasks rule delete <任务ID> --rule 策略ID` | 删除策略 |
| `tasks rule enable\|disable <任务ID> --rule 策略ID` | 启停策略 |

`tasks create` 参数：

| 参数 | 说明 |
|---|---|
| `--name` / `-n` | 任务名称（必填） |
| `--source` / `-s` | 源目录，可重复；也可直接写在末尾 |
| `--description` | 说明 |
| `--mode` | `incremental`（默认）/ `full` |
| `--read-mode` | 数据读取模式：`vss` / `normal` / `global`（默认，跟随全局 `restic.default_read_mode`） |
| `--cron` | 默认计划的 cron，默认 `0 3 * * *`，可不加引号写 5 段 |
| `--no-plan` | 不创建默认计划（仅手动执行） |
| `--tag` / `-t` | 标签，可重复 |
| `--exclude` | 排除规则，可重复 |
| `--repo` | 自定义仓库路径（默认 `<backup_root>/<任务ID>`） |
| `--password-file` | 自定义密码文件 |
| `--host` | 快照主机标识 |
| `--compression` | `auto` / `max` / `off` |
| `--disabled` | 创建后不启用 |
| `--plan-name` | 默认计划名称 |
| `--timezone` | 计划时区 |

`tasks update` 支持 `--name --description --mode --read-mode --host --repo --password-file --source --exclude --tag --compression --enabled --disabled`。

计划通用参数：

| 参数 | 说明 |
|---|---|
| `--action` | `backup`（默认）/ `check` / `restore_test` / `forget` |
| `--cron` | 5 段 cron，可重复用于策略；支持不写引号 |
| `--name` / `-n` | 计划名称 |
| `--subset` | 仅 `check`：抽样比例，如 `5%`、`1/3`、`256M` |
| `--prune` / `--no-prune` | 仅 `forget`：是否执行 prune |
| `--path` | 仅 `restore_test`：演练关键文件，可重复 |
| `--enabled` / `--disabled` | 计划启停 |
| `--timezone` | 计划时区 |

保留策略通用参数：

| 参数 | 说明 |
|---|---|
| `--name` / `-n` | 策略名称 |
| `--last --hourly --daily --weekly --monthly --yearly` | 各维度保留数量（至少配置一项或 `--within`） |
| `--within` | 时间窗口，如 `30d`、`12h`、`2y` |
| `--tag-full` / `--no-tag-full` | 是否保留 `full` 基线 |
| `--prune` / `--no-prune` | forget 后是否 prune |
| `--after-backup` / `--no-after-backup` | 是否在每次备份成功后执行 |
| `--cron` | 绑定的定时任务，可重复（多个 cron） |
| `--enabled` / `--disabled` | 策略启停 |

> 注意：备份动作的增量/全量由任务的 `backup.mode` 决定，计划里不再单独选择。

### 执行

| 命令 | 说明 |
|---|---|
| `backup <任务ID\|all> [--full\|--incremental] [--no-wait]` | 立即备份；默认按任务模式，`all` 批量 |
| `forget <任务ID> [--rule 策略ID] [--no-prune]` | 执行保留策略 |
| `check <任务ID> [--subset 5%]` | 仓库校验 |
| `restore-test <任务ID> [--path 文件]` | 恢复演练 |
| `restore <任务ID> [快照ID\|latest] [--target 目录] [--keep-structure] [--overwrite always\|never] [--cleanup]` | 恢复快照（默认拍平源路径前缀） |
| `unlock <任务ID>` | 解除仓库残留锁 |
| `cancel <运行ID>` | 取消当前进程内运行（别名 `stop`） |

以上执行类命令默认**阻塞等待**并打印结果；加 `--no-wait` 立即返回运行 ID，用 `runs wait` 等待。
可用 `--timeout 秒` 控制等待上限（默认 6 小时）。

### 仓库与快照

| 命令 | 说明 |
|---|---|
| `snapshots list <任务ID> [--refresh] [--page] [--size]` | 快照列表，`--refresh` 先从仓库同步 |
| `snapshots show <任务ID> <快照ID>` | 快照详情 |
| `snapshots files <任务ID> <快照ID> [--path] [--limit]` | 浏览快照内文件 |
| `snapshots diff <任务ID> <起始快照> <目标快照>` | 文件差异 |
| `repo stats <任务ID> [--mode restore-size]` | 仓库统计 |
| `repo init <任务ID>` | 初始化仓库 |
| `repo info <任务ID>` | 仓库路径、初始化状态、缓存快照数 |
| `repo delete <任务ID> --yes` | **永久删除仓库目录**（危险） |

### 运行记录

| 命令 | 说明 |
|---|---|
| `runs list [--task] [--kind] [--status] [--page] [--size]` | 运行记录 |
| `runs show <运行ID>` | 运行详情（含明细 JSON） |
| `runs active` | 排队/运行中的任务 |
| `runs wait <运行ID> [--timeout]` | 等待运行结束 |

### 日志

| 命令 | 说明 |
|---|---|
| `logs tail [-n 50] [--level] [--task] [--run] [--q] [--from] [--to]` | 最近日志 |
| `logs query [过滤] [--page] [--size]` | 分页查询 + 级别统计 |
| `logs stats [过滤]` | 按条件统计各级别数量 |
| `logs export [过滤]` | 导出 CSV 到 `data/exports` |
| `logs purge --yes` | 清理超过保留期的日志 |
| `logs watch [--interval 2] [--level] [--task] [--run]` | 实时跟随（Ctrl+C 退出） |

过滤参数：`--level ERROR|WARN|INFO|DEBUG`、`--task 任务ID`、`--run 运行ID`、`--q 关键词`、
`--from 2026-12-20T20:00`、`--to 2026-12-20T21:00`。

### 系统

| 命令 | 说明 |
|---|---|
| `status` | 服务、调度、日志、存储总体状态 |
| `doctor` | 自检：目录、restic、SQLite/DuckDB、磁盘水位 |
| `env` | restic 与系统环境 |
| `config show [app\|paths\|restic\|alerts\|logging]` | 查看 app.yaml |
| `settings show` | SMTP（脱敏）、告警、存储、管理员 |
| `settings set <键> <值> [--apply-mode] [--dry-run]` | 修改告警/主机/统一备份位置 |
| `upgrade [--dry-run]` | 自动升级配置与数据库 |
| `password [--password 新密码]` | 重置管理员密码（别名 `reset-password`） |
| `paths` | 所有数据路径 |
| `audit [--limit] [--page]` | 审计日志 |
| `storage [--preview 新路径]` | 存储概览 / 迁移预演 |

`settings set` 支持的键：

| 键 | 取值 |
|---|---|
| `alerts.enabled` | `true` / `false` |
| `alerts.min_level` | `error` / `warn` |
| `alerts.on_success` | `true` / `false` |
| `alerts.cooldown_minutes` | 整数 |
| `alerts.recipients` | 逗号分隔的邮箱 |
| `system.hostname` | 快照主机标识 |
| `system.max_concurrent_tasks` | 1~16，普通最大并发备份数，保存后立即生效 |
| `system.vss_max_concurrent_tasks` | 1~16，VSS 最大并发备份数（默认 1），保存后立即生效 |
| `system.default_read_mode` | `vss` / `normal`，默认数据读取模式 |
| `system.queue_timeout_minutes` | 1~1440，排队超时分钟数，保存后立即生效（任务可单独覆盖） |
| `storage.backup_root` | 绝对路径；需配合 `--apply-mode new_only\|follow`，`--dry-run` 可预演 |

## 3. 典型用法

```bat
:: 日常巡检
status
doctor
runs active
logs tail -n 30 --level ERROR

:: 新建任务并绑定校验/清理
tasks create --name 生产站点 --source D:/inetpub/wwwroot --mode full
tasks plan add 393039196553322496 --name 每周校验 --action check --cron "0 5 * * 6" --subset 5%
tasks rule add 393039196553322496 --name 每日保留 --daily 7 --weekly 4 --cron "0 7 * * *"

:: 立即备份并等待结果
backup 393039196553322496

:: 排障：查看某次运行的明细与日志
runs show 12
logs query --run 12

:: 恢复演练 / 实际恢复
restore-test 393039196553322496 --path D:/inetpub/wwwroot/web.config
restore 393039196553322496 latest --target D:/restore-test

:: 脚本采集
python cli.py shell -c "tasks list --json" --json
python cli.py shell -c "status --json" --json
```

## 4. 退出码与错误

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 执行异常（Python 异常） |
| 2 | 参数/命令错误（CliError） |

交互模式下单条命令失败只打印错误，不会退出会话；设置 `RB_CLI_TRACE=1` 可打印完整堆栈。

## 5. 模块结构

```
app/cli/
├── __init__.py       导入入口
├── registry.py       Command / Registry / Args（参数白名单、cron 自动合并）
├── output.py         表格、键值、JSON、中文宽度对齐
├── shell.py          REPL、历史、补全、别名展开、异常兜底
├── helpers.py        任务取用、确认、等待运行
└── commands/
    ├── meta.py       会话命令
    ├── tasks.py      任务与计划/策略
    ├── ops.py        备份/校验/清理/恢复
    ├── repo.py       快照与仓库
    ├── runs.py       运行记录
    ├── logs.py       日志
    └── system.py     状态/设置/升级/密码/审计/存储
```

新增命令只需在对应模块写一个 `handler(ctx, argv)`，再用 `Command(...)` 注册；
参数通过 `Args(argv, flags=..., allowed=..., aliases=...)` 解析，未知参数会得到明确提示。
