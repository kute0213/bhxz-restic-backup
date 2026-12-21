import { api } from "./api.js";
import { $, fmtBytes } from "./ui.js";
import { registerView, start } from "./router.js";
import { subscribeRealtime } from "./modules/realtime.js";
import { initDashboard } from "./views/dashboard.js";
import { initTasks } from "./views/tasks.js";
import { initTaskForm } from "./views/task-form.js";
import { initTaskDetail } from "./views/task-detail.js";
import { initRunDetail } from "./views/run-detail.js";
import { initSnapshots } from "./views/snapshots.js";
import { initRestore } from "./views/restore.js";
import { initVerify } from "./views/verify.js";
import { initLogs } from "./views/logs.js";
import { initSettings } from "./views/settings.js";

registerView("dashboard", initDashboard);
registerView("tasks", initTasks);
registerView("task-form", initTaskForm);
registerView("task-detail", initTaskDetail);
registerView("run-detail", initRunDetail);
registerView("snapshots", initSnapshots);
registerView("restore", initRestore);
registerView("verify", initVerify);
registerView("logs", initLogs);
registerView("settings", initSettings);

document.addEventListener("click", async (event) => {
  const button = event.target.closest('[data-action="logout"]');
  if (!button) return;
  try {
    await api.post("/api/auth/logout");
  } catch (error) {
    /* 忽略注销异常，直接回到登录页 */
  }
  location.replace("/login");
});

function setChip(selector, text, kind = "") {
  const chip = $(selector);
  if (!chip) return;
  chip.className = `chip ${kind}`.trim();
  chip.textContent = text;
}

async function refreshStatus() {
  try {
    const [info, storage] = await Promise.all([api.get("/api/system/info"), api.get("/api/settings/storage")]);
    setChip("#chip-restic", info.restic?.ok ? `restic ${(info.restic.version || "").split(" ")[1] || "ok"}` : "restic 未就绪", info.restic?.ok ? "chip-ok" : "chip-err");
    setChip("#chip-admin", info.is_admin ? "管理员权限" : "无管理员权限", info.is_admin ? "chip-ok" : "chip-warn");
    setChip("#chip-running", `运行 ${info.running_count ?? 0}`, info.running_count ? "chip-info" : "");
    const percent = storage.total_bytes ? (storage.free_bytes / storage.total_bytes) * 100 : null;
    setChip(
      "#chip-disk",
      `备份盘 ${percent === null ? "-" : percent.toFixed(0) + "%"} · ${fmtBytes(storage.free_bytes)}`,
      percent !== null && percent < 10 ? "chip-err" : percent !== null && percent < 20 ? "chip-warn" : ""
    );
    if (info.config_errors?.length && info.config_errors.length) {
      setChip("#chip-restic", "配置有错误", "chip-err");
    }
  } catch (error) {
    /* 状态条失败不打扰用户 */
  }
}

function applyRealtime(frame) {
  const counts = frame.counts || {};
  setChip(
    "#chip-running",
    `运行 ${(counts.running || 0) + (counts.queued || 0)}`,
    (counts.running || counts.queued) ? "chip-info" : ""
  );
  const disks = frame.disks || [];
  const backup = disks.find((disk) => disk.key === "backup") || disks[0];
  if (backup && backup.total) {
    const freePercent = (backup.free / backup.total) * 100;
    setChip(
      "#chip-disk",
      `${backup.label} ${freePercent.toFixed(0)}% · ${fmtBytes(backup.free)}`,
      freePercent < 10 ? "chip-err" : freePercent < 20 ? "chip-warn" : ""
    );
  }
}

refreshStatus();
subscribeRealtime(applyRealtime);
start();
