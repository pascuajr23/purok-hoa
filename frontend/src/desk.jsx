import { useMemo, useState } from "react";
import { closePanel } from "./store";
import { Actions, Form, Head, Links, Search, Table, usePlace, Value } from "./ui";
import { Facts, PrintHead } from "./pages";

const Held = ({ amount }) => <p className="held">Cash you're holding <strong>{amount}</strong></p>;

export function Collect({ q, found, today, total, count, onHand }) {
  return <><Head title="Accept payments" sub="Find the unit, then take the payment."><Held amount={onHand} /></Head>
    <Search q={q} label="Name, block and lot, or street" path="/collect/" />
    {q && <ul className="picks">{found.map((u) => <li key={u.href}><a href={u.href} data-side><span><strong>{u.label}</strong>{u.note}</span><b className={u.owes ? "owes" : ""}>{u.amount}</b></a></li>)}{!found.length && <li className="empty">No unit matches “{q}”. Try the family name, or block and lot like 2 5.</li>}</ul>}
    <section className="gap"><div className="split"><h2>You took today</h2><span>{count} {count === 1 ? "payment" : "payments"}, {total} in cash</span></div>
      {today.length ? <Table columns={[{ label: "Unit" }, { label: "Paid through" }, { label: "Status" }, { label: "Amount", num: true }]} rows={today} /> : <p className="empty">Nothing yet today.</p>}</section></>;
}

export function Route({ stops, total, onHand }) {
  const streets = useMemo(() => [...new Set(stops.map((s) => s.street))], [stops]);
  const [street, setStreet] = useState(""), [hide, setHide] = useState(true);
  const left = stops.filter((s) => (!street || s.street === street) && !(hide && s.today));
  const done = stops.filter((s) => s.today).length;
  return <><Head title="Collection route" sub={`${stops.length} houses with a balance, ${total} in all.`}><Held amount={onHand} /></Head>
    {stops.length > 0 && <div className="tabs"><button type="button" aria-pressed={!street} onClick={() => setStreet("")}>All streets</button>{streets.map((s) => <button type="button" key={s} aria-pressed={street === s} onClick={() => setStreet(s)}>{s}</button>)}
      {done > 0 && <label className="inline"><input type="checkbox" checked={hide} onChange={(e) => setHide(e.target.checked)} />Hide {done} visited today</label>}</div>}
    {streets.filter((s) => left.some((x) => x.street === s)).map((s) => <section key={s} className="street"><h2>{s}</h2><ul className="picks">{left.filter((x) => x.street === s).map((u) => <li key={u.href}><a href={u.href} data-side>
      <span><strong>{u.label}</strong>{u.note}{u.visit && <em><Value v={u.visit} /> {u.visit[2]}</em>}</span><b className="owes">{u.amount}</b></a></li>)}</ul></section>)}
    {!left.length && <p className="empty">{stops.length ? "You've been to every house on this list today." : "Nobody has a balance. There's nothing to collect."}</p>}</>;
}

export function Pay({ title, sub, phone, balance, owes, items, pay, visit, visits, statement }) {
  const wrong = visit?.fields.some((f) => f.errors.length);
  const [tab, setTab] = useState(wrong ? "visit" : "pay"), [method, setMethod] = useState(() => pay.fields.find((f) => f.name === "method")?.value || "cash");
  const shown = { ...pay, fields: pay.fields.map((f) => (f.name === "reference" ? { ...f, required: method !== "cash" } : f)) };
  return <><Head title={title} sub={sub}>{phone && <a className="btn quiet" href={`tel:${phone}`} target="_self">Call {phone}</a>}</Head>
    <div className="owed"><span>{owes ? "Total to pay" : "Nothing to pay"}</span><strong>{balance}</strong><a href={statement} data-side>Statement</a></div>
    {items.length > 0 && <ul className="rows after">{items.map(([d, due, left], i) => <li key={i} className="split"><span>{d}<small>Due {due}</small></span><strong>{left}</strong></li>)}</ul>}
    {visit && <div className="tabs"><button type="button" aria-pressed={tab === "pay"} onClick={() => setTab("pay")}>Take payment</button><button type="button" aria-pressed={tab === "visit"} onClick={() => setTab("visit")}>No payment today</button></div>}
    {tab === "pay" ? <div className="fade" onChange={(e) => e.target.name === "method" && setMethod(e.target.value)}><Form form={shown} submit="Save payment" extra={{ what: "pay" }} skip={method === "cash" ? ["reference"] : []} /></div>
      : <div className="fade"><Form form={visit} submit="Save visit" extra={{ what: "visit" }} /></div>}
    {visits.length > 0 && <section className="gap"><h2>Earlier visits</h2><Links items={visits.map(([label, text, note]) => ({ label, text, note }))} /></section>}</>;
}

export function Receipt({ org, number, amount, status, facts, note }) {
  const { side } = usePlace();
  return <div className="receipt"><PrintHead org={org} /><div className="tick" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg></div>
    <h1 tabIndex={-1}>{amount}</h1><p className="soft">Receipt {number}</p><Value v={status} />
    <Facts items={facts.map(([label, value]) => ({ label, value }))} /><p className="soft">{note}</p>
    <div className="actions"><button type="button" className="btn" onClick={() => window.print()}>Print receipt</button>{side && <button type="button" className="btn quiet" onClick={closePanel}>Done</button>}</div></div>;
}

export function Cash({ held, past }) {
  return <><Head title="Cash turnover" sub="Count the cash with the person who collected it, then receive it here." />
    <ul className="picks after">{held.map((h) => <li key={h.id}><div><span><strong>{h.name}</strong>{h.role}, {h.items} {h.items === 1 ? "payment" : "payments"}</span><b>{h.amount}</b>
      {h.own ? <small>Someone else has to receive this.</small> : <Actions items={[{ label: "Receive", href: "/cash/", kind: "primary", post: { member: h.id, amount: h.raw }, confirm: `Did you count ${h.amount} from ${h.name}?` }]} />}</div></li>)}
      {!held.length && <li className="empty">Nobody is holding cash.</li>}</ul>
    {past.length > 0 && <section><h2>Received before</h2><Table columns={[{ label: "When" }, { label: "From" }, { label: "Received by" }, { label: "Payments", num: true }, { label: "Amount", num: true }]} rows={past} /></section>}</>;
}

export function Gate({ q, form, types, passes, vehicles, onHand }) {
  const typed = form.fields.find((f) => f.name === "type").value;
  const [type, setType] = useState(typed || String(types[0]?.[0] || "")), kind = types.find((t) => String(t[0]) === type), fee = kind && Number(kind[2]) > 0;
  return <><Head title="Gate"><Held amount={onHand} /></Head>
    <div className="cols gate"><section><h2>Log a visitor</h2>
      <Form form={form} submit={fee ? `Collect ${kind[3]} and let in` : "Let in"} skip={["type", "date"]} hidden={types.length > 0 && <fieldset className="chips"><legend>Who is it?</legend>{types.map(([id, name, , f]) => <label key={id}><input type="radio" name="type" value={id} checked={type === String(id)} onChange={() => setType(String(id))} /><span>{name}{Number(types.find((t) => t[0] === id)[2]) > 0 && <small>{f}</small>}</span></label>)}</fieldset>}>
        {fee && <label className="toggle"><input type="checkbox" name="waive" /><span><strong>No fee this time</strong>The activity log shows that you waived it.</span></label>}
      </Form></section>
      <section><Search q={q} label="Pass code, visitor or plate" path="/gate/" />
        {vehicles.length > 0 && <div className="after"><h2>Registered vehicles</h2><ul className="rows">{vehicles.map((v) => <li key={v.label} className="split"><span><b className="plate">{v.label}</b> {v.note}</span><span>{v.unit}</span></li>)}</ul></div>}
        <h2>{q ? "Passes for today" : "Today's visitors"}</h2>
        <ul className="picks">{passes.map((p) => <li key={p.code}><div><span><strong><a href={`/gate/${p.code}/`} data-side>{p.visitor}</a></strong>{[p.unit, p.type, p.plate, p.time, p.fee && `${p.fee} paid`].filter(Boolean).join(", ")}</span>
          {p.inside ? <Actions items={[{ label: "Mark as left", href: `/gate/${p.code}/`, kind: "quiet", post: { move: "out", back: 1 } }]} /> : <Value v={p.status} />}</div></li>)}
          {!passes.length && <li className="empty">{q ? `No pass for today matches “${q}”.` : "No visitors yet today."}</li>}</ul></section></div></>;
}

export function GatePass({ title, status, problem, move, fee, facts }) {
  const [waive, setWaive] = useState(false), charge = move === "in" && fee && !waive;
  return <><Head title={title}><Value v={status} /></Head>{problem && <div className="note error" role="alert">{problem}</div>}<Facts items={facts} />
    {move === "in" && fee && <label className="toggle"><input type="checkbox" checked={waive} onChange={(e) => setWaive(e.target.checked)} /><span><strong>No {fee} entry fee this time</strong>The activity log shows that you waived it.</span></label>}
    {move && <div className="gap"><Actions items={[{ label: move === "out" ? "Mark as left" : charge ? `Collect ${fee} and let in` : "Let in", href: "", kind: "primary", post: { move, ...(waive ? { waive: 1 } : {}) } }]} /></div>}</>;
}
