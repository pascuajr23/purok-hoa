import { useMemo, useRef, useState } from "react";
import { Logo, useShell } from "./ui";

// The hero's sample subdivision. Every value is made up and derived from the lot's position.
const G = "#8fc7a5", Y = "#f2b134", R = "#d9574d", N = "#eef5f0", D = "#1f7a4d";
const LAYERS = {
  dues: ["Dues", [["Paid", G], ["Due this month", Y], ["Overdue", R]], ["Paid", "₱500 due", "₱1,530 overdue"], [1, 68, 87]],
  vehicles: ["Vehicles", [["None registered", N], ["One", G], ["Two or more", D]], ["None", "1 registered", "2 registered"], [2, 28, 72]],
  concerns: ["Concerns", [["None", N], ["Being fixed", Y], ["New", R]], ["None", "Streetlight, being fixed", "Drainage, new"], [3, 88, 95]],
  visitors: ["Visitors", [["None today", N], ["Expected", Y], ["Inside now", D]], ["None today", "1 expected", "1 inside now"], [4, 80, 92]],
};
const NAMES = ["Reyes", "Santos", "Cruz", "Bautista", "Ocampo", "Garcia", "Mendoza", "Torres", "Castillo", "Flores", "Villanueva", "Ramos", "Aquino", "Navarro", "Dizon", "Lim", "Soriano"];
const STREETS = ["Sampaguita St.", "Narra St.", "Ilang-Ilang St."];
const pick = (i, salt, a, b) => { const n = (i * 73 + salt * 41 + ((i * i) % 29) * 7) % 100; return n < a ? 0 : n < b ? 1 : 2; };
const LOTS = [], BLOCKS = [], LABELS = [];
[-372, 150, 730].forEach((x, c) => {
  const count = c === 1 ? 9 : 8;
  [20, 228, 436].forEach((y, r) => {
    if (c === 2 && r === 1) return; // the park, court and clubhouse take this block's place
    const no = c * 3 + r + 1;
    BLOCKS.push({ x: x - 8, y: y - 8, width: count * 58 + 16 });
    for (let i = 0; i < count * 2; i++) {
      const id = LOTS.length, row = i < count ? 0 : 1, lx = x + (i % count) * 58, ly = y + row * 76;
      const lot = { id, x: lx, y: ly, hy: ly + (row ? 14 : 22), w: 30 + (id % 3) * 3, name: `Blk ${no} Lot ${i + 1}`, label: `Block ${no} Lot ${i + 1}`, street: STREETS[r], owner: `${NAMES[id % NAMES.length]} family` };
      for (const k in LAYERS) lot[k] = pick(id, ...LAYERS[k][3]);
      LOTS.push(lot);
    }
  });
  LABELS.push([x + 8, 206, STREETS[0]], [x + 8, 414, STREETS[1]]);
});
const FIRST = (LOTS.find((l) => l.street === STREETS[1] && l.x > 300 && l.x < 600 && l.dues === 2) || LOTS[0]).id;

const Fixed = () => <><rect className="road" x={-400} y={0} width={2000} height={620} />{BLOCKS.map((b) => <rect key={`${b.x},${b.y}`} {...b} height={168} rx={14} fill="#dce9e0" />)}{LABELS.map(([x, y, t]) => <text key={`${x},${y}`} className="street" x={x} y={y}>{t}</text>)}
  <rect x={722} y={220} width={480} height={168} rx={14} fill="#b9d8c4" /><rect x={748} y={246} width={170} height={116} rx={4} fill="#e8a33a" /><path d="M833 246v116M748 280h34v48h-34M918 280h-34v48h34" fill="none" stroke="#fff" strokeWidth={3} /><circle cx={833} cy={304} r={16} fill="none" stroke="#fff" strokeWidth={3} />
  {[[950, 262, 16], [985, 340, 20], [1015, 268, 13], [1170, 350, 18], [1165, 256, 13]].map(([cx, cy, r]) => <circle key={cx} cx={cx} cy={cy} r={r} fill="#6fae88" />)}<rect x={1045} y={278} width={96} height={62} rx={4} fill="#fff" /><text className="street" x={1056} y={314}>Clubhouse</text></>;

function Plan() {
  const [layer, setLayer] = useState("dues"), [on, setOn] = useState(FIRST), svg = useRef(null), lot = LOTS[on], fixed = useMemo(() => <Fixed />, []);
  const choose = (id) => { setOn(id); svg.current.querySelectorAll(".lot")[id].focus({ preventScroll: true }); };
  const move = (e) => { const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]; if (step) { e.preventDefault(); choose((on + step + LOTS.length) % LOTS.length); } };
  return <section className="plan" aria-label="Sample subdivision map">
    <div className="wrap plan-bar"><div className="layers" role="group" aria-label="Show on the map">{Object.entries(LAYERS).map(([k, [name]]) => <button key={k} type="button" aria-pressed={layer === k} onClick={() => setLayer(k)}>{name}</button>)}</div>
      <ul className="legend">{LAYERS[layer][1].map(([t, c]) => <li key={t}><i style={{ background: c }} />{t}</li>)}</ul></div>
    <svg ref={svg} className="map" viewBox="0 0 1200 612" preserveAspectRatio="xMidYMid slice" role="group" aria-label="Lots. Use the arrow keys to move between them." onKeyDown={move}>{fixed}
      {LOTS.map((l) => <g key={l.id} className={l.id === on ? "lot on" : "lot"} role="button" tabIndex={l.id === on ? 0 : -1} aria-label={l.label} onClick={() => choose(l.id)}>
        <rect x={l.x} y={l.y} width={58} height={76} rx={5} fill={LAYERS[layer][1][l[layer]][1]} style={{ transitionDelay: `${Math.round(Math.max(0, l.x) / 3)}ms` }} /><rect className="roof" x={l.x + 12} y={l.hy} width={l.w} height={38} rx={2} /><path className="ridge" d={`M${l.x + 12} ${l.hy + 19}h${l.w}`} strokeWidth={2} /></g>)}</svg>
    <div className="record" aria-live="polite"><h2>{lot.name}</h2><p>{lot.owner}, {lot.street}</p><dl><dt>Dues</dt><dd>{LAYERS.dues[2][lot.dues]}</dd><dt>Vehicles</dt><dd>{LAYERS.vehicles[2][lot.vehicles]}</dd><dt>Concern</dt><dd>{LAYERS.concerns[2][lot.concerns]}</dd><dt>Visitors</dt><dd>{LAYERS.visitors[2][lot.visitors]}</dd></dl></div>
  </section>;
}

export function Landing({ trial }) {
  const s = useShell();
  return <>
<header className="wrap bar"><a className="logo" href="/"><Logo />{s.site}</a>
  <nav aria-label="Main"><a href="#features">Features</a><a href="#start">Getting started</a><a href="#questions">Questions</a><a className="keep" href="/find/">Sign in</a><a className="btn" href="/demo/">Book a demo</a></nav></header>
<main>
<div className="wrap hero"><h1>Know where every lot stands.</h1>
  <div><p>{s.site} runs your homeowners association online: dues, records, complaints and the gate, at your subdivision's own web address.</p><a className="btn" href="/demo/">Book a demo</a></div></div>
<Plan />
<p className="wrap" style={{ paddingTop: 14, color: "var(--soft)" }}>An illustration with made-up homeowners. In the portal, each lot has a page with these records.</p>

<section className="wrap sect" id="features"><h2>Everything the HOA office does</h2><p className="lead">Every feature below is included for every association. Officers, cashiers, collectors, guards and homeowners each see only what they need.</p>
  <div style={{ marginTop: 28 }}>
  <div className="feat"><div><h3>Records</h3><p>One list everyone can trust, in place of scattered spreadsheets.</p></div><dl>
    <div><dt>Units</dt><dd>Every block and lot with its street, area, occupancy and full account history.</dd></div>
    <div><dt>Homeowners and tenants</dt><dd>Contact details, lease dates, contracts and household members. Past occupants stay on file.</dd></div>
    <div><dt>Vehicles and motorcycles</dt><dd>Homeowners register online with their OR/CR. You approve and assign the sticker.</dd></div>
    <div><dt>Linked records</dt><dd>Each unit with its people and the vehicles they use, on one screen.</dd></div>
    <div><dt>Import from Excel</dt><dd>Upload your current list with owners and unpaid balances. Mistakes are listed row by row before anything is saved.</dd></div></dl></div>
  <div className="feat"><div><h3>Money</h3><p>Dues that bill themselves, and books you can show at the assembly.</p></div><dl>
    <div><dt>Monthly dues</dt><dd>Billed on the 1st, at a flat rate, by lot area, or at a special rate per unit.</dd></div>
    <div><dt>Penalties</dt><dd>Added once a month after your due date and grace period, on unpaid dues only.</dd></div>
    <div><dt>Statement of account</dt><dd>Every charge and payment with a running balance, ready to print.</dd></div>
    <div><dt>Payment checking</dt><dd>Homeowners send their GCash, Maya or bank receipt. The balance changes once your treasurer verifies it.</dd></div>
    <div><dt>Office cashier</dt><dd>Find the unit, take the payment, print the receipt. The homeowner gets a message at once.</dd></div>
    <div><dt>House-to-house collection</dt><dd>Collectors see which houses have a balance, street by street, and log promises to pay.</dd></div>
    <div><dt>Cash turnover</dt><dd>See how much cash each cashier, collector and guard is holding until the treasurer receives it.</dd></div>
    <div><dt>Overdue accounts</dt><dd>See who is 30, 60 or 90 days late and remind all of them at once.</dd></div>
    <div><dt>Expenses and reports</dt><dd>Billed, collected and spent for each month. Download it, or share the totals with homeowners.</dd></div></dl></div>
  <div className="feat"><div><h3>Community</h3><p>Homeowners get answers without a trip to the office.</p></div><dl>
    <div><dt>Homeowner portal</dt><dd>Balance, statement, visitors and announcements, on any phone, at any hour.</dd></div>
    <div><dt>Announcements</dt><dd>Post once. It reaches the portal and email, plus SMS if it's on your plan.</dd></div>
    <div><dt>Complaints and requests</dt><dd>Filed with a photo, tracked from open to resolved, with your reply on record.</dd></div>
    <div><dt>Events</dt><dd>Assemblies, clean-up drives and schedules, sent to everyone when you add them.</dd></div>
    <div><dt>Amenity booking</dt><dd>Clubhouse, court or pool, with opening hours and rules. Two people can't book the same time.</dd></div>
    <div><dt>Votes and polls</dt><dd>One vote per unit, owners only, counted for you.</dd></div></dl></div>
  <div className="feat"><div><h3>Security and property</h3><p>Guards and officers work from the same list.</p></div><dl>
    <div><dt>QR gate passes</dt><dd>Homeowners create a pass, guards scan it, and entry and exit times are saved.</dd></div>
    <div><dt>Visitor types and entry fees</dt><dd>Guest, delivery rider, contractor or your own list. Set a fee per type and the guard collects it.</dd></div>
    <div><dt>Incident log</dt><dd>Guards write what happened on their shift. Officers record the action taken.</dd></div>
    <div><dt>Plate lookup</dt><dd>Guards type a plate and see which unit it belongs to.</dd></div>
    <div><dt>Violations</dt><dd>Notices with photos and history. Fines go straight to the unit's account.</dd></div>
    <div><dt>Construction bonds</dt><dd>Permit, contractor, inspection notes and refund status for every project.</dd></div>
    <div><dt>Maintenance</dt><dd>Streetlights, roads and common areas: who is fixing what, by when, and the cost.</dd></div></dl></div>
  <div className="feat"><div><h3>Governance</h3><p>What the next board needs is already written down.</p></div><dl>
    <div><dt>Minutes and documents</dt><dd>Minutes, resolutions, by-laws and forms. Choose which ones homeowners can open.</dd></div>
    <div><dt>Board directory</dt><dd>Who holds each position, their term and how to reach them.</dd></div>
    <div><dt>Activity log</dt><dd>Who changed what, and when. Officers can't edit or erase it.</dd></div>
    <div><dt>Permissions per person</dt><dd>Start from a role such as cashier or guard, then change what that one person can open.</dd></div></dl></div>
  </div></section>

<section className="wrap two"><div><h2>No more “I already paid”</h2><p className="lead">Homeowners and officers look at the same statement.</p><ul><li>Payments cover the oldest charge first.</li><li>A month can't be billed twice by accident.</li><li>Payments are never deleted. Corrections stay visible.</li></ul></div>
  <figure className="paper"><h3>Statement of account</h3><p>Blk 2 Lot 5, sample</p><table><tbody><tr><td>Monthly dues, October</td><td>₱500.00</td></tr><tr><td>Monthly dues, November</td><td>₱500.00</td></tr><tr><td>Payment, GCash</td><td>−₱500.00</td></tr><tr><td>Penalty, November</td><td>₱10.00</td></tr><tr><td>Total to pay</td><td>₱510.00</td></tr></tbody></table></figure></section>
<section className="wrap two"><figure className="ticket"><div><h3>Carlo Santos</h3><p>Visiting Blk 2 Lot 5<br />Aircon repair<br />Today only</p></div><div><svg viewBox="0 0 21 21" shapeRendering="crispEdges" aria-hidden="true"><path fill="#10261e" d="M0 0h7v7H0zM14 0h7v7h-7zM0 14h7v7H0zM9 0h1v3H9zM11 2h2v1h-2zM9 5h3v2H9zM8 8h2v2H8zM12 8h1v3h-1zM15 9h3v1h-3zM19 8h2v3h-2zM0 9h3v1H0zM4 11h3v1H4zM9 12h2v3H9zM13 13h3v2h-3zM18 13h1v3h-1zM9 17h3v1H9zM11 19h4v2h-4zM16 17h2v2h-2zM20 18h1v3h-1z"/><path fill="#f2b134" d="M1 1h5v5H1zM15 1h5v5h-5zM1 15h5v5H1z"/><path fill="#10261e" d="M2 2h3v3H2zM16 2h3v3h-3zM2 16h3v3H2z"/></svg></div></figure>
  <div><h2>The guard already knows</h2><p className="lead">Homeowners send the pass before the visitor arrives. The guard scans it with a phone camera, no extra equipment needed, and the homeowner gets a message at check-in.</p></div></section>

<section className="own"><div className="wrap"><h2>Your subdivision's own address</h2><p>We set up a private portal under your association's name. Your records stay separate from every other association's.</p>
  <p className="sample">yourvillage<span>.{s.root}</span></p><a className="btn" href="/demo/">Book a demo</a></div></section>

<section className="wrap sect" id="start"><h2>Four steps to open your portal</h2><ol className="steps">
  <li><h3>Book a demo</h3><p>We show you around with your own questions. When you're ready, we open your portal and email you a link to set your password.</p></li>
  <li><h3>Import your list</h3><p>Fill in our template with units, owners and unpaid balances, then upload it.</p></li>
  <li><h3>Set your rules</h3><p>Monthly dues, due date, penalty, and where homeowners send payments.</p></li>
  <li><h3>Invite people</h3><p>Officers, guards and homeowners each get their own sign-in by email.</p></li></ol></section>

<section className="wrap sect faq" id="questions"><h2 style={{ fontSize: 36, fontWeight: 800, letterSpacing: "-.02em" }}>Questions boards ask</h2><div>
  <details><summary>Does {s.site} hold our money?</summary><p>No. Homeowners pay your GCash, Maya or bank account directly, or pay cash at the office. {s.site} records the payment and its receipt.</p></details>
  <details><summary>Can homeowners see each other's balances?</summary><p>No. A homeowner sees only their own units. If the board turns on the shared financial report, everyone sees monthly totals and never individual accounts.</p></details>
  <details><summary>What if some homeowners don't use email?</summary><p>Officers can record payments, complaints and visitors for them, and print their statement.</p></details>
  <details><summary>Do we need to install anything?</summary><p>No. It works in the browser on a phone, tablet or computer.</p></details>
  <details><summary>Can we take our data with us?</summary><p>Yes. Officers can download each list as a CSV file that opens in Excel.</p></details>
  <details><summary>What happens after the free {trial} days?</summary><p>The portal pauses and your records are kept. Write to <a href={`mailto:${s.contact}`}>{s.contact}</a> for a subscription that fits your number of units.</p></details></div></section>
</main>
<footer className="wrap foot"><a className="logo" href="/"><Logo />{s.site}</a><a href={`mailto:${s.contact}`}>{s.contact}</a><a href="/find/">Sign in</a></footer>
  </>;
}
