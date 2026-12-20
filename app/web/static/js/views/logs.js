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
  const read = (selector) => $(selector, root);
  return {
    level: read("#log-level")?.value || "",
    task_id: (read("#log-task")?.value || read("#log-task-manual")?.value || "").trim(),
    run_id: (read("#log-run")?.value || "").trim(),
    q: (read("#log-keyword")?.value || "").trim(),
    from: localInputToIso(read("#log-from")?.value || ""),
    to: localInputToIso(read("#log-to")?.value || ""),
  };
}

function queryString(root) {
  const params = new URLSearchParams();
  Object.entries(collectFilters(root)).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  return params.toString();
}

export function initLogs(root) {
  const list = $("#log-list", root);
  const scroll = $("#log-scroll", root);
  const alerts = $("#logs-alerts", root);
  const live = $("#log-live", root);
  if (!list || !scroll || !alerts) {
    const container = $("#view") || root;
    container.insertAdjacentHTML(
      "afterbegin",
      '<div class="alert alert-error">日志页模板与脚本版本不一致，请强制刷新浏览器（Ctrl+F5）后重试。</div>'
    );
    return () => {};
  }

  const on = (selector, handler) => {
    const node = root.querySelector(selector);
    if (node) node.addEventListener("click", handler);
    return node;
  };

  function setState(text, cls = "") {
    const chip = $("#log-state", root);
    if (!chip) return;
    chip.textContent = text;
    chip.className = `chip ${cls}`.trim();
  }

  const nearBottom = (node) => node.scrollHeight - node.scrollTop - node.clientHeight < 48;
  const scrollToBottom = (node) => {
    node.scrollTop = node.scrollHeight;
  };

  function trimLines() {
    while (list.childElementCount > MAX_LINES) {
      list.removeChild(list.firstElementChild);
    }
  }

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
      setState("已暂停");
      return;
    }
    const query = queryString(root);
    setState("连接中");
    list.innerHTML = '<p class="dim">正在连接日志流…</p>';
    source = new EventSource(`/api/logs/stream${query ? `?${query}` : ""}`);

    source.addEventListener("open", () => setState("实时", "chip-ok"));

    source.addEventListener("backlog", (event) => {
      try {
        const payload = JSON.parse(event.data);
        const rows = payload.rows || [];
        firstTs = rows.length ? rows[0].ts : null;
        hasOlder = rows.length >= PAGE_SIZE;
        list.innerHTML = rows.length ? renderLines(rows) : '<p class="dim">暂无匹配日志，等待新日志…</p>';
        trimLines();
        const count = $("#log-count", root);
        if (count) count.textContent = `共 ${payload.total ?? rows.length} 条`;
        const facets = $("#log-facets", root);
        if (facets) facets.innerHTML = renderFacets(payload.facets || {});
        if (payload.db_error) alertInto(alerts, "warn", `日志库异常：${payload.db_error}`);
        setState("实时", "chip-ok");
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
        trimLines();
        if (nearBottom(scroll)) scrollToBottom(scroll);
      } catch (error) {
        /* 单条日志解析失败不影响后续推送 */
      }
    });

    source.onerror = () => setState("重连中", "chip-warn");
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
      trimLines();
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

  on('[data-action="search"]', connect);
  on('[data-action="refresh"]', connect);
  on('[data-action="clear"]', () => {
    list.innerHTML = "";
    firstTs = null;
    hasOlder = false;
  });
  on('[data-action="reset"]', () => {
    ["#log-level", "#log-task", "#log-task-manual", "#log-run", "#log-keyword", "#log-from", "#log-to"].forEach(
      (selector) => {
        const node = $(selector, root);
        if (node) node.value = "";
      }
    );
    connect();
  });
  on('[data-action="export"]', async () => {
    try {
      const query = queryString(root);
      const result = await api.get(`/api/logs/export${query ? `?${query}` : ""}`);
      window.open(result.url, "_blank");
      toast(`已导出 ${result.rows} 条日志`);
    } catch (error) {
      toast(error.message, "err");
    }
  });

  if (live) live.addEventListener("change", connect);
  $("#log-keyword", root)?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") connect();
  });
  $("#log-level", root)?.addEventListener("change", connect);
  $("#log-task", root)?.addEventListener("change", connect);

  (async () => {
    const params = new URLSearchParams(location.search);
    const preset = {
      "#log-task": params.get("task_id") || "",
      "#log-run": params.get("run_id") || "",
      "#log-level": params.get("level") || "",
      "#log-keyword": params.get("q") || "",
    };
    Object.entries(preset).forEach(([selector, value]) => {
      const node = $(selector, root);
      if (node && value) node.value = value;
    });
    try {
      const tasks = await api.get("/api/tasks");
      const select = $("#log-task", root);
      if (select) {
        select.innerHTML =
          '<option value="">全部任务</option>' +
          tasks.map((task) => `<option value="${task.id}">${task.id}</option>`).join("");
        if (preset["#log-task"]) select.value = preset["#log-task"];
      }
    } catch (error) {
      /* 任务下拉失败不影响日志流 */
    }
    connect();
  })();

  return () => close();
}
