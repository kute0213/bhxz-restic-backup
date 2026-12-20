/** DOM 基础工具：查询与提示容器操作。 */

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

export function alertInto(container, level, message) {
  if (!container) return;
  const node = document.createElement("div");
  node.className = `alert alert-${level}`;
  node.textContent = message;
  container.appendChild(node);
}

export function clearAlerts(container) {
  if (container) container.innerHTML = "";
}
