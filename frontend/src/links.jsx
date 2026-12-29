import { useDeferredValue, useMemo, useState } from "react";
import { Head } from "./ui";

const FILTERS = [["all", "All units", () => true], ["owes", "With a balance", (u) => u.owes], ["people", "No people", (u) => !u.people.length], ["cars", "No vehicles", (u) => !u.cars.length], ["wait", "Vehicle to approve", (u) => u.cars.some((c) => c.waiting)]];

const Car = ({ c }) => <li><a className={c.waiting ? "plate wait" : "plate"} href={`/m/vehicles/${c.id}/`} data-side title={c.waiting ? "Waiting for approval" : undefined}>{c.plate}</a><small>{c.make}</small></li>;

// Drawn as a tree: the unit, the people in it, and the vehicles each of them uses.
function Unit({ u, canAdd }) {
  const ids = new Set(u.people.map((p) => p.id)), loose = u.cars.filter((c) => !ids.has(c.who));
  return <article className="node"><header><a href={`/m/units/${u.id}/`} data-side>{u.name}</a>{u.owes ? <span className="badge bad">Owes {u.owes}</span> : <span className="badge">{u.status[0]}</span>}</header>{u.street && <p>{u.street}</p>}
    <ul className="tree">{u.people.map((p) => <li key={p.id}><span className="who"><i className={p.kind} /><a href={`/m/residents/${p.id}/`} data-side>{p.name}</a><small>{p.role}</small></span>
      {u.cars.some((c) => c.who === p.id) && <ul>{u.cars.filter((c) => c.who === p.id).map((c) => <Car key={c.id} c={c} />)}</ul>}</li>)}
      {loose.length > 0 && <li><span className="who"><i /><small>Vehicles with no driver set</small></span><ul>{loose.map((c) => <Car key={c.id} c={c} />)}</ul></li>}</ul>
    {!u.people.length && !u.cars.length && <p>Nobody recorded yet.</p>}
    {(canAdd.residents || canAdd.vehicles) && <footer>{canAdd.residents && <a href={`/m/residents/new/?unit=${u.id}`} data-side>Add person</a>}{canAdd.vehicles && <a href={`/m/vehicles/new/?unit=${u.id}`} data-side>Add vehicle</a>}</footer>}</article>;
}

export function Linked({ units, canAdd }) {
  const [q, setQ] = useState(""), [filter, setFilter] = useState("all"), typed = useDeferredValue(q);
  const index = useMemo(() => units.map((u) => [u, [u.name, u.street, ...u.people.map((p) => p.name), ...u.cars.flatMap((c) => [c.plate, c.make])].join(" ").toLowerCase()]), [units]);
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean), test = FILTERS.find((f) => f[0] === filter)[2];
  const shown = index.filter(([u, text]) => test(u) && words.every((w) => text.includes(w))).map(([u]) => u);
  const blocks = [...new Set(shown.map((u) => u.block))].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  const people = units.reduce((n, u) => n + u.people.length, 0), cars = units.reduce((n, u) => n + u.cars.length, 0);
  return <><Head title="Linked records" sub={`${units.length} units, ${people} people and ${cars} vehicles. Open any of them to see or edit it.`} actions={canAdd.units ? [{ label: "Add unit", href: "/m/units/new/", kind: "primary", panel: true }] : []} />
    <div className="search"><input type="search" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search units, people and plates" placeholder="Unit, name or plate" autoComplete="off" /></div>
    <div className="tabs">{FILTERS.map(([k, l, f]) => { const n = units.filter(f).length; return (k === "all" || n > 0) && <button type="button" key={k} aria-pressed={filter === k} onClick={() => setFilter(k)}>{l} <small>{n}</small></button>; })}</div>
    <ul className="key"><li><i className="owner" />Owner</li><li><i className="tenant" />Tenant</li><li><i className="household" />Household member</li><li><b className="plate">ABC1234</b>Vehicle</li></ul>
    {blocks.map((b) => <section key={b} className="block"><h2>Block {b}</h2><div className="nodes">{shown.filter((u) => u.block === b).map((u) => <Unit key={u.id} u={u} canAdd={canAdd} />)}</div></section>)}
    {!shown.length && <p className="empty">{units.length ? "Nothing matches. Try a different name, plate or filter." : "Add your first unit, or import your whole list from a spreadsheet."}</p>}</>;
}
