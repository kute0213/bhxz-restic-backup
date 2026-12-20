/** 展示格式化：字节、时长、时间、转义与本地时间输入转换。 */

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function fmtBytes(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "-";
  let size = Number(value);
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let index = 0;
  while (Math.abs(size) >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return index === 0 ? `${Math.round(size)} B` : `${size.toFixed(1)} ${units[index]}`;
}

export function fmtDuration(ms) {
  if (ms === null || ms === undefined) return "-";
  const seconds = Math.floor(Number(ms) / 1000);
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分 ${seconds % 60} 秒`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

/** 统一时间显示：`2026-12-20T20:00:00+08:00` → `2026-12-20 20:00:00`。 */
export function fmtTime(value) {
  if (!value) return "-";
  const text = String(value).trim();
  if (!text) return "-";
  const normalized = text.replace("T", " ");
  const match = normalized.match(/^(\d{4}-\d{2}-\d{2})[ ](\d{2}:\d{2}(?::\d{2})?)/);
  if (match) return `${match[1]} ${match[2].length === 5 ? `${match[2]}:00` : match[2]}`;
  return normalized.slice(0, 19);
}

export function localInputToIso(value) {
  if (!value) return "";
  const offset = -new Date().getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const abs = Math.abs(offset);
  const hh = String(Math.floor(abs / 60)).padStart(2, "0");
  const mm = String(abs % 60).padStart(2, "0");
  const normalized = value.length === 16 ? `${value}:00` : value;
  return `${normalized}${sign}${hh}:${mm}`;
}
