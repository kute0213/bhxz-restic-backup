/** Toast 提示：统一右下角轻提示。 */

import { $ } from "./dom.js";

export function toast(message, kind = "ok") {
  const root = $("#toast-root") || document.body;
  const node = document.createElement("div");
  node.className = `toast ${kind === "err" ? "toast-err" : "toast-ok"}`;
  node.textContent = message;
  root.appendChild(node);
  setTimeout(() => node.remove(), 3800);
}
