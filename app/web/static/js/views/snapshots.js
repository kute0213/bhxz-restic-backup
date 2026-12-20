import { api } from "../api.js";
import { $, alertInto, clearAlerts, escapeHtml, fmtBytes, fmtTime, toast } from "../ui.js";

async function fillTasks(select) {
  const tasks = await api.get("/api/tasks");
  select.innerHTML = tasks.map((task) => `<option value="${escapeHtml(task.id)}">${escapeHtml(task.name)}（${escapeHtml(task.id)}）</option>`).join("");
  return tasks;
}

function renderSnapshots(root, items) {
  const container = $("#snap-table", root);
  $("#snap-count", root).textContent = `${items.length} 个快照`;
  container.innerHTML = items.length
    ? `<table class="data"><thead><tr><th>时间</th><th>快照 ID</th><th>主机</th><th>标签</th><th>路径</th><th>操作</th></tr></thead><tbody>${items
        .map(
          (item) => `<tr>
            <td class="mono">${fmtTime(item.time)}</td>
            <td class="mono">${escapeHtml(item.short_id || item.id || "")}</td>
            <td class="mono">${escapeHtml(item.hostname || "-")}</td>
            <td>${(item.tags || []).map((tag) => `<span class="tag">${escapeHtml(tag)}</span>`).join("") || '<span class="dim">-</span>'}</td>
            <td class="mono dim">${(item.paths || []).map(escapeHtml).join("<br>")}</td>
            <td><button class="btn btn-sm" data-action="browse" data-id="${escapeHtml(item.id || "")}">浏览</button></td>
          </tr>`
        )
        .join("")}</tbody></table>`
    : '<p class="dim">该任务暂无快照</p>';
}

async function browse(root, taskId, snapshotId) {
  const container = $("#snap-tree", root);
  $("#snap-browse-title", root).textContent = `${taskId} · ${snapshotId.slice(0, 8)}`;
  container.innerHTML = '<p class="dim">读取中…</p>';
  try {
    const entries = await api.get(
      `/api/tasks/${encodeURIComponent(taskId)}/snapshots/${encodeURIComponent(snapshotId)}/ls`
    );
    const files = entries.filter((entry) => entry.type === "file");
    const dirs = entries.filter((entry) => entry.type === "dir");
    container.innerHTML = `<p class="dim">目录 ${dirs.length} 个，文件 ${files.length} 个（最多显示 500 条）</p>
      <table class="data"><thead><tr><th>类型</th><th>路径</th><th>大小</th><th>修改时间</th></tr></thead><tbody>${entries
        .slice(0, 500)
        .map(
          (entry) => `<tr>
            <td class="mono">${entry.type === "dir" ? "dir" : "file"}</td>
            <td class="mono">${escapeHtml(entry.path)}</td>
            <td class="num">${entry.type === "dir" ? "-" : fmtBytes(entry.size)}</td>
            <td class="mono dim">${fmtTime(entry.mtime)}</td>
          </tr>`
        )
        .join("")}</tbody></table>`;
  } catch (error) {
    container.innerHTML = `<div class="alert alert-error">${escapeHtml(error.message)}</div>`;
  }
}

export function initSnapshots(root) {
  const select = $("#snap-task", root);
  const alerts = $("#snap-alerts", root);
  let currentTask = "";

  async function loadList() {
    currentTask = select.value;
    if (!currentTask) return;
    clearAlerts(alerts);
    try {
      const items = await api.get(`/api/tasks/${encodeURIComponent(currentTask)}/snapshots`);
      renderSnapshots(root, items);
    } catch (error) {
      alertInto(alerts, "error", `加载失败：${error.message}`);
    }
  }

  select.addEventListener("change", loadList);

  root.querySelector('[data-action="refresh"]').addEventListener("click", async () => {
    if (!currentTask) return;
    try {
      const items = await api.post(`/api/tasks/${encodeURIComponent(currentTask)}/snapshots/refresh`);
      renderSnapshots(root, items);
      toast("已从仓库刷新快照");
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  $("#snap-table", root).addEventListener("click", (event) => {
    const button = event.target.closest('button[data-action="browse"]');
    if (!button) return;
    browse(root, currentTask, button.dataset.id);
  });

  (async () => {
    try {
      await fillTasks(select);
      await loadList();
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  })();
}
