/** 计划表达式：cron 与界面控件互转、可读描述。
 *
 * 支持模式：
 *   daily       每天 HH:MM                 → `M H * * *`
 *   daily_times 每天多个时间（03:00,15:00）→ `M H1,H2 * * *`
 *   hourly      每 N 小时（第 M 分）        → `M *\/N * * *`
 *   minutely    每 N 分钟                  → `*\/N * * * *`
 *   weekly      每周 星期X HH:MM            → `M H * * D`
 *   monthly     每月 D 日 HH:MM             → `M H D * *`
 *   custom      自定义 cron
 */

const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

const pad = (value) => String(value).padStart(2, "0");

function isNumber(value) {
  return /^\d+$/.test(String(value || ""));
}

function isStep(value) {
  return /^\*\/\d+$/.test(String(value || ""));
}

export function parseTimes(text) {
  return String(text || "")
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => {
      const match = item.match(/^(\d{1,2}):(\d{1,2})$/);
      if (!match) return null;
      const hour = Number(match[1]);
      const minute = Number(match[2]);
      if (hour > 23 || minute > 59) return null;
      return { hour, minute };
    })
    .filter(Boolean);
}

export function parseCron(cron) {
  const fallback = { mode: "custom", hour: 3, minute: 0, weekday: 0, day: 1, times: [], interval: 1 };
  const parts = String(cron || "").trim().split(/\s+/);
  if (parts.length !== 5) return fallback;
  const [minute, hour, dom, month, dow] = parts;
  const plainDay = dom === "*" && month === "*" && dow === "*";

  // 每 N 分钟：*/N * * * * 或 * * * * *
  if ((minute === "*" || isStep(minute)) && hour === "*" && plainDay) {
    const interval = minute === "*" ? 1 : Number(minute.slice(2));
    return { mode: "minutely", hour: 0, minute: 0, weekday: 0, day: 1, times: [], interval };
  }

  // 每 N 小时：M */N * * * 或 M * * * *
  if (isNumber(minute) && (hour === "*" || isStep(hour)) && plainDay) {
    const interval = hour === "*" ? 1 : Number(hour.slice(2));
    return { mode: "hourly", hour: 0, minute: Number(minute), weekday: 0, day: 1, times: [], interval };
  }

  // 每天多个时间：M H1,H2,... * * *
  if (isNumber(minute) && /^\d+(,\d+)+$/.test(hour) && plainDay) {
    const minutes = Number(minute);
    const times = hour
      .split(",")
      .map((item) => Number(item))
      .filter((item) => item <= 23)
      .sort((left, right) => left - right)
      .map((item) => ({ hour: item, minute: minutes }));
    return { mode: "daily_times", hour: times[0]?.hour ?? 3, minute: minutes, weekday: 0, day: 1, times, interval: 1 };
  }

  if (isNumber(minute) && isNumber(hour)) {
    if (plainDay) {
      return { mode: "daily", hour: +hour, minute: +minute, weekday: 0, day: 1, times: [], interval: 1 };
    }
    if (dom === "*" && month === "*" && /^\d$/.test(dow)) {
      return { mode: "weekly", hour: +hour, minute: +minute, weekday: +dow % 7, day: 1, times: [], interval: 1 };
    }
    if (month === "*" && dow === "*" && isNumber(dom)) {
      return { mode: "monthly", hour: +hour, minute: +minute, weekday: 0, day: +dom, times: [], interval: 1 };
    }
  }
  return fallback;
}

export function buildCron({ mode, hour, minute, weekday, day, times, interval }) {
  if (mode === "daily") return `${minute} ${hour} * * *`;
  if (mode === "weekly") return `${minute} ${hour} * * ${weekday}`;
  if (mode === "monthly") return `${minute} ${hour} ${day} * *`;
  if (mode === "hourly") return `${minute} */${Math.max(1, Number(interval) || 1)} * * *`;
  if (mode === "minutely") return `*/${Math.max(1, Number(interval) || 1)} * * * *`;
  if (mode === "daily_times") {
    const list = (times || []).filter(Boolean);
    if (!list.length) return "";
    const minutes = list[0].minute;
    const hours = [...new Set(list.map((item) => item.hour))].sort((left, right) => left - right);
    if (hours.length === 1) return `${minutes} ${hours[0]} * * *`;
    return `${minutes} ${hours.join(",")} * * *`;
  }
  return "";
}

export function describeCron(cron) {
  const parsed = parseCron(cron);
  const clock = `${pad(parsed.hour)}:${pad(parsed.minute)}`;
  if (parsed.mode === "daily") return `每天 ${clock}`;
  if (parsed.mode === "daily_times") {
    const times = (parsed.times || []).map((item) => `${pad(item.hour)}:${pad(item.minute)}`).join("、");
    return `每天 ${times || clock}`;
  }
  if (parsed.mode === "hourly") return `每 ${parsed.interval} 小时（第 ${pad(parsed.minute)} 分）`;
  if (parsed.mode === "minutely") return `每 ${parsed.interval} 分钟`;
  if (parsed.mode === "weekly") return `每${WEEKDAYS[parsed.weekday]} ${clock}`;
  if (parsed.mode === "monthly") return `每月 ${parsed.day} 日 ${clock}`;
  return `自定义 cron：${cron || "未填写"}`;
}

function role(container, name) {
  return container.querySelector(`[data-role="${name}"]`);
}

export function readSched(container) {
  const modeEl = role(container, "mode");
  const mode = modeEl ? modeEl.value : "custom";
  if (mode === "custom") {
    const cronEl = role(container, "cron");
    return (cronEl?.value || "").trim();
  }
  const timeEl = role(container, "time");
  const time = (timeEl?.value || "03:00").split(":");
  const common = {
    mode,
    hour: Number(time[0] || 3),
    minute: Number(time[1] || 0),
    weekday: Number(role(container, "weekday")?.value || 0),
    day: Number(role(container, "day")?.value || 1),
  };
  if (mode === "daily_times") {
    const parsed = parseTimes(role(container, "times")?.value || "");
    return buildCron({ ...common, times: parsed });
  }
  if (mode === "hourly" || mode === "minutely") {
    return buildCron({ ...common, interval: Number(role(container, "interval")?.value || 1) });
  }
  return buildCron(common);
}

export function syncSchedVisibility(container) {
  const modeEl = role(container, "mode");
  const mode = modeEl ? modeEl.value : "custom";
  const visibility = {
    weekday: mode === "weekly",
    day: mode === "monthly",
    time: mode === "daily" || mode === "weekly" || mode === "monthly",
    times: mode === "daily_times",
    interval: mode === "hourly" || mode === "minutely",
    cron: mode === "custom",
  };
  Object.entries(visibility).forEach(([name, visible]) => {
    const element = role(container, name);
    if (element) element.style.display = visible ? "" : "none";
  });
}

export function writeSched(container, cron) {
  const parsed = parseCron(cron);
  const modeEl = role(container, "mode");
  if (modeEl) modeEl.value = parsed.mode;
  const timeEl = role(container, "time");
  if (timeEl) timeEl.value = `${pad(parsed.hour)}:${pad(parsed.minute)}`;
  const weekdayEl = role(container, "weekday");
  if (weekdayEl) weekdayEl.value = String(parsed.weekday);
  const dayEl = role(container, "day");
  if (dayEl) dayEl.value = String(parsed.day);
  const timesEl = role(container, "times");
  if (timesEl) {
    timesEl.value = (parsed.times || []).map((item) => `${pad(item.hour)}:${pad(item.minute)}`).join(",");
  }
  const intervalEl = role(container, "interval");
  if (intervalEl) intervalEl.value = String(parsed.interval || 1);
  const cronEl = role(container, "cron");
  if (cronEl) cronEl.value = parsed.mode === "custom" ? cron : "";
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
