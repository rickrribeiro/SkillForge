// Loading feedback for slow (AI) form submissions: <form data-loading="Analyzing…">
// Disables the form's buttons (no double submit from this page) and shows elapsed time.
document.addEventListener("submit", (event) => {
  const form = event.target;
  const text = form.dataset.loading;
  if (!text) return;
  if (form.dataset.submitted) {
    event.preventDefault();
    return;
  }
  form.dataset.submitted = "1";
  const button = event.submitter || form.querySelector("button[type=submit], button:not([type])");
  if (!button) return;
  if (button.name) {
    const hidden = Object.assign(document.createElement("input"), { type: "hidden", name: button.name, value: button.value });
    form.appendChild(hidden);
  }
  // Disabled buttons are not submitted, hence the hidden copy of the clicked one above.
  form.querySelectorAll("button").forEach((b) => (b.disabled = true));
  const spinner = '<span class="inline-block h-3 w-3 animate-spin rounded-full border-2 border-current border-r-transparent" aria-hidden="true"></span>';
  const started = Date.now();
  const label = document.createElement("span");
  label.setAttribute("role", "status");
  label.textContent = text;
  button.innerHTML = spinner + " ";
  button.appendChild(label);
  setInterval(() => {
    const seconds = Math.round((Date.now() - started) / 1000);
    label.textContent = `${text} ${seconds} s`;
  }, 1000);
  const hint = form.querySelector("[data-loading-hint]");
  if (hint) hint.hidden = false;
});

// Pages showing a generation that is still running refresh themselves until it is done.
document.addEventListener("DOMContentLoaded", () => {
  const banner = document.querySelector("[data-auto-reload]");
  if (banner) setTimeout(() => window.location.reload(), Number(banner.dataset.autoReload) * 1000);
});

// Example buttons that fill a field: <button type="button" data-fill="#id_goal" data-value="…">
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-fill]");
  if (!button) return;
  const field = document.querySelector(button.dataset.fill);
  if (!field) return;
  field.value = button.dataset.value;
  field.dispatchEvent(new Event("input"));
  field.focus();
});
