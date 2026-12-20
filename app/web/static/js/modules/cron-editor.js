/** 统一 cron 可视化编辑器弹窗：面板内所有 cron 输入都通过它编辑。 */

import { $ } from "./dom.js";
import { describeCron } from "./cron.js";
import { escapeHtml } from "./format.js";

const MODES = [
  ["daily", "每天多个时间"],
  ["hourly", "每 N 小时"],
  ["minutes", "每 N 分钟"],
  ["weekly", "每周"],
  ["monthly", "每月"],
  ["custom", "自定义"],
];

const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

const pad = (value) => String(value).padStart(2, "0");

/** 从 cron 反推编辑器状态，便于打开时回显。 */
export function cronToState(expr) {
  const text = String(expr || "").trim();
  const parts = text.split(/\s+/);
  const fallback = { mode: "custom", cron: text, times: ["03:00"], hours: 6, minute: 0, minutes: 30, weekday: 0, day: 1 };
  if (parts.length !== 5) return fallback;
  const [minute, hour, dom, month, dow] = parts;
  if (/^\*\/\d+$/.test(minute) && hour === "*" && dom === "*" && month === "*" && dow === "*") {
    return { ...fallback, mode: "minutes", minutes: Number(minute.slice(2)) || 30 };
  }
  if (/^\d+$/.test(minute) && /^\*\/\d+$/.test(hour) && dom === "*" && month === "*" && dow === "*") {
    return { ...fallback, mode: "hourly", minute: Number(minute), hours: Number(hour.slice(2)) || 6 };
  }
  if (/^[\d,]+$/.test(minute) && /^[\d,]+$/.test(hour) && dom === "*" && month === "*" && dow === "*") {
    const minutes = minute.split(",");
    const hours = hour.split(",");
    if (new Set(minutes).size === 1) {
      return {
        ...fallback,
        mode: "daily",
        times: hours.map((item) => `${pad(item)}:${pad(minutes[0])}`),
      };
    }
  }
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && dom === "*" && month === "*" && /^\d$/.test(dow)) {
    return { ...fallback, mode: "weekly", minute: Number(minute), hours: Number(hour), weekday: Number(dow) % 7 };
  }
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && /^\d+$/.test(dom) && month === "*" && dow === "*") {
    return { ...fallback, mode: "monthly", minute: Number(minute), hours: Number(hour), day: Number(dom) };
  }
  return fallback;
}

/** 把编辑器状态编译成 cron；非法时返回 {error} 或 {cron}。 */
export function stateToCron(state) {
  const time = (item) => {
    const [hour, minute] = String(item).split(":");
    const h = Number(hour);
    const m = Number(minute);
    if (!Number.isInteger(h) || !Number.isInteger(m) || h < 0 || h > 23 || m < 0 || m > 59) {
      return null;
    }
    return [h, m];
  };
  if (state.mode === "custom") {
    const cron = String(state.cron || "").trim().replace(/\s+/g, " ");
    if (cron.split(" ").length !== 5) return { error: "cron 必须是 5 段：分 时 日 月 周" };
    return { cron };
  }
  if (state.mode === "daily") {
    const times = (state.times || []).map(time);
    if (!times.length || times.some((item) => item === null)) return { error: "请至少填写一个有效时间" };
    const minutes = new Set(times.map((item) => item[1]));
    if (minutes.size > 1) return { error: "多个时间的分钟必须一致（如需不同分钟请拆成多条计划）" };
    const hours = [...new Set(times.map((item) => item[0]))].sort((a, b) => a - b);
    return { cron: `${[...minutes][0]} ${hours.join(",")} * * *` };
  }
  if (state.mode === "hourly") {
    const step = Number(state.hours);
    const minute = Number(state.minute);
    if (!Number.isInteger(step) || step < 1 || step > 23) return { error: "小时间隔需在 1~23 之间" };
    if (!Number.isInteger(minute) || minute < 0 || minute > 59) return { error: "分钟需在 0~59 之间" };
    return { cron: `${minute} */${step} * * *` };
  }
  if (state.mode === "minutes") {
    const step = Number(state.minutes);
    if (!Number.isInteger(step) || step < 5 || step > 59) return { error: "分钟间隔需在 5~59 之间（最小 5 分钟）" };
    return { cron: `*/${step} * * * *` };
  }
  if (state.mode === "weekly") {
    const unit = time(`${pad(state.hours)}:${pad(state.minute)}`);
    if (!unit) return { error: "时间不合法" };
    return { cron: `${unit[1]} ${unit[0]} * * ${Number(state.weekday) % 7}` };
  }
  if (state.mode === "monthly") {
    const unit = time(`${pad(state.hours)}:${pad(state.minute)}`);
    const day = Number(state.day);
    if (!unit) return { error: "时间不合法" };
    if (!Number.isInteger(day) || day < 1 || day > 28) return { error: "日期需在 1~28 之间（避免月末缺失）" };
    return { cron: `${unit[1]} ${unit[0]} ${day} * *` };
  }
  return { error: "未知模式" };
}

export function openCronEditor({ value = "", title = "cron 可视化编辑", onSave } = {}) {
  const state = cronToState(value);
  const root = $("#modal-root") || document.body;
  const mask = document.createElement("div");
  mask.className = "modal-mask";
  mask.innerHTML = `
    <div class="modal modal-wide">
      <div class="modal-head">${escapeHtml(title)}</div>
      <div class="modal-body">
        <div class="seg" data-role="modes">
          ${MODES.map(
            ([key, label]) =>
              `<button type="button" class="seg-btn ${state.mode === key ? "is-active" : ""}" data-mode="${key}">${label}</button>`
          ).join("")}
        </div>
        <div class="cron-fields" data-role="fields"></div>
        <div class="cron-preview">
          <span class="dim">生成的 cron：</span><code class="mono" data-role="cron"></code>
          <div class="dim" data-role="desc"></div>
          <div class="form-error" data-role="error"></div>
        </div>
      </div>
      <div class="modal-foot">
        <button class="btn" type="button" data-role="cancel">取消</button>
        <button class="btn btn-primary" type="button" data-role="ok">确定</button>
      </div>
    </div>`;
  root.appendChild(mask);

  const fields = mask.querySelector('[data-role="fields"]');
  const cronNode = mask.querySelector('[data-role="cron"]');
  const descNode = mask.querySelector('[data-role="desc"]');
  const errorNode = mask.querySelector('[data-role="error"]');

  function timeRows() {
    return (state.times || [])
      .map(
        (item, index) => `<div class="cron-time-row">
          <input class="input mono" type="time" data-role="time" data-index="${index}" value="${escapeHtml(item)}">
          <button class="btn btn-sm" type="button" data-action="del-time" data-index="${index}">删除</button>
        </div>`
      )
      .join("");
  }

  function renderFields() {
    if (state.mode === "daily") {
      fields.innerHTML = `<div class="cron-time-list">${timeRows()}</div>
        <button class="btn btn-sm" type="button" data-action="add-time">+ 添加时间</button>
        <p class="dim">多个时间需使用相同分钟，例如 03:00、15:00。</p>`;
    } else if (state.mode === "hourly") {
      fields.innerHTML = `<div class="field-row">
        <label class="field"><span>每 N 小时</span><input class="input" type="number" min="1" max="23" data-role="hours" value="${state.hours}"></label>
        <label class="field"><span>第几分钟</span><input class="input" type="number" min="0" max="59" data-role="minute" value="${state.minute}"></label>
      </div>`;
    } else if (state.mode === "minutes") {
      fields.innerHTML = `<div class="field-row">
        <label class="field"><span>每 N 分钟</span><input class="input" type="number" min="5" max="59" data-role="minutes" value="${state.minutes}"></label>
      </div>`;
    } else if (state.mode === "weekly") {
      fields.innerHTML = `<div class="field-row">
        <label class="field"><span>星期</span><select class="input" data-role="weekday">${WEEKDAYS.map(
          (label, index) => `<option value="${index}" ${index === state.weekday ? "selected" : ""}>${label}</option>`
        ).join("")}</select></label>
        <label class="field"><span>小时</span><input class="input" type="number" min="0" max="23" data-role="hours" value="${state.hours}"></label>
        <label class="field"><span>分钟</span><input class="input" type="number" min="0" max="59" data-role="minute" value="${state.minute}"></label>
      </div>`;
    } else if (state.mode === "monthly") {
      fields.innerHTML = `<div class="field-row">
        <label class="field"><span>每月第几天（1~28）</span><input class="input" type="number" min="1" max="28" data-role="day" value="${state.day}"></label>
        <label class="field"><span>小时</span><input class="input" type="number" min="0" max="23" data-role="hours" value="${state.hours}"></label>
        <label class="field"><span>分钟</span><input class="input" type="number" min="0" max="59" data-role="minute" value="${state.minute}"></label>
      </div>`;
    } else {
      fields.innerHTML = `<label class="field"><span>cron 表达式（分 时 日 月 周）</span>
        <input class="input mono" data-role="cron-input" value="${escapeHtml(state.cron || "")}" placeholder="0 3 * * *"></label>`;
    }
    refresh();
  }

  function readFields() {
    fields.querySelectorAll("input, select").forEach((node) => {
      const role = node.dataset.role;
      if (!role || node.dataset.index !== undefined) return;
      if (role === "hours" || role === "minute" || role === "minutes" || role === "day") {
        state[role] = Number(node.value);
      } else if (role === "weekday") {
        state.weekday = Number(node.value);
      } else if (role === "cron-input") {
        state.cron = node.value;
      }
    });
    fields.querySelectorAll('[data-role="time"]').forEach((node) => {
      state.times[Number(node.dataset.index)] = node.value;
    });
  }

  function refresh() {
    readFields();
    const result = stateToCron(state);
    errorNode.textContent = result.error || "";
    cronNode.textContent = result.cron || "-";
    descNode.textContent = result.cron ? describeCron(result.cron) : "";
    mask.querySelector('[data-role="ok"]').disabled = Boolean(result.error);
    return result;
  }

  mask.querySelector('[data-role="modes"]').addEventListener("click", (event) => {
    const button = event.target.closest("button[data-mode]");
    if (!button) return;
    readFields();
    state.mode = button.dataset.mode;
    mask.querySelectorAll(".seg-btn").forEach((node) => node.classList.toggle("is-active", node === button));
    renderFields();
  });

  fields.addEventListener("input", refresh);
  fields.addEventListener("change", refresh);
  fields.addEventListener("click", (event) => {
    if (event.target.closest('[data-action="add-time"]')) {
      readFields();
      state.times.push(state.times[0] || "03:00");
      renderFields();
    }
    const del = event.target.closest('[data-action="del-time"]');
    if (del) {
      readFields();
      if (state.times.length > 1) state.times.splice(Number(del.dataset.index), 1);
      renderFields();
    }
  });

  const close = (result) => {
    mask.remove();
    if (result && typeof onSave === "function") onSave(result);
  };
  mask.querySelector('[data-role="cancel"]').addEventListener("click", () => close(null));
  mask.addEventListener("click", (event) => {
    if (event.target === mask) close(null);
  });
  mask.querySelector('[data-role="ok"]').addEventListener("click", () => {
    const result = refresh();
    if (!result.error) close(result.cron);
  });

  renderFields();
  return { close: () => close(null) };
}
