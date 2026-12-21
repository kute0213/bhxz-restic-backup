import { api } from "../api.js";
import { $, alertInto, clearAlerts, describeCron, escapeHtml, toast } from "../ui.js";
import { openCronEditor } from "../modules/cron-editor.js";

const lines = (value) =>
  String(value || "")
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean);

const commas = (value) =>
  String(value || "")
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean);

const CRON_PRESETS = [
  ["", "自定义"],
  ["0 3 * * *", "每天 03:00"],
  ["0 3,15 * * *", "每天 03:00、15:00"],
  ["0 */6 * * *", "每 6 小时"],
  ["*/30 * * * *", "每 30 分钟"],
  ["0 4 * * 0", "每周日 04:00"],
  ["0 6 1 * *", "每月 1 日 06:00"],
];

const ACTIONS = [
  ["backup", "备份（按任务模式）"],
  ["check", "仓库校验"],
  ["restore_test", "恢复演练"],
  ["forget", "保留清理"],
];

function options(items, selected) {
  return items
    .map(([value, label]) => `<option value="${value}" ${value === selected ? "selected" : ""}>${label}</option>`)
    .join("");
}

function planRow(plan = {}) {
  const action = plan.action || "backup";
  return `<div class="plan-row" data-plan-id="${escapeHtml(plan.id || "")}">
    <div class="plan-grid">
      <label class="field">
        <span>名称</span>
        <input class="input" data-role="name" placeholder="每日增量" value="${escapeHtml(plan.name || "")}">
      </label>
      <label class="field">
        <span>动作</span>
        <select class="input" data-role="action">${options(ACTIONS, action)}</select>
      </label>
      <label class="field field-grow">
        <span>cron（分 时 日 月 周）</span>
        <input class="input mono" data-role="cron" placeholder="0 3 * * *" value="${escapeHtml(plan.cron || "")}">
      </label>
      <div class="field">
        <span>可视化</span>
        <button class="btn btn-sm" type="button" data-action="cron-editor">编辑</button>
      </div>
      <label class="field">
        <span>快速预设</span>
        <select class="input" data-role="preset">${options(CRON_PRESETS, "")}</select>
      </label>
      <label class="field" data-role="subset-field">
        <span>抽样读校验</span>
        <input class="input mono" data-role="subset" placeholder="5%" value="${escapeHtml(plan.read_data_subset || "")}">
      </label>
      <label class="check" data-role="enabled-field">
        <input type="checkbox" data-role="enabled" ${plan.enabled === false ? "" : "checked"}>
        <span>启用</span>
      </label>
      <label class="check" data-role="prune-field">
        <input type="checkbox" data-role="prune" ${plan.prune === false ? "" : "checked"}>
        <span>执行 prune</span>
      </label>
      <button class="btn btn-sm btn-danger" type="button" data-action="remove-schedule">删除</button>
    </div>
    <label class="field" data-role="paths-field">
      <span>演练关键文件（每行一个，可空）</span>
      <textarea class="input mono" rows="2" data-role="paths" placeholder="D:/inetpub/wwwroot/web.config">${escapeHtml(
        (plan.verify_paths || []).join("\n")
      )}</textarea>
    </label>
    <p class="dim mono" data-role="desc"></p>
  </div>`;
}

function ruleRow(rule = {}) {
  const cronText = (rule.schedules || []).map((item) => (typeof item === "string" ? item : item.cron)).join("\n");
  return `<div class="rule-row" data-rule-id="${escapeHtml(rule.id || "")}">
    <div class="rule-head">
      <label class="field">
        <span>策略名称</span>
        <input class="input" data-role="name" placeholder="每日保留" value="${escapeHtml(rule.name || "")}">
      </label>
      <label class="check">
        <input type="checkbox" data-role="enabled" ${rule.enabled === false ? "" : "checked"}>
        <span>启用</span>
      </label>
      <label class="check">
        <input type="checkbox" data-role="run_after_backup" ${rule.run_after_backup === false ? "" : "checked"}>
        <span>备份成功后自动执行</span>
      </label>
      <button class="btn btn-sm btn-danger" type="button" data-action="remove-rule">删除</button>
    </div>
    <div class="rule-keep">
      <label class="field"><span>最近 N 个</span><input class="input" type="number" min="0" max="3650" data-role="keep_last" value="${rule.keep_last ?? 0}"></label>
      <label class="field"><span>每小时</span><input class="input" type="number" min="0" max="8760" data-role="keep_hourly" value="${rule.keep_hourly ?? 0}"></label>
      <label class="field"><span>每日</span><input class="input" type="number" min="0" max="3650" data-role="keep_daily" value="${rule.keep_daily ?? 7}"></label>
      <label class="field"><span>每周</span><input class="input" type="number" min="0" max="3650" data-role="keep_weekly" value="${rule.keep_weekly ?? 4}"></label>
      <label class="field"><span>每月</span><input class="input" type="number" min="0" max="3650" data-role="keep_monthly" value="${rule.keep_monthly ?? 6}"></label>
      <label class="field"><span>每年</span><input class="input" type="number" min="0" max="100" data-role="keep_yearly" value="${rule.keep_yearly ?? 0}"></label>
      <label class="field"><span>时间窗口</span><input class="input mono" data-role="keep_within" placeholder="30d" value="${escapeHtml(rule.keep_within || "")}"></label>
    </div>
    <div class="rule-flags">
      <label class="check">
        <input type="checkbox" data-role="keep_tag_full" ${rule.keep_tag_full === false ? "" : "checked"}>
        <span>保留 full 基线（--keep-tag full）</span>
      </label>
      <label class="check">
        <input type="checkbox" data-role="auto_prune" ${rule.auto_prune === false ? "" : "checked"}>
        <span>forget 后自动 prune</span>
      </label>
    </div>
    <div class="field">
      <span>定时执行（每行一个 cron，留空 = 不单独定时）</span>
      <textarea class="input mono" rows="2" data-role="crons" placeholder="0 5 * * *">${escapeHtml(cronText)}</textarea>
      <button class="btn btn-sm" type="button" data-action="rule-cron-editor">可视化添加时间</button>
    </div>
    <p class="dim" data-role="desc"></p>
  </div>`;
}

export function initTaskForm(root, params = {}) {
  const taskId = params.taskId || null;
  const form = $("#task-form", root);
  const alerts = $("#form-alerts", root);
  const scheduleList = $("#schedule-list", root);
  const ruleList = $("#rule-list", root);
  let backupRoot = "";
  let timezone = "Asia/Shanghai";

  const repoMode = () => (form.querySelector('input[name="repo-mode"]:checked') || {}).value || "default";

  function updateRepoHint() {
    const id = $("#f-id", root).value.trim() || "<自动生成>";
    const custom = repoMode() === "custom";
    $("#f-repository", root).disabled = !custom;
    $("#repo-hint", root).textContent = custom
      ? "填写绝对路径；不能与源目录重叠，也不能与其他任务重复"
      : `将自动使用 ${backupRoot || "<统一备份位置>"}/${id}`;
  }

  form.querySelectorAll('input[name="repo-mode"]').forEach((radio) => {
    radio.addEventListener("change", updateRepoHint);
  });
  $("#f-id", root).addEventListener("input", updateRepoHint);
  $("#f-backup-mode", root).addEventListener("change", () => {
    scheduleList.querySelectorAll(".plan-row").forEach(updatePlanDesc);
  });

  function backupModeText() {
    return $("#f-backup-mode", root).value === "full" ? "全量" : "增量";
  }

  function syncPlan(row) {
    const action = row.querySelector('[data-role="action"]').value;
    const show = (name, visible) => {
      const node = row.querySelector(`[data-role="${name}-field"]`);
      if (node) node.style.display = visible ? "" : "none";
    };
    show("subset", action === "check");
    show("prune", action === "forget");
    show("paths", action === "restore_test");
    updatePlanDesc(row);
  }

  function updatePlanDesc(row) {
    const cron = row.querySelector('[data-role="cron"]').value.trim();
    const action = row.querySelector('[data-role="action"]').value;
    const modeHint = action === "backup" ? ` · 模式跟随任务：${backupModeText()}` : "";
    row.querySelector('[data-role="desc"]').textContent = cron
      ? describeCron(cron) + modeHint
      : "请填写 cron 表达式";
  }

  function syncRule(row) {
    const crons = lines(row.querySelector('[data-role="crons"]').value);
    const desc = row.querySelector('[data-role="desc"]');
    desc.textContent = crons.length
      ? crons.map((cron) => `${cron} · ${describeCron(cron)}`).join("　|　")
      : "不单独定时，仅在备份成功后执行";
  }

  function appendPlan(plan = {}) {
    scheduleList.insertAdjacentHTML("beforeend", planRow(plan));
    const row = scheduleList.lastElementChild;
    syncPlan(row);
    return row;
  }

  function appendRule(rule = {}) {
    ruleList.insertAdjacentHTML("beforeend", ruleRow(rule));
    const row = ruleList.lastElementChild;
    syncRule(row);
    return row;
  }

  function renderSchedules(schedules) {
    scheduleList.innerHTML = "";
    if (!schedules.length) {
      appendPlan({ name: "每日备份", action: "backup", cron: "0 3 * * *" });
      return;
    }
    schedules.forEach((plan) => appendPlan(plan));
  }

  function renderRules(rules) {
    ruleList.innerHTML = "";
    if (!rules.length) {
      appendRule({});
      return;
    }
    rules.forEach((rule) => appendRule(rule));
  }

  function fill(task) {
    $("#f-id", root).value = task.id;
    $("#f-id", root).readOnly = true;
    $("#f-name", root).value = task.name || "";
    $("#f-description", root).value = task.description || "";
    $("#f-enabled", root).checked = !!task.enabled;

    if (task.repository_mode === "custom") {
      $("#f-repo-custom", root).checked = true;
      $("#f-repository", root).value = task.repository || "";
    } else {
      $("#f-repo-default", root).checked = true;
      $("#f-repository", root).value = "";
    }
    $("#f-sources", root).value = (task.source_paths || []).join("\n");
    $("#f-excludes", root).value = (task.exclude_patterns || []).join("\n");
    $("#f-tags", root).value = (task.tags || []).join(", ");

    const backup = task.backup || {};
    $("#f-host", root).value = task.host || "";
    $("#f-queue-timeout", root).value = task.queue_timeout_minutes ?? "";
    $("#f-backup-mode", root).value = backup.mode || "incremental";
    $("#f-compression", root).value = backup.compression || "auto";
    $("#f-read-concurrency", root).value = backup.read_concurrency ?? 0;
    $("#f-exclude-larger", root).value = backup.exclude_larger || "";
    $("#f-exclude-if-present", root).value = (backup.exclude_if_present || []).join("\n");
    $("#f-one-file-system", root).checked = !!backup.one_file_system;
    $("#f-exclude-caches", root).checked = !!backup.exclude_caches;
    $("#f-skip-if-unchanged", root).checked = !!backup.skip_if_unchanged;

    renderSchedules(task.schedules || []);
    renderRules((task.retention || {}).rules || []);

    $("#form-title", root).textContent = `编辑任务 · ${task.name}`;
    timezone = task.schedules?.[0]?.timezone || timezone;
    updateRepoHint();
  }

  function collectSchedules() {
    return [...scheduleList.querySelectorAll(".plan-row")].map((row) => {
      const action = row.querySelector('[data-role="action"]').value;
      return {
        id: row.dataset.planId || undefined,
        name: row.querySelector('[data-role="name"]').value.trim(),
        enabled: row.querySelector('[data-role="enabled"]').checked,
        action,
        cron: row.querySelector('[data-role="cron"]').value.trim(),
        timezone,
        read_data_subset: row.querySelector('[data-role="subset"]').value.trim() || null,
        prune: row.querySelector('[data-role="prune"]').checked,
        verify_paths: lines(row.querySelector('[data-role="paths"]').value),
      };
    });
  }

  function collectRules() {
    return [...ruleList.querySelectorAll(".rule-row")].map((row) => {
      const value = (role) => row.querySelector(`[data-role="${role}"]`);
      return {
        id: row.dataset.ruleId || undefined,
        name: value("name").value.trim(),
        enabled: value("enabled").checked,
        run_after_backup: value("run_after_backup").checked,
        keep_last: Number(value("keep_last").value || 0),
        keep_hourly: Number(value("keep_hourly").value || 0),
        keep_daily: Number(value("keep_daily").value || 0),
        keep_weekly: Number(value("keep_weekly").value || 0),
        keep_monthly: Number(value("keep_monthly").value || 0),
        keep_yearly: Number(value("keep_yearly").value || 0),
        keep_within: value("keep_within").value.trim() || null,
        keep_tag_full: value("keep_tag_full").checked,
        auto_prune: value("auto_prune").checked,
        schedules: lines(value("crons").value).map((cron) => ({ cron, timezone })),
      };
    });
  }

  function collect() {
    const id = $("#f-id", root).value.trim();
    const custom = repoMode() === "custom";
    return {
      id: id || undefined,
      name: $("#f-name", root).value.trim(),
      description: $("#f-description", root).value.trim(),
      enabled: $("#f-enabled", root).checked,
      repository: custom ? $("#f-repository", root).value.trim() : null,
      password_file: null,
      source_paths: lines($("#f-sources", root).value),
      exclude_patterns: lines($("#f-excludes", root).value),
      tags: commas($("#f-tags", root).value),
      host: $("#f-host", root).value.trim() || null,
      queue_timeout_minutes: $("#f-queue-timeout", root).value.trim()
        ? Number($("#f-queue-timeout", root).value)
        : null,
      backup: {
        mode: $("#f-backup-mode", root).value,
        compression: $("#f-compression", root).value,
        read_concurrency: Number($("#f-read-concurrency", root).value || 0),
        exclude_larger: $("#f-exclude-larger", root).value.trim() || null,
        exclude_if_present: lines($("#f-exclude-if-present", root).value),
        one_file_system: $("#f-one-file-system", root).checked,
        exclude_caches: $("#f-exclude-caches", root).checked,
        skip_if_unchanged: $("#f-skip-if-unchanged", root).checked,
      },
      schedules: collectSchedules(),
      retention: { rules: collectRules() },
    };
  }

  async function submit(validateOnly) {
    clearAlerts(alerts);
    const payload = collect();
    if (!payload.name) {
      alertInto(alerts, "error", "任务名称不能为空");
      return;
    }
    if (!payload.source_paths.length) {
      alertInto(alerts, "error", "至少填写一个源目录");
      return;
    }
    if (validateOnly) {
      try {
        const result = await api.post("/api/tasks/validate", payload);
        alertInto(alerts, "ok", `校验通过，实际仓库：${result.repository_effective}`);
      } catch (error) {
        alertInto(alerts, "error", error.message);
      }
      return;
    }
    try {
      const saved = taskId
        ? await api.put(`/api/tasks/${encodeURIComponent(taskId)}`, payload)
        : await api.post("/api/tasks", payload);
      toast("任务已保存，配置已热重载");
      if (window.RB?.navigate) {
        window.RB.navigate(`/tasks/${encodeURIComponent(saved.id)}`);
      } else {
        location.href = `/tasks/${encodeURIComponent(saved.id)}`;
      }
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit(false);
  });

  root.querySelector('[data-action="validate"]').addEventListener("click", () => submit(true));
  root.querySelector('[data-action="add-schedule"]').addEventListener("click", () => {
    const row = appendPlan({ name: "新计划", action: "backup", cron: "0 3 * * *" });
    row.querySelector('[data-role="name"]').focus();
  });
  root.querySelector('[data-action="add-rule"]').addEventListener("click", () => {
    const row = appendRule({});
    row.querySelector('[data-role="name"]').focus();
  });

  scheduleList.addEventListener("change", (event) => {
    const row = event.target.closest(".plan-row");
    if (!row) return;
    if (event.target.matches('[data-role="preset"]')) {
      const value = event.target.value;
      if (value) row.querySelector('[data-role="cron"]').value = value;
      updatePlanDesc(row);
      return;
    }
    if (event.target.matches('[data-role="cron"]')) {
      updatePlanDesc(row);
      return;
    }
    if (event.target.matches('[data-role="action"]')) {
      syncPlan(row);
    }
  });
  scheduleList.addEventListener("input", (event) => {
    const row = event.target.closest(".plan-row");
    if (row && event.target.matches('[data-role="cron"]')) updatePlanDesc(row);
  });
  scheduleList.addEventListener("click", (event) => {
    const editorButton = event.target.closest('button[data-action="cron-editor"]');
    if (editorButton) {
      const row = editorButton.closest(".plan-row");
      const input = row.querySelector('[data-role="cron"]');
      openCronEditor({
        value: input.value,
        onSave: (cron) => {
          input.value = cron;
          updatePlanDesc(row);
        },
      });
      return;
    }
    const button = event.target.closest('button[data-action="remove-schedule"]');
    if (!button) return;
    const row = button.closest(".plan-row");
    if (row) row.remove();
  });

  ruleList.addEventListener("input", (event) => {
    const row = event.target.closest(".rule-row");
    if (row && event.target.matches('[data-role="crons"]')) syncRule(row);
  });
  ruleList.addEventListener("click", (event) => {
    const editorButton = event.target.closest('button[data-action="rule-cron-editor"]');
    if (editorButton) {
      const row = editorButton.closest(".rule-row");
      const area = row.querySelector('[data-role="crons"]');
      openCronEditor({
        value: lines(area.value)[0] || "",
        title: "为保留策略添加定时",
        onSave: (cron) => {
          const current = lines(area.value);
          if (!current.includes(cron)) current.push(cron);
          area.value = current.join("\n");
          syncRule(row);
        },
      });
      return;
    }
    const button = event.target.closest('button[data-action="remove-rule"]');
    if (!button) return;
    const row = button.closest(".rule-row");
    if (row) row.remove();
  });

  (async () => {
    try {
      const settings = await api.get("/api/settings");
      backupRoot = (settings.storage?.backup_root || "").replace(/[\\/]+$/, "");
      timezone = settings.system?.timezone || timezone;
      if (taskId) {
        const task = await api.get(`/api/tasks/${encodeURIComponent(taskId)}`);
        fill(task);
      } else {
        updateRepoHint();
        renderSchedules([]);
        renderRules([]);
      }
    } catch (error) {
      alertInto(alerts, "error", `初始化失败：${error.message}`);
    }
  })();
}
