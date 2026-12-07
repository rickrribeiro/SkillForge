// Knowledge map: layered SVG layout of the goal subgraph. All text is set via textContent.
(() => {
  const data = JSON.parse(document.getElementById("kgraph").textContent);
  const svg = document.getElementById("kmap");
  const detail = document.getElementById("kdetail");
  const NS = "http://www.w3.org/2000/svg";
  const W = 190, H = 52, GX = 56, GY = 14, PAD = 16;
  const COLORS = {
    source: ["#f5f5f4", "#d6d3d1", "#44403c"], known: ["#ecfdf5", "#34d399", "#065f46"],
    transferable: ["#fffbeb", "#f59e0b", "#78350f"], gap: ["#fff1f2", "#fb7185", "#9f1239"],
    learning: ["#f0f9ff", "#0ea5e9", "#075985"], demonstrated: ["#059669", "#059669", "#ffffff"],
  };

  const byId = new Map(data.nodes.map((n) => [n.id, n]));
  const prereqs = new Map(data.nodes.map((n) => [n.id, []]));
  data.edges.filter((e) => e.kind === "prerequisite").forEach((e) => prereqs.get(e.to).push(e.from));
  const depth = new Map();
  const depthOf = (id, seen = new Set()) => {
    if (depth.has(id)) return depth.get(id);
    if (seen.has(id)) return 0;
    seen.add(id);
    const node = byId.get(id);
    const base = node.status === "source" ? 0 : 1;
    const d = Math.max(base, ...prereqs.get(id).map((p) => depthOf(p, seen) + 1));
    depth.set(id, d);
    return d;
  };
  data.nodes.forEach((n) => depthOf(n.id));
  const columns = [];
  data.nodes.forEach((n) => (columns[depth.get(n.id)] ||= []).push(n));
  const pos = new Map();
  // Order each column by the average row of its prerequisites, so most arrows run level instead of crossing.
  columns.forEach((col, x) => {
    if (!col) return;
    if (x > 0) {
      const row = (n) => {
        const rows = prereqs.get(n.id).map((p) => pos.get(p)).filter(Boolean).map((p) => p.y);
        return rows.length ? rows.reduce((a, b) => a + b, 0) / rows.length : Infinity;
      };
      col.sort((a, b) => row(a) - row(b));
    }
    col.forEach((n, y) => pos.set(n.id, { x: PAD + x * (W + GX), y: PAD + y * (H + GY) }));
  });
  const width = PAD * 2 + columns.length * (W + GX) - GX;
  const height = PAD * 2 + Math.max(...columns.map((c) => (c || []).length)) * (H + GY) - GY;
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  // Fit the panel's width so every column is visible; on narrow screens keep a readable minimum and scroll.
  svg.style.width = "100%";
  svg.style.maxWidth = `${width}px`;
  svg.style.minWidth = `${Math.min(width, 720)}px`;
  svg.style.height = "auto";

  const el = (tag, attrs, parent = svg) => {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    parent.appendChild(node);
    return node;
  };
  const defs = el("defs", {});
  const marker = el("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" }, defs);
  el("path", { d: "M 0 0 L 10 5 L 0 10 z", fill: "#0284c7" }, marker);

  data.edges.forEach((e) => {
    const a = pos.get(e.from), b = pos.get(e.to);
    if (!a || !b) return;
    const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, mx = (x1 + x2) / 2;
    el("path", {
      d: `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2 - 2} ${y2}`, fill: "none",
      stroke: e.kind === "transfer" ? "#d97706" : "#0284c7", "stroke-width": 1.5,
      "stroke-dasharray": e.kind === "transfer" ? "4 3" : "", "marker-end": e.kind === "transfer" ? "" : "url(#arrow)",
      // Transfer lines appear for the selected skill only; with many skills they would hide the structure.
      opacity: e.kind === "transfer" ? 0 : 0.45, "data-from": e.from, "data-to": e.to, "data-kind": e.kind, class: "kedge",
    });
  });

  const show = (n) => {
    detail.replaceChildren();
    const add = (tag, text, cls) => { const t = document.createElement(tag); t.textContent = text; if (cls) t.className = cls; detail.appendChild(t); return t; };
    add("p", n.classification + (n.official ? " · skill graph" : " · extended"), "eyebrow");
    add("h2", n.name, "h2 mt-1 text-lg");
    add("p", "Evidence: " + n.stage, "mt-1 text-xs text-stone-500");
    if (n.rationale) add("p", n.rationale, "mt-3 text-sm text-zinc-700");
    if (n.transfer) add("p", n.transfer, "mt-3 rounded-md bg-amber-50 px-3 py-2 text-[13px] text-amber-950");
    const pre = prereqs.get(n.id).map((id) => byId.get(id).name);
    if (pre.length) add("p", "After: " + pre.join(", "), "mt-3 text-xs text-sky-700");
    if (n.steps.length) {
      add("p", "Steps", "eyebrow mt-4");
      const ul = add("ul", "", "mt-1 space-y-1 text-sm");
      n.steps.forEach((s) => {
        const li = document.createElement("li");
        const a = document.createElement("a");
        a.href = s.url; a.textContent = s.title; a.className = "underline decoration-stone-300 hover:text-ink";
        li.append(a, ` · ${s.status}`);
        ul.appendChild(li);
      });
    }
    const related = new Set([n.id]);
    document.querySelectorAll(".kedge").forEach((p) => {
      const on = p.dataset.from == n.id || p.dataset.to == n.id;
      if (on) { related.add(Number(p.dataset.from)); related.add(Number(p.dataset.to)); }
      p.setAttribute("opacity", on ? 1 : p.dataset.kind === "transfer" ? 0 : 0.12);
      p.setAttribute("stroke-width", on ? 2.5 : 1.5);
    });
    // Fade the skills that are not connected to the selected one.
    document.querySelectorAll(".knode").forEach((g) => g.setAttribute("opacity", related.has(Number(g.dataset.id)) ? 1 : 0.35));
  };

  data.nodes.forEach((n) => {
    const p = pos.get(n.id);
    const [fill, stroke, text] = COLORS[n.status] || COLORS.gap;
    const g = el("g", { transform: `translate(${p.x},${p.y})`, tabindex: 0, role: "button", style: "cursor:pointer", class: "knode", "data-id": n.id, "aria-label": n.name });
    el("rect", { width: W, height: H, rx: 8, fill, stroke, "stroke-width": 1.5 }, g);
    // Up to two lines of about 25 characters, broken at spaces; the full name is in the tooltip and the detail panel.
    const lines = [""];
    n.name.split(/\s+/).forEach((word) => {
      const last = lines.length - 1;
      if (!lines[last]) lines[last] = word;
      else if ((lines[last] + " " + word).length <= 25) lines[last] += " " + word;
      else lines.push(word);
    });
    if (lines.length > 2) lines.splice(1, lines.length - 1, lines.slice(1).join(" ").slice(0, 24) + "…");
    else if (lines[0].length > 25) lines[0] = lines[0].slice(0, 24) + "…";
    const label = el("text", { x: 12, y: lines.length === 1 ? H / 2 + 4 : H / 2 - 3, fill: text, "font-size": 12.5, "font-weight": 600, "font-family": "Inter, system-ui, sans-serif" }, g);
    lines.forEach((line, i) => {
      const t = el("tspan", { x: 12, dy: i ? 15 : 0 }, label);
      t.textContent = line;
    });
    const title = el("title", {}, g);
    title.textContent = n.name;
    g.addEventListener("click", () => show(n));
    g.addEventListener("keydown", (ev) => ev.key === "Enter" && show(n));
  });
})();
