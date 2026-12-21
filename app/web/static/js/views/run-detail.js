import { api } from "../api.js";
import {
  $,
  alertInto,
  clearAlerts,
  escapeHtml,
  fmtBytes,
  fmtDuration,
  fmtTime,
  statusChip,
  toast,
} from "../ui.js";
import { fmtEta, fmtSpeed, subscribeRealtime } from "../modules/realtime.js";

const KIND_LABELS = {
  backup: "备份",
  full: "全量备份",
  check: "仓库校验",
  restore_test: "恢复演练",
  restore: "恢复",
  forget: "保留清理",
  prune: "仓库整理",
};

const ACTIVE = ["queued", "running"];

function infoItem(label, value) {
  return `<div class="info-item"><span class="label">${escapeHtml(label)}</span><span class="value">${value}</span></div>`;
}

export function initRunDetail(root) {
  const match = location.pathname.match(/^\/runs\/(\d+)/);
  const runId = match ? Number(match[1]) : Number(root.dataset.runId || 0);
  const alerts = $("#run-alerts", root);
  let watching = false;
  let finished = false;

  function renderProgress(run) {
    const kind = KIND_LABELS[run.kind] || run.kind;
    $("#run-progress-card", root).hidden = false;
    $("#run-progress-label", root).textContent = `${kind} · ${run.status}`;
    $("#run-progress-bar", root).style.width = `${Math.max(
      0,
      Math.min(100, Number(run.percent || 0) * 100)
    ).toFixed(1)}%`;
    const parts = [
      `文件 ${run.files_done || 0}/${run.total_files || 0}`,
      fmtBytes(run.bytes_done || 0) + (run.total_bytes ? ` / ${fmtBytes(run.total_bytes)}` : ""),
    ];
    if (run.speed_bps) parts.push(fmtSpeed(run.speed_bps));
    if (run.eta_seconds) parts.push(`剩余 ${fmtEta(run.eta_seconds)}`);
    $("#run-progress-text", root).textContent = parts.join("　");
  }

  const unsubscribe = subscribeRealtime((frame) => {
    if (!root.isConnected) return;
    const run = (frame.runs || []).find((item) => item.id === runId);
    if (run) {
      watching = true;
      renderProgress(run);
      return;
    }
    if (watching && !finished) {
      finished = true;
      load();
    }
  });

  async function loadSnapshots(taskId, snapshotId) {
    const container = $("#run-snapshots", root);
    try {
      const { data, meta } = await api.getWithMeta(
        `/api/tasks/${encodeURIComponent(taskId)}/snapshots?page=1&page_size=50`
      );
      const items = data || [];
      $("#run-snapshot-count", root).textContent = `${items.length}/${meta.total ?? items.length} 个快照`;
      container.innerHTML = items.length
        ? `<table class="data"><thead><tr><th>时间</th><th>快照</th><th>标签</th><th>操作</th></tr></thead><tbody>${items
            .map(
              (item) => `<tr class="${item.id === snapshotId ? "row-active" : ""}">
                <td class="mono">${fmtTime(item.time)}</td>
                <td class="mono">${escapeHtml(item.short_id || item.id || "")}${
                  item.id === snapshotId ? ' <span class="chip chip-ok">本次</span>' : ""
                }</td>
                <td>${(item.tags || []).map((tag) => `<span class="tag">${escapeHtml(tag)}</span>`).join("") || '<span class="dim">-</span>'}</td>
                <td><a class="btn btn-sm" href="/restore?task=${encodeURIComponent(taskId)}&snapshot=${encodeURIComponent(item.id || "")}" data-link>恢复</a></td>
              </tr>`
            )
            .join("")}</tbody></table>`
        : '<p class="dim">该任务暂无快照缓存，可在任务详情页点击「刷新」</p>';
    } catch (error) {
      container.innerHTML = `<div class="alert alert-error">读取快照失败：${escapeHtml(error.message)}</div>`;
    }
  }

  async function load() {
    clearAlerts(alerts);
    try {
      const run = await api.get(`/api/runs/${runId}`);
      const task = await api.get(`/api/tasks/${encodeURIComponent(run.task_id)}`).catch(() => null);
      const kind = KIND_LABELS[run.kind] || run.kind;
      $("#run-title", root).textContent = `运行 #${run.id} · ${kind}`;
      $("#run-subtitle", root).textContent = `${run.task_id}${task ? ` · ${task.name}` : ""}`;
      const taskLink = $("#run-task-link", root);
      if (taskLink) {
        taskLink.href = `/tasks/${encodeURIComponent(run.task_id)}`;
        taskLink.dataset.link = "";
      }
      const logsLink = $("#run-logs-link", root);
      if (logsLink) {
        logsLink.href = `/logs?run_id=${run.id}&task_id=${encodeURIComponent(run.task_id)}`;
        logsLink.dataset.link = "";
      }
      document.title = `运行 #${run.id} · Restic 备份面板`;

      const progress = run.progress || {};
      const active = ACTIVE.includes(run.status);
      $("#run-progress-card", root).hidden = !active;
      if (active) {
        $("#run-progress-label", root).textContent = `${kind} · ${run.status}`;
        $("#run-progress-bar", root).style.width = `${Math.max(
          0,
          Math.min(100, Number(progress.percent_done || 0) * 100)
        ).toFixed(1)}%`;
        $("#run-progress-text", root).textContent = `文件 ${progress.files_done || 0}/${
          progress.total_files || 0
        }　${fmtBytes(progress.bytes_done || 0)}`;
      }

      $("#run-info", root).innerHTML = `<div class="info-grid">
        ${infoItem("运行 ID", `<span class="mono">#${run.id}</span>`)}
        ${infoItem("任务", `<a href="/tasks/${encodeURIComponent(run.task_id)}" data-link class="mono">${escapeHtml(run.task_id)}</a>`)}
        ${infoItem("动作", escapeHtml(kind))}
        ${infoItem("触发方式", escapeHtml(run.trigger || "-"))}
        ${infoItem("状态", statusChip(run.status))}
        ${infoItem("开始时间", `<span class="mono">${fmtTime(run.started_at)}</span>`)}
        ${infoItem("结束时间", `<span class="mono">${run.finished_at ? fmtTime(run.finished_at) : "-"}</span>`)}
        ${infoItem("耗时", fmtDuration(run.duration_ms))}
        ${infoItem("退出码", `<span class="mono">${run.exit_code ?? "-"}</span>`)}
        ${infoItem("快照", `<span class="mono">${escapeHtml(run.snapshot_id || "-")}</span>`)}
        ${infoItem("新增数据", fmtBytes(run.data_added))}
        ${infoItem("处理总量", fmtBytes(run.total_bytes_processed))}
        ${infoItem("新增文件", `${run.files_new ?? 0}`)}
        ${infoItem("变更文件", `${run.files_changed ?? 0}`)}
        ${infoItem("未变文件", `${run.files_unmodified ?? 0}`)}
        ${infoItem(
          "错误",
          run.error_code
            ? `<span class="mono">${escapeHtml(run.error_code)}</span> ${escapeHtml(run.error_message || "")}`
            : '<span class="dim">无</span>'
        )}
      </div>`;
      $("#run-detail-json", root).textContent = JSON.stringify(run.detail ?? {}, null, 2);

      await loadSnapshots(run.task_id, run.snapshot_id);

      if (active) {
        watching = true;
        finished = false;
        renderProgress({
          kind: run.kind,
          status: run.status,
          percent: progress.percent_done,
          files_done: progress.files_done,
          total_files: progress.total_files,
          bytes_done: progress.bytes_done,
        });
      } else {
        watching = false;
        $("#run-progress-card", root).hidden = true;
      }
    } catch (error) {
      alertInto(alerts, "error", `加载失败：${error.message}`);
    }
  }

  const refresh = root.querySelector('[data-action="refresh"]');
  if (refresh) {
    refresh.addEventListener("click", async () => {
      await load();
      toast("已刷新");
    });
  }

  load();
  return () => unsubscribe();
}
