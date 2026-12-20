/** 确认弹窗：支持输入指定文本二次确认。 */

import { $ } from "./dom.js";
import { escapeHtml } from "./format.js";

export function confirmDialog({ title, message, requireText = "", confirmLabel = "确认" }) {
  return new Promise((resolve) => {
    const root = $("#modal-root") || document.body;
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    const confirmField = requireText
      ? `<label class="field" style="margin-top:12px"><span>请输入 ${escapeHtml(requireText)} 确认</span><input class="input mono" data-role="confirm-text"></label>`
      : "";
    mask.innerHTML = `
      <div class="modal">
        <div class="modal-head">${escapeHtml(title)}</div>
        <div class="modal-body">
          <p>${escapeHtml(message)}</p>
          ${confirmField}
        </div>
        <div class="modal-foot">
          <button class="btn" data-role="cancel">取消</button>
          <button class="btn btn-danger" data-role="ok">${escapeHtml(confirmLabel)}</button>
        </div>
      </div>`;
    root.appendChild(mask);

    const input = mask.querySelector('[data-role="confirm-text"]');
    if (input) input.focus();
    const close = (result) => {
      mask.remove();
      resolve(result);
    };
    mask.querySelector('[data-role="cancel"]').addEventListener("click", () => close(false));
    mask.querySelector('[data-role="ok"]').addEventListener("click", () => {
      if (requireText && (!input || input.value.trim() !== requireText)) {
        if (input) input.classList.add("input-error");
        return;
      }
      close(true);
    });
    mask.addEventListener("click", (event) => {
      if (event.target === mask) close(false);
    });
  });
}
