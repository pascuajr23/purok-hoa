// The hero's sample subdivision. Every value is made up and derived from the lot's position.
const svg = document.querySelector(".map"), NS = svg.namespaceURI;
const add = (parent, tag, attrs) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return parent.appendChild(e); };
const G = "#8fc7a5", Y = "#f2b134", R = "#d9574d", N = "#eef5f0", D = "#1f7a4d";
const LAYERS = {
  dues: [["Paid", G], ["Due this month", Y], ["Overdue", R]],
  vehicles: [["None registered", N], ["One", G], ["Two or more", D]],
  concerns: [["None", N], ["Being fixed", Y], ["New", R]],
  visitors: [["None today", N], ["Expected", Y], ["Inside now", D]],
};
const DUES = ["Paid", "₱500 due", "₱1,530 overdue"], CARS = ["None", "1 registered", "2 registered"], CONCERN = ["None", "Streetlight, being fixed", "Drainage, new"], VISIT = ["None today", "1 expected", "1 inside now"];
const NAMES = ["Reyes", "Santos", "Cruz", "Bautista", "Ocampo", "Garcia", "Mendoza", "Torres", "Castillo", "Flores", "Villanueva", "Ramos", "Aquino", "Navarro", "Dizon", "Lim", "Soriano"];
const STREETS = ["Sampaguita St.", "Narra St.", "Ilang-Ilang St."];
const pick = (i, salt, a, b) => { const n = (i * 73 + salt * 41 + ((i * i) % 29) * 7) % 100; return n < a ? 0 : n < b ? 1 : 2; };
let layer = "dues", lots = [], current;

add(svg, "rect", { class: "road", x: -400, y: 0, width: 2000, height: 620 });
let n = 0;
function block(no, x, y, count, street) {
  add(svg, "rect", { x: x - 8, y: y - 8, width: count * 58 + 16, height: 168, rx: 14, fill: "#dce9e0" });
  for (let i = 0; i < count * 2; i++) {
    const row = i < count ? 0 : 1, lx = x + (i % count) * 58, ly = y + row * 76, id = n++;
    const g = add(svg, "g", { class: "lot", role: "button", tabindex: -1, "aria-label": `Block ${no} Lot ${i + 1}` });
    add(g, "rect", { x: lx, y: ly, width: 58, height: 76, rx: 5, fill: N });
    const hy = ly + (row ? 14 : 22), w = 30 + (id % 3) * 3;
    add(g, "rect", { class: "roof", x: lx + 12, y: hy, width: w, height: 38, rx: 2 });
    add(g, "path", { class: "ridge", d: `M${lx + 12} ${hy + 19}h${w}`, "stroke-width": 2 });
    const lot = { g, x: lx, name: `Blk ${no} Lot ${i + 1}`, street, owner: `${NAMES[id % NAMES.length]} family`, dues: pick(id, 1, 68, 87), vehicles: pick(id, 2, 28, 72), concerns: pick(id, 3, 88, 95), visitors: pick(id, 4, 80, 92) };
    g.addEventListener("click", () => select(lot, true));
    lots.push(lot);
  }
}
const label = (x, y, t) => { add(svg, "text", { class: "street", x, y }).textContent = t; };
[-372, 150, 730].forEach((x, c) => {
  const count = c === 1 ? 9 : 8;
  block(c * 3 + 1, x, 20, count, STREETS[0]);
  if (c !== 2) block(c * 3 + 2, x, 228, count, STREETS[1]);
  block(c * 3 + 3, x, 436, count, STREETS[2]);
  label(x + 8, 206, STREETS[0]); label(x + 8, 414, STREETS[1]);
});
// The park, court and clubhouse take the place of one block.
add(svg, "rect", { x: 722, y: 220, width: 480, height: 168, rx: 14, fill: "#b9d8c4" });
add(svg, "rect", { x: 748, y: 246, width: 170, height: 116, rx: 4, fill: "#e8a33a" });
add(svg, "path", { d: "M833 246v116M748 280h34v48h-34M918 280h-34v48h34", fill: "none", stroke: "#fff", "stroke-width": 3 });
add(svg, "circle", { cx: 833, cy: 304, r: 16, fill: "none", stroke: "#fff", "stroke-width": 3 });
[[950, 262, 16], [985, 340, 20], [1015, 268, 13], [1170, 350, 18], [1165, 256, 13]].forEach(([cx, cy, r]) => add(svg, "circle", { cx, cy, r, fill: "#6fae88" }));
add(svg, "rect", { x: 1045, y: 278, width: 96, height: 62, rx: 4, fill: "#fff" });
label(1056, 314, "Clubhouse");

function select(lot, focus) {
  if (current) { current.g.classList.remove("on"); current.g.tabIndex = -1; }
  current = lot; lot.g.classList.add("on"); lot.g.tabIndex = 0;
  if (focus) lot.g.focus({ preventScroll: true });
  const set = (id, t) => { document.getElementById(id).textContent = t; };
  set("r-lot", lot.name); set("r-who", `${lot.owner}, ${lot.street}`);
  set("r-dues", DUES[lot.dues]); set("r-cars", CARS[lot.vehicles]); set("r-concern", CONCERN[lot.concerns]); set("r-visit", VISIT[lot.visitors]);
}
function paint(name) {
  layer = name;
  document.querySelectorAll(".layers button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.layer === name));
  document.querySelector(".legend").replaceChildren(...LAYERS[name].map(([t, c]) => { const li = document.createElement("li"), i = document.createElement("i"); i.style.background = c; li.append(i, t); return li; }));
  for (const lot of lots) { const r = lot.g.firstChild; r.style.transitionDelay = `${Math.max(0, lot.x) / 3}ms`; r.setAttribute("fill", LAYERS[name][lot[name]][1]); }
}
svg.addEventListener("keydown", (e) => {
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (step) { e.preventDefault(); select(lots[(lots.indexOf(current) + step + lots.length) % lots.length], true); }
});
document.querySelector(".layers").addEventListener("click", (e) => { if (e.target.dataset.layer) paint(e.target.dataset.layer); });
select(lots.find((l) => l.street === STREETS[1] && l.x > 300 && l.x < 600 && l.dues === 2) || lots[0]);
requestAnimationFrame(() => requestAnimationFrame(() => paint("dues")));
