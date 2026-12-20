# Windows 首次并行验证清单

> 目的：在一台真实 Windows Server 上，用「手工 restic」与「本系统」并行跑同一个测试目录，交叉比对结果，并证明备份过程对源文件零改动。
> 适用：代码实施完成后的首次上线验收。**未走完本清单不得投入生产。**

---

## 阶段 0：环境前提

| 检查项 | 命令 | 通过标准 |
|---|---|---|
| 管理员权限 | `whoami /groups \| findstr /C:"S-1-16-12288"` | 有输出（高完整性级别） |
| restic 可用 | `restic version` | 输出版本号，建议 ≥ 0.16 |
| 卷影复制服务 | `sc query vss` | `STATE: 4 RUNNING` |
| Python | `python --version` | 3.11+ |
| 磁盘空间 | `Get-PSDrive D` | 仓库盘剩余 ≥ 测试数据量 × 3 |
| 时区 | `Get-TimeZone` | 与 `schedule.timezone` 一致 |

测试数据准备（不要用生产目录做首测）：

```powershell
New-Item -ItemType Directory -Path D:\testdata -Force | Out-Null
1..2000 | ForEach-Object {
  $p = "D:\testdata\dir$($_ % 40)"
  New-Item -ItemType Directory -Path $p -Force | Out-Null
  Set-Content -Path "$p\file$_.txt" -Value ("payload-" + $_ + ("x" * ($_ % 500)))
}
New-Item -ItemType Directory -Path D:\testdata\locked -Force | Out-Null
Set-Content -Path D:\testdata\locked\always-open.txt -Value "held-by-handle"
```

---

## 阶段 1：手工 restic 基线（独立于系统）

```powershell
$REPO = "D:\verify\manual-repo"
$PF   = "D:\verify\manual.key"
New-Item -ItemType Directory -Path D:\verify -Force | Out-Null
if (-not (Test-Path $PF)) { -join ((48..57)+(97..122) | Get-Random -Count 40 | % {[char]$_}) | Set-Content -NoNewline $PF }

restic -r $REPO --password-file $PF init

$t0 = Get-Date
restic -r $REPO --password-file $PF backup D:\testdata `
  --use-fs-snapshot --json --host SRV-BACKUP-01 --tag manual `
  --compression auto 2>&1 | Tee-Object D:\verify\manual-backup.out | Out-Null
$t1 = Get-Date

restic -r $REPO --password-file $PF snapshots --json | Out-File D:\verify\manual-snapshots.json -Encoding utf8
restic -r $REPO --password-file $PF stats --json --mode restore-size | Out-File D:\verify\manual-stats.json -Encoding utf8
"手工备份耗时: $(($t1-$t0).TotalSeconds) 秒" | Out-File D:\verify\manual-time.txt -Encoding utf8
```

检查点：
- `init` 成功，`D:\verify\manual-repo\config` 存在；
- 输出 JSON 最后一行是 `summary`，含 `snapshot_id`、`files_new`、`total_bytes_processed`；
- `always-open.txt` 未出现 "unable to open" 类错误（证明 VSS 生效）。

---

## 阶段 2：源目录快照指纹（备份前）

对源目录生成全量哈希清单，用于事后证明零改动：

```powershell
Get-ChildItem D:\testdata -Recurse -File -Force |
  Get-FileHash -Algorithm SHA256 |
  Select-Object Path, Hash, @{n='Length';e={(Get-Item $_.Path).Length}} |
  Sort-Object Path |
  Export-Csv D:\verify\hash-before.csv -NoTypeInformation -Encoding utf8
Get-ChildItem D:\testdata -Recurse -Force |
  Select-Object FullName, Length, LastWriteTimeUtc |
  Sort-Object FullName |
  Export-Csv D:\verify\meta-before.csv -NoTypeInformation -Encoding utf8
```

---

## 阶段 3：本系统跑同一目录

1. 启动面板：`python cli.py serve`，浏览器打开 `http://127.0.0.1:8000`，输入管理员密码 `admin1324`（登录页只输密码）登录并立即改密。
2. 「设置 → 存储」把统一备份位置设为 `D:/verify/sys-root`，确认面板显示可写、剩余空间正常。
3. 新建任务：
   - `id`: `verify-test`
   - `source_paths`: `["D:/testdata"]`
   - 仓库位置：选「默认」→ 面板应显示实际路径 `D:/verify/sys-root/verify-test`
   - `password_file`: 留空由系统自动生成
   - `schedule.cron`: `0 3 * * *`
   - `retention`: `keep_daily=3, keep_weekly=1, keep_monthly=1`
4. 点「立即备份」，观察进度条走完，状态为成功。
5. 进入任务详情，记录：快照 ID、文件数、新增数据量、耗时、实际仓库路径。

检查点：
- 面板显示的 `files_new + files_unmodified` 与阶段 1 手工结果的 `files_new + files_unmodified` 数量级一致（允许因排除规则不同而差异，但不得少一个数量级）；
- `D:/verify/sys-root/verify-test` 生成成功（默认位置派生正确），`data/passwords/verify-test.key` 权限仅有运行账户可读；
- 运行记录 `runs` 中出现一条 `kind=backup, status=success`；
- 再建一个任务并选「自定义目录」`D:/verify/custom-repo`，确认它不受统一备份位置影响。

---

## 阶段 4：并行结果交叉比对

```powershell
# 系统仓库快照（路径取自任务详情「实际仓库路径」）
restic -r D:\verify\sys-root\verify-test --password-file D:\restic-backup\data\passwords\verify-test.key snapshots --json | Out-File D:\verify\sys-snapshots.json -Encoding utf8
restic -r D:\verify\sys-root\verify-test --password-file D:\restic-backup\data\passwords\verify-test.key stats --json --mode restore-size | Out-File D:\verify\sys-stats.json -Encoding utf8

# 对比两次 stats 的 total_size 与 total_file_count
Get-Content D:\verify\manual-stats.json | ConvertFrom-Json | Select-Object total_size, total_file_count
Get-Content D:\verify\sys-stats.json    | ConvertFrom-Json | Select-Object total_size, total_file_count

# 对比备份耗时（面板运行记录里的 duration_ms）
```

通过标准：
- 两个仓库的 `total_file_count` 相同（排除规则为空时）；
- `total_size` 差异为 0；
- 系统耗时与手工耗时差异在 ±20% 内（差异过大说明有额外扫描或缓存未生效）。

再验证增量有效性：改动少量文件后第二次备份。

```powershell
Add-Content D:\testdata\dir1\file1.txt "changed-by-verify"
New-Item -ItemType File -Path D:\testdata\dir2\new-file.txt -Value "new" -Force | Out-Null
```
第二次备份后检查 `runs.data_added` 应远小于首次（通常 < 5%），且 `files_new=1`、`files_changed=1`，`files_unmodified` 显著大于 0。

---

## 阶段 5：源目录零改动证明（硬性门槛）

```powershell
Get-ChildItem D:\testdata -Recurse -File -Force |
  Get-FileHash -Algorithm SHA256 |
  Select-Object Path, Hash, @{n='Length';e={(Get-Item $_.Path).Length}} |
  Sort-Object Path |
  Export-Csv D:\verify\hash-after.csv -NoTypeInformation -Encoding utf8

Compare-Object (Import-Csv D:\verify\hash-before.csv) (Import-Csv D:\verify\hash-after.csv) `
  -Property Path, Hash, Length | Format-Table -AutoSize
```

通过标准：
- **输出为空**（0 处差异）；
- 文件数量前后一致；
- `D:\testdata` 下没有新增任何 `.lock`、`.log`、`.tmp`、`.json` 文件。

> 若此处有任何差异，立即停止验收并排查，这是本系统的第一红线。

---

## 阶段 6：恢复验证

1. 面板「恢复演练」：应自动恢复到 `data/temp/verify-<uuid>`，校验关键文件后清理。
2. 面板「恢复」：选择最新快照，目标目录填 `D:/verify/restore-target`，输入任务名确认。
3. 比对恢复结果：

```powershell
Get-ChildItem D:\verify\restore-target\testdata -Recurse -File |
  Get-FileHash -Algorithm SHA256 |
  Select-Object Path, Hash | Sort-Object Path |
  Export-Csv D:\verify\hash-restored.csv -NoTypeInformation -Encoding utf8
```

通过标准：
- 恢复目录内文件哈希与 `hash-before.csv` 完全一致（路径前缀不同需自行对齐）；
- 恢复到源目录被拒绝（返回 422）；
- 恢复到盘符根 `D:/` 被拒绝；
- 恢复操作在审计日志中可查。

---

## 阶段 7：故障演练

| 演练 | 操作 | 期望 |
|---|---|---|
| 磁盘满 | 用 `fsutil file createnew` 占满测试盘 | 任务失败，错误码 `DISK_FULL`，收到告警邮件，源文件不受影响 |
| 密码错误 | 手工改坏 `password_file` 内容 | 失败 `REPO_AUTH`，不反复重试，告警一次 |
| 进程被杀 | 备份中 `taskkill /F /IM restic.exe` | 状态 `failed`，下次运行前提示仓库锁，可面板解锁 |
| 非管理员 | 用普通用户启动面板 | 顶部红条提示，备份按钮禁用 |
| 配置语法错误 | 把某个任务 YAML 改成非法 | 保存被拒绝；热重载整体回滚并报错，其他任务照常运行 |
| 邮件不可达 | 填错 SMTP 端口 | 告警写发件箱，重试 3 次后标记失败，面板可见 |
| 断电 | 备份中断电重启 | 启动时把残留 `running` 标为 `interrupted`，仓库可 `check` 通过 |

---

## 阶段 8：保留策略验证

```powershell
restic -r D:\verify\sys-root\verify-test --password-file D:\restic-backup\data\passwords\verify-test.key snapshots
```
- 手动触发「执行保留策略」，确认 `forget` 删除了超出 `keep_daily` 的快照；
- 带 `full` 标签的基线快照仍存在（即使超出 `keep_daily`）；
- `prune` 后仓库体积下降，再次 `check` 通过。

---

## 验收记录表

| 阶段 | 结果 | 执行人 | 日期 | 备注 |
|---|---|---|---|---|
| 0 环境 |  |  |  |  |
| 1 手工基线 |  |  |  |  |
| 2 指纹采集 |  |  |  |  |
| 3 系统备份 |  |  |  |  |
| 4 交叉比对 |  |  |  |  |
| 5 源零改动 |  |  |  |  |
| 6 恢复验证 |  |  |  |  |
| 7 故障演练 |  |  |  |  |
| 8 保留策略 |  |  |  |  |
