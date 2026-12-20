/** 日志页：查询、级别统计、分页、自动刷新与导出。 */

import { api } from "../api.js";
import { $, alertInto, clearAlerts, localInputToIso, toast } from "../ui.js";
import { renderFacets, renderRows } from "../modules/logs.js";

const PAGE_SIZE = 100;
const AUTO_REFRESH_MS = 3000;

let page = 1;
let autoTimer = null;

function filters(root) {
  return {
    level: $("#log-level", root).value,
    task_id: ($("#log-task", root).value || $("#log-task-manual", root).value || "").trim(),
    run_id: $("#log-run", root).value.trim(),
    q: $("#log-keyword", root).value.trim(),
    from: localInputToIso($("#log-from", root).value),
    to: localInputToIso($("#log-to", root).value),
  };
}

function queryString(root, withPage = true) {
  const params = new URLSearchParams();
  Object.entries(filters(root)).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  if (withPage) {
    params.set("page", String(page));
    params.set("page_size", String(PAGE_SIZE));
  }
  return params.toString();
}

async function search(root, { silent = false } = {}) {
  const alerts = $("#logs-alerts", root);
  if (!silent) clearAlerts(alerts);
  try {
    const { data: rows, meta } = await api.getWithMeta(`/api/logs?${queryString(root)}`);
    const total = meta.total ?? rows.length;
    $("#log-count", root).textContent = `共 ${total} 条`;
    $("#log-facets", root).innerHTML = renderFacets(meta.facets);
    $("#log-table", root).innerHTML = renderRows(rows);
    if (meta.db_error) {
      alertInto(alerts, "warn", `日志库异常：${meta.db_error}`);
    }
    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    if (page > pages) page = pages;
    $("#log-pager", root).innerHTML = `
      <button class="btn btn-sm" data-action="prev" ${page <= 1 ? "disabled" : ""}>上一页</button>
      <span class="dim">第 ${page} / ${pages} 页</span>
      <button class="btn btn-sm" data-action="next" ${page >= pages ? "disabled" : ""}>下一页</button>`;
  } catch (error) {
    if (!silent) alertInto(alerts, "error", error.message);
  }
}

function stopAutoRefresh() {
  if (autoTimer) clearInterval(autoTimer);
  autoTimer = null;
}

export function initLogs(root) {
  page = 1;
  const auto = $("#log-auto", root);

  function syncAutoRefresh() {
    stopAutoRefresh();
    if (auto && auto.checked) {
      autoTimer = setInterval(() => search(root, { silent: true }), AUTO_REFRESH_MS);
    }
  }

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

  root.querySelector('[data-action="refresh"]').addEventListener("click", () => search(root));

  root.querySelector('[data-action="reset"]').addEventListener("click", () => {
    ["#log-level", "#log-task", "#log-task-manual", "#log-run", "#log-keyword", "#log-from", "#log-to"].forEach(
      (selector) => {
        const node = $(selector, root);
        if (node) node.value = "";
      }
    );
    page = 1;
    search(root);
  });

  root.querySelector('[data-action="export"]').addEventListener("click", async () => {
    try {
      const result = await api.get(`/api/logs/export?${queryString(root, false)}`);
      window.open(result.url, "_blank");
      toast(`已导出 ${result.rows} 条日志`);
    } catch (error) {
      toast(error.message, "err");
    }
  });

  if (auto) auto.addEventListener("change", syncAutoRefresh);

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
        tasks.map((task) => `<option value="${task.id}">${task.id}</option>`).join("");
    } catch (error) {
      /* 任务下拉失败不影响日志查询 */
    }
    await search(root);
    syncAutoRefresh();
  })();

  return () => stopAutoRefresh();
}
