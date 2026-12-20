/** 日志页：SSE 实时推送 + 滚动到顶部向上分段加载 + 级别/任务/时间过滤。 */

import { api } from "../api.js";
import { $, alertInto, clearAlerts, localInputToIso, toast } from "../ui.js";
import { renderFacets, renderLine, renderLines } from "../modules/logs.js";

const PAGE_SIZE = 100;
const MAX_LINES = 3000;
const TOP_THRESHOLD = 24;

let source = null;
let firstTs = null;
let hasOlder = true;
let loadingOlder = false;

function collectFilters(root) {
  return {
    level: $("#log-level", root).value,
    task_id: ($("#log-task", root).value || $("#log-task-manual", root).value || "").trim(),
    run_id: $("#log-run", root).value.trim(),
    q: $("#log-keyword", root).value.trim(),
    from: localInputToIso($("#log-from", root).value),
    to: localInputToIso($("#log-to", root).value),
  };
}

function queryString(root) {
  const params = new URLSearchParams();
  Object.entries(collectFilters(root)).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  return params.toString();
}

function setState(root, text, cls = "") {
  const chip = $("#log-state", root);
  if (!chip) return;
  chip.textContent = text;
  chip.className = `chip ${cls}`.trim();
}

function nearBottom(node) {
  return node.scrollHeight - node.scrollTop - node.clientHeight < 48;
}

function scrollToBottom(node) {
  node.scrollTop = node.scrollHeight;
}

function trimLines(list) {
  while (list.childElementCount > MAX_LINES) {
    list.removeChild(list.firstElementChild);
  }
}

export function initLogs(root) {
  const list = $("#log-list", root);
  const scroll = $("#log-scroll", root);
  const alerts = $("#logs-alerts", root);
  const live = $("#log-live", root);

  function close() {
    if (source) {
      source.close();
      source = null;
    }
  }

  function connect() {
    close();
    clearAlerts(alerts);
    firstTs = null;
    hasOlder = true;
    loadingOlder = false;
    if (live && !live.checked) {
      setState(root, "已暂停");
      return;
    }
    const query = queryString(root);
    setState(root, "连接中");
    list.innerHTML = '<p class="dim">正在连接日志流…</p>';
    source = new EventSource(`/api/logs/stream${query ? `?${query}` : ""}`);

    source.addEventListener("open", () => setState(root, "实时", "chip-ok"));

    source.addEventListener("backlog", (event) => {
      try {
        const payload = JSON.parse(event.data);
        const rows = payload.rows || [];
        firstTs = rows.length ? rows[0].ts : null;
        hasOlder = rows.length >= PAGE_SIZE;
        list.innerHTML = rows.length ? renderLines(rows) : '<p class="dim">暂无匹配日志，等待新日志…</p>';
        trimLines(list);
        $("#log-count", root).textContent = `共 ${payload.total ?? rows.length} 条`;
        $("#log-facets", root).innerHTML = renderFacets(payload.facets || {});
        if (payload.db_error) alertInto(alerts, "warn", `日志库异常：${payload.db_error}`);
        setState(root, "实时", "chip-ok");
        scrollToBottom(scroll);
      } catch (error) {
        alertInto(alerts, "error", `日志首帧解析失败：${error.message}`);
      }
    });

    source.addEventListener("log", (event) => {
      try {
        const row = JSON.parse(event.data);
        if (!list.querySelector(".log-line")) list.innerHTML = "";
        list.insertAdjacentHTML("beforeend", renderLine(row));
        trimLines(list);
        if (nearBottom(scroll)) scrollToBottom(scroll);
      } catch (error) {
        /* 单条日志解析失败不影响后续推送 */
      }
    });

    source.onerror = () => setState(root, "重连中", "chip-warn");
  }

  async function loadOlder() {
    if (loadingOlder || !hasOlder || !firstTs) return;
    loadingOlder = true;
    const previousHeight = scroll.scrollHeight;
    const previousTop = scroll.scrollTop;
    try {
      const query = queryString(root);
      const { data, meta } = await api.getWithMeta(
        `/api/logs/older?before=${encodeURIComponent(firstTs)}&page_size=${PAGE_SIZE}${query ? `&${query}` : ""}`
      );
      const rows = (data || []).slice().reverse();
      if (!rows.length) {
        hasOlder = false;
        return;
      }
      firstTs = rows[0].ts;
      hasOlder = Boolean(meta.has_more);
      list.insertAdjacentHTML("afterbegin", renderLines(rows));
      trimLines(list);
      scroll.scrollTop = previousTop + (scroll.scrollHeight - previousHeight);
    } catch (error) {
      hasOlder = false;
      alertInto(alerts, "error", `加载更早日志失败：${error.message}`);
    } finally {
      loadingOlder = false;
    }
  }

  scroll.addEventListener("scroll", () => {
    if (scroll.scrollTop <= TOP_THRESHOLD) loadOlder();
  });

  root.querySelector('[data-action="search"]').addEventListener("click", connect);
  root.querySelector('[data-action="refresh"]').addEventListener("click", connect);
  root.querySelector('[data-action="clear"]').addEventListener("click", () => {
    list.innerHTML = "";
    firstTs = null;
    hasOlder = false;
  });
  root.querySelector('[data-action="reset"]').addEventListener("click", () => {
    ["#log-level", "#log-task", "#log-task-manual", "#log-run", "#log-keyword", "#log-from", "#log-to"].forEach(
      (selector) => {
        const node = $(selector, root);
        if (node) node.value = "";
      }
    );
    connect();
  });
  root.querySelector('[data-action="export"]').addEventListener("click", async () => {
    try {
      const query = queryString(root);
      const result = await api.get(`/api/logs/export${query ? `?${query}` : ""}`);
      window.open(result.url, "_blank");
      toast(`已导出 ${result.rows} 条日志`);
    } catch (error) {
      toast(error.message, "err");
    }
  });

  if (live) {
    live.addEventListener("change", connect);
  }
  $("#log-keyword", root).addEventListener("keydown", (event) => {
    if (event.key === "Enter") connect();
  });
  $("#log-level", root).addEventListener("change", connect);
  $("#log-task", root).addEventListener("change", connect);

  (async () => {
    try {
      const tasks = await api.get("/api/tasks");
      $("#log-task", root).innerHTML =
        '<option value="">全部任务</option>' +
        tasks.map((task) => `<option value="${task.id}">${task.id}</option>`).join("");
    } catch (error) {
      /* 任务下拉失败不影响日志流 */
    }
    connect();
  })();

  return () => close();
}
