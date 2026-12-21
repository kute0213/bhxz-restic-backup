import { api } from "../api.js";
import { $, alertInto, clearAlerts, confirmDialog, fmtBytes, fmtTime, toast } from "../ui.js";

const splitEmails = (value) =>
  String(value || "")
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean);

export function initSettings(root) {
  const alerts = $("#settings-alerts", root);
  const setValue = (selector, value) => {
    const node = $(selector, root);
    if (node) node.value = value ?? "";
  };

  async function load() {
    clearAlerts(alerts);
    try {
      const data = await api.get("/api/settings");
      const smtp = data.smtp || {};
      setValue("#smtp-host", smtp.host);
      setValue("#smtp-port", smtp.port || 465);
      setValue("#smtp-security", smtp.security || "ssl");
      setValue("#smtp-username", smtp.username);
      setValue("#smtp-password", "");
      setValue("#smtp-from-addr", smtp.from_addr);
      setValue("#smtp-from-name", smtp.from_name || "备份系统");

      const alertsCfg = data.alerts || {};
      $("#alert-enabled", root).checked = alertsCfg.enabled !== false;
      setValue("#alert-recipients", (alertsCfg.recipients || []).join("\n"));
      setValue("#alert-level", alertsCfg.min_level || "error");
      $("#alert-on-success", root).checked = !!alertsCfg.on_success;
      setValue("#alert-cooldown", alertsCfg.cooldown_minutes ?? 30);

      const storage = data.storage || {};
      setValue("#storage-root", storage.backup_root);
      $("#storage-summary", root).textContent = `当前：${storage.backup_root}　剩余 ${fmtBytes(
        storage.free_bytes
      )} / ${fmtBytes(storage.total_bytes)}　默认位置任务 ${storage.task_count_default} 个，自定义 ${storage.task_count_custom} 个`;

      const system = data.system || {};
      setValue("#sys-hostname", system.hostname);
      setValue("#sys-base-url", system.base_url || `http://${location.host}`);
      setValue("#sys-concurrency", system.max_concurrent_tasks ?? 2);
      setValue("#sys-vss-concurrency", system.vss_max_concurrent_tasks ?? 1);
      setValue("#sys-queue-timeout", system.queue_timeout_minutes ?? 15);
      setValue("#sys-read-mode", system.default_read_mode || "vss");
      $("#admin-updated", root).textContent = data.admin?.password_updated_at
        ? `上次修改：${fmtTime(data.admin.password_updated_at)}`
        : "尚未修改过初始密码";

      const info = await api.get("/api/system/info");
      $("#sys-info", root).textContent = JSON.stringify(
        {
          restic: info.restic,
          is_admin: info.is_admin,
          platform: info.platform,
          python: info.python,
          data_dir: info.data_dir,
          scheduler: info.scheduler,
        },
        null,
        2
      );
    } catch (error) {
      alertInto(alerts, "error", `加载设置失败：${error.message}`);
    }
  }

  root.querySelector('[data-action="storage-preview"]').addEventListener("click", async () => {
    try {
      const result = await api.put("/api/settings/storage", {
        backup_root: $("#storage-root", root).value.trim(),
        apply_mode: $("#storage-mode", root).value,
        dry_run: true,
      });
      const box = $("#storage-preview", root);
      box.hidden = false;
      box.textContent = JSON.stringify(result, null, 2);
      if (result.blocking_errors?.length) {
        alertInto(alerts, "error", result.blocking_errors.join("；"));
      }
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  root.querySelector('[data-action="storage-save"]').addEventListener("click", async () => {
    const mode = $("#storage-mode", root).value;
    const confirmed = await confirmDialog({
      title: "修改统一备份位置",
      message:
        mode === "follow"
          ? "现有默认位置任务的仓库会被移动到新目录，迁移期间不要执行备份。确认继续？"
          : "现有默认位置任务会固定到当前路径，新位置只影响之后新建的任务。确认继续？",
      confirmLabel: "确认修改",
    });
    if (!confirmed) return;
    try {
      const result = await api.put("/api/settings/storage", {
        backup_root: $("#storage-root", root).value.trim(),
        apply_mode: mode,
        dry_run: false,
      });
      toast(`备份位置已更新：${result.new_root}`);
      await load();
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  root.querySelector('[data-action="change-password"]').addEventListener("click", async () => {
    const oldPassword = $("#pwd-old", root).value;
    const newPassword = $("#pwd-new", root).value;
    const confirmPassword = $("#pwd-confirm", root).value;
    if (newPassword !== confirmPassword) {
      alertInto(alerts, "error", "两次输入的新密码不一致");
      return;
    }
    try {
      await api.post("/api/auth/password", { old_password: oldPassword, new_password: newPassword });
      toast("密码已修改，请重新登录");
      setTimeout(() => location.replace("/login"), 800);
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  root.querySelector('[data-action="save-smtp"]').addEventListener("click", async () => {
    try {
      const payload = {
        smtp: {
          host: $("#smtp-host", root).value.trim(),
          port: Number($("#smtp-port", root).value || 465),
          security: $("#smtp-security", root).value,
          username: $("#smtp-username", root).value.trim(),
          from_addr: $("#smtp-from-addr", root).value.trim(),
          from_name: $("#smtp-from-name", root).value.trim(),
        },
      };
      const password = $("#smtp-password", root).value;
      if (password) payload.smtp.password = password;
      await api.put("/api/settings", payload);
      toast("邮件设置已保存");
      await load();
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  root.querySelector('[data-action="test-mail"]').addEventListener("click", async () => {
    try {
      const to = splitEmails($("#alert-recipients", root).value);
      const result = await api.post("/api/settings/mail/test", { to });
      toast(`测试邮件已发送至 ${(result.to || []).join(", ")}`);
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  root.querySelector('[data-action="save-alerts"]').addEventListener("click", async () => {
    try {
      await api.put("/api/settings", {
        alerts: {
          enabled: $("#alert-enabled", root).checked,
          recipients: splitEmails($("#alert-recipients", root).value),
          min_level: $("#alert-level", root).value,
          on_success: $("#alert-on-success", root).checked,
          cooldown_minutes: Number($("#alert-cooldown", root).value || 30),
        },
      });
      toast("告警设置已保存");
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  root.querySelector('[data-action="save-system"]').addEventListener("click", async () => {
    try {
      await api.put("/api/settings", {
        system: {
          hostname: $("#sys-hostname", root).value.trim(),
          base_url: $("#sys-base-url", root).value.trim(),
          max_concurrent_tasks: Number($("#sys-concurrency", root).value || 2),
          vss_max_concurrent_tasks: Number($("#sys-vss-concurrency", root).value || 1),
          queue_timeout_minutes: Number($("#sys-queue-timeout", root).value || 15),
          default_read_mode: $("#sys-read-mode", root).value,
        },
      });
      toast("系统设置已保存");
    } catch (error) {
      alertInto(alerts, "error", error.message);
    }
  });

  load();
}

