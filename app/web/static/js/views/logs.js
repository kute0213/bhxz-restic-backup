import { api } from "../api.js";
import { $, alertInto, escapeHtml, localInputToIso, toast } from "../ui.js";

let page = 1;
const PAGE_SIZE = 100;

function levelChip(level) {
  const map = { ERROR: "chip-err", WARN: "chip-warn", INFO: "chip-info", DEBUG: "" };
  return `<span class="chip ${map[level] || ""}">${escapeHtml(level)}</span>`;
}

function currentFilters(root) {
  return {
    level: $("#log-level", root).value,
    task_id: $("#log-task", root).value || $("#log-task-manual", root).value.trim(),
    q: $("#log-keyword", root).value.trim(),
    from: localInputToIso($("#log-from", root).value),
    to: localInputToIso($("#log-to", root).value),
  };
}

function toQuery(filters, withPage = true) {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  if (withPage) {
    params.set("page", String(page));
    params.set("page_size", String(PAGE_SIZE));
  }
  return params.toString();
}

async function search(root) {
  const alerts = $("#logs-alerts", root);
  alerts.innerHTML = "";
  try {
    const filters = currentFilters(root);
    const response = await fetch(`/api/logs?${toQuery(filters)}`, { credentials: "same-origin" });
    const payload = await response.json();
    if (!payload.ok) throw new Error(payload.error?.message || "查询失败");
    const rows = payload.data || [];
    const total = payload.meta?.total ?? rows.length;
    $("#log-count", root).textContent = `共 ${total} 条`;
    $("#log-table", root).innerHTML = rows.length
      ? `<table class="data"><thead><tr><th>时间</th><th>级别</th><th>模块</th><th>任务</th><th>运行</th><th>事件</th><th>内容</th></tr></thead><tbody>${rows
          .map(
            (row) => `<tr>
              <td class="mono">${escapeHtml(row.ts)}</td>
              <td>${levelChip(row.level)}</td>
              <td class="mono">${escapeHtml(row.module)}</td>
              <td class="mono">${escapeHtml(row.task_id || "-")}</td>
              <td class="mono">${row.run_id ? `#${row.run_id}` : "-"}</td>
              <td class="mono">${escapeHtml(row.event)}</td>
              <td>${escapeHtml(row.message)}</td>
            </tr>`
          )
          .join("")}</tbody></table>`
      : '<p class="dim">没有匹配的日志</p>';

    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    $("#log-pager", root).innerHTML = `
      <button class="btn btn-sm" data-action="prev" ${page <= 1 ? "disabled" : ""}>上一页</button>
      <span class="dim">第 ${page} / ${pages} 页</span>
      <button class="btn btn-sm" data-action="next" ${page >= pages ? "disabled" : ""}>下一页</button>`;
  } catch (error) {
    alertInto(alerts, "error", error.message);
  }
}

export function initLogs(root) {
  page = 1;

  $("#log-pager", root).addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    page += button.dataset.action === "next" ? 1 : -1;
    if (page < 1) page = 1;
    search(root);
  });

  root.querySelector('[data-action="search"]').addEventListener("click", () => {
    page = 1;
    search(root);
  });

  root.querySelector('[data-action="reset"]').addEventListener("click", () => {
    $("#log-level", root).value = "";
    $("#log-task", root).value = "";
    $("#log-task-manual", root).value = "";
    $("#log-keyword", root).value = "";
    $("#log-from", root).value = "";
    $("#log-to", root).value = "";
    page = 1;
    search(root);
  });

  root.querySelector('[data-action="export"]').addEventListener("click", async () => {
    try {
      const filters = currentFilters(root);
      const result = await api.get(`/api/logs/export?${toQuery(filters, false)}`);
      window.open(result.url, "_blank");
      toast(`已导出 ${result.rows} 条日志`);
    } catch (error) {
      toast(error.message, "err");
    }
  });

  $("#log-keyword", root).addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      page = 1;
      search(root);
    }
  });

  (async () => {
    try {
      const tasks = await api.get("/api/tasks");
      $("#log-task", root).innerHTML =
        '<option value="">全部任务</option>' +
        tasks.map((task) => `<option value="${escapeHtml(task.id)}">${escapeHtml(task.id)}</option>`).join("");
    } catch (error) {
      /* 任务下拉失败不影响日志查询 */
    }
    search(root);
  })();
}
