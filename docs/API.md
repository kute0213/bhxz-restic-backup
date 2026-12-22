# 接口契约（API）

> 前缀：`/api`　格式：JSON（`Content-Type: application/json`）　字符集：UTF-8
> 页面路由（Jinja2）与片段路由（HTML 局部）见 §7，与 API 分离。

---

## 1. 通用约定

### 1.1 鉴权

- 登录成功后服务端下发 HttpOnly + SameSite=Lax 的会话 Cookie。
- 所有 `/api/**` 与 `/partials/**` 未登录返回 `401`，前端跳转 `/login`。
- 登录接口限制：同一 IP 连续失败 5 次锁定 5 分钟。

### 1.2 响应结构

成功：

```json
{ "ok": true, "data": { }, "meta": { } }
```

失败：

```json
{
  "ok": false,
  "error": {
    "code": "VALIDATION_FAILED",
    "message": "source_paths[0] 不是绝对路径",
    "field": "source_paths[0]",
    "details": {}
  }
}
```

### 1.3 错误码

| HTTP | code | 含义 |
|---|---|---|
| 400 | `BAD_REQUEST` | 参数缺失或语法错误 |
| 401 | `UNAUTHENTICATED` | 未登录/会话过期 |
| 403 | `FORBIDDEN` | 未授权操作（如未确认的危险操作） |
| 404 | `NOT_FOUND` | 对象不存在 |
| 409 | `CONFLICT` | 重名、任务正忙、仓库已锁 |
| 422 | `VALIDATION_FAILED` | 字段级校验失败 |
| 429 | `RATE_LIMITED` | 登录或操作过于频繁 |
| 500 | `INTERNAL` | 未预期异常（带 `trace_id`） |
| 503 | `PRECONDITION_FAILED` | restic 缺失、非管理员、磁盘不足 |

### 1.4 分页

`?page=1&page_size=50`，响应 `meta: {page, page_size, total}`，`page_size` 上限 200。

---

## 2. 认证

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/auth/status` | 返回 `{authenticated, username, must_change_password}` |
| POST | `/api/auth/login` | body `{password}`（`username` 可省略，固定为 `admin`）；成功返回 200 并下发 Cookie |
| POST | `/api/auth/logout` | 注销会话 |
| POST | `/api/auth/password` | body `{old_password, new_password}`；成功后强制重新登录 |

---

## 3. 任务

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/tasks` | 任务列表（含最近一次运行与下次执行时间）；可选 `page/page_size` 分段，省略时返回全量 |
| GET | `/api/tasks/<id>` | 任务详情 + 配置原文 |
| POST | `/api/tasks` | 新建任务（创建 YAML + 自动生成密码文件 + 索引） |
| PUT | `/api/tasks/<id>` | 全量更新（校验通过后原子写回，id 不可改） |
| PATCH | `/api/tasks/<id>/enabled` | body `{enabled: bool}` |
| DELETE | `/api/tasks/<id>` | 删除任务配置（保留仓库，需 `?confirm=<id>`） |
| POST | `/api/tasks/<id>/backup` | 立即备份，按任务 `backup.mode` 决定增量/全量，返回 `{run_id}` |
| POST | `/api/tasks/<id>/full-backup` | 强制立即打全量基线（忽略 `backup.mode`），返回 `{run_id}` |
| POST | `/api/tasks/<id>/forget` | 立即执行保留策略，返回 `{run_id}` |
| POST | `/api/tasks/validate` | 仅校验配置并返回解析后的实际仓库/密码路径，不写盘 |
| POST | `/api/tasks/<id>/repo/init` | 手动初始化仓库 |
| POST | `/api/tasks/<id>/repo/unlock` | 清除仓库锁（危险，需 `confirm=<id>`） |
| DELETE | `/api/tasks/<id>/repo` | 删除整个本地仓库（需 `confirm=<id>` + 二次密码） |

新建任务请求体（`id` 可省略，省略时由雪花算法生成；`repository` / `password_file` 可省略，省略即使用默认子目录）：

```json
{
  "name": "生产 Web 站点",
  "enabled": true,
  "repository": null,
  "password_file": null,
  "source_paths": ["D:/inetpub/wwwroot"],
  "exclude_patterns": ["*/node_modules"],
  "tags": ["prod"],
  "queue_timeout_minutes": 15,
  "backup": { "mode": "incremental", "read_mode": "vss", "compression": "auto" },
  "schedules": [
    { "name": "每日备份", "action": "backup", "cron": "0 3,15 * * *", "timezone": "Asia/Shanghai" },
    { "name": "每周校验", "action": "check", "cron": "0 5 * * 6", "read_data_subset": "5%" },
    { "name": "每日清理", "action": "forget", "cron": "0 6 * * *", "prune": true }
  ],
  "retention": {
    "rules": [
      {
        "name": "每日保留",
        "keep_daily": 7,
        "keep_weekly": 4,
        "keep_monthly": 6,
        "keep_tag_full": true,
        "auto_prune": true,
        "run_after_backup": true,
        "schedules": [{ "cron": "0 7 * * *" }, { "cron": "0 19 * * *" }]
      }
    ]
  }
}
```

响应与详情均额外返回解析结果，前端据此展示「实际落点」：

```json
{
  "ok": true,
  "data": {
    "id": "393039196553322496",
    "repository": null,
    "repository_effective": "D:/backup/393039196553322496",
    "repository_mode": "default",
    "queue_timeout_minutes": null,
    "queue_timeout_effective": 15,
    "password_file": null,
    "password_file_effective": "data/passwords/393039196553322496.key",
    "repo_exists": false,
    "schedules": [{ "id": "4129647616", "name": "每日备份", "action": "backup", "cron": "0 3 * * *" }],
    "retention": { "rules": [{ "id": "4133841920", "name": "每日保留", "keep_daily": 7 }] }
  }
}
```

`repository_mode` 为 `default`（跟随统一备份位置）或 `custom`（任务自定义）。告警配置不在任务体内，统一通过 `PUT /api/settings` 的 `alerts` 段维护。

---

## 4. 运行记录与日志

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/runs` | 过滤：`task_id, kind, status, from, to`；分页 |
| GET | `/api/runs/<run_id>` | 单条详情（含进度、统计、错误） |
| POST | `/api/runs/<run_id>/cancel` | 请求取消（发送终止信号并标记 canceled） |
| GET | `/api/runs/active` | 当前运行中/排队中的运行 |
| GET | `/api/logs` | 统一日志查询：`level, task_id, run_id, event, q, from, to` + `page/page_size`（上限 500） |
| GET | `/api/logs/older` | 向上分段加载：`before=<YYYY-MM-DDTHH:MM:SS>` + 同样过滤条件；返回时间倒序一页，`meta.has_more` 表示还有更早日志 |
| GET | `/api/logs/stream` | **SSE 实时流**：首帧 `event: backlog`（最近 100 条 + 总数 + 级别统计 + `db_error`），随后 `event: log` 逐条推送；15 秒心跳 `: ping`；支持同样的过滤参数 |
| GET | `/api/logs/export` | 按同样过滤条件导出 CSV，落 `data/exports/` 并返回下载地址 |
| GET | `/api/logs/tail?run_id=` | 最近 200 行（时间正序），用于详情页流式尾随 |

日志查询约定：

- `level` 只接受 `DEBUG / INFO / WARN / ERROR`，非法值返回 `422 VALIDATION_FAILED`；
- `from` / `to` 支持 `2026-12-20`、`2026-12-20T20:00`、`2026-12-20T20:00:00+08:00`，非法或起止颠倒返回 `422`；
- 响应 `meta`：`{page, page_size, total, facets: {DEBUG, INFO, WARN, ERROR}, db_error, dropped}`；
  `db_error` 非空表示 DuckDB 落点异常（面板会提示原因），`dropped` 为队列溢出丢弃条数；
- 每行日志：`{ts: "YYYY-MM-DD HH:MM:SS", level, module, task_id, run_id, event, message, extra}`。
- SSE 事件格式：`event: backlog` 的 `data` 为 `{rows: [...], total, facets, db_error}`；`event: log` 的 `data` 为单行日志对象。
  浏览器 `EventSource` 同源自动携带会话 Cookie，未登录返回 `401`；响应头含 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`，便于反向代理下不缓冲。

运行记录对象：

```json
{
  "id": 393385908915941376,
  "task_id": "prod-web",
  "kind": "backup",
  "status": "success",
  "trigger": "schedule",
  "started_at": "2026-12-20T03:00:02+08:00",
  "finished_at": "2026-12-20T03:06:41+08:00",
  "duration_ms": 399000,
  "exit_code": 0,
  "snapshot_id": "a1b2c3d4...",
  "files_new": 1204,
  "files_changed": 58,
  "files_unmodified": 90211,
  "data_added": 734003200,
  "total_bytes_processed": 88123456789,
  "progress": {"percent_done": 1.0, "files_done": 91473, "bytes_done": 88123456789},
  "error_code": null,
  "error_message": null
}
```

### 4.1 实时数据流（SSE）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/stream` | **SSE 统一实时帧**：磁盘容量、磁盘读写速度、运行中任务进度与速度；首帧立即返回当前快照，随后每秒一帧，15 秒无数据发送 `: ping` |
| GET | `/api/stream/now` | 一次性快照（结构同 SSE 帧），供脚本或 SSE 不可用时兜底 |

帧结构：

```json
{
  "seq": 128,
  "ts": "2026-12-21 22:50:35",
  "disks": [
    {"key": "data", "label": "数据盘", "path": "D:/backup", "total": 4000, "free": 1200, "used": 2800, "percent": 70.0, "device": "dev:…"},
    {"key": "backup", "label": "备份盘", "path": "E:/backup", "total": 8000, "free": 5000, "used": 3000, "percent": 37.5, "device": "dev:…"}
  ],
  "io": {
    "available": true,
    "read_bps": 1668936,
    "write_bps": 48544000,
    "devices": [{"name": "PhysicalDrive1", "label": "物理磁盘 1", "read_bps": 0, "write_bps": 48544000}]
  },
  "runs": [
    {
      "id": 393414944770744320,
      "task_id": "393414836096327680",
      "kind": "backup",
      "status": "running",
      "phase": "running",
      "percent": 0.63,
      "bytes_done": 345328364,
      "total_bytes": 545259520,
      "files_done": 1,
      "total_files": 2,
      "speed_bps": 54795214,
      "eta_seconds": 3,
      "vss": false,
      "started_at": "2026-12-21T22:50:32+08:00"
    }
  ],
  "counts": {"running": 1, "queued": 0, "gate_in_use": 1, "vss_in_use": 0},
  "changed": false
}
```

约定：

- 服务端**单采样线程**，无论多少页面订阅都只采样一次；每个订阅者只有 4 帧的小队列，满了丢最旧帧（实时性优先）；
- 数据盘与备份盘同盘时只返回一条，`label` 合并为「数据盘 / 备份盘」；
- `io.available=false` 表示未安装 psutil，前端会提示无法读取读写速度；
- Windows 的物理磁盘无法映射盘符，`devices` 按物理磁盘聚合；Linux 为整盘设备（已过滤 ram/loop 等虚拟设备）；
- `changed=true` 表示运行集合或状态与上一帧不同，前端据此刷新静态表格（不是轮询）；
- 前端全局只建立**一条** SSE 连接（`app/web/static/js/modules/realtime.js`），所有页面组件共享，断线指数退避重连。

---

## 5. 快照与恢复

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/tasks/<id>/snapshots` | 列表（合并 restic 实际结果，刷新缓存）；可选 `page/page_size` 分段。缓存超过 60 秒会自动从仓库同步一次，`forget` 后也会立即同步，面板无需手动刷新 |
| GET | `/api/tasks/<id>/snapshots/<snapshot_id>` | 快照详情（路径、标签、统计）；缓存未命中时会先同步仓库再查一次 |
| GET | `/api/tasks/<id>/snapshots/<snapshot_id>/ls?path=` | 浏览快照内目录（`restic ls --json`） |
| POST | `/api/tasks/<id>/snapshots/<snapshot_id>/restore` | 恢复，见下 |
| POST | `/api/tasks/<id>/restore-test` | 恢复演练：恢复到临时目录→校验关键文件→清理，返回 `{run_id}` |
| GET | `/api/tasks/<id>/diff?from=&to=` | 两个快照差异（`restic diff`），用于容量与变更核对 |

恢复请求体：

```json
{
  "snapshot_id": "latest",
  "target_dir": "D:/restore/prod-web-20261220",
  "include_paths": [],
  "overwrite": "always",
  "strip_components": true,
  "confirm_task_id": "prod-web",
  "cleanup_after": false
}
```

约束：
- `target_dir` 省略 → 服务端生成 `data/temp/restore-<uuid>` 并返回。
- `target_dir` 为盘符根、与源目录重叠、位于仓库内 → `422`。
- `confirm_task_id` 必须与任务 `id` 完全一致，否则 `403`。
- `overwrite` 仅允许 `always | never`；`never` 时目标已有内容直接拒绝。
- `strip_components` 默认 `true`：先恢复到 `data/temp/restore-stage-*`，再按快照 `paths` 剥离 `C:/Users/...` 等前缀合并进 `target_dir`；传 `false` 保留 restic 原始目录结构。

---

## 6. 校验、设置、系统

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/tasks/<id>/check` | 触发 `restic check`，body 可带 `{read_data_subset:"5%"}` |
| GET | `/api/verify/summary` | 各任务最近一次 check / 演练结果汇总 |
| GET | `/api/settings` | 读取设置（SMTP 口令以 `********` 掩码返回） |
| PUT | `/api/settings` | 更新设置（部分字段可选传，未传保持不变） |
| POST | `/api/settings/mail/test` | 发送测试邮件，body `{to:[]}` |
| GET | `/api/settings/mail/test-saved` | 用已保存配置给收件人列表发测试邮件 |
| GET | `/api/settings/storage` | 统一备份位置：`{backup_root, free_bytes, total_bytes, writable, task_count_default, task_count_custom}` |
| PUT | `/api/settings/storage` | 修改统一备份位置，body 见下；默认只预览影响，`dry_run=false` 才落盘 |
| GET | `/api/system/info` | restic 版本、管理员权限、data 目录用量、任务数、运行中数量 |
| GET | `/api/system/health` | 各任务仓库可读性、磁盘水位、最近失败数 |
| POST | `/api/system/reload` | 热重载配置，返回变更摘要 `{added:[],updated:[],removed:[],errors:[]}` |
| GET | `/api/system/disk` | 源盘与仓库盘剩余空间 |
| GET | `/api/audit` | 审计日志（分页），过滤 `action, target, from, to` |

设置更新请求体示例：

```json
{
  "smtp": {"host": "smtp.exmail.qq.com", "port": 465, "security": "ssl", "username": "backup@example.com", "password": "******", "from_addr": "backup@example.com", "from_name": "备份系统"},
  "alerts": {"enabled": true, "recipients": ["ops@example.com"], "min_level": "error", "on_success": false, "cooldown_minutes": 30},
  "system": {"hostname": "SRV-BACKUP-01", "max_concurrent_tasks": 4, "vss_max_concurrent_tasks": 1, "queue_timeout_minutes": 15, "default_read_mode": "vss"}
}
```

`system.max_concurrent_tasks`（普通）与 `system.vss_max_concurrent_tasks`（VSS）取值均为 1~16，保存后立即调整对应并发闸门与线程池，正在执行的备份不受影响（非法值返回 422）。
VSS 备份会同时占用一个 VSS 槽位和一个普通槽位，因此 VSS 备份的实际并发数不会超过两个上限中的较小值。
`system.queue_timeout_minutes` 取值 1~1440（分钟），保存后立即生效；任务级 `queue_timeout_minutes` 可单独覆盖，超时的运行标记为 `failed` 且 `error_code=QUEUE_TIMEOUT`。
`system.default_read_mode` 取值 `vss` / `normal`，任务未指定 `backup.read_mode` 时使用。

修改统一备份位置：

```json
{
  "backup_root": "E:/backup",
  "apply_mode": "new_only",
  "dry_run": true
}
```

| 字段 | 取值 | 说明 |
|---|---|---|
| `backup_root` | 绝对路径 | 必须是可写目录（不存在则创建），不得位于任一任务的源目录内 |
| `apply_mode` | `new_only` / `follow` | `new_only`：现有默认模式任务把当前路径写死为自定义；`follow`：现有任务跟随新位置并迁移仓库目录 |
| `dry_run` | bool | true 只返回影响清单，不写配置、不迁移 |

影响预览响应：

```json
{
  "ok": true,
  "data": {
    "old_root": "D:/backup",
    "new_root": "E:/backup",
    "affected": [{"id": "prod-web", "old": "D:/backup/prod-web", "new": "E:/backup/prod-web", "size_bytes": 88123456789}],
    "unaffected_custom": ["legacy-db"],
    "required_free_bytes": 97035002467,
    "target_free_bytes": 500000000000,
    "blocking_errors": []
  }
}
```

`dry_run=false` 时返回 `{migrated:[], failed:[]}`；`follow` 迁移前要求 `target_free_bytes ≥ required_free_bytes`，否则返回 422 且不做任何修改。

---

## 7. 页面与片段路由（非 API）

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/login` | 登录页完整 HTML |
| GET | `/` | 总览页完整 HTML |
| GET | `/tasks`、`/tasks/new`、`/tasks/<id>`、`/tasks/<id>/edit` | 对应页面完整 HTML（可直接刷新） |
| GET | `/snapshots`、`/restore`、`/verify`、`/logs`、`/settings` | 对应页面完整 HTML |
| GET | `/partials/<view>` | 仅主容器 HTML 片段，供无刷新切换 |

无刷新切换流程：`pushState` → `fetch('/partials/tasks')` → 替换 `#view` → 执行视图脚本 → 数据由 `/api/*` 拉取。刷新任意子路由均由服务端渲染同名完整页面，不出现 404。

---

## 8. 时间与编码

- 所有时间字段为带时区的 ISO 8601（`+08:00`）。
- 字节数为整数（byte），前端负责格式化。
- 路径统一使用正斜杠 `/` 传输，服务端在 Windows 上接受并归一化，落盘时由 restic 自行处理。
