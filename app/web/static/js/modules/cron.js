/** 计划表达式：cron 与界面控件互转、可读描述。 */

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
  if (parsed.mode === "weekly") {
    return `每${["周日", "周一", "周二", "周三", "周四", "周五", "周六"][parsed.weekday]} ${clock}`;
  }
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
