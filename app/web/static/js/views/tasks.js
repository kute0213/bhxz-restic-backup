import { api } from "../api.js";
import { $, alertInto, clearAlerts, confirmDialog, escapeHtml, fmtTime, statusChip, toast } from "../ui.js";

const PAGE_SIZE = 20;

let items = [];
let loadedPage = 0;
let total = 0;

function render(root, tasks) {
  const container = $("#tasks-table", root);
  const more = $("#tasks-more", root);
  $("#tasks-count", root).textContent = `${tasks.length}/${total} 个任务`;
  if (!tasks.length) {
    container.innerHTML = '<p class="dim">还没有任务。<a href="/tasks/new" data-link>现在创建一个</a>。</p>';
    if (more) more.innerHTML = "";
    return;
  }
  const rows = tasks
    .map((task) => {
      const plans = task.schedules || [];
      const firstPlan = plans[0] || {};
      const planTimes = Object.values(task.next_runs || {}).filter(Boolean).sort();
      const next = planTimes[0] || "";
      const last = task.last_run;
      return `<tr>
        <td>
          <a href="/tasks/${encodeURIComponent(task.id)}" data-link><strong>${escapeHtml(task.name)}</strong></a>
          <div class="dim mono">${escapeHtml(task.id)}</div>
        </td>
        <td>${task.enabled ? '<span class="chip chip-ok">启用</span>' : '<span class="chip">已禁用</span>'}</td>
        <td class="mono">${escapeHtml(task.repository_effective)}
          <div class="dim">${task.repository_mode === "default" ? "统一位置" : "自定义"}${task.repo_exists ? "" : " · 待初始化"}</div>
        </td>
        <td class="mono">${plans.length ? `${plans.length} 个计划` : "无计划"}
          <div class="dim">${plans.length ? escapeHtml(firstPlan.cron || "") + (plans.length > 1 ? " 等" : "") : "仅手动"}</div>
          <div class="dim">${next ? fmtTime(next) : "未排期"}</div>
        </td>
        <td>${last ? statusChip(last.status) + `<div class="dim mono">${fmtTime(last.started_at)}</div>` : '<span class="dim">尚未运行</span>'}</td>
        <td>
          <div class="actions">
            <button class="btn btn-sm btn-primary" data-action="backup" data-id="${escapeHtml(task.id)}">备份</button>
            <button class="btn btn-sm" data-action="toggle" data-id="${escapeHtml(task.id)}" data-enabled="${task.enabled}">${task.enabled ? "禁用" : "启用"}</button>
            <a class="btn btn-sm" href="/tasks/${encodeURIComponent(task.id)}/edit" data-link>编辑</a>
            <button class="btn btn-sm btn-danger" data-action="delete" data-id="${escapeHtml(task.id)}">删除</button>
          </div>
        </td>
      </tr>`;
    })
    .join("");
  container.innerHTML = `<table class="data">
    <thead><tr><th>任务</th><th>状态</th><th>仓库</th><th>计划</th><th>上次结果</th><th>操作</th></tr></thead>
    <tbody>${rows}</tbody></table>`;
  if (more) {
    more.innerHTML =
      tasks.length < total
        ? `<button class="btn btn-sm" data-action="more">加载更多（${tasks.length}/${total}）</button>`
        : "";
  }
}

async function load(root, more = false) {
  const alerts = $("#tasks-alerts", root);
  if (!more) {
    clearAlerts(alerts);
    items = [];
    loadedPage = 0;
  }
  try {
    const nextPage = loadedPage + 1;
    const { data, meta } = await api.getWithMeta(`/api/tasks?page=${nextPage}&page_size=${PAGE_SIZE}`);
    loadedPage = nextPage;
    items = items.concat(data);
    total = meta.total ?? items.length;
    render(root, items);
  } catch (error) {
    alertInto(alerts, "error", `加载失败：${error.message}`);
  }
}

export function initTasks(root) {
  $("#tasks-table", root).addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const id = button.dataset.id;
    const action = button.dataset.action;
    const alerts = $("#tasks-alerts", root);
    try {
      if (action === "backup") {
        await api.post(`/api/tasks/${encodeURIComponent(id)}/backup`);
        toast(`已提交备份任务：${id}`);
      } else if (action === "toggle") {
        const enabled = button.dataset.enabled !== "true";
        await api.patch(`/api/tasks/${encodeURIComponent(id)}/enabled`, { enabled });
        toast(enabled ? "任务已启用" : "任务已禁用");
        await load(root);
      } else if (action === "delete") {
        const confirmed = await confirmDialog({
          title: "删除任务",
          message: `仅删除配置文件与调度，仓库数据会保留。确认删除 ${id}？`,
          requireText: id,
          confirmLabel: "删除任务",
        });
        if (!confirmed) return;
        await api.del(`/api/tasks/${encodeURIComponent(id)}?confirm=${encodeURIComponent(id)}`);
        toast("任务已删除");
        await load(root);
      }
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  const more = $("#tasks-more", root);
  if (more) {
    more.addEventListener("click", (event) => {
      if (!event.target.closest('button[data-action="more"]')) return;
      load(root, true);
    });
  }

  const reloadButton = root.querySelector('[data-action="reload-config"]');
  if (reloadButton) {
    reloadButton.addEventListener("click", async () => {
      try {
        const result = await api.post("/api/system/reload");
        if (result.ok === false && result.errors?.length) {
          alertInto($("#tasks-alerts", root), "error", result.errors.join("；"));
        } else {
          toast("配置已热重载");
        }
        await load(root);
      } catch (error) {
        toast(error.message, "err");
      }
    });
  }

  load(root);
}
