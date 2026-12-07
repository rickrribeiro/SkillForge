// Knowledge map: layered SVG layout of the goal subgraph. All text is set via textContent.
(() => {
  const data = JSON.parse(document.getElementById("kgraph").textContent);
  const svg = document.getElementById("kmap");
  const detail = document.getElementById("kdetail");
  const NS = "http://www.w3.org/2000/svg";
  const W = 190, H = 46, GX = 90, GY = 16, PAD = 16;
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
  columns.forEach((col, x) => (col || []).forEach((n, y) => pos.set(n.id, { x: PAD + x * (W + GX), y: PAD + y * (H + GY) })));
  const width = PAD * 2 + columns.length * (W + GX) - GX;
  const height = PAD * 2 + Math.max(...columns.map((c) => (c || []).length)) * (H + GY) - GY;
  svg.setAttribute("width", width);
  svg.setAttribute("height", height);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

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
      opacity: e.kind === "transfer" ? 0 : 0.75, "data-from": e.from, "data-to": e.to, "data-kind": e.kind, class: "kedge",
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
    document.querySelectorAll(".kedge").forEach((p) => {
      const on = p.dataset.from == n.id || p.dataset.to == n.id;
      p.setAttribute("opacity", on ? 1 : p.dataset.kind === "transfer" ? 0 : 0.2);
      p.setAttribute("stroke-width", on ? 2.5 : 1.5);
    });
  };

  data.nodes.forEach((n) => {
    const p = pos.get(n.id);
    const [fill, stroke, text] = COLORS[n.status] || COLORS.gap;
    const g = el("g", { transform: `translate(${p.x},${p.y})`, tabindex: 0, role: "button", style: "cursor:pointer" });
    el("rect", { width: W, height: H, rx: 8, fill, stroke, "stroke-width": 1.5 }, g);
    const label = el("text", { x: 12, y: H / 2 + 4, fill: text, "font-size": 13, "font-weight": 600, "font-family": "Inter, system-ui, sans-serif" }, g);
    label.textContent = n.name.length > 24 ? n.name.slice(0, 23) + "…" : n.name;
    const title = el("title", {}, g);
    title.textContent = n.name;
    g.addEventListener("click", () => show(n));
    g.addEventListener("keydown", (ev) => ev.key === "Enter" && show(n));
  });
})();
