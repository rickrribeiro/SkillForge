// Searchable multi-select with chips, layered over a native <select multiple data-chips>.
// The <select> stays the source of truth (and the no-JS fallback); text is set with textContent.
document.querySelectorAll("select[multiple][data-chips]").forEach((select) => {
  const options = Array.from(select.options);
  const box = document.createElement("div");
  box.className = "chips-box";
  const chips = document.createElement("div");
  chips.className = "flex flex-wrap gap-1.5";
  const input = Object.assign(document.createElement("input"), {
    type: "text",
    className: "chips-input",
    placeholder: select.dataset.chips === "1" ? "Search skills…" : select.dataset.chips,
    autocomplete: "off",
  });
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-label", (select.labels[0] && select.labels[0].textContent.trim()) || "Search");
  const list = document.createElement("ul");
  list.className = "chips-list";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  let active = 0;
  let matches = [];

  function renderChips() {
    chips.replaceChildren();
    options.filter((o) => o.selected).forEach((o) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.append(o.textContent);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Remove ${o.textContent}`);
      remove.addEventListener("click", () => { o.selected = false; renderChips(); input.focus(); });
      chip.append(remove);
      chips.append(chip);
    });
  }

  function renderList() {
    const q = input.value.trim().toLowerCase();
    matches = q ? options.filter((o) => !o.selected && o.textContent.toLowerCase().includes(q)).slice(0, 8) : [];
    list.replaceChildren();
    matches.forEach((o, i) => {
      const li = document.createElement("li");
      li.textContent = o.textContent;
      li.setAttribute("role", "option");
      li.className = i === active ? "active" : "";
      li.addEventListener("mousedown", (e) => { e.preventDefault(); pick(o); });
      list.append(li);
    });
    list.hidden = matches.length === 0;
    input.setAttribute("aria-expanded", String(!list.hidden));
  }

  function pick(option) {
    option.selected = true;
    input.value = "";
    active = 0;
    renderChips();
    renderList();
  }

  input.addEventListener("input", () => { active = 0; renderList(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { active = Math.min(active + 1, matches.length - 1); renderList(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { active = Math.max(active - 1, 0); renderList(); e.preventDefault(); }
    else if (e.key === "Enter" && matches[active]) { pick(matches[active]); e.preventDefault(); }
    else if (e.key === "Backspace" && !input.value) {
      const last = options.filter((o) => o.selected).pop();
      if (last) { last.selected = false; renderChips(); }
    } else if (e.key === "Escape") { input.value = ""; renderList(); }
  });
  input.addEventListener("blur", () => { list.hidden = true; });

  select.hidden = true;
  box.append(chips, input, list);
  select.after(box);
  renderChips();
});
