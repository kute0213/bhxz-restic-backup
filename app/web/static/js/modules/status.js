/** 运行状态展示：状态胶囊与文案映射。 */

import { escapeHtml } from "./format.js";

const STATUS_MAP = {
  success: ["chip-ok", "成功"],
  running: ["chip-info", "运行中"],
  queued: ["chip-warn", "排队中"],
  failed: ["chip-err", "失败"],
  partial: ["chip-warn", "部分失败"],
  interrupted: ["chip-err", "已中断"],
  canceled: ["chip-warn", "已取消"],
};

export function statusChip(status) {
  const [cls, label] = STATUS_MAP[status] || ["", status || "未知"];
  return `<span class="chip ${cls}">${escapeHtml(label)}</span>`;
}
