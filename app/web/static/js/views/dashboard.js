import { api } from "../api.js";
import { $, alertInto, clearAlerts, escapeHtml, fmtBytes, fmtDuration, fmtTime, statusChip, toast } from "../ui.js";

function statCard(label, value, hint) {
  return `<div class="stat">
    <span class="stat-label">${escapeHtml(label)}</span>
    <span class="stat-value">${escapeHtml(value)}</span>
    <span class="stat-hint">${escapeHtml(hint || "")}</span>
  </div>`;
}

function nextRunOf(task) {
  const runs = task.next_runs || {};
  const entries = Object.entries(runs).filter(([, value]) => value);
  if (!entries.length) return null;
  entries.sort((a, b) => String(a[1]).localeCompare(String(b[1])));
  return entries[0][1];
}

async function load(root, silent = false) {
  if (!root.isConnected) return;
  const alerts = $("#dash-alerts", root);
  if (!silent) clearAlerts(alerts);
  try {
    const [info, tasks, runs] = await Promise.all([
      api.get("/api/system/info"),
      api.get("/api/tasks"),
      api.get("/api/runs?page_size=8"),
    ]);

    if (info.config_errors && info.config_errors.length) {
      alertInto(alerts, "error", `配置存在错误，已保留旧配置：${info.config_errors.join("；")}`);
    }
    if (!info.restic?.ok) {
      alertInto(alerts, "error", `restic 不可用：${info.restic?.error || "未知原因"}`);
    }
    if (!info.is_admin) {
      alertInto(alerts, "warn", "当前进程没有管理员权限，Windows 下无法创建 VSS 快照，备份可能失败。");
    }

    const enabled = tasks.filter((task) => task.enabled);
    const nearest = enabled
      .map((task) => nextRunOf(task))
      .filter(Boolean)
      .sort((a, b) => String(a).localeCompare(String(b)))[0];

    $("#dash-stats", root).innerHTML = [
      statCard("任务总数", `${tasks.length}`, `启用 ${enabled.length} 个`),
      statCard("运行中", `${info.running_count ?? 0}`, "含排队中的运行"),
      statCard("近 24 小时失败", `${info.failed_24h ?? 0}`, "状态为 failed 的记录"),
      statCard("下次执行", nearest ? fmtTime(nearest) : "未排期", "按 cron 计算"),
    ].join("");

    const taskRows = tasks
      .map((task) => {
        const last = task.last_run;
        const next = nextRunOf(task);
        return `<tr>
          <td><a href="/tasks/${encodeURIComponent(task.id)}" data-link><strong>${escapeHtml(task.name)}</strong></a>
            <div class="dim mono">${escapeHtml(task.id)}</div></td>
          <td>${task.enabled ? '<span class="chip chip-ok">启用</span>' : '<span class="chip">已禁用</span>'}</td>
          <td>${task.repo_exists ? '<span class="chip chip-ok">就绪</span>' : '<span class="chip chip-warn">待初始化</span>'}</td>
          <td>${last ? statusChip(last.status) : '<span class="dim">尚未运行</span>'}</td>
          <td class="mono">${next ? fmtTime(next) : "-"}</td>
        </tr>`;
      })
      .join("");
    $("#dash-tasks", root).innerHTML = tasks.length
      ? `<table class="data"><thead><tr><th>任务</th><th>状态</th><th>仓库</th><th>上次结果</th><th>下次执行</th></tr></thead><tbody>${taskRows}</tbody></table>`
      : '<p class="dim">还没有任务，点击右上角「新建任务」开始。</p>';
    $("#dash-task-count", root).textContent = `${tasks.length} 个任务`;

    const runRows = runs
      .map(
        (run) => `<tr>
          <td class="mono">${fmtTime(run.started_at)}</td>
          <td><a href="/tasks/${encodeURIComponent(run.task_id)}" data-link>${escapeHtml(run.task_id)}</a></td>
          <td class="mono">${escapeHtml(run.kind)}</td>
          <td>${statusChip(run.status)}</td>
          <td class="num">${fmtBytes(run.data_added)}</td>
          <td class="num">${fmtDuration(run.duration_ms)}</td>
        </tr>`
      )
      .join("");
    $("#dash-runs", root).innerHTML = runs.length
      ? `<table class="data"><thead><tr><th>开始</th><th>任务</th><th>类型</th><th>状态</th><th>新增</th><th>耗时</th></tr></thead><tbody>${runRows}</tbody></table>`
      : '<p class="dim">暂无运行记录。</p>';
  } catch (error) {
    if (!silent) alertInto(alerts, "error", `加载失败：${error.message}`);
  }
}

export function initDashboard(root) {
  const refresh = root.querySelector('[data-action="refresh"]');
  if (refresh) {
    refresh.addEventListener("click", async () => {
      await load(root);
      toast("已刷新");
    });
  }
  load(root);
  const timer = setInterval(() => {
    if (!root.isConnected) {
      clearInterval(timer);
      return;
    }
    load(root, true);
  }, 15000);
}
