# 运维手册

> 前提：定时调度由**面板主进程内的 APScheduler** 承担（不另起进程、不使用 Windows 计划任务）。
> 因此面板主进程必须常驻：进程停止 = 定时备份停止。

---

## 1. 主进程常驻部署（Windows）

### 1.1 NSSM 注册服务

```powershell
# 以管理员身份
nssm install ResticBackup "C:\Python311\python.exe" "D:\restic-backup\cli.py serve"
nssm set ResticBackup AppDirectory "D:\restic-backup"
nssm set ResticBackup AppStdout "D:\restic-backup\data\logs\service.out.log"
nssm set ResticBackup AppStderr "D:\restic-backup\data\logs\service.err.log"
nssm set ResticBackup Start SERVICE_AUTO_START
nssm start ResticBackup
```

服务账户需满足：对源目录**只读**权限、对统一备份位置（含各任务自定义仓库目录）与 `data/passwords` 读写权限、属于 `Backup Operators` 或以管理员身份运行（VSS 快照必需）。

服务的作用只是让主进程持续存活与自动重启，**调度逻辑本身仍在主进程内**：任务注册、下次执行时间、排队与并发控制都由主进程内存态持有，不落系统计划任务。

> 日志页使用 SSE 长连接，每个打开的日志页会占用一个 Waitress 工作线程。默认线程数已提高到 **32**，可用 `python cli.py serve --threads 48` 或环境变量 `RB_THREADS` 上调；若日志出现 `Task queue depth` 告警，说明 HTTP 请求已开始排队，优先增加线程数或减少同时打开的日志页。仪表盘/任务详情/执行详情/恢复页共享**同一套实时数据通道**（`/api/stream`，前端全局只有一条连接），不会随页面切换重复建连；备份/校验/清理在独立线程池执行、邮件在独立子进程执行，不会占用 Waitress 线程。
>
> 实时监控（磁盘容量、磁盘读写速度、任务速度）依赖 `psutil`。未安装时服务照常运行，只是 `io.available=false`、速度显示为「—」；安装命令见 [docs/README.md](README.md)。
>
> 控制台模式（`python cli.py shell`）的输出本身就是日志，会同时写入 DuckDB 与 `app.log`；详见 [CLI 手册](CLI.md)。

> 需要「面板常驻 + 可下发命令 + 日志照常输出」时，用 `python cli.py serve shell`：
> 面板在后台线程运行，前台是完整 shell，MCSM 可继续采集 stdout 并向 stdin 写入 `status`、`backup ...` 等命令。

### 1.2 验证常驻

```powershell
Get-Service ResticBackup                 # 应为 Running
curl http://127.0.0.1:8000/api/system/health
```

面板顶部应显示 restic 版本、管理员权限=是、运行中任务数。

---

## 2. 日常操作速查

| 需求 | 操作 |
|---|---|
| 立即备份某任务 | 面板任务页「立即备份」→ 或 `python cli.py run-task <id>` |
| 打全量基线 | 任务详情「全量基线」 |
| 手动校验 | 校验中心「结构校验」/「恢复演练」 |
| 新增任务 | 任务向导（分 6 步），保存即生效，无需重启 |
| 改配置不重启 | 保存任务或 `POST /api/system/reload`；目录变更 3 秒内自动重载 |
| 查看历史失败 | 日志中心按 `level=ERROR` + 时间范围筛选 |
| 恢复整机数据 | 恢复页选快照 → 指定目标盘 → 点击确认 |

---

## 3. 告警规则

| 触发条件 | 级别 | 邮件标题 |
|---|---|---|
| 备份失败（含退出码非 0） | error | `[备份失败] <任务名> - <错误码>` |
| 部分失败（快照生成但有读取错误） | warn | `[备份部分失败] <任务名>` |
| 磁盘满 / 剩余低于 `disk_free_fail_percent` | error | `[磁盘告警] <任务名> - 剩余 <X>%` |
| `restic check` 失败 | error | `[校验失败] <任务名>` |
| 恢复演练失败 | error | `[恢复演练失败] <任务名>` |
| 仓库锁残留 | warn | `[仓库已锁定] <任务名>` |
| 连续 N 次失败 | error | `[持续失败] <任务名> 连续 N 次` |

- 冷却窗口：同任务同类型 30 分钟内只发一次（`alerts.cooldown_minutes`）。
- 失败重试：发件失败重试 3 次，间隔 1/5/15 分钟；结果记 `alert_outbox`。
- 收件人 = 设置页全局列表（任务内不再单独配置），自动去重。
- 成功汇总邮件由设置页「备份成功也发送汇总邮件」总开关控制。

---

## 4. 故障处理

### 4.1 `VSS_FAIL`（无法创建卷影副本）

```powershell
vssadmin list writers          # 查看 writer 状态
sc query vss
sc qc vss                      # 确认启动类型
```
常见原因：非管理员运行、卷影复制服务停止、源盘为网络映射盘/ReFS 特殊配置。网络路径无法做 VSS，需改为本地挂载盘或关闭快照（本系统强制开启，故只支持本地卷）。

### 4.2 `DISK_FULL`（磁盘满）

1. 检查该任务仓库所在盘剩余：默认任务为 `<统一备份位置>/<任务ID>`，自定义任务看任务详情里的「实际路径」；
2. 降低 `keep_daily/weekly/monthly` 或临时关闭 `auto_prune` 后手动 `prune`；
3. 清理 `data/temp` 下残留的 `restore-*`、`verify-*` 目录（系统启动时会自动清理超过 24 小时的临时目录）；
4. 不要手工删除仓库内 `data/` 子目录，会破坏仓库。

### 4.3 `REPO_LOCKED`

restic 进程被强杀或断电后可能残留锁。

保留策略（`forget`）与仓库整理（`prune`）遇到该错误时，会先等待 2 秒，再自动执行一次 `restic unlock`（只清理残留锁，不会删除仍在运行进程的锁），随后重试一次；日志出现 `retention.unlock_attempt` / `retention.unlock_done` 即表示自动解锁生效。重试仍失败才会告警，此时在面板「解锁仓库」或在服务器执行：

```powershell
restic -r D:\backup\prod-web --password-file D:\restic-backup\data\passwords\prod-web.key unlock
```

路径以任务详情页显示的「实际仓库路径 / 实际密码文件」为准，默认任务的仓库在统一备份位置下。

确认没有进程在运行该任务再解锁，否则可能损坏仓库索引。

### 4.4 `REPO_AUTH`（密码错误）

密码文件被改动或指向错误文件。检查 `password_file` 内容与仓库是否匹配。**此项无自动修复**，需人工确认；密码文件丢失只能从离线备份取回。

### 4.5 面板打不开

1. `Get-Service ResticBackup` 是否 Running；
2. 端口占用：`netstat -ano | findstr :8000`；
3. DuckDB 被占用：确认只有一个进程在运行（不要同时开两个面板实例）；
4. 日志：`data/logs/service.err.log`。

### 4.6 任务不按计划执行

1. 面板任务详情看「下次执行时间」是否为空 → cron 解析失败；
2. `enabled` 是否为 true；
3. 并发已满（普通 `max_concurrent_tasks` 默认 2；VSS `vss_max_concurrent_tasks` 默认 1），任务会排队；排队超过 `queue_timeout_minutes`（任务级优先，否则取全局，默认 15 分钟）会以 `QUEUE_TIMEOUT` 失败；
4. VSS 备份会同时占用一个 VSS 槽位和一个普通槽位，多个 VSS 任务同时到点时会按 VSS 上限串行执行；若希望并发，可调大 VSS 并发上限（不建议 >1，易触发 VSS 冲突）；
5. 系统时区与 `schedule.timezone` 是否一致。

### 4.7 改了统一备份位置后任务找不到仓库

现象：任务详情「实际仓库路径」指向新位置，备份却像首次运行（重新 init 一个空仓库）。

原因：这些任务原本使用默认位置，仓库仍在旧目录，没有被迁移。

处理：
1. 面板「设置 → 存储」重新改回旧位置，或
2. 把旧目录下的仓库手工移动到新位置（先停服务，用 `robocopy /MIR` 或同盘 `Move-Item`，移动后 `restic -r <新路径> --password-file <pf> snapshots` 确认能列出快照），
3. 后续修改位置时选择「全部跟随并迁移」，让系统代为搬移并校验。

---

## 5. 容量与窗口规划

| 建议项 | 数值 |
|---|---|
| 统一备份位置 | 独立数据盘，不要与系统盘、源数据同盘 |
| 单任务备份窗口 | 避开业务高峰，建议 02:00–06:00 |
| 同时运行任务数 | ≤2（机械盘 ≤1，SSD ≤3） |
| 仓库预留空间 | ≥ 源数据量的 1.3 倍（首次全量后去重可降低增长） |
| DuckDB 体积 | 每任务每天约 200–800 KB，180 天保留需预留 500 MB |
| SQLite 体积 | 极小（<50 MB/年），可忽略 |

---

## 6. 灾备要点（必须执行）

1. **仓库密码文件离线副本**：`data/passwords/*.key` 与 `data/cache/secret.key` 各复制一份到离线介质/密码管理器。丢失即无法恢复。
2. **仓库异地副本**：本地磁盘仓库不能抵御磁盘损坏。至少每周把统一备份位置（或各任务自定义目录）同步到另一块物理盘或移动硬盘（`robocopy /MIR`）。
3. **恢复演练**：每月自动演练 + 每季度人工做一次「整目录恢复到备用盘」并抽查关键文件可打开。
4. **配置备份**：`data/config` 纳入版本管理或每日复制，配置本身就是灾备资产。

```powershell
robocopy D:\backup E:\backup-copy\backup /MIR /R:1 /W:1 /LOG:D:\restic-backup\data\logs\robocopy.log
```

---

## 7. 升级与回滚

### 7.1 一键更新（推荐）

服务器上执行（纯标准库，不依赖 git，可不停服务）：

```powershell
cd D:\restic-backup
python update.py --dry-run     # 预演：只打印将覆盖 / 将删除的内容，不写盘
python update.py               # 正式更新：下载 GitHub 最新源码并合并覆盖
python cli.py upgrade --dry-run # 检查配置文件/数据库是否需要补键与迁移（不写盘）
python cli.py upgrade           # 补齐 app.yaml、任务 YAML 缺省键并迁移数据库（幂等）
nssm restart ResticBackup      # 重启面板进程使新代码生效
```

> `cli.py` 的每个命令（含 `serve`）在运行前都会自动执行一次 `upgrade`，因此正常重启即可完成配置与数据库升级；上面的手动命令用于提前检查。

脚本行为（`update.py`）：

| 环节 | 说明 |
|---|---|
| 镜像测速 | 官方 + codeload + 30 余个代理镜像（共 39 个）并发探测，单镜像 2 秒超时，整体 ≤ 2 秒；只有速度 > 0 且返回合法 ZIP 的镜像才进入候选 |
| 始终最新 | 直接下载分支归档（不查询 commit SHA），请求带 `Cache-Control: no-cache`，尽量避免镜像 / CDN 返回缓存旧包 |
| 失败重试 | 失败不切换镜像、不回退分支，而是「完全重新执行」整轮流程（重新测速 + 重新下载），默认无限重试，2 秒起线性退避、封顶 15 秒；测速结果全为 0 或非 ZIP 时自动重测，最多 3 轮 |
| 合并覆盖 | 逐文件覆盖；除 `data/`、`.git`、虚拟环境、`.env*`、`start.*` 等保护项外，代码与 `requirements.txt` 全部按新版更新 |
| 自动清理 | 以新版清单为准，删除 GitHub 上已删除的文件与目录 |
| 数据保护 | `data/` 整棵目录（含 `config/db/logs/repos/passwords/temp/exports/cache`）在覆盖与清理两个环节都被强制跳过，**绝不覆盖、绝不删除** |
| 依赖 | `uv pip install` → `python -m pip` → `ensurepip` 自举三级兜底；`--no-pip` 可跳过 |
| 追溯 | 结果追加写入 `data/logs/update.log` |
| 退出码 | `0` 成功 / `1` 失败（Ctrl+C 中止返回 `0`） |

常用参数：`--dry-run`（预演只跑一轮，不写盘）、`--branch dev`（指定分支，失败**不会**回退 `main`/`master`）、`--no-pip`、`--quiet`（或 `RB_UPDATE_QUIET=1`）。

> 升级前建议先停服务，或至少确认当前没有正在运行的备份：更新只替换代码文件，改动在重启后生效，但运行中的进程可能读到替换中的文件。

### 7.2 手工升级

1. 停服务 → 备份 `data/config`、`data/db`、`data/logs` → 替换 `app/` 代码 → 启动服务；
2. 启动时自动执行 SQLite 迁移；
3. 回滚：恢复上述三个目录 + 旧代码目录，重启即可（restic 仓库格式由 restic 版本决定，升级 restic 前先读其兼容性说明）。


## 8. 日志留存

- DuckDB 日志保留 180 天，超期由每日维护任务清理；
- 服务 stdout/err 日志按 NSSM 轮转，建议每周归档；
- 审计日志保留 365 天，不支持面板删除，只能由管理员在服务器上按需处理。
