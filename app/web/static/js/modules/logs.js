/** 日志展示模块：级别元数据、单行渲染与统计条。 */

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

/** 控制台单行：时间 · 级别 · 模块 · 任务/运行 · 事件 · 内容。 */
export function renderLine(row) {
  const level = String(row.level || "").toUpperCase();
  const run = row.run_id ? `#${row.run_id}` : "";
  return `<div class="log-line log-${escapeHtml(level.toLowerCase() || "info")}">
    <span class="log-ts">${escapeHtml(fmtTime(row.ts))}</span>
    <span class="log-level">${escapeHtml(level || "-")}</span>
    <span class="log-module">${escapeHtml(row.module || "-")}</span>
    <span class="log-task">${escapeHtml(row.task_id || "-")}${run}</span>
    <span class="log-event">${escapeHtml(row.event || "-")}</span>
    <span class="log-msg">${escapeHtml(row.message || "")}</span>
  </div>`;
}

export function renderLines(rows) {
  return rows.map(renderLine).join("");
}
