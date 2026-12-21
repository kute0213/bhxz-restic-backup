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
import { fmtEta, fmtSpeed, subscribeRealtime } from "../modules/realtime.js";

const ACTION_LABELS = {
  backup: "备份",
  full_backup: "备份",
  check: "仓库校验",
  restore_test: "恢复演练",
  forget: "保留清理",
};

function infoItem(label, value) {
  return `<div class="info-item"><span class="label">${escapeHtml(label)}</span><span class="value">${value}</span></div>`;
}

function retentionText(rule) {
  const parts = [];
  if (rule.keep_last) parts.push(`最近 ${rule.keep_last}`);
  if (rule.keep_hourly) parts.push(`每小时 ${rule.keep_hourly}`);
  if (rule.keep_daily) parts.push(`每日 ${rule.keep_daily}`);
  if (rule.keep_weekly) parts.push(`每周 ${rule.keep_weekly}`);
  if (rule.keep_monthly) parts.push(`每月 ${rule.keep_monthly}`);
  if (rule.keep_yearly) parts.push(`每年 ${rule.keep_yearly}`);
  if (rule.keep_within) parts.push(`窗口 ${rule.keep_within}`);
  if (rule.keep_tag_full) parts.push("保底 full");
  if (rule.auto_prune) parts.push("自动 prune");
  return parts.join(" / ") || "未设置";
}

function backupText(backup) {
  const parts = [backup.mode === "full" ? "默认全量" : "默认增量", `压缩 ${backup.compression || "auto"}`];
  const readMode = backup.read_mode === "normal" ? "非 VSS" : backup.read_mode === "vss" ? "VSS" : "跟随全局";
  parts.push(`读取 ${readMode}`);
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
  let watchedRunId = null;
  let watchedMiss = 0;
  let runsPage = 0;
  let runsItems = [];
  let snapsPage = 0;
  let snapsItems = [];

  async function loadTask() {
    const task = await api.get(`/api/tasks/${encodeURIComponent(taskId)}`);
    $("#detail-title", root).textContent = task.name;
    $("#detail-subtitle", root).textContent = task.id;
    document.title = `${task.name} · Restic 备份面板`;
    $("#detail-edit", root).href = `/tasks/${encodeURIComponent(task.id)}/edit`;
    $("#detail-edit", root).dataset.link = "";

    const next = task.next_runs || {};
    const nextTimes = Object.values(next).filter(Boolean).sort();
    const nextLines = nextTimes.length ? fmtTime(nextTimes[0]) : "未排期";
    const plans = task.schedules || [];
    const rules = (task.retention || {}).rules || [];
    const enabledPlans = plans.filter((plan) => plan.enabled !== false).length;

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
      ${infoItem(
        "排队超时",
        task.queue_timeout_minutes
          ? `<span class="mono">${task.queue_timeout_minutes} 分钟</span><span class="dim">（任务自定义）</span>`
          : `<span class="mono">${task.queue_timeout_effective ?? 15} 分钟</span><span class="dim">（跟随全局）</span>`
      )}
      ${infoItem("执行计划", `${plans.length} 个（启用 ${enabledPlans} 个）`)}
      ${infoItem("保留策略", `${rules.length} 条`)}
      ${infoItem("下次执行", `<span class="mono">${escapeHtml(nextLines)}</span>`)}
      ${infoItem("标签", task.tags.length ? task.tags.map((tag) => `<span class="tag">${escapeHtml(tag)}</span>`).join("") : '<span class="dim">无</span>')}
    </div>`;

    const planRows = plans
      .map((plan) => {
        const nextRun = next[`plan:${plan.id}`];
        return `<tr>
          <td><strong>${escapeHtml(plan.name || plan.id)}</strong><div class="dim mono">${escapeHtml(plan.id)}</div></td>
          <td>${escapeHtml(ACTION_LABELS[plan.action] || plan.action)}${
            plan.action === "backup"
              ? `<div class="dim">${(task.backup || {}).mode === "full" ? "全量" : "增量"}（任务配置）</div>`
              : ""
          }</td>
          <td class="mono">${escapeHtml(plan.cron || "")}<div class="dim">${escapeHtml(describeCron(plan.cron || ""))}</div></td>
          <td>${plan.enabled === false ? '<span class="chip">已停用</span>' : '<span class="chip chip-ok">启用</span>'}</td>
          <td class="mono dim">${nextRun ? fmtTime(nextRun) : "-"}</td>
        </tr>`;
      })
      .join("");
    $("#detail-plans", root).innerHTML = plans.length
      ? `<table class="data"><thead><tr><th>计划</th><th>动作</th><th>cron</th><th>状态</th><th>下次执行</th></tr></thead><tbody>${planRows}</tbody></table>`
      : '<p class="dim">尚未配置执行计划，只能手动运行</p>';
    $("#detail-plan-count", root).textContent = `${plans.length} 个`;

    const ruleRows = rules
      .map((rule) => {
        const crons = (rule.schedules || []).map((item) => item.cron || item);
        return `<tr>
          <td><strong>${escapeHtml(rule.name || rule.id)}</strong><div class="dim mono">${escapeHtml(rule.id)}</div></td>
          <td class="dim">${escapeHtml(retentionText(rule))}</td>
          <td class="mono dim">${crons.length ? crons.map(escapeHtml).join("<br>") : "仅备份后执行"}${
            rule.enabled === false ? '<div class="chip">已停用</div>' : ""
          }</td>
        </tr>`;
      })
      .join("");
    $("#detail-retentions", root).innerHTML = rules.length
      ? `<table class="data"><thead><tr><th>策略</th><th>规则</th><th>定时</th></tr></thead><tbody>${ruleRows}</tbody></table>`
      : '<p class="dim">尚未配置保留策略</p>';
    $("#detail-rule-count", root).textContent = `${rules.length} 条`;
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
      ? `<table class="data"><thead><tr><th>开始</th><th>类型</th><th>状态</th><th>新增</th><th>耗时</th><th>错误</th><th></th></tr></thead><tbody>${runsItems
          .map(
            (run) => `<tr>
              <td class="mono">${fmtTime(run.started_at)}</td>
              <td class="mono">${escapeHtml(run.kind)}<div class="dim">${escapeHtml(run.trigger || "")}</div></td>
              <td>${statusChip(run.status)}</td>
              <td class="num">${fmtBytes(run.data_added)}</td>
              <td class="num">${fmtDuration(run.duration_ms)}</td>
              <td class="dim">${escapeHtml(run.error_code || "")} ${escapeHtml((run.error_message || "").slice(0, 60))}</td>
              <td><a class="btn btn-sm" href="/runs/${run.id}" data-link>详情</a></td>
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
    watchedRunId = runId;
    watchedMiss = 0;
    showProgress(`运行 #${runId} · 已提交`, 0, "等待调度…");
  }

  async function finishRun(runId) {
    watchedRunId = null;
    try {
      const run = await api.get(`/api/runs/${runId}`);
      toast(
        run.status === "success" ? `${run.kind} 完成` : `${run.kind} 结束：${run.error_code || run.status}`,
        run.status === "success" ? "ok" : "err"
      );
      await loadRuns();
      await loadTask();
      if (["success", "partial"].includes(run.status)) await loadSnapshots();
    } catch (error) {
      /* 终态刷新失败不影响页面 */
    }
  }

  const unsubscribe = subscribeRealtime((frame) => {
    if (!root.isConnected || !watchedRunId) return;
    const run = (frame.runs || []).find((item) => item.id === watchedRunId);
    if (run) {
      watchedMiss = 0;
      showProgress(
        `运行 #${run.id} · ${run.kind} · ${run.status}`,
        Number(run.percent || 0),
        `文件 ${run.files_done || 0}/${run.total_files || 0}　${fmtBytes(run.bytes_done || 0)}${
          run.speed_bps ? `　${fmtSpeed(run.speed_bps)}` : ""
        }${run.eta_seconds ? `　剩余 ${fmtEta(run.eta_seconds)}` : ""}`
      );
      return;
    }
    // 连续两帧（约 2 秒）都看不到该运行，视为已结束，拉一次终态
    watchedMiss += 1;
    if (watchedMiss >= 2) finishRun(watchedRunId);
  });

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

  return () => unsubscribe();
}
