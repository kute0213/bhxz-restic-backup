import { api } from "../api.js";
import {
  $,
  alertInto,
  clearAlerts,
  describeCron,
  escapeHtml,
  fmtBytes,
  fmtDuration,
  fmtTime,
  statusChip,
  toast,
} from "../ui.js";

function infoItem(label, value) {
  return `<div class="info-item"><span class="label">${escapeHtml(label)}</span><span class="value">${value}</span></div>`;
}

function scheduleText(cron) {
  return `${escapeHtml(describeCron(cron))}<div class="dim mono">${escapeHtml(cron)}</div>`;
}

function retentionText(retention) {
  const parts = [];
  if (retention.keep_last) parts.push(`最近 ${retention.keep_last}`);
  if (retention.keep_hourly) parts.push(`每小时 ${retention.keep_hourly}`);
  if (retention.keep_daily) parts.push(`每日 ${retention.keep_daily}`);
  if (retention.keep_weekly) parts.push(`每周 ${retention.keep_weekly}`);
  if (retention.keep_monthly) parts.push(`每月 ${retention.keep_monthly}`);
  if (retention.keep_yearly) parts.push(`每年 ${retention.keep_yearly}`);
  if (retention.keep_within) parts.push(`窗口 ${retention.keep_within}`);
  if (retention.keep_tag_full) parts.push("保底 full");
  if (retention.auto_prune) parts.push("自动 prune");
  return parts.join(" / ") || "未设置";
}

function backupText(backup) {
  const parts = [backup.mode === "full" ? "每次全量" : "增量", `压缩 ${backup.compression || "auto"}`];
  if (backup.one_file_system) parts.push("不跨文件系统");
  if (backup.exclude_caches) parts.push("跳过缓存目录");
  if (backup.exclude_larger) parts.push(`超过 ${backup.exclude_larger} 跳过`);
  if ((backup.exclude_if_present || []).length) {
    parts.push(`标记 ${backup.exclude_if_present.join(", ")}`);
  }
  if (backup.read_concurrency) parts.push(`读取并发 ${backup.read_concurrency}`);
  if (backup.skip_if_unchanged) parts.push("无变化跳过");
  return parts.join(" · ");
}

export function initTaskDetail(root, params = {}) {
  const taskId = params.taskId || root.dataset.taskId;
  const alerts = $("#detail-alerts", root);
  const PAGE_SIZE = 20;
  let timer = null;
  let runsPage = 0;
  let runsItems = [];
  let snapsPage = 0;
  let snapsItems = [];

  function stopTimer() {
    if (timer) clearInterval(timer);
    timer = null;
  }

  async function loadTask() {
    const task = await api.get(`/api/tasks/${encodeURIComponent(taskId)}`);
    $("#detail-title", root).textContent = task.name;
    $("#detail-subtitle", root).textContent = task.id;
    document.title = `${task.name} · Restic 备份面板`;
    $("#detail-edit", root).href = `/tasks/${encodeURIComponent(task.id)}/edit`;
    $("#detail-edit", root).dataset.link = "";

    const next = task.next_runs || {};
    const nextLines = Object.entries(next)
      .filter(([, value]) => value)
      .map(([kind, value]) => `${kind}: ${fmtTime(value)}`)
      .join("　");
    $("#detail-info", root).innerHTML = `<div class="info-grid">
      ${infoItem("仓库路径", `<span class="mono">${escapeHtml(task.repository_effective)}</span>`)}
      ${infoItem("仓库模式", task.repository_mode === "default" ? "统一备份位置" : "自定义目录")}
      ${infoItem("仓库状态", task.repo_exists ? '<span class="chip chip-ok">已初始化</span>' : '<span class="chip chip-warn">待初始化</span>')}
      ${infoItem("密码文件", `<span class="mono">${escapeHtml(task.password_file_effective)}</span>`)}
      ${infoItem("源目录", task.source_paths.map((item) => `<div class="mono">${escapeHtml(item)}</div>`).join(""))}
      ${infoItem(
        "快照主机",
        `<span class="mono">${escapeHtml(task.host_effective || "-")}</span>` +
          (task.host ? '<span class="dim">（任务自定义）</span>' : '<span class="dim">（系统默认）</span>')
      )}
      ${infoItem("备份参数", escapeHtml(backupText(task.backup || {})))}
      ${infoItem("备份计划", scheduleText(task.schedule.cron))}
      ${infoItem("全量基线", task.full_backup.enabled ? scheduleText(task.full_backup.cron) : "未启用")}
      ${infoItem("下次执行", `<span class="mono">${escapeHtml(nextLines || "未排期")}</span>`)}
      ${infoItem("保留策略", escapeHtml(retentionText(task.retention)))}
      ${infoItem(
        "校验",
        task.verify.check_enabled === false
          ? "结构校验已关闭"
          : `check ${escapeHtml(task.verify.check_cron)}${
              task.verify.restore_test_cron_enabled ? `；演练 ${escapeHtml(task.verify.restore_test_cron)}` : ""
            }`
      )}
      ${infoItem("标签", task.tags.length ? task.tags.map((tag) => `<span class="tag">${escapeHtml(tag)}</span>`).join("") : '<span class="dim">无</span>')}
      ${infoItem(
        "告警",
        task.notify.enabled
          ? `最低级别 ${escapeHtml(task.notify.min_level)}${task.notify.on_success ? " · 成功也通知" : ""}`
          : "已关闭"
      )}
    </div>`;
    return task;
  }

  async function loadRuns(more = false) {
    if (!more) {
      runsPage = 0;
      runsItems = [];
    }
    const nextPage = runsPage + 1;
    const { data: rows, meta } = await api.getWithMeta(
      `/api/runs?task_id=${encodeURIComponent(taskId)}&page=${nextPage}&page_size=${PAGE_SIZE}`
    );
    runsPage = nextPage;
    runsItems = runsItems.concat(rows);
    const total = meta.total ?? runsItems.length;
    const table = runsItems.length
      ? `<table class="data"><thead><tr><th>开始</th><th>类型</th><th>状态</th><th>新增</th><th>耗时</th><th>错误</th></tr></thead><tbody>${runsItems
          .map(
            (run) => `<tr>
              <td class="mono">${fmtTime(run.started_at)}</td>
              <td class="mono">${escapeHtml(run.kind)}<div class="dim">${escapeHtml(run.trigger || "")}</div></td>
              <td>${statusChip(run.status)}</td>
              <td class="num">${fmtBytes(run.data_added)}</td>
              <td class="num">${fmtDuration(run.duration_ms)}</td>
              <td class="dim">${escapeHtml(run.error_code || "")} ${escapeHtml((run.error_message || "").slice(0, 60))}</td>
            </tr>`
          )
          .join("")}</tbody></table>`
      : '<p class="dim">暂无运行记录</p>';
    const moreRuns = runsItems.length < total && runsItems.length
      ? `<div class="card-foot"><button class="btn btn-sm" data-action="more-runs">加载更多运行记录（${runsItems.length}/${total}）</button></div>`
      : "";
    $("#detail-run-count", root).textContent = `${runsItems.length}/${total} 条`;
    $("#detail-runs", root).innerHTML = table + moreRuns;
  }

  async function loadSnapshots(more = false) {
    if (!more) {
      snapsPage = 0;
      snapsItems = [];
    }
    const nextPage = snapsPage + 1;
    const { data: rows, meta } = await api.getWithMeta(
      `/api/tasks/${encodeURIComponent(taskId)}/snapshots?page=${nextPage}&page_size=${PAGE_SIZE}`
    );
    snapsPage = nextPage;
    snapsItems = snapsItems.concat(rows);
    const total = meta.total ?? snapsItems.length;
    const table = snapsItems.length
      ? `<table class="data"><thead><tr><th>时间</th><th>快照</th><th>标签</th><th>操作</th></tr></thead><tbody>${snapsItems
          .map(
            (item) => `<tr>
              <td class="mono">${fmtTime(item.time)}</td>
              <td class="mono">${escapeHtml(item.short_id || item.id || "")}</td>
              <td>${(item.tags || []).map((tag) => `<span class="tag">${escapeHtml(tag)}</span>`).join("") || '<span class="dim">-</span>'}</td>
              <td><a class="btn btn-sm" href="/restore?task=${encodeURIComponent(taskId)}&snapshot=${encodeURIComponent(item.id || "")}" data-link>恢复</a></td>
            </tr>`
          )
          .join("")}</tbody></table>`
      : '<p class="dim">暂无快照，先执行一次备份</p>';
    const moreSnaps = snapsItems.length < total && snapsItems.length
      ? `<div class="card-foot"><button class="btn btn-sm" data-action="more-snaps">加载更多快照（${snapsItems.length}/${total}）</button></div>`
      : "";
    $("#detail-snapshots", root).innerHTML = table + moreSnaps;
  }

  function showProgress(label, percent, text) {
    $("#detail-progress-card", root).hidden = false;
    $("#detail-progress-label", root).textContent = label;
    $("#detail-progress-bar", root).style.width = `${Math.max(0, Math.min(100, percent * 100)).toFixed(1)}%`;
    $("#detail-progress-text", root).textContent = text;
  }

  function watchRun(runId) {
    stopTimer();
    const started = Date.now();
    timer = setInterval(async () => {
      if (!root.isConnected || Date.now() - started > 6 * 3600 * 1000) {
        stopTimer();
        return;
      }
      try {
        const run = await api.get(`/api/runs/${runId}`);
        const progress = run.progress || {};
        showProgress(
          `运行 #${run.id} · ${run.kind} · ${run.status}`,
          Number(progress.percent_done || 0),
          `文件 ${progress.files_done || 0}/${progress.total_files || 0}　${fmtBytes(progress.bytes_done || 0)}`
        );
        if (["success", "failed", "partial", "canceled", "interrupted"].includes(run.status)) {
          stopTimer();
          toast(
            run.status === "success" ? `${run.kind} 完成` : `${run.kind} 结束：${run.error_code || run.status}`,
            run.status === "success" ? "ok" : "err"
          );
          await loadRuns();
          await loadTask();
          if (["success", "partial"].includes(run.status)) await loadSnapshots();
        }
      } catch (error) {
        stopTimer();
      }
    }, 2000);
  }

  async function trigger(path, label) {
    clearAlerts(alerts);
    try {
      const result = await api.post(path);
      toast(`已提交：${label}`);
      if (result.run_id) watchRun(result.run_id);
      await loadRuns();
    } catch (error) {
      alertInto(alerts, "error", `${label}失败：${error.message}`);
    }
  }

  const actions = root.querySelectorAll("[data-action]");
  actions.forEach((button) => {
    const action = button.dataset.action;
    if (action === "backup") button.addEventListener("click", () => trigger(`/api/tasks/${encodeURIComponent(taskId)}/backup`, "备份"));
    if (action === "full-backup") button.addEventListener("click", () => trigger(`/api/tasks/${encodeURIComponent(taskId)}/full-backup`, "全量基线"));
    if (action === "check") button.addEventListener("click", () => trigger(`/api/tasks/${encodeURIComponent(taskId)}/check`, "仓库校验"));
    if (action === "restore-test") button.addEventListener("click", () => trigger(`/api/tasks/${encodeURIComponent(taskId)}/restore-test`, "恢复演练"));
    if (action === "forget") button.addEventListener("click", () => trigger(`/api/tasks/${encodeURIComponent(taskId)}/forget`, "保留策略"));
    if (action === "refresh-snapshots") {
      button.addEventListener("click", async () => {
        try {
          await api.post(`/api/tasks/${encodeURIComponent(taskId)}/snapshots/refresh`);
          await loadSnapshots();
          toast("快照列表已刷新");
        } catch (error) {
          alertInto(alerts, "error", error.message);
        }
      });
    }
  });

  root.addEventListener("click", (event) => {
    const button = event.target.closest('button[data-action="more-runs"], button[data-action="more-snaps"]');
    if (!button) return;
    const load = button.dataset.action === "more-runs" ? loadRuns(true) : loadSnapshots(true);
    load.catch((error) => alertInto(alerts, "error", error.message));
  });

  (async () => {
    try {
      await loadTask();
      await Promise.all([loadRuns(), loadSnapshots()]);
    } catch (error) {
      alertInto(alerts, "error", `加载失败：${error.message}`);
    }
  })();

  return () => stopTimer();
}
