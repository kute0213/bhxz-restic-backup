import { api } from "../api.js";
import { $, alertInto, clearAlerts, escapeHtml, fmtDuration, fmtTime, statusChip, toast } from "../ui.js";

function render(root, items) {
  $("#verify-count", root).textContent = `${items.length} 个任务`;
  const container = $("#verify-table", root);
  if (!items.length) {
    container.innerHTML = '<p class="dim">还没有任务</p>';
    return;
  }
  container.innerHTML = `<table class="data">
    <thead><tr><th>任务</th><th>仓库</th><th>最近 check</th><th>最近恢复演练</th><th>计划</th><th>操作</th></tr></thead>
    <tbody>${items
      .map((item) => {
        const check = item.check;
        const restore = item.restore_test;
        return `<tr>
          <td><strong>${escapeHtml(item.name)}</strong><div class="dim mono">${escapeHtml(item.task_id)}</div></td>
          <td class="mono dim">${escapeHtml(item.repository)}</td>
          <td>${check ? `${statusChip(check.status)}<div class="dim mono">${fmtTime(check.started_at)} · ${fmtDuration(check.duration_ms)}</div>` : '<span class="dim">未执行</span>'}
            ${check?.error_message ? `<div class="dim">${escapeHtml(check.error_message.slice(0, 60))}</div>` : ""}</td>
          <td>${restore ? `${statusChip(restore.status)}<div class="dim mono">${fmtTime(restore.started_at)}</div>` : '<span class="dim">未执行</span>'}
            ${restore?.error_message ? `<div class="dim">${escapeHtml(restore.error_message.slice(0, 60))}</div>` : ""}</td>
          <td class="mono dim">check ${escapeHtml(item.check_cron || "-")}<br>${item.restore_test_enabled ? `演练 ${escapeHtml(item.restore_test_cron || "-")}` : "演练未启用"}</td>
          <td>
            <div class="actions">
              <button class="btn btn-sm btn-primary" data-action="check" data-id="${escapeHtml(item.task_id)}">校验</button>
              <button class="btn btn-sm" data-action="restore-test" data-id="${escapeHtml(item.task_id)}">恢复演练</button>
            </div>
          </td>
        </tr>`;
      })
      .join("")}</tbody></table>`;
}

async function load(root) {
  const alerts = $("#verify-alerts", root);
  try {
    const items = await api.get("/api/verify/summary");
    render(root, items);
  } catch (error) {
    alertInto(alerts, "error", `加载失败：${error.message}`);
  }
}

export function initVerify(root) {
  const alerts = $("#verify-alerts", root);

  $("#verify-table", root).addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const id = button.dataset.id;
    clearAlerts(alerts);
    try {
      if (button.dataset.action === "check") {
        await api.post(`/api/tasks/${encodeURIComponent(id)}/check`);
        toast(`已提交校验：${id}`);
      } else {
        await api.post(`/api/tasks/${encodeURIComponent(id)}/restore-test`);
        toast(`已提交恢复演练：${id}`);
      }
      setTimeout(() => load(root), 2500);
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  root.querySelector('[data-action="refresh"]').addEventListener("click", () => load(root));
  load(root);
}
