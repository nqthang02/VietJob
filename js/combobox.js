import { get } from "./api.js";
import { h } from "./dom.js";

let nextId = 0;

// Ô nhập có gợi ý từ máy chủ (hiểu gõ không dấu và gõ sai). field: "title" hoặc "skill"
export function combobox({ id, field, value = "", placeholder, onpick }) {
  const listId = `suggest-${nextId++}`;
  const list = h("ul", { id: listId, role: "listbox", "aria-label": "Gợi ý", hidden: true });
  const input = h("input", {
    id, type: "text", placeholder, autocomplete: "off", maxlength: 100, role: "combobox",
    "aria-expanded": "false", "aria-controls": listId, "aria-autocomplete": "list",
  });
  input.value = value;
  let active = -1, timer, request;
  let upToDate = false; // danh sách đang hiện có đúng với chữ vừa gõ không

  function close() {
    clearTimeout(timer);
    request?.abort();
    list.hidden = true;
    active = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  function pick(text) {
    input.value = text;
    close();
    onpick(text);
  }

  function highlight(index) {
    active = index;
    [...list.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === index)));
    const current = list.children[index];
    if (current) {
      input.setAttribute("aria-activedescendant", current.id);
      current.scrollIntoView({ block: "nearest" });
    }
  }

  async function open() {
    request?.abort();
    request = new AbortController();
    let options;
    try {
      options = await get("suggest", { field, q: input.value }, request.signal);
    } catch { return; } // gợi ý chỉ là phần thêm, lỗi thì vẫn gõ và tìm được
    list.replaceChildren(...options.map((text, i) => h("li", {
      id: `${listId}-${i}`, role: "option", "aria-selected": "false",
      onpointerdown: (e) => { e.preventDefault(); pick(text); },
    }, text)));
    active = -1;
    upToDate = true;
    list.hidden = !options.length || document.activeElement !== input;
    input.setAttribute("aria-expanded", String(!list.hidden));
  }

  input.addEventListener("input", () => {
    upToDate = false;
    active = -1;
    clearTimeout(timer);
    timer = setTimeout(open, 120);
  });
  input.addEventListener("focus", open);
  input.addEventListener("blur", close);
  input.addEventListener("keydown", (e) => {
    const size = list.hidden || !upToDate ? 0 : list.children.length;
    if (e.key === "ArrowDown" && !size) open();
    else if (e.key === "ArrowDown") { e.preventDefault(); highlight((active + 1) % size); }
    else if (e.key === "ArrowUp" && size) { e.preventDefault(); highlight((active - 1 + size) % size); }
    else if (e.key === "Enter") { e.preventDefault(); pick(active >= 0 ? list.children[active].textContent : input.value.trim()); }
    else if (e.key === "Escape") close();
  });
  return { element: h("div", { class: "combo" }, input, list), input };
}
