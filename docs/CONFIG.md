# 配置规范

> 配置真实源全部是文件：`data/config/app.yaml` 与 `data/config/tasks/<task_id>.yaml`。
> SQLite 中的设置页数据（SMTP、告警收件人）属于运行时密钥类配置，存 `settings` 表；任务本身永远以文件为准。

---

## 1. 应用配置 `data/config/app.yaml`

```yaml
version: 1
app:
  hostname: "SRV-BACKUP-01"        # 写入快照 --host，跨机区分用
  timezone: "Asia/Shanghai"
  secret_key_file: "data/cache/secret.key"   # 会话与字段加密密钥，首次启动自动生成
  max_concurrent_tasks: 2          # 同时运行的 restic 任务数
  task_timeout_minutes: 360        # 单次命令超时
  admin_username: "admin"
  # 管理员密码哈希存 SQLite settings，不写在此文件

paths:
  backup_root: "D:/backup"          # 统一备份位置（出厂默认 data/repos，生产建议改独立数据盘）；默认任务仓库 = <backup_root>/<task_id>
  passwords_root: "data/passwords"  # 仓库密码文件默认目录（与仓库分盘存放更安全）
  temp_root: "data/temp"
  export_root: "data/exports"

restic:
  executable: "restic"             # 允许绝对路径，如 "C:/Program Files/restic/restic.exe"
  default_compression: "auto"      # auto|off|max
  use_fs_snapshot: true            # 全局强制，Windows 必须为 true

defaults:
  retention:
    keep_daily: 7
    keep_weekly: 4
    keep_monthly: 6
    keep_tag_full: true
  auto_prune: true                 # forget 后是否自动 prune
  verify:
    check_cron: "0 5 * * 6"
    restore_test_cron: "0 6 1 * *"
    read_data_subset: "5%"
  exclude_patterns:
    - "*.tmp"
    - "*/pagefile.sys"
    - "*/System Volume Information"
    - "*/$RECYCLE.BIN"

alerts:
  enabled: true
  min_level: "error"               # error|warn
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
| `app.max_concurrent_tasks` | int | 是 | 1~8，超过磁盘 IO 能力会拖慢备份 |
| `restic.use_fs_snapshot` | bool | 是 | Windows 上必须 true，false 仅用于排障 |
| `alerts.disk_free_*` | int | 是 | 磁盘水位告警与阻断阈值 |
| `logging.retention_days` | int | 是 | DuckDB 日志清理周期 |
| `logging.level` | str | 是 | `DEBUG/INFO/WARN/ERROR`，低于该级别的日志在入队前丢弃 |
| `logging.duckdb_file` | str | 是 | 结构化日志位置；同目录同时写 `app.log`（文本，2MB 轮转） |
| 环境变量 `RB_LOG_CONSOLE` | — | 否 | 设为 `0` 关闭控制台日志（默认开启，NSSM/MCSM 可收集） |
| `paths.backup_root` | str | 是 | **统一备份位置**，必须是绝对路径；默认模式任务的仓库自动取 `<backup_root>/<task_id>` |

### 1.1 统一备份位置（`backup_root`）

- 全局只设一个备份位置，面板「设置 → 存储」可改；默认值建议指向独立数据盘（如 `D:/backup`），不要放系统盘。
- 新建任务时**默认不填仓库路径**，系统自动落在 `<backup_root>/<task_id>`，例如 `D:/backup/prod-web`。
- 任务可覆盖为自定义目录（例如另一块盘 `E:/backup/prod-web`），此时该任务不再跟随全局位置。
- 密码文件同理：不填时落在 `<passwords_root>/<task_id>.key`，建议与仓库分盘，避免单盘损坏同时丢失仓库与密钥。
- 面板创建任务时会即时显示「实际落点」，避免用户误以为备份在默认目录。

**修改 `backup_root` 的语义**：默认模式任务跟随新位置。由于位置变化后旧仓库不会自动搬过去，保存前必须做影响预览并选择处理方式：

| 处理方式 | 效果 |
|---|---|
| 仅影响新建任务（默认推荐） | 现有默认模式任务把当前解析路径写死进 `repository`，变为自定义；仓库原地不动 |
| 全部跟随并迁移 | 现有任务改为跟随新根，并把旧目录下的仓库移动到新路径（同盘 rename / 跨盘复制校验后删除旧副本） |
| 取消 | 不修改任何配置 |

跨盘迁移前会检查源、目标剩余空间（目标需 ≥ 旧仓库体积 × 1.1），空间不足直接拒绝；迁移过程记录为 `kind=migrate` 的运行记录。

---

## 2. 任务配置 `data/config/tasks/<task_id>.yaml`

```yaml
id: prod-web
name: 生产 Web 站点
description: IIS 站点 + 应用数据目录
enabled: true

repository: null                            # 留空 = 使用统一备份位置下的 <backup_root>/prod-web
# repository: "E:/backup/prod-web"          # 自定义时写绝对路径
password_file: null                         # 留空 = <passwords_root>/prod-web.key（不存在则自动生成）

source_paths:
  - "D:/inetpub/wwwroot"
  - "E:/app/data"

exclude_patterns:
  - "*/node_modules"
  - "*.log"
  - "*/Cache/*"

tags: ["prod", "web"]

host: null                                  # restic --host；留空使用 app.hostname

backup:
  mode: "incremental"                       # incremental（默认）/ full（每次全量基线）
  compression: "auto"                       # auto / max / off
  one_file_system: false                    # --one-file-system
  exclude_caches: false                     # --exclude-caches
  exclude_larger: null                      # --exclude-larger-than，如 "50M"
  exclude_if_present: []                    # --exclude-if-present，如 [".nobackup"]
  read_concurrency: 0                       # --read-concurrency，0 = restic 默认
  skip_if_unchanged: false                  # --skip-if-unchanged

schedule:
  cron: "0 3 * * *"                        # 每天 03:00
  timezone: "Asia/Shanghai"

full_backup:
  enabled: true
  cron: "0 4 * * 0"                        # 每周日 04:00 打全量基线

retention:
  keep_last: 0                              # --keep-last
  keep_hourly: 0                            # --keep-hourly
  keep_daily: 7
  keep_weekly: 4
  keep_monthly: 6
  keep_yearly: 0
  keep_within: null                         # --keep-within，如 "30d"
  keep_tag_full: true
  auto_prune: true

verify:
  check_enabled: true                       # 关闭后不再按计划 check
  check_cron: "0 5 * * 6"
  restore_test_cron: "0 6 1 * *"
  restore_test_cron_enabled: true
  read_data_subset: "5%"
  verify_paths:                            # 恢复演练时校验存在的关键文件（相对源根 or 绝对）
    - "D:/inetpub/wwwroot/web.config"
    - "E:/app/data/App_Data/version.txt"

notify:
  enabled: true
  min_level: "error"
  on_success: false                         # 备份成功也发一封汇总邮件
  extra_recipients: []                     # 追加收件人，与设置页全局列表合并去重
```

### 2.1 字段规范

| 字段 | 类型 | 必填 | 校验规则 |
|---|---|---|---|
| `id` | str | 是 | `[a-z0-9-]{2,40}`，与文件名一致，创建后不可改 |
| `name` | str | 是 | 1~80 字符，可中文 |
| `enabled` | bool | 是 | 禁用后不调度，但可手动执行 |
| `repository` | str \| null | 否 | 留空/null 时取 `<backup_root>/<id>`；自定义时必须绝对路径；不得位于任一 `source_paths` 内；不得等于盘符根；不得与其他任务解析后的路径相同 |
| `password_file` | str \| null | 否 | 留空/null 时取 `<passwords_root>/<id>.key`；自定义时必须绝对路径；不存在时自动生成 32 字节随机密码（0600 / icacls 收紧） |
| `source_paths` | list[str] | 是 | ≥1；每项必须绝对路径且当前存在；不允许重复；不允许包含解析后的仓库路径 |
| `exclude_patterns` | list[str] | 是 | 可为空数组；不允许空字符串 |
| `tags` | list[str] | 是 | 可为空；不允许空格；保留字 `full` 由系统在基线快照时自动追加 |
| `host` | str \| null | 否 | 覆盖 `restic --host`；留空取 `app.hostname`；不允许空白字符（改主机名后旧快照不在新 host 下，需注意） |
| `backup.mode` | str | 是 | `incremental`（默认，只上传变化数据）/ `full`（每次打 tag=full 的全量基线）；按任务独立配置，计划触发与「立即备份」都遵循它 |
| `backup.compression` | str | 是 | `auto` / `max` / `off`，默认 `auto` |
| `backup.one_file_system` | bool | 是 | 透传 `--one-file-system`，不跨挂载点 |
| `backup.exclude_caches` | bool | 是 | 透传 `--exclude-caches`，跳过 CACHEDIR.TAG 目录 |
| `backup.exclude_larger` | str \| null | 否 | `--exclude-larger-than`，格式如 `50M` / `2G` / `512K` |
| `backup.exclude_if_present` | list[str] | 是 | `--exclude-if-present`，每项只能是文件名（不能含路径分隔符） |
| `backup.read_concurrency` | int | 是 | 0~64，0 表示使用 restic 默认并发 |
| `backup.skip_if_unchanged` | bool | 是 | 透传 `--skip-if-unchanged`，内容无变化时不产生新快照 |
| `schedule.cron` | str | 是 | 5 段标准 cron；最小间隔 5 分钟 |
| `schedule.timezone` | str | 是 | 默认取 `app.timezone` |
| `full_backup.enabled` | bool | 是 | 关闭后不再产生基线，`keep_tag_full` 自动失效 |
| `retention.keep_last/hourly/daily/weekly/monthly/yearly` | int | 是 | 各档保留数量，范围见下；可全为 0 但必须至少有一条规则 |
| `retention.keep_within` | str \| null | 否 | `--keep-within`，格式 `<数字><h/d/w/m/y>`，如 `30d`、`12h`、`2y` |
| `retention.keep_daily` 等上限 | — | — | last/day/week/month ≤ 3650，hourly ≤ 8760，yearly ≤ 100 |
| `verify.check_enabled` | bool | 是 | 关闭后不注册 `check` 计划任务（手动仍可触发） |
| `verify.verify_paths` | list[str] | 否 | 为空时演练只校验快照整体结构 |
| `notify.on_success` | bool | 是 | 备份成功后额外发送汇总邮件（不受 `min_level` 过滤） |

### 2.2 路径解析规则

配置文件里可以写 `null`，但**传给 restic 的永远是解析后的绝对路径**：解析在 `task_service` 加载配置时完成，结果写入内存任务对象 `repository_effective` / `password_file_effective`，命令构建器只接受这两个字段，不做二次推导。

```
repository_effective  = task.repository  or  <backup_root>/<task.id>
password_file_effective = task.password_file  or  <passwords_root>/<task.id>.key
```

- 未显式配置的任务在 `backup_root` 变化后自动跟随（解析结果随之变化）。
- 已显式配置的任务不受全局位置影响。
- 解析结果同样要过 `path_guard`：不得与任一源路径重叠、不得为盘符根、不得与其他任务重复；`backup_root` 本身若落在某个任务的源目录内，保存该任务时直接拒绝并提示改位置。

### 2.3 校验与热重载

- 保存时：`task_service.save` 先做完整校验（含文件系统存在性），通过才写文件；写入使用「临时文件 → `os.replace`」原子替换。
- 校验失败：返回 422 与逐字段错误，**旧配置保持不变**。
- 热重载：`data/config/tasks` 目录 mtime 变化 → 3 秒内自动重载；也可 `POST /api/system/reload` 强制重载。
- 重载原子性：只有全部任务解析成功才整体替换内存配置；任一失败则全部回滚并上报错误行。
- 调度对齐：重载后按 `id` 比对，新增任务注册 job，删除任务移除 job，cron 变化 reschedule；正在运行的任务不被中断。
- 删除任务：仅删除 YAML 与索引，**不删除仓库**；面板提供独立的「删除仓库」操作，需输入任务名确认。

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
| `alert.recipients` | 收件人列表（数组） | 否 |
| `system.hostname_override` | 覆盖 app.yaml 的主机名 | 否 |
| `storage.backup_root` | 统一备份位置，仅作面板读写入口，**实际写回 `app.yaml` 的 `paths.backup_root`** | 否 |

`data/cache/secret.key` 首次启动自动生成，用于 Fernet 与 Flask session。**该文件丢失将导致 SMTP 口令无法解密**，需重新填写；会话失效不影响任务。

---

## 4. 计划表达式与界面映射

面板不直接暴露 cron，默认给「每天 HH:MM」「每周 星期X HH:MM」「每月 D 日 HH:MM」等模式，内部转换为 cron：

| 界面 | cron | 说明 |
|---|---|---|
| 每天 03:00 | `0 3 * * *` | 单次 |
| 每天 03:00、15:00 | `0 3,15 * * *` | 每天多个时间，分钟需一致 |
| 每 6 小时（第 00 分） | `0 */6 * * *` | 按小时等间隔 |
| 每 15 分钟 | `*/15 * * * *` | 按分钟等间隔，最小间隔仍受 5 分钟下限约束 |
| 每周日 04:00 | `0 4 * * 0` | 按星期 |
| 每月 1 日 06:00 | `0 6 1 * *` | 按日 |
| 自定义 | 直接填写 5 段 cron | 保存前用 `cronutil.validate` 校验 |

界面与 cron 双向映射：打开任务时会把已有 cron 解析回对应控件，无法解析的表达式自动落到「自定义」。

---

## 5. 配置样例：最小可运行任务

```yaml
id: test-data
name: 测试目录
enabled: true
repository: null                # → <backup_root>/test-data
password_file: null             # → <passwords_root>/test-data.key
source_paths: ["D:/testdata"]
exclude_patterns: []
tags: ["test"]
schedule: {cron: "0 3 * * *", timezone: "Asia/Shanghai"}
full_backup: {enabled: false, cron: "0 4 * * 0"}
retention: {keep_daily: 3, keep_weekly: 1, keep_monthly: 1, keep_tag_full: true, auto_prune: false}
verify: {check_cron: "0 5 * * 6", restore_test_cron: "0 6 1 * *", restore_test_cron_enabled: false, read_data_subset: "1%", verify_paths: []}
notify: {enabled: true, min_level: "error", extra_recipients: []}
```

---

## 6. 自动升级（配置文件与数据库）

`app/upgrade.py` 负责配置结构与数据库结构的自动升级，**幂等**且**只补不覆盖**：

| 环节 | 行为 |
|---|---|
| 补 config 版本 | `app.yaml` 的 `version` 低于 `CURRENT_CONFIG_VERSION` 时同步 |
| 补 app.yaml | 递归对比 `default_app_config()`，把缺失的键补上，已有值一律保留 |
| 补任务 YAML | 递归对比 `DEFAULT_TASK`，为每个任务补齐 `backup.mode`、`retention.*`、`verify.*`、`notify.*` 等缺失键，原子写回 |
| 数据库 | 执行 SQLite 建表/补列迁移；DuckDB 日志表按需补列 |
| 目录 | 确保 `data/` 下所有子目录存在 |

执行时机：

- `bootstrap.prepare()` 内调用 → `python cli.py serve`、`run-task`、`check`、`forget`、`restore`、`reload`、`reset-password` **运行前都会自动执行**；
- 手动检查：`python cli.py upgrade --dry-run`（只报告不写盘）、`python cli.py upgrade`（正式补齐）。

> 升级不会改动 `data/repos`、`data/passwords`、会话密钥等业务数据，也不会删除用户已填写的值。
