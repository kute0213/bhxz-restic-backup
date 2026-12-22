# 安全约束

> 本文档是硬约束，实施阶段必须逐条落地；任何一条不满足视为缺陷。

---

## 1. 源数据只读（最高优先级）

| 编号 | 约束 | 落地方式 |
|---|---|---|
| S-01 | 备份链路对源目录只有读取 | 全部源操作由 `restic backup`（只读扫描）完成；Python 侧对源路径仅做 `os.path.exists` / `os.stat` / `scandir` 计数 |
| S-02 | 代码中不得存在针对源路径的删除/移动/重命名 | `app/services`、`app/core`、`app/api` 内禁止出现 `os.remove`、`os.unlink`、`os.rename`、`os.replace`、`shutil.rmtree`、`shutil.move` 对 `source_paths` 的调用；仅允许用于 `data/` 下自有路径（临时目录清理、配置原子写） |
| S-03 | 不向源目录写入任何文件（含锁文件、日志、清单） | 锁与日志一律落 `data/temp`、`data/logs`；restic 的 `--cache-dir` 指向 `data/cache/restic` |
| S-04 | 排除规则只影响读取范围，不改动文件 | `--exclude` 仅传给 restic，Python 不预处理、不移动被排除文件 |
| S-05 | 恢复目标不得覆盖源 | `path_guard` 强制：目标不得等于/包含/被包含于任一 `source_paths`；默认恢复到 `data/temp` |
| S-06 | 清理与备份逻辑分离 | 保留策略在备份成功提交后才异步执行，异常只告警，不回滚备份结果 |

**验证方式**（写进首次验收）：`docs/VERIFICATION.md` §5 用 PowerShell `Get-FileHash` 生成备份前/后全量清单并比对，要求 0 处差异、0 个新增/删除文件。

---

## 2. 路径校验（`app/security/path_guard.py`）

| 规则 | 说明 |
|---|---|
| 绝对路径 | 所有 `source_paths`、`repository`、`password_file`、恢复目标必须绝对路径；相对路径直接 422 |
| 存在性 | 源路径保存时必须存在，否则拒绝 |
| 盘符根 | 不允许把盘符根（`D:/`）作为仓库或恢复目标 |
| 仓库隔离 | 解析后的仓库路径（含默认派生的 `<backup_root>/<task_id>`）不得位于任一 `source_paths` 内，反之亦然（防止备份产物被再次备份或恢复覆盖） |
| 仓库唯一 | 任意两个任务解析后的仓库路径不得相同，防止两个任务写同一个仓库造成索引损坏 |
| 全局位置 | `backup_root` 不得位于任一任务的源目录内；修改后必须重新校验全部任务，校验失败的变更整体拒绝 |
| 恢复目标 | 不得等于盘符根、不得与源重叠、不得位于任一任务仓库内、不得包含 `data/config` |
| 符号链接/联接点 | 解析 realpath 后再比较，避免通过 Junction 绕过重叠检测 |
| 临时目录 | 统一 `data/temp/<prefix>-<uuid>`，创建时限定父目录，用完 `rmtree` 只作用于该 uuid 目录 |

---

## 3. 认证与访问

- 单管理员：账号固定 `admin`，登录页**只需输入密码**，初始密码 `admin1324`，首次登录后提示修改；密码以 PBKDF2-SHA256（60 万次迭代 + 16 字节盐）入库，不存明文。
- 会话：Flask session（`secret_key` 来自 `data/cache/secret.key`），Cookie `HttpOnly`、`SameSite=Lax`、`Secure`（启用 HTTPS 时），空闲 8 小时过期。
- 登录限流：同 IP 5 次失败锁定 5 分钟；锁定事件写 `audit_log` 与 DuckDB。
- 无账号体系：不存在注册、多用户、权限角色、找回密码。忘记密码通过服务器本地执行 `python cli.py reset-password` 重置。
- 危险操作确认：删除任务、删除仓库、unlock、恢复到指定目录，由前端弹窗做一次点击确认；后端只做登录鉴权、参数校验、路径越界检查（仓库路径必须位于统一备份根目录下，或为自定义模式）与审计留痕，不再要求用户手动输入任务 ID。

---

## 4. 密钥与凭据

| 对象 | 保护方式 |
|---|---|
| restic 仓库密码文件 | 首次自动生成 32 字节随机密码；Windows `icacls <file> /inheritance:r /grant:r "<运行账户>:R"`；Linux `chmod 600`。面板只显示路径与是否就绪，不显示内容 |
| SMTP 口令 | Fernet 对称加密后存 SQLite；密钥在 `data/cache/secret.key`（600），不入库、不进日志 |
| 会话密钥 | 同上，首次启动生成 |
| 日志脱敏 | 日志写入前过滤 `password`、`--password-file` 后的取值、SMTP 口令、Cookie 值 |

> restic 密码文件丢失 = 仓库不可恢复。运维要求：仓库密码文件与 `secret.key` 必须异地留一份离线副本（见 `docs/OPERATIONS.md` §6）。

---

## 5. 命令执行安全

- 全部命令以 `argv` 列表传给 `subprocess`，`shell=False`，禁止字符串拼接与 `cmd /c`。
- 命令模板集中在 `core/command.py`，参数白名单校验：路径参数必须存在于允许集合，标签/排除规则禁用换行与控制字符。
- 子进程环境变量显式传入：`RESTIC_CACHE_DIR`、`RESTIC_REPOSITORY` 不依赖系统环境，避免串仓。
- 超时到达时终止整个进程树（Windows `taskkill /T /F` 等价实现），避免 restic 残留持有仓库锁。
- `restic.exe` 路径从配置读取，启动时校验存在并执行 `restic version`；不允许从当前目录隐式加载同名程序。

---

## 6. 网络与部署

- 默认仅监听内网地址，建议 `host=0.0.0.0` 时前置反向代理并启用 HTTPS。
- 不开放任何匿名接口；`/api/system/info` 也需登录。
- 关闭 Flask 调试模式；生产用 waitress（Windows 友好）承载 WSGI。
- 上传功能仅限无（本项目不接受文件上传），减少攻击面。

---

## 7. 审计

以下动作写 `audit_log`：登录成功/失败、改密、任务新增/修改/删除/启停、仓库初始化/删除/解锁、手动备份、恢复、校验、设置变更、配置热重载。审计记录包含 `actor`、`ip`、`action`、`target`、`detail_json`、时间，保留 365 天。
