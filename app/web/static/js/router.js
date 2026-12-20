import { $, $$ } from "./ui.js";

const ROUTES = [
  { pattern: /^\/$/, view: "dashboard", title: "总览" },
  { pattern: /^\/tasks$/, view: "tasks", title: "任务" },
  { pattern: /^\/tasks\/new$/, view: "task-form", title: "新建任务" },
  { pattern: /^\/tasks\/([^/]+)\/edit$/, view: "task-form", title: "编辑任务", params: (m) => ({ taskId: decodeURIComponent(m[1]) }) },
  { pattern: /^\/tasks\/([^/]+)$/, view: "task-detail", title: "任务详情", params: (m) => ({ taskId: decodeURIComponent(m[1]) }) },
  { pattern: /^\/runs\/(\d+)$/, view: "run-detail", title: "执行详情" },
  { pattern: /^\/snapshots$/, view: "snapshots", title: "快照" },
  { pattern: /^\/restore$/, view: "restore", title: "恢复" },
  { pattern: /^\/verify$/, view: "verify", title: "校验" },
  { pattern: /^\/logs$/, view: "logs", title: "日志" },
  { pattern: /^\/settings$/, view: "settings", title: "设置" },
];

const views = new Map();
let currentView = null;
let cleanupCurrent = null;

export function registerView(name, init) {
  views.set(name, init);
}

function disposeCurrent() {
  if (typeof cleanupCurrent === "function") {
    try {
      cleanupCurrent();
    } catch (error) {
      /* 清理失败不影响页面切换 */
    }
  }
  cleanupCurrent = null;
}

export function resolveRoute(path) {
  for (const route of ROUTES) {
    const match = path.match(route.pattern);
    if (match) {
      return {
        view: route.view,
        title: route.title,
        params: route.params ? route.params(match) : {},
        path,
      };
    }
  }
  return { view: "dashboard", title: "总览", params: {}, path: "/" };
}

function setActive(view) {
  $$("#nav a").forEach((link) => {
    link.classList.toggle("active", link.dataset.view === view);
  });
}

async function mount(view, params) {
  const root = $("#view");
  if (!root) return;
  const init = views.get(view);
  if (!init) return;
  disposeCurrent();
  try {
    const cleanup = await init(root, params);
    cleanupCurrent = typeof cleanup === "function" ? cleanup : null;
  } catch (error) {
    root.insertAdjacentHTML(
      "afterbegin",
      `<div class="alert alert-error">页面初始化失败：${error.message || error}</div>`
    );
  }
}

export async function navigate(path, push = true) {
  const route = resolveRoute(path);
  const response = await fetch(`/partials/${route.view}`, { credentials: "same-origin" });
  if (response.redirected && response.url.includes("/login")) {
    location.replace("/login");
    return;
  }
  if (!response.ok) {
    location.href = path;
    return;
  }
  const html = await response.text();
  const root = $("#view");
  root.innerHTML = html;
  if (push) history.pushState({}, "", path);
  document.title = `${route.title} · Restic 备份面板`;
  const title = $("#page-title");
  if (title) title.textContent = route.title;
  setActive(route.view);
  currentView = route.view;
  window.scrollTo({ top: 0 });
  await mount(route.view, route.params);
}

export function start() {
  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[data-link]");
    if (!link) return;
    const href = link.getAttribute("href");
    if (!href || href.startsWith("http") || href.startsWith("#")) return;
    event.preventDefault();
    navigate(href);
  });

  window.addEventListener("popstate", () => navigate(location.pathname, false));

  const route = resolveRoute(location.pathname);
  setActive(route.view);
  currentView = route.view;
  mount(route.view, route.params);

  window.RB = { navigate, views };
}
