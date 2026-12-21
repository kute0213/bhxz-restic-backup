# 配置规范

> 配置真实源全部是文件：`data/config/app.yaml` 与 `data/config/tasks/<task_id>.yaml`。
> SQLite 中的设置页数据（SMTP、告警收件人）属于运行时密钥类配置，存 `settings` 表；任务本身永远以文件为准。

---

## 1. 应用配置 `data/config/app.yaml`

```yaml
version: 3
app:
  hostname: "SRV-BACKUP-01"        # 写入快照 --host，跨机区分用
  timezone: "Asia/Shanghai"
  secret_key_file: "data/cache/secret.key"   # 会话与字段加密密钥，首次启动自动生成
  max_concurrent_tasks: 2          # 普通最大并发备份数（1~16，默认 2；非 VSS 备份使用）
  vss_max_concurrent_tasks: 1      # VSS 最大并发备份数（1~16，默认 1；VSS 备份同时占用 VSS 与普通槽位）
  queue_timeout_minutes: 15        # 排队超时（1~1440 分钟，任务可单独覆盖；超时按 QUEUE_TIMEOUT 失败）
  task_timeout_minutes: 360        # 单次命令超时
  admin_username: "admin"
  # 管理员密码哈希存 SQLite settings，不写在此文件

paths:
  backup_root: "D:/backup"          # 统一备份位置；默认任务仓库 = <backup_root>/<task_id>
  passwords_root: "data/passwords"  # 仓库密码文件默认目录（与仓库分盘存放更安全）
  temp_root: "data/temp"
  export_root: "data/exports"

restic:
  executable: "restic"             # 允许绝对路径，如 "C:/Program Files/restic/restic.exe"
  default_compression: "auto"      # auto|off|max
  default_read_mode: "vss"         # 默认数据读取模式：vss（热备份）/ normal（普通读取）
  use_fs_snapshot: true            # 全局开关，Windows 必须为 true；任务 read_mode=normal 时不启用 VSS

defaults:
  retention:
    keep_daily: 7
    keep_weekly: 4
    keep_monthly: 6
    keep_tag_full: true
  auto_prune: true
  exclude_patterns:
    - "*.tmp"
    - "*/pagefile.sys"
    - "*/System Volume Information"
    - "*/$RECYCLE.BIN"

alerts:
  enabled: true
  min_level: "error"               # error|warn
  on_success: false                # 备份成功也发汇总邮件
  cooldown_minutes: 30             # 同任务同类型冷却窗口
  max_attempts: 3
  disk_free_warn_percent: 15       # 仓库所在盘低于此值发出预警
  disk_free_fail_percent: 5        # 低于此值拒绝启动新备份

logging:
  level: "INFO"
  retention_days: 180
  duckdb_file: "data/logs/app.duckdb"
```

字段说明：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `app.hostname` | str | 是 | 快照 host 标识，建议用计算机名 |
| `app.max_concurrent_tasks` | int | 是 | 1~16，默认 2；**普通**（非 VSS）备份的并发上限，设置页或 `settings set system.max_concurrent_tasks` 修改后立即生效 |
| `app.vss_max_concurrent_tasks` | int | 是 | 1~16，默认 1；**VSS** 备份的并发上限。VSS 任务会同时占用一个 VSS 槽位和一个普通槽位 |
| `app.queue_timeout_minutes` | int | 是 | 1~1440，默认 15；任务排队等待执行槽位的上限，超时标记 `QUEUE_TIMEOUT`；任务级 `queue_timeout_minutes` 可覆盖 |
| `restic.default_read_mode` | str | 是 | `vss` / `normal`，默认 `vss`；任务未指定 `backup.read_mode` 时使用 |
| `restic.use_fs_snapshot` | bool | 是 | Windows 上必须 true，false 仅用于排障；总开关，任务 `read_mode=normal` 时不会启用 VSS |
| `alerts.disk_free_*` | int | 是 | 磁盘水位告警与阻断阈值 |
| `alerts.on_success` | bool | 是 | 是否发送成功汇总邮件（全局，任务内不再配置） |
| `logging.retention_days` | int | 是 | DuckDB 日志清理周期 |
| `logging.level` | str | 是 | `DEBUG/INFO/WARN/ERROR`，低于该级别的日志在入队前丢弃 |
| `logging.duckdb_file` | str | 是 | 结构化日志位置；同目录同时写 `app.log`（文本，2MB 轮转） |
| 环境变量 `RB_LOG_CONSOLE` | — | 否 | 设为 `0` 关闭常驻面板的控制台日志（默认开启，NSSM/MCSM 可收集）；CLI 会自动补齐控制台落点以显示命令输出 |
| `paths.backup_root` | str | 是 | **统一备份位置**，必须是绝对路径；默认模式任务的仓库自动取 `<backup_root>/<task_id>` |

### 1.1 统一备份位置（`backup_root`）

- 全局只设一个备份位置，面板「设置 → 存储」可改；默认值建议指向独立数据盘（如 `D:/backup`），不要放系统盘。
- 新建任务时**默认不填仓库路径**，系统自动落在 `<backup_root>/<task_id>`，例如 `D:/backup/393039196553322496`。
- 任务可覆盖为自定义目录（例如另一块盘 `E:/backup/prod-web`），此时该任务不再跟随全局位置。
- 密码文件同理：不填时落在 `<passwords_root>/<task_id>.key`，建议与仓库分盘。
- 面板创建任务时会即时显示「实际落点」，避免用户误以为备份在默认目录。

**修改 `backup_root` 的语义**：默认模式任务跟随新位置。由于位置变化后旧仓库不会自动搬过去，保存前必须做影响预览并选择处理方式：

| 处理方式 | 效果 |
|---|---|
| 仅影响新建任务（默认推荐） | 现有默认模式任务把当前解析路径写死进 `repository`，变为自定义；仓库原地不动 |
| 全部跟随并迁移 | 现有任务改为跟随新根，并把旧目录下的仓库移动到新路径 |
| 取消 | 不修改任何配置 |

跨盘迁移前会检查源、目标剩余空间（目标需 ≥ 旧仓库体积 × 1.1），空间不足直接拒绝；迁移过程记录为 `kind=migrate` 的运行记录。

---

## 2. 任务配置 `data/config/tasks/<task_id>.yaml`

任务 ID 由**雪花算法**自动生成（见 §7），文件名即 `<task_id>.yaml`。

```yaml
id: "393039196553322496"                    # 雪花 ID，创建后不可修改
name: 生产 Web 站点
description: IIS 站点 + 应用数据目录
enabled: true

repository: null                            # 留空 = <backup_root>/<id>
password_file: null                         # 留空 = <passwords_root>/<id>.key

source_paths:
  - "D:/inetpub/wwwroot"
  - "E:/app/data"

exclude_patterns: ["*/node_modules", "*.log"]
tags: ["prod", "web"]
host: null                                  # restic --host；留空使用 app.hostname
queue_timeout_minutes: null                 # 排队超时覆盖；null = 跟随 app.queue_timeout_minutes

backup:
  mode: "incremental"                       # 默认备份模式：incremental / full
  read_mode: null                          # 数据读取模式：vss / normal；null = 跟随 restic.default_read_mode
  compression: "auto"
  one_file_system: false
  exclude_caches: false
  exclude_larger: null
  exclude_if_present: []
  read_concurrency: 0
  skip_if_unchanged: false

# 执行计划列表：可自由添加多条，每条独立配置动作/cron/参数
schedules:
  - id: "393385466346635264"
    name: 每日备份
    enabled: true
    action: backup                          # backup | check | restore_test | forget
    cron: "0 3 * * *"
    timezone: "Asia/Shanghai"
    read_data_subset: null                  # 仅 check 使用
    prune: true                             # 仅 forget 使用
    verify_paths: []                        # 仅 restore_test 使用
  - id: "393385466346635265"
    name: 每周校验
    enabled: true
    action: check
    cron: "0 5 * * 6"
    read_data_subset: "5%"
  - id: "393385466346635266"
    name: 每日清理
    enabled: true
    action: forget
    cron: "0 6 * * *"
    prune: true

# 保留策略列表：每条策略一套规则，可绑定多个定时任务
retention:
  rules:
    - id: "393385466346635267"
      name: 每日保留
      enabled: true
      keep_last: 0
      keep_hourly: 0
      keep_daily: 7
      keep_weekly: 4
      keep_monthly: 6
      keep_yearly: 0
      keep_within: null
      keep_tag_full: true
      auto_prune: true
      run_after_backup: true                # 备份成功后自动执行
      schedules:                            # 绑定多个定时任务（每项一个 cron）
        - cron: "0 7 * * *"
          timezone: "Asia/Shanghai"
        - cron: "0 19 * * *"
          timezone: "Asia/Shanghai"
```

### 2.1 字段规范

| 字段 | 类型 | 必填 | 校验规则 |
|---|---|---|---|
| `id` | str | 否 | 缺省由雪花算法生成；`[a-z0-9][a-z0-9-]{1,39}`，与文件名一致，创建后不可改 |
| `name` | str | 是 | 1~80 字符，可中文 |
| `enabled` | bool | 是 | 禁用后不调度，但可手动执行 |
| `repository` | str \| null | 否 | 留空取 `<backup_root>/<id>`；自定义必须绝对路径；不得与源目录重叠、不得为盘符根、不得与其他任务重复 |
| `password_file` | str \| null | 否 | 留空取 `<passwords_root>/<id>.key`；不存在时自动生成 32 字节随机密码（0600 / icacls 收紧） |
| `source_paths` | list[str] | 是 | ≥1；每项必须绝对路径且当前存在；不允许重复 |
| `tags` | list[str] | 是 | 不允许空格；`full` 由系统在全量快照时自动追加 |
| `host` | str \| null | 否 | 覆盖 `restic --host`；不允许空白字符 |
| `queue_timeout_minutes` | int \| null | 否 | 1~1440；任务排队超时，留空/null 跟随 `app.queue_timeout_minutes` |
| `backup.mode` | str | 是 | `incremental` / `full`；**所有「备份」动作与「立即备份」都按它执行**，计划内不再单独选择 |
| `backup.read_mode` | str \| null | 否 | `vss` / `normal`；空或 null 跟随 `restic.default_read_mode`；VSS 会占用 VSS 并发槽位 |
| `backup.compression` | str | 是 | `auto` / `max` / `off` |
| `backup.one_file_system` / `exclude_caches` / `skip_if_unchanged` | bool | 是 | 对应 restic 同名参数 |
| `backup.exclude_larger` | str \| null | 否 | 如 `50M` / `2G` / `512K` |
| `backup.exclude_if_present` | list[str] | 是 | 每项只能是文件名（不能含路径分隔符） |
| `backup.read_concurrency` | int | 是 | 0~64，0 = restic 默认 |
| `schedules[].id` | str | 否 | 缺省自动生成；`[A-Za-z0-9_-]{1,40}`，任务内唯一 |
| `schedules[].name` | str | 否 | ≤80 字符，缺省「动作 + 序号」 |
| `schedules[].enabled` | bool | 是 | 停用后不注册该计划 |
| `schedules[].action` | str | 是 | `backup` / `check` / `restore_test` / `forget`；旧配置的 `full_backup` 自动归一为 `backup` |
| `schedules[].cron` | str | 是 | 5 段标准 cron，最小间隔 5 分钟 |
| `schedules[].timezone` | str | 否 | 缺省取 `app.timezone` |
| `schedules[].mode` | — | 否 | **已废弃**：增量/全量统一由 `backup.mode` 决定，写了也会被忽略 |
| `schedules[].read_data_subset` | str \| null | 否 | 仅 `check`；格式 `5%` / `1/3` / `256M` |
| `schedules[].prune` | bool | 否 | 仅 `forget`；是否在 forget 后执行 prune |
| `schedules[].verify_paths` | list[str] | 否 | 仅 `restore_test`；为空时只校验快照结构 |
| `retention.rules[].id` | str | 否 | 缺省自动生成，任务内唯一 |
| `retention.rules[].keep_*` | int | 是 | 可全为 0，但每条规则至少要有一条保留条件 |
| `retention.rules[].keep_daily` 等上限 | — | — | last/hourly/daily/weekly/monthly ≤ 3650（hourly ≤ 8760），yearly ≤ 100 |
| `retention.rules[].keep_within` | str \| null | 否 | 格式 `<数字><h/d/w/m/y>`，如 `30d` |
| `retention.rules[].keep_tag_full` | bool | 是 | 透传 `--keep-tag full` |
| `retention.rules[].auto_prune` | bool | 是 | forget 后是否 prune |
| `retention.rules[].run_after_backup` | bool | 是 | 每次备份成功后自动执行本策略 |
| `retention.rules[].schedules` | list | 否 | 绑定的定时任务，每项 `{cron, timezone}`；可 0~N 个 |

> 告警不再写在任务里：收件人、最低级别、成功通知、冷却全部由**设置页 → 告警**统一控制。

### 2.2 路径解析规则

配置文件里可以写 `null`，但**传给 restic 的永远是解析后的绝对路径**：解析在 `task_service` 加载配置时完成，结果写入 `repository_effective` / `password_file_effective`，命令构建器只接受这两个字段。

```
repository_effective    = task.repository     or  <backup_root>/<task.id>
password_file_effective = task.password_file  or  <passwords_root>/<task.id>.key
```

- 未显式配置的任务在 `backup_root` 变化后自动跟随（解析结果随之变化）。
- 已显式配置的任务不受全局位置影响。
- 解析结果同样要过 `path_guard`：不得与任一源路径重叠、不得为盘符根、不得与其他任务重复。

### 2.3 校验与热重载

- 保存时：`task_service.save` 先做完整校验（含文件系统存在性），通过才写文件；写入使用「临时文件 → `os.replace`」原子替换。
- 校验失败：返回 422 与逐字段错误，**旧配置保持不变**。
- 热重载：`data/config/tasks` 目录 mtime 变化 → 5 秒内自动重载；也可 `POST /api/system/reload` 强制重载。
- 重载原子性：只有全部任务解析成功才整体替换内存配置；任一失败则全部回滚并上报错误行。
- 调度对齐：重载后按「任务 + 计划 ID」「任务 + 策略 ID + 序号」比对，新增注册、删除移除、cron 变化 reschedule；正在运行的任务不被中断。
- 删除任务：仅删除 YAML 与索引，**不删除仓库**。

---

## 3. 运行时设置（SQLite `settings`）

| key | 说明 | 是否加密 |
|---|---|---|
| `admin.password_hash` | PBKDF2-SHA256，含盐与迭代次数 | 哈希 |
| `admin.password_updated_at` | 最近修改时间 | 否 |
| `smtp.host` / `smtp.port` | SMTP 服务器 | 否 |
| `smtp.security` | `ssl` / `starttls` / `none` | 否 |
| `smtp.username` | 登录账号 | 否 |
| `smtp.password` | 登录口令 | **Fernet 加密存储** |
| `smtp.from_addr` | 发件人 | 否 |
| `smtp.from_name` | 发件人显示名 | 否 |
| `alert.recipients` | 收件人列表（数组），**全局唯一来源** | 否 |
| `system.hostname_override` | 覆盖 app.yaml 的主机名 | 否 |
| `system.max_concurrent_tasks` | 普通最大并发备份数（写回 `app.yaml`，立即生效） | 否 |
| `system.vss_max_concurrent_tasks` | VSS 最大并发备份数（写回 `app.yaml`，默认 1） | 否 |
| `system.default_read_mode` | 默认数据读取模式 `vss` / `normal`（写回 `app.yaml`） | 否 |
| `system.queue_timeout_minutes` | 排队超时分钟数（写回 `app.yaml`，立即生效） | 否 |
| `storage.backup_root` | 统一备份位置读写入口，**实际写回 `app.yaml`** | 否 |

`data/cache/secret.key` 首次启动自动生成，用于 Fernet 与 Flask session。**该文件丢失将导致 SMTP 口令无法解密**，需重新填写；会话失效不影响任务。

---

## 4. 计划表达式

每条执行计划 / 保留策略的定时任务都使用 **5 段标准 cron**（分 时 日 月 周），支持：

| 写法 | 含义 |
|---|---|
| `0 3 * * *` | 每天 03:00 |
| `0 3,15 * * *` | 每天 03:00、15:00 |
| `0 */6 * * *` | 每 6 小时 |
| `*/30 * * * *` | 每 30 分钟（最小间隔仍为 5 分钟） |
| `0 4 * * 0` | 每周日 04:00 |
| `0 6 1 * *` | 每月 1 日 06:00 |

面板提供统一的 **cron 可视化编辑弹窗**（计划与保留策略共用）：先选模式（每天多个时间 / 每 N 小时 / 每 N 分钟 / 每周 / 每月 / 自定义），再填参数，弹窗实时显示生成的 cron 与可读描述；也能直接粘贴表达式到「自定义」。

---

## 5. 配置样例：最小可运行任务

```yaml
id: "393039196553322496"
name: 测试目录
enabled: true
repository: null
password_file: null
source_paths: ["D:/testdata"]
exclude_patterns: []
tags: ["test"]
backup: {mode: incremental, compression: auto}
schedules:
  - {id: "s1", name: 每日备份, enabled: true, action: backup, cron: "0 3 * * *"}
retention:
  rules:
    - {id: "r1", name: 基础保留, enabled: true, keep_daily: 3, keep_weekly: 1, keep_monthly: 1,
       keep_tag_full: true, auto_prune: false, run_after_backup: true, schedules: []}
```

---

## 6. 自动升级（配置文件与数据库）

`app/upgrade.py` 负责配置结构与数据库结构的自动升级，**幂等**且**只补不覆盖**：

| 环节 | 行为 |
|---|---|
| 补 config 版本 | `app.yaml` 的 `version` 低于 `CURRENT_CONFIG_VERSION` 时同步 |
| 补 app.yaml | 递归对比 `default_app_config()`，补缺失键，已有值一律保留 |
| 迁移任务结构 | v0.4.x 的 `schedule` / `full_backup` / `verify` / `notify` 自动转换为 `schedules` + `retention.rules`，并删除旧键 |
| 补任务缺失键 | 递归对比 `DEFAULT_TASK` 补齐 `backup.*` 等缺失键，原子写回 |
| 数据库 | 执行 SQLite 建表/补列迁移；DuckDB 日志表按需补列 |
| 重建主键 | `runs` / `audit_log` / `alert_outbox` 若仍是 `AUTOINCREMENT`，重建为显式主键表（数据原样保留，索引自动补回） |
| 目录 | 确保 `data/` 下所有子目录存在 |

执行时机：

- `bootstrap.prepare()` 内调用 → `python cli.py serve`、`run-task`、`check`、`forget`、`restore`、`reload`、`reset-password` **运行前都会自动执行**；
- 手动检查：`python cli.py upgrade --dry-run`（只报告不写盘）、`python cli.py upgrade`（正式补齐）。

> 升级不会改动 `data/repos`、`data/passwords`、会话密钥等业务数据，也不会删除用户已填写的值。

---

## 7. 雪花 ID（全部长期对象）

`app/utils/snowflake.py` 独立实现，**所有长期数据都不使用数据库自增**，统一由它生成：

| 组成 | 位数 | 说明 |
|---|---|---|
| 毫秒时间戳 | 41 | 自定义纪元 2024-01-01T00:00:00Z |
| worker id | 10 | 0~1023；首次启动随机生成并持久化到 `data/config/worker.id`，可用环境变量 `RB_WORKER_ID` 覆盖 |
| 序列号 | 12 | 同一毫秒最多 4096 个 ID |

| 使用位置 | 形式 | 说明 |
|---|---|---|
| 任务 ID | 十进制字符串 | 作为 `<task_id>.yaml` 文件名，创建后不可修改 |
| 执行计划 `schedules[].id`、保留策略 `retention.rules[].id` | 十进制字符串 | 每个计划/策略创建时生成完整雪花 ID |
| 运行记录 `runs.id` | 有符号 64 位整数 | 仍可在接口路径 `/api/runs/<id>` 直接使用 |
| 审计 `audit_log.id`、告警发件箱 `alert_outbox.id` | 64 位整数 | 仅内部使用 |

- 进程内加锁，时钟回拨时钳制到上次时间戳，毫秒序列耗尽时自旋到下一毫秒；
- 多个面板实例部署在同一目录时，请为每个实例显式设置不同的 `RB_WORKER_ID`；
- 新建任务时 ID 留空即自动生成；创建后不可修改；
- **升级兼容**：历史库里的 `runs` / `audit_log` / `alert_outbox` 主键会由 `sqlite._drop_autoincrement()` 重建为显式主键表，旧行（小整数 ID）原样保留，日志中的历史 `run_id` 引用继续有效；此后新行全部是雪花 ID，无需任何兼容分支。
