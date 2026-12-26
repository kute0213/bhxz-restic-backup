# Windows 服务器增量备份系统

基于 **restic + Python + Flask** 的 Windows 服务器备份管理系统：增量去重备份、VSS 热备份、定时调度、保留策略、校验与恢复演练、失败邮件告警、Web 管理面板。

> **当前状态**：v0.9.4 已实现全部功能（后端引擎、API、内置调度、交互式 CLI、计划列表与保留策略列表、全局雪花 ID、VSS / 普通双并发槽位与读取模式、可配置排队超时、执行详情页、SSE 实时日志与磁盘/任务速度监控、快照列表自动同步、危险操作仅需一次点击确认、清理遇锁自动解锁重试、多镜像无限重试的一键更新、自动升级、全量输出即日志、邮件独立进程、响应式白色+深灰 MCSM 风格面板）。
> 上线前请按 [首次并行验证清单](VERIFICATION.md) 在 Windows 实机走完验收流程。

---

## 1. 特性

| 分类 | 能力 |
|---|---|
| 备份 | restic 增量去重；每日增量快照；每周 `full` 标签全量基线；**VSS / 非 VSS 读取模式可配** |
| 调度 | 主进程内 APScheduler；**普通并发默认 2、VSS 并发默认 1**（VSS 任务同时占两种槽位）；排队超时全局可配且支持任务级覆盖 |
| 安全 | 源目录只读（零写入、零删除）；所有路径绝对化；恢复目标重叠校验；危险操作前端点击确认 + 审计 |
| 管理 | 任务向导、一键备份/校验/恢复、热重载配置、实时进度、快照浏览 |
| 保留 | `forget --keep-daily/--keep-weekly/--keep-monthly --keep-tag full`，清理与备份解耦 |
| 校验 | `restic check`、抽样读校验、恢复演练（恢复→校验关键文件→清理） |
| 观测 | DuckDB 结构化日志、SQLite 运行记录、失败/磁盘满/校验失败邮件告警（含冷却） |
| 面板 | MCSM 风格「白色 + 深灰」界面，Jinja2 + API，History API 无刷新切换，登录只需管理员密码 |

---

## 2. 架构速览

```
浏览器（Jinja2 首屏 + 无刷新路由 + fetch JSON）
        │
Flask（app/web 页面 + app/api 接口）
        │
services（备份/保留/校验/恢复/告警/调度）── storage（YAML / SQLite / DuckDB）
        │
core（restic 命令构建、执行、NDJSON 解析）
        │
restic.exe ── VSS 快照 ── 本地磁盘仓库 <统一备份位置>/<任务ID>
```

配置真实源：`data/config/tasks/*.yaml`；元数据：SQLite；日志：DuckDB。详见 [架构说明](ARCHITECTURE.md)。

---

## 3. 快速开始

### 3.1 安装 restic

方式一（winget，推荐）：

```powershell
winget install --id restic.restic -e
restic version
```

方式二（scoop）：

```powershell
scoop install restic
```

方式三（手工）：从 restic GitHub Release 下载 `restic_<version>_windows_amd64.zip`，解压到 `C:\Program Files\restic\`，把该目录加入系统 `PATH`，或在 `data/config/app.yaml` 里写死 `restic.executable`。

要求：**restic ≥ 0.16**（`--json` 输出与 `--compression` 支持）；面板必须**以管理员身份运行**（VSS 需要）。

### 3.2 安装本系统

```powershell
cd D:\restic-backup
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # 按需修改端口等
python cli.py serve
```

浏览器打开 `http://127.0.0.1:8000`，登录页只需输入管理员密码（账号固定 `admin`，初始密码 `admin1324`），**首次登录后立即在「设置 → 安全」修改**。

### 3.3 设置统一备份位置

登录后进入「设置 → 存储」，把**统一备份位置**设为一块独立数据盘（例如 `D:/backup`）。之后新建任务默认把仓库放在 `<备份位置>/<任务ID>`，例如 `D:/backup/prod-web`，无需逐个填路径。

- 面板会显示该目录是否可写、剩余空间，以及有多少任务使用默认位置、多少任务使用自定义目录。
- 个别任务需要放到别处时，在任务向导里切换为「自定义目录」即可，该任务不再跟随全局位置。
- 修改备份位置时面板会先给出影响预览，要求选择「仅影响新建任务」或「全部跟随并迁移」，避免旧仓库被误认为丢失（见 [配置规范 §1.1](CONFIG.md)）。

### 3.4 初始化 restic 仓库

面板方式：任务向导保存时会自动 `restic init`（仓库不存在时），也可在任务详情点「初始化仓库」。

手工方式（等价命令，便于排查；`<备份位置>` 换成你设置的值）：

```powershell
restic -r D:\backup\prod-web --password-file D:\restic-backup\data\passwords\prod-web.key init
```

密码文件由系统自动生成（32 字节随机），默认放 `data/passwords/<任务ID>.key`，与仓库分盘更安全。**务必备份该文件到离线介质**，丢失则仓库无法恢复。

### 3.5 配置任务

面板「任务 → 新建」，按向导填写；或直接创建 `data/config/tasks/prod-web.yaml`（不写 `repository` 即使用统一备份位置）：

```yaml
id: "393039196553322496"              # 雪花 ID；面板新建留空即自动生成
name: 生产 Web 站点
enabled: true
repository: null                      # → <备份位置>/<任务ID>；要自定义就写绝对路径
password_file: null                   # → data/passwords/<任务ID>.key
source_paths: ["D:/inetpub/wwwroot", "E:/app/data"]
exclude_patterns: ["*/node_modules", "*.log", "*/Cache/*"]
tags: ["prod", "web"]
schedules:
  - {id: "s1", name: 每日备份, enabled: true, action: backup, cron: "0 3 * * *"}
  - {id: "s2", name: 每周校验, enabled: true, action: check, cron: "0 5 * * 6", read_data_subset: "5%"}
  - {id: "s3", name: 每日清理, enabled: true, action: forget, cron: "0 6 * * *", prune: true}
retention:
  rules:
    - {id: "r1", name: 每日保留, enabled: true, keep_daily: 7, keep_weekly: 4, keep_monthly: 6,
       keep_tag_full: true, auto_prune: true, run_after_backup: true,
       schedules: [{cron: "0 7 * * *"}, {cron: "0 19 * * *"}]}
```

告警（收件人、最低级别、成功通知、冷却）统一在「设置 → 邮件告警」配置，任务里不再单独设置。所有 cron 输入都可点「可视化编辑」用弹窗配置。

保存后自动生效（热重载），无需重启。字段含义见 [配置规范](CONFIG.md)。

### 3.6 配置告警邮件

面板「设置 → 邮件告警」：SMTP 服务器、端口、加密方式（SSL / STARTTLS）、账号、口令、发件人、收件人列表 → 点「发送测试邮件」确认可达。口令加密存储。

### 3.7 让面板主进程常驻（调度在进程内）

定时调度由**面板主进程内的 APScheduler** 完成：任务注册、下次执行时间、排队与并发控制都是主进程内存态，不另起进程，也不使用 Windows 任务计划程序。所以只需保证主进程不间断运行：

```powershell
nssm install ResticBackup "D:\restic-backup\.venv\Scripts\python.exe" "D:\restic-backup\cli.py serve"
nssm set ResticBackup AppDirectory "D:\restic-backup"
nssm set ResticBackup Start SERVICE_AUTO_START
nssm set ResticBackup AppStdout "D:\restic-backup\data\logs\service.out.log"
nssm set ResticBackup AppStderr "D:\restic-backup\data\logs\service.err.log"
nssm start ResticBackup
Get-Service ResticBackup
```

服务账户权限要求：源目录**读**权限、统一备份位置（及自定义仓库目录）与 `data/passwords` 读写权限、具备创建 VSS 快照的权限（管理员或 Backup Operators + 相应策略）。

NSSM 只负责「挂住进程 + 崩溃自动重启」，不承担任何定时职责；停掉主进程即等于停掉全部定时备份。面板顶部会持续显示调度器状态与各任务下次执行时间，可据此确认调度已装载。

### 3.8 首次并行验证

上线前必须按 [首次并行验证清单](VERIFICATION.md) 走完：手工 restic 与系统对同一测试目录各跑一遍，交叉比对文件数与体积，并用 SHA256 清单证明源目录零改动。

最短路径：

1. 造测试数据 `D:\testdata`；
2. 手工 `restic init` + `restic backup --use-fs-snapshot --json`；
3. 系统建同源任务并「立即备份」；
4. 比对两边 `files`、`total_size`、耗时；
5. 备份前后各生成一次 `Get-FileHash` 清单，`Compare-Object` 必须为空；
6. 做一次恢复到 `D:/verify/restore-target` 并比对哈希；
7. 做磁盘满与密码错误两次故障演练。

### 3.9 升级到新版本（`update.py`）

`update.py` 是纯标准库的一键更新脚本，不需要 git，也不用停服务：

```powershell
python update.py --dry-run     # 先预演：只打印将覆盖与将删除的文件，不动磁盘
python update.py               # 正式更新
nssm restart ResticBackup      # 重启面板进程，新代码生效
```

规则：

- **`data/` 整棵目录绝不覆盖、绝不删除**（SQLite、DuckDB 日志、restic 仓库、密码文件、会话密钥都在里面）；
- 其余代码文件**按新版 GitHub 源码合并覆盖**，并自动删除「新版已删除」的多余文件；
- 保护名单还包括 `.git`、虚拟环境、`.env`、`start.*` 本地启动脚本、`.uploads`；
- 更新流程是「39 个镜像并发测速 → 用最快的合法 ZIP 下载覆盖」：测速整体 ≤ 2 秒，镜像全为 0 速度或返回非 ZIP 时自动重测（最多 3 轮）；
- 失败不切换镜像、不回退分支，而是整轮重新测速 + 重新下载，默认**无限重试**（2 秒起线性退避，Ctrl+C 可中止）；
- 依赖安装优先 `uv`，其次 `pip`，最后 `ensurepip` 自举；`--no-pip` 可跳过；
- 更新结果同时写入 `data/logs/update.log`，便于静默运行后追溯。

详见 [运维手册 §7 升级与回滚](OPERATIONS.md)。

---

## 4. 使用方式

| 场景 | 入口 |
|---|---|
| 看总体健康 | 总览页：任务状态、下次执行、最近失败、磁盘水位 |
| 立即备份 | 任务页「立即备份」 |
| 打全量基线 | 任务详情「全量基线」 |
| 改计划/保留 | 任务编辑向导，保存即热生效 |
| 查某次失败原因 | 运行记录详情 → 结构化日志尾随 |
| 恢复数据 | 恢复页：选任务 → 选快照 → 选目标 → 点击确认 |
| 校验仓库 | 校验中心：结构校验 / 抽样读校验 / 恢复演练 |
| 改管理员密码 | 设置 → 安全 → 修改密码 |

命令行等价入口：

```powershell
python cli.py serve                    # 启动面板主进程（含进程内定时调度）
python cli.py run-task prod-web        # 手工触发一次备份（排障用，不替代调度）
python cli.py check prod-web           # 手动校验
python cli.py restore prod-web latest D:\restore\prod-web
python cli.py reload                   # 强制热重载配置
python cli.py reset-password           # 本地重置管理员密码
```

> 定时备份只由 `serve` 主进程负责。`run-task` 是独立进程的临时触发，需先确认没有同名任务正在运行（文件锁会阻止并发）。

---

## 5. 目录说明

| 路径 | 内容 | 是否可删 |
|---|---|---|
| `app/` | 代码（api / web / services / core / observability / storage / security / utils） | 否 |
| `data/config/` | `app.yaml` + `tasks/*.yaml` | **否**（配置资产） |
| `data/db/` | SQLite（运行记录、设置、审计） | 否（可重建但丢历史） |
| `data/logs/` | `app.duckdb`（结构化日志，面板查询）、`app.log`（文本，2MB 轮转）、服务输出日志 | 可定期清理 |
| `data/repos/` | 统一备份位置留空时的默认仓库根（等价于 `backup_root` 默认值），实际仓库为 `<backup_root>/<任务ID>` | **否**（备份本体） |
| `data/passwords/` | restic 密码文件 | **否**（丢失即不可恢复） |
| `data/temp/` | 恢复/演练临时目录 | 可清（启动自动清 24h 以上） |
| `data/exports/` | 日志导出 CSV | 可删 |
| `data/cache/` | `secret.key`、restic 缓存 | `secret.key` 不可删 |

---

## 6. 文档索引

| 文档 | 内容 |
|---|---|
| [PLAN.md](PLAN.md) | 执行计划：目标、决策、目录、流程、阶段验收 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 分层架构、线程模型、错误码、数据一致性 |
| [CONFIG.md](CONFIG.md) | `app.yaml` 与任务 YAML 全字段规范 |
| [API.md](API.md) | 全部 HTTP 接口契约与页面路由 |
| [CLI.md](CLI.md) | 交互式 CLI：全部命令、参数、别名与示例 |
| [SECURITY.md](SECURITY.md) | 源只读、路径防护、密钥、审计硬约束 |
| [OPERATIONS.md](OPERATIONS.md) | 常驻部署、告警规则、故障处理、灾备 |
| [VERIFICATION.md](VERIFICATION.md) | Windows 首次并行验证与故障演练清单 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录 |

---

## 7. 常见问题

**Q：调度是怎么实现的？**
由面板主进程内的 APScheduler 承担：启动时按各任务 `schedule.cron` 注册 job，配置热重载时就地对齐（新增/更新/移除），执行时进入进程内线程池并受任务锁与并发闸门约束。不另起调度进程，也不注册 Windows 计划任务。

**Q：每个任务能不能放到不同位置？**
能。默认所有任务落在统一备份位置的子目录 `<backup_root>/<任务ID>`；需要单独放时在任务向导里选「自定义目录」并填绝对路径，该任务就不再跟随全局位置。

**Q：改了统一备份位置，已有备份会怎样？**
旧仓库不会被自动搬走。保存前面板给出影响预览，让你二选一：只影响新建任务（现有默认任务把当前路径写死为自定义，旧仓库原地不动），或全部跟随并迁移（迁移前校验目标盘剩余空间，不足直接拒绝）。

**Q：主进程重启会丢失定时吗？**
不会丢失配置。重启时读取 `data/config/tasks/*.yaml` 重新注册 job，并把残留的 `running` 运行记录标记为 `interrupted`。但进程停止期间不会执行任何定时备份，因此需要用 NSSM 之类的守护手段保证主进程持续存活。

**Q：网络共享目录能备份吗？**
不能做 VSS。系统强制 `--use-fs-snapshot`，只支持本地卷；网络路径请先映射为本地盘并确认 VSS 可用，或将该路径改为本地目录。

**Q：备份会影响源文件吗？**
不会。备份链路只读；代码层禁止对源路径的删除/移动/重命名/写入；验收阶段用 SHA256 清单证明。见 [SECURITY.md](SECURITY.md)。

**Q：仓库密码文件丢了怎么办？**
无法恢复仓库内容。因此必须把 `data/passwords/*.key` 与 `data/cache/secret.key` 各留一份离线副本。

**Q：能改管理员密码吗？**
可以，设置页修改后立即生效并强制重登；忘记密码在服务器执行 `python cli.py reset-password`。
