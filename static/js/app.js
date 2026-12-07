// Loading feedback for slow (AI) form submissions: <form data-loading="Analyzing…">
document.addEventListener("submit", (event) => {
  const form = event.target;
  const text = form.dataset.loading;
  if (!text) return;
  const button = event.submitter || form.querySelector("button[type=submit], button:not([type])");
  if (!button) return;
  form.querySelectorAll("button").forEach((b) => (b.disabled = true));
  if (button.name) {
    const hidden = Object.assign(document.createElement("input"), { type: "hidden", name: button.name, value: button.value });
    form.appendChild(hidden);
  }
  button.innerHTML = `<span class="inline-block h-3 w-3 animate-spin rounded-full border-2 border-current border-r-transparent"></span> ${text}`;
  const hint = form.querySelector("[data-loading-hint]");
  if (hint) hint.hidden = false;
});
