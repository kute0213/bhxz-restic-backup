import { api } from "../api.js";
import { $, alertInto, clearAlerts, escapeHtml, fmtBytes, fmtDuration, fmtTime, statusChip, toast } from "../ui.js";
import { fmtEta, fmtSpeed, subscribeRealtime } from "../modules/realtime.js";

function statCard(label, value, hint) {
  return `<div class="stat">
    <span class="stat-label">${escapeHtml(label)}</span>
    <span class="stat-value">${escapeHtml(value)}</span>
    <span class="stat-hint">${escapeHtml(hint || "")}</span>
  </div>`;
}

function nextRunOf(task) {
  const runs = task.next_runs || {};
  const entries = Object.entries(runs).filter(([, value]) => value);
  if (!entries.length) return null;
  entries.sort((a, b) => String(a[1]).localeCompare(String(b[1])));
  return entries[0][1];
}

async function load(root, silent = false) {
  if (!root.isConnected) return;
  const alerts = $("#dash-alerts", root);
  if (!silent) clearAlerts(alerts);
  try {
    const [info, tasks, runs] = await Promise.all([
      api.get("/api/system/info"),
      api.get("/api/tasks"),
      api.get("/api/runs?page_size=8"),
    ]);

    if (info.config_errors && info.config_errors.length) {
      alertInto(alerts, "error", `配置存在错误，已保留旧配置：${info.config_errors.join("；")}`);
    }
    if (!info.restic?.ok) {
      alertInto(alerts, "error", `restic 不可用：${info.restic?.error || "未知原因"}`);
    }
    if (!info.is_admin) {
      alertInto(alerts, "warn", "当前进程没有管理员权限，Windows 下无法创建 VSS 快照，备份可能失败。");
    }

    const enabled = tasks.filter((task) => task.enabled);
    const nearest = enabled
      .map((task) => nextRunOf(task))
      .filter(Boolean)
      .sort((a, b) => String(a).localeCompare(String(b)))[0];

    $("#dash-stats", root).innerHTML = [
      statCard("任务总数", `${tasks.length}`, `启用 ${enabled.length} 个`),
      statCard("运行中", `${info.running_count ?? 0}`, "含排队中的运行"),
      statCard("近 24 小时失败", `${info.failed_24h ?? 0}`, "状态为 failed 的记录"),
      statCard("下次执行", nearest ? fmtTime(nearest) : "未排期", "按 cron 计算"),
    ].join("");

    const taskRows = tasks
      .map((task) => {
        const last = task.last_run;
        const next = nextRunOf(task);
        return `<tr>
          <td><a href="/tasks/${encodeURIComponent(task.id)}" data-link><strong>${escapeHtml(task.name)}</strong></a>
            <div class="dim mono">${escapeHtml(task.id)}</div></td>
          <td>${task.enabled ? '<span class="chip chip-ok">启用</span>' : '<span class="chip">已禁用</span>'}</td>
          <td>${task.repo_exists ? '<span class="chip chip-ok">就绪</span>' : '<span class="chip chip-warn">待初始化</span>'}</td>
          <td>${last ? statusChip(last.status) : '<span class="dim">尚未运行</span>'}</td>
          <td class="mono">${next ? fmtTime(next) : "-"}</td>
        </tr>`;
      })
      .join("");
    $("#dash-tasks", root).innerHTML = tasks.length
      ? `<table class="data"><thead><tr><th>任务</th><th>状态</th><th>仓库</th><th>上次结果</th><th>下次执行</th></tr></thead><tbody>${taskRows}</tbody></table>`
      : '<p class="dim">还没有任务，点击右上角「新建任务」开始。</p>';
    $("#dash-task-count", root).textContent = `${tasks.length} 个任务`;

    const runRows = runs
      .map(
        (run) => `<tr>
          <td class="mono">${fmtTime(run.started_at)}</td>
          <td><a href="/tasks/${encodeURIComponent(run.task_id)}" data-link>${escapeHtml(run.task_id)}</a></td>
          <td class="mono">${escapeHtml(run.kind)}</td>
          <td>${statusChip(run.status)}</td>
          <td class="num">${fmtBytes(run.data_added)}</td>
          <td class="num">${fmtDuration(run.duration_ms)}</td>
        </tr>`
      )
      .join("");
    $("#dash-runs", root).innerHTML = runs.length
      ? `<table class="data"><thead><tr><th>开始</th><th>任务</th><th>类型</th><th>状态</th><th>新增</th><th>耗时</th></tr></thead><tbody>${runRows}</tbody></table>`
      : '<p class="dim">暂无运行记录。</p>';
  } catch (error) {
    if (!silent) alertInto(alerts, "error", `加载失败：${error.message}`);
  }
}

export function initDashboard(root) {
  const refresh = root.querySelector('[data-action="refresh"]');
  if (refresh) {
    refresh.addEventListener("click", async () => {
      await load(root);
      toast("已刷新");
    });
  }
  load(root);

  let lastRefresh = 0;
  const unsubscribe = subscribeRealtime((frame) => {
    if (!root.isConnected) {
      unsubscribe();
      return;
    }
    renderDisks(root, frame);
    renderIo(root, frame);
    renderRunning(root, frame);
    const updated = $("#live-updated", root);
    if (updated) updated.textContent = `更新于 ${frame.ts}`;
    const values = root.querySelectorAll("#dash-stats .stat-value");
    if (values[1]) values[1].textContent = `${frame.counts.running + frame.counts.queued}`;
    // 运行集合/状态变化时刷新一次静态表格（由 SSE 驱动，不再定时轮询）
    if (frame.changed && Date.now() - lastRefresh > 5000) {
      lastRefresh = Date.now();
      load(root, true);
    }
  });
  return () => unsubscribe();
}

function renderDisks(root, frame) {
  const target = $("#live-disks", root);
  if (!target) return;
  target.innerHTML = (frame.disks || [])
    .map((disk) => {
      const percent = disk.percent === null || disk.percent === undefined ? 0 : Number(disk.percent);
      const tone = percent >= 90 ? " is-danger" : percent >= 75 ? " is-warn" : "";
      return `<div class="disk-row">
        <div class="disk-head"><strong>${escapeHtml(disk.label)}</strong><span class="mono">${percent.toFixed(1)}%</span></div>
        <div class="progress${tone}"><div class="progress-bar" style="width:${Math.min(100, percent).toFixed(1)}%"></div></div>
        <div class="dim mono">已用 ${fmtBytes(disk.used)} / ${fmtBytes(disk.total)} · 剩余 ${fmtBytes(disk.free)}</div>
        <div class="dim mono ellipsis" title="${escapeHtml(disk.path)}">${escapeHtml(disk.path)}</div>
      </div>`;
    })
    .join("");
}

function renderIo(root, frame) {
  const target = $("#live-io", root);
  if (!target) return;
  const io = frame.io || {};
  if (!io.available) {
    target.innerHTML = '<p class="dim">当前环境未安装 psutil，无法读取磁盘读写速度。</p>';
    return;
  }
  const devices = (io.devices || [])
    .map(
      (device) => `<div class="io-device">
        <span class="dim">${escapeHtml(device.label)}</span>
        <span class="mono">读 ${fmtSpeed(device.read_bps)} · 写 ${fmtSpeed(device.write_bps)}</span>
      </div>`
    )
    .join("");
  target.innerHTML = `
    <div class="io-row"><span class="dim">读</span><strong class="mono io-value">${fmtSpeed(io.read_bps)}</strong></div>
    <div class="io-row"><span class="dim">写</span><strong class="mono io-value">${fmtSpeed(io.write_bps)}</strong></div>
    ${devices ? `<div class="io-devices">${devices}</div>` : '<p class="dim">未采集到物理磁盘明细。</p>'}`;
}

function renderRunning(root, frame) {
  const target = $("#live-runs", root);
  if (!target) return;
  const runs = frame.runs || [];
  const count = $("#live-runs-count", root);
  if (count) count.textContent = runs.length ? `${runs.length} 个进行中` : "";
  if (!runs.length) {
    target.innerHTML = '<p class="dim">当前没有运行中的任务。</p>';
    return;
  }
  const rows = runs
    .map((run) => {
      const percent = Math.max(0, Math.min(100, Number(run.percent || 0) * 100));
      return `<tr>
        <td><a href="/runs/${run.id}" data-link class="mono">#${run.id}</a><div class="dim ellipsis">${escapeHtml(run.task_id)}</div></td>
        <td><span class="chip">${escapeHtml(run.kind)}</span>${run.vss ? ' <span class="chip chip-info">VSS</span>' : ""}</td>
        <td>${statusChip(run.status)}</td>
        <td class="progress-cell">
          <div class="progress"><div class="progress-bar" style="width:${percent.toFixed(1)}%"></div></div>
          <div class="dim mono">${percent.toFixed(0)}% · ${fmtBytes(run.bytes_done)}${
            run.total_bytes ? ` / ${fmtBytes(run.total_bytes)}` : ""
          }</div>
        </td>
        <td class="num mono">${fmtSpeed(run.speed_bps)}</td>
        <td class="num mono">${fmtEta(run.eta_seconds)}</td>
      </tr>`;
    })
    .join("");
  target.innerHTML = `<table class="data"><thead><tr><th>运行</th><th>类型</th><th>状态</th><th>进度</th><th>速度</th><th>剩余</th></tr></thead><tbody>${rows}</tbody></table>`;
}
