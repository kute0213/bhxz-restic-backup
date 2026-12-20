/** 日志展示模块：级别元数据、行渲染与统计条。 */

import { escapeHtml, fmtTime } from "./format.js";

export const LEVELS = ["DEBUG", "INFO", "WARN", "ERROR"];

const LEVEL_CHIP = {
  DEBUG: "",
  INFO: "chip-info",
  WARN: "chip-warn",
  ERROR: "chip-err",
};

export function levelChip(level) {
  const key = String(level || "").toUpperCase();
  return `<span class="chip ${LEVEL_CHIP[key] ?? ""}">${escapeHtml(key || "-")}</span>`;
}

export function renderFacets(facets = {}) {
  return LEVELS.map(
    (level) =>
      `<span class="chip ${LEVEL_CHIP[level]}">${level} ${Number(facets[level] || 0)}</span>`
  ).join("");
}

export function renderRows(rows) {
  if (!rows.length) return '<p class="dim">没有匹配的日志</p>';
  const body = rows
    .map(
      (row) => `<tr>
        <td class="mono">${escapeHtml(fmtTime(row.ts))}</td>
        <td>${levelChip(row.level)}</td>
        <td class="mono">${escapeHtml(row.module || "-")}</td>
        <td class="mono">${escapeHtml(row.task_id || "-")}</td>
        <td class="mono">${row.run_id ? `#${row.run_id}` : "-"}</td>
        <td class="mono">${escapeHtml(row.event || "-")}</td>
        <td>${escapeHtml(row.message || "")}</td>
      </tr>`
    )
    .join("");
  return `<table class="data"><thead><tr><th>时间</th><th>级别</th><th>模块</th><th>任务</th><th>运行</th><th>事件</th><th>内容</th></tr></thead><tbody>${body}</tbody></table>`;
}
