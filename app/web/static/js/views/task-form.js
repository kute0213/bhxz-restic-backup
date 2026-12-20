import { api } from "../api.js";
import {
  $,
  alertInto,
  bindCronPreview,
  clearAlerts,
  readSched,
  toast,
  writeSched,
} from "../ui.js";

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

export function initTaskForm(root, params = {}) {
  const taskId = params.taskId || null;
  const form = $("#task-form", root);
  const alerts = $("#form-alerts", root);
  const schedEls = {
    schedule: form.querySelector('[data-sched="schedule"]'),
    full: form.querySelector('[data-sched="full"]'),
    verify: form.querySelector('[data-sched="verify"]'),
    restoretest: form.querySelector('[data-sched="restoretest"]'),
  };
  let backupRoot = "";
  let timezone = "Asia/Shanghai";

  Object.values(schedEls).forEach((element) => {
    if (element) bindCronPreview(element, null);
  });

  const repoMode = () => (form.querySelector('input[name="repo-mode"]:checked') || {}).value || "default";

  function updateRepoHint() {
    const id = $("#f-id", root).value.trim() || "<任务ID>";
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

  function fill(task) {
    $("#f-id", root).value = task.id;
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
    $("#f-backup-mode", root).value = backup.mode || "incremental";
    $("#f-compression", root).value = backup.compression || "auto";
    $("#f-read-concurrency", root).value = backup.read_concurrency ?? 0;
    $("#f-exclude-larger", root).value = backup.exclude_larger || "";
    $("#f-exclude-if-present", root).value = (backup.exclude_if_present || []).join("\n");
    $("#f-one-file-system", root).checked = !!backup.one_file_system;
    $("#f-exclude-caches", root).checked = !!backup.exclude_caches;
    $("#f-skip-if-unchanged", root).checked = !!backup.skip_if_unchanged;

    writeSched(schedEls.schedule, task.schedule?.cron || "0 3 * * *");
    $("#f-full-enabled", root).checked = !!task.full_backup?.enabled;
    writeSched(schedEls.full, task.full_backup?.cron || "0 4 * * 0");

    $("#f-keep-last", root).value = task.retention?.keep_last ?? 0;
    $("#f-keep-hourly", root).value = task.retention?.keep_hourly ?? 0;
    $("#f-keep-daily", root).value = task.retention?.keep_daily ?? 7;
    $("#f-keep-weekly", root).value = task.retention?.keep_weekly ?? 4;
    $("#f-keep-monthly", root).value = task.retention?.keep_monthly ?? 6;
    $("#f-keep-yearly", root).value = task.retention?.keep_yearly ?? 0;
    $("#f-keep-within", root).value = task.retention?.keep_within || "";
    $("#f-keep-tag-full", root).checked = task.retention?.keep_tag_full ?? true;
    $("#f-auto-prune", root).checked = task.retention?.auto_prune ?? true;

    $("#f-check-enabled", root).checked = task.verify?.check_enabled ?? true;
    writeSched(schedEls.verify, task.verify?.check_cron || "0 5 * * 6");
    writeSched(schedEls.restoretest, task.verify?.restore_test_cron || "0 6 1 * *");
    $("#f-restore-test-enabled", root).checked = !!task.verify?.restore_test_cron_enabled;
    $("#f-subset", root).value = task.verify?.read_data_subset || "";
    $("#f-verify-paths", root).value = (task.verify?.verify_paths || []).join("\n");

    $("#f-notify-enabled", root).checked = task.notify?.enabled ?? true;
    $("#f-notify-level", root).value = task.notify?.min_level || "error";
    $("#f-notify-success", root).checked = !!task.notify?.on_success;
    $("#f-notify-extra", root).value = (task.notify?.extra_recipients || []).join(", ");

    $("#form-title", root).textContent = `编辑任务 · ${task.name}`;
    timezone = task.schedule?.timezone || timezone;
    updateRepoHint();
  }

  function collect() {
    const id = $("#f-id", root).value.trim();
    const custom = repoMode() === "custom";
    return {
      id,
      name: $("#f-name", root).value.trim(),
      description: $("#f-description", root).value.trim(),
      enabled: $("#f-enabled", root).checked,
      repository: custom ? $("#f-repository", root).value.trim() : null,
      password_file: null,
      source_paths: lines($("#f-sources", root).value),
      exclude_patterns: lines($("#f-excludes", root).value),
      tags: commas($("#f-tags", root).value),
      host: $("#f-host", root).value.trim() || null,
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
      schedule: { cron: readSched(schedEls.schedule), timezone },
      full_backup: { enabled: $("#f-full-enabled", root).checked, cron: readSched(schedEls.full) },
      retention: {
        keep_last: Number($("#f-keep-last", root).value || 0),
        keep_hourly: Number($("#f-keep-hourly", root).value || 0),
        keep_daily: Number($("#f-keep-daily", root).value || 0),
        keep_weekly: Number($("#f-keep-weekly", root).value || 0),
        keep_monthly: Number($("#f-keep-monthly", root).value || 0),
        keep_yearly: Number($("#f-keep-yearly", root).value || 0),
        keep_within: $("#f-keep-within", root).value.trim() || null,
        keep_tag_full: $("#f-keep-tag-full", root).checked,
        auto_prune: $("#f-auto-prune", root).checked,
      },
      verify: {
        check_enabled: $("#f-check-enabled", root).checked,
        check_cron: readSched(schedEls.verify),
        restore_test_cron: readSched(schedEls.restoretest),
        restore_test_cron_enabled: $("#f-restore-test-enabled", root).checked,
        read_data_subset: $("#f-subset", root).value.trim() || null,
        verify_paths: lines($("#f-verify-paths", root).value),
      },
      notify: {
        enabled: $("#f-notify-enabled", root).checked,
        min_level: $("#f-notify-level", root).value,
        on_success: $("#f-notify-success", root).checked,
        extra_recipients: commas($("#f-notify-extra", root).value),
      },
    };
  }

  async function submit(validateOnly) {
    clearAlerts(alerts);
    const payload = collect();
    if (!payload.id) {
      alertInto(alerts, "error", "任务 ID 不能为空");
      return;
    }
    if (!payload.source_paths.length) {
      alertInto(alerts, "error", "至少填写一个源目录");
      return;
    }
    try {
      if (validateOnly) {
        const result = await api.post("/api/tasks/validate", payload);
        alertInto(alerts, "ok", `校验通过，实际仓库：${result.repository_effective}`);
        return;
      }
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
        writeSched(schedEls.schedule, "0 3 * * *");
        writeSched(schedEls.full, "0 4 * * 0");
        writeSched(schedEls.verify, "0 5 * * 6");
        writeSched(schedEls.restoretest, "0 6 1 * *");
      }
    } catch (error) {
      alertInto(alerts, "error", `初始化失败：${error.message}`);
    }
  })();
}
