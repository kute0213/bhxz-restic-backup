import { api } from "../api.js";
import { $, alertInto, clearAlerts, escapeHtml, fmtTime, statusChip, toast } from "../ui.js";
import { fmtEta, fmtSpeed, subscribeRealtime } from "../modules/realtime.js";

export function initRestore(root) {
  const taskSelect = $("#restore-task", root);
  const snapshotSelect = $("#restore-snapshot", root);
  const alerts = $("#restore-alerts", root);
  const resultBox = $("#restore-result", root);
  const params = new URLSearchParams(location.search);
  let watchedRunId = null;
  let watchedMiss = 0;

  async function finishRestore(runId) {
    watchedRunId = null;
    try {
      const run = await api.get(`/api/runs/${runId}`);
      if (run.status === "success") {
        showResult(`<div class="alert alert-ok">恢复完成：<span class="mono">${escapeHtml(
          run.detail?.target_dir || ""
        )}</span>，共 ${run.detail?.file_count ?? 0} 个文件。</div>`);
        toast("恢复完成");
      } else {
        showResult(`<div class="alert alert-error">恢复结束：${escapeHtml(run.error_code || run.status)} ${escapeHtml(
          run.error_message || ""
        )}</div>`);
      }
    } catch (error) {
      showResult('<div class="alert alert-error">读取恢复结果失败，请到日志页查看。</div>');
    }
  }

  const unsubscribe = subscribeRealtime((frame) => {
    if (!root.isConnected || !watchedRunId) return;
    const run = (frame.runs || []).find((item) => item.id === watchedRunId);
    if (run) {
      watchedMiss = 0;
      showResult(`<p>运行 #${run.id} ${statusChip(run.status)}</p>
        <div class="progress"><div class="progress-bar" style="width:${Math.max(
          0,
          Math.min(100, Number(run.percent || 0) * 100)
        ).toFixed(1)}%"></div></div>
        <p class="dim mono">${run.percent ? `${(run.percent * 100).toFixed(1)}% · ` : ""}${fmtSpeed(
          run.speed_bps
        )}${run.eta_seconds ? ` · 剩余 ${fmtEta(run.eta_seconds)}` : ""}</p>`);
      return;
    }
    watchedMiss += 1;
    if (watchedMiss >= 2) finishRestore(watchedRunId);
  });

  async function loadSnapshots(preselect) {
    snapshotSelect.innerHTML = '<option value="latest">latest（最新快照）</option>';
    const taskId = taskSelect.value;
    if (!taskId) return;
    try {
      const items = await api.get(`/api/tasks/${encodeURIComponent(taskId)}/snapshots`);
      snapshotSelect.innerHTML += items
        .map(
          (item) =>
            `<option value="${escapeHtml(item.id)}">${fmtTime(item.time)} · ${escapeHtml(item.short_id || "")}${
              (item.tags || []).includes("full") ? " · full" : ""
            }</option>`
        )
        .join("");
      if (preselect) snapshotSelect.value = preselect;
    } catch (error) {
      alertInto(alerts, "error", `读取快照失败：${error.message}`);
    }
  }

  function showResult(html) {
    resultBox.innerHTML = html;
  }

  function poll(runId) {
    watchedRunId = runId;
    watchedMiss = 0;
    showResult(`<p>运行 #${runId} 已提交，等待开始…</p>`);
  }

  taskSelect.addEventListener("change", () => {
    const confirm = $("#restore-confirm", root);
    confirm.placeholder = taskSelect.value;
    confirm.value = "";
    loadSnapshots();
  });

  root.querySelector('[data-action="restore"]').addEventListener("click", async () => {
    clearAlerts(alerts);
    const taskId = taskSelect.value;
    const confirm = $("#restore-confirm", root).value.trim();
    if (!taskId) {
      alertInto(alerts, "error", "请选择任务");
      return;
    }
    if (confirm !== taskId) {
      alertInto(alerts, "error", `二次确认失败：请准确输入任务 ID ${taskId}`);
      return;
    }
    const include = $("#restore-include", root).value
      .split(/\r?\n/)
      .map((item) => item.trim())
      .filter(Boolean);
    const payload = {
      snapshot_id: snapshotSelect.value || "latest",
      target_dir: $("#restore-target", root).value.trim() || null,
      include_paths: include,
      overwrite: $("#restore-overwrite", root).value,
      cleanup_after: $("#restore-cleanup", root).value === "true",
      strip_components: $("#restore-flatten", root).value === "true",
      confirm_task_id: taskId,
    };
    try {
      const result = await api.post(`/api/tasks/${encodeURIComponent(taskId)}/restore`, payload);
      showResult(`<p>已提交恢复，目标：<span class="mono">${escapeHtml(result.target_dir)}</span></p>`);
      toast("恢复已开始");
      poll(result.run_id);
    } catch (error) {
      alertInto(alerts, "error", `恢复失败：${error.message}`);
    }
  });

  (async () => {
    try {
      const tasks = await api.get("/api/tasks");
      taskSelect.innerHTML = tasks
        .map((task) => `<option value="${escapeHtml(task.id)}">${escapeHtml(task.name)}（${escapeHtml(task.id)}）</option>`)
        .join("");
      const presetTask = params.get("task");
      if (presetTask && tasks.some((task) => task.id === presetTask)) taskSelect.value = presetTask;
      await loadSnapshots(params.get("snapshot") || "");
      $("#restore-confirm", root).placeholder = taskSelect.value;
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  })();

  return () => unsubscribe();
}
