export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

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

export function fmtTime(value) {
  if (!value) return "-";
  const text = String(value);
  if (text.includes("T")) {
    return text.replace("T", " ").replace(/(\+|Z).*$/, "").slice(0, 19);
  }
  return text.slice(0, 19);
}

export function statusChip(status) {
  const map = {
    success: ["chip-ok", "成功"],
    running: ["chip-info", "运行中"],
    queued: ["chip-warn", "排队中"],
    failed: ["chip-err", "失败"],
    partial: ["chip-warn", "部分失败"],
    interrupted: ["chip-err", "已中断"],
    canceled: ["chip-warn", "已取消"],
  };
  const [cls, label] = map[status] || ["", status || "未知"];
  return `<span class="chip ${cls}">${escapeHtml(label)}</span>`;
}

export function toast(message, kind = "ok") {
  const root = $("#toast-root") || document.body;
  const node = document.createElement("div");
  node.className = `toast ${kind === "err" ? "toast-err" : "toast-ok"}`;
  node.textContent = message;
  root.appendChild(node);
  setTimeout(() => node.remove(), 3800);
}

export function alertInto(container, level, message) {
  if (!container) return;
  const node = document.createElement("div");
  node.className = `alert alert-${level}`;
  node.textContent = message;
  container.appendChild(node);
}

export function clearAlerts(container) {
  if (container) container.innerHTML = "";
}

export function confirmDialog({ title, message, requireText = "", confirmLabel = "确认" }) {
  return new Promise((resolve) => {
    const root = $("#modal-root") || document.body;
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    mask.innerHTML = `
      <div class="modal">
        <div class="modal-head">${escapeHtml(title)}</div>
        <div class="modal-body">
          <p>${escapeHtml(message)}</p>
          ${requireText ? `<label class="field" style="margin-top:12px"><span>请输入 ${escapeHtml(requireText)} 确认</span><input class="input mono" data-role="confirm-text"></label>` : ""}
        </div>
        <div class="modal-foot">
          <button class="btn" data-role="cancel">取消</button>
          <button class="btn btn-danger" data-role="ok">${escapeHtml(confirmLabel)}</button>
        </div>
      </div>`;
    root.appendChild(mask);
    const input = mask.querySelector('[data-role="confirm-text"]');
    if (input) input.focus();
    const close = (result) => {
      mask.remove();
      resolve(result);
    };
    mask.querySelector('[data-role="cancel"]').addEventListener("click", () => close(false));
    mask.querySelector('[data-role="ok"]').addEventListener("click", () => {
      if (requireText && (!input || input.value.trim() !== requireText)) {
        if (input) input.classList.add("input-error");
        return;
      }
      close(true);
    });
    mask.addEventListener("click", (event) => {
      if (event.target === mask) close(false);
    });
  });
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

export function parseCron(cron) {
  const parts = String(cron || "").trim().split(/\s+/);
  if (parts.length !== 5) return { mode: "custom", hour: 3, minute: 0, weekday: 0, day: 1 };
  const [minute, hour, dom, month, dow] = parts;
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour)) {
    if (dom === "*" && month === "*" && dow === "*") {
      return { mode: "daily", hour: +hour, minute: +minute, weekday: 0, day: 1 };
    }
    if (dom === "*" && month === "*" && /^\d$/.test(dow)) {
      return { mode: "weekly", hour: +hour, minute: +minute, weekday: +dow % 7, day: 1 };
    }
    if (month === "*" && dow === "*" && /^\d+$/.test(dom)) {
      return { mode: "monthly", hour: +hour, minute: +minute, weekday: 0, day: +dom };
    }
  }
  return { mode: "custom", hour: 3, minute: 0, weekday: 0, day: 1 };
}

export function buildCron({ mode, hour, minute, weekday, day }) {
  if (mode === "daily") return `${minute} ${hour} * * *`;
  if (mode === "weekly") return `${minute} ${hour} * * ${weekday}`;
  if (mode === "monthly") return `${minute} ${hour} ${day} * *`;
  return "";
}

export function describeCron(cron) {
  const parsed = parseCron(cron);
  const clock = `${String(parsed.hour).padStart(2, "0")}:${String(parsed.minute).padStart(2, "0")}`;
  if (parsed.mode === "daily") return `每天 ${clock}`;
  if (parsed.mode === "weekly") return `每${["周日", "周一", "周二", "周三", "周四", "周五", "周六"][parsed.weekday]} ${clock}`;
  if (parsed.mode === "monthly") return `每月 ${parsed.day} 日 ${clock}`;
  return `自定义 cron：${cron}`;
}

export function readSched(container) {
  const mode = container.querySelector('[data-role="mode"]').value;
  if (mode === "custom") return container.querySelector('[data-role="cron"]').value.trim();
  const time = (container.querySelector('[data-role="time"]').value || "03:00").split(":");
  return buildCron({
    mode,
    hour: Number(time[0] || 3),
    minute: Number(time[1] || 0),
    weekday: Number(container.querySelector('[data-role="weekday"]').value || 0),
    day: Number(container.querySelector('[data-role="day"]').value || 1),
  });
}

export function writeSched(container, cron) {
  const parsed = parseCron(cron);
  container.querySelector('[data-role="mode"]').value = parsed.mode;
  container.querySelector('[data-role="time"]').value =
    `${String(parsed.hour).padStart(2, "0")}:${String(parsed.minute).padStart(2, "0")}`;
  container.querySelector('[data-role="weekday"]').value = String(parsed.weekday);
  container.querySelector('[data-role="day"]').value = String(parsed.day);
  container.querySelector('[data-role="cron"]').value = parsed.mode === "custom" ? cron : "";
  syncSchedVisibility(container);
}

export function syncSchedVisibility(container) {
  const mode = container.querySelector('[data-role="mode"]').value;
  const weekday = container.querySelector('[data-role="weekday"]');
  const day = container.querySelector('[data-role="day"]');
  const time = container.querySelector('[data-role="time"]');
  const cron = container.querySelector('[data-role="cron"]');
  weekday.style.display = mode === "weekly" ? "" : "none";
  day.style.display = mode === "monthly" ? "" : "none";
  time.style.display = mode === "custom" ? "none" : "";
  cron.style.display = mode === "custom" ? "" : "none";
}

export function bindCronPreview(container, target, onChange) {
  const update = () => {
    syncSchedVisibility(container);
    const cron = readSched(container);
    if (target) target.textContent = cron ? describeCron(cron) : "请填写 cron 表达式";
    if (onChange) onChange(cron);
  };
  container.addEventListener("change", update);
  container.addEventListener("input", update);
  return update;
}
