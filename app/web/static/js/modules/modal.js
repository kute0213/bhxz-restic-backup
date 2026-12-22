/** 确认弹窗：只做一次点击确认，不再要求输入任何文本。 */

import { $ } from "./dom.js";
import { escapeHtml } from "./format.js";

export function confirmDialog({ title, message, confirmLabel = "确认" }) {
  return new Promise((resolve) => {
    const root = $("#modal-root") || document.body;
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    mask.innerHTML = `
      <div class="modal">
        <div class="modal-head">${escapeHtml(title)}</div>
        <div class="modal-body">
          <p>${escapeHtml(message)}</p>
        </div>
        <div class="modal-foot">
          <button class="btn" data-role="cancel">取消</button>
          <button class="btn btn-danger" data-role="ok">${escapeHtml(confirmLabel)}</button>
        </div>
      </div>`;
    root.appendChild(mask);

    const close = (result) => {
      mask.remove();
      resolve(result);
    };
    mask.querySelector('[data-role="cancel"]').addEventListener("click", () => close(false));
    mask.querySelector('[data-role="ok"]').addEventListener("click", () => close(true));
    mask.addEventListener("click", (event) => {
      if (event.target === mask) close(false);
    });
  });
}
