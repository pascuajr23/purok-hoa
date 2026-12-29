import { useEffect, useRef, useState } from "react";
import { visit } from "./store";
import { Actions, Form, Head, Links, Narrow, Pager, Search, Table, usePlace, Value } from "./ui";

export function List({ title, sub, path, columns, rows, q, search, status, statuses, page, pages, count, actions, empty }) {
  const query = new URLSearchParams(Object.entries({ q, status }).filter(([, v]) => v)).toString();
  return <><Head title={title} sub={sub}><Actions items={actions} query={query && `&${query}`} /></Head>
    {search && <Search q={q} label={`Search ${title.toLowerCase()}`} path={path} keepParams={{ status }} />}
    {statuses && <div className="tabs">{[["", "All"], ...statuses].map(([v, l]) => {
      const p = new URLSearchParams(Object.entries({ q, status: v }).filter(([, x]) => x)).toString();
      return <a key={v} href={path + (p && `?${p}`)} aria-current={status === v || undefined}>{l}</a>;
    })}</div>}
    {rows.length ? <><Table columns={columns} rows={rows} />{count > 50 && <p className="soft tally">{count.toLocaleString()} in all</p>}<Pager page={page} pages={pages} params={{ q, status }} /></> : <p className="empty">{empty}</p>}</>;
}

export function TablePage({ title, sub, org, actions, columns, rows, foot, empty, extra }) {
  return <>{org && <PrintHead org={org} />}<Head title={title} sub={sub} actions={actions} />
    {rows.length ? <Table columns={columns} rows={rows} foot={foot} /> : <p className="empty">{empty}</p>}
    {extra && <section className="gap thin"><h2>{extra.title}</h2><ul className="rows">{extra.rows.map(([a, b]) => <li key={a} className="split"><span>{a}</span><strong>{b}</strong></li>)}{!extra.rows.length && <li className="soft">{extra.empty}</li>}</ul></section>}</>;
}
export const PrintHead = ({ org }) => <div className="print-only"><strong>{org[0]}</strong>{org.slice(1).filter(Boolean).map((x) => <div key={x}>{x}</div>)}</div>;

export function Detail({ title, back, facts, actions, sections, edit, qr, poll, secret }) {
  const { side } = usePlace(), [editing, setEditing] = useState(!!edit?.open), [form, setForm] = useState(edit?.form), heading = useRef(null), was = useRef(editing);
  useEffect(() => { setForm(edit?.form); setEditing(!!edit?.open); }, [title, edit?.action]);
  useEffect(() => { if (!editing || edit?.open) setForm(edit?.form); }, [edit]);
  useEffect(() => { if (was.current && !editing) heading.current.focus({ preventScroll: true }); was.current = editing; }, [editing]);
  // Mistakes come back as a form page. They belong here, in the form that is already open.
  const keep = (data) => {
    if (data.component === "Form") { setForm(data.props.form); return true; }
    setEditing(!!data.props.edit?.open);
    return false;
  };
  const buttons = edit && !editing ? [...actions.filter((a) => a.kind !== "danger"), { label: edit.label || "Edit", kind: "quiet", edit: true }, ...actions.filter((a) => a.kind === "danger")] : actions;
  return <><div className="head"><div>{!side && back && <p><a href={back[0]}>{back[1]}</a></p>}<h1 tabIndex={-1} ref={heading}>{title}</h1></div></div>
    {editing ? <div className="fade"><Form form={form} submit={edit.submit} action={edit.action} extra={edit.extra} keep={keep} cancel={() => setEditing(false)} /></div> : <div className="fade">
      <EditActions items={buttons} onEdit={() => setEditing(true)} />
      {secret && <Secret link={secret} />}
      {qr && <div className="pass"><div className="qr" dangerouslySetInnerHTML={{ __html: qr.svg }} /><p className="code">{qr.code}</p><p>Send your visitor a screenshot of this code. The guard scans it or types it in at the gate.</p></div>}
      {poll && <Poll {...poll} />}
      <Facts items={facts} />
      {sections.map((s) => <section key={s.title} className="gap"><div className="split"><h2>{s.title}</h2>{s.add && <a href={s.add.href} data-side>{s.add.label}</a>}</div><Links items={s.rows} empty={s.empty || "None recorded."} /></section>)}
    </div>}</>;
}
function EditActions({ items, onEdit }) {
  const i = items.findIndex((a) => a.edit);
  if (i < 0) return <div className="gapless"><Actions items={items} /></div>;
  return <div className="actions gapless"><Actions items={items.slice(0, i)} /><button type="button" className="btn quiet" onClick={onEdit}>{items[i].label}</button><Actions items={items.slice(i + 1)} /></div>;
}
export const Facts = ({ items }) => <dl className="facts">{items.map((f) => <div key={f.label}><dt>{f.label}</dt><dd className={f.strong ? "big" : undefined}>
  {f.file ? <a href={f.href} target={f.href.startsWith("http") ? "_blank" : undefined} rel="noopener" download={!f.href.startsWith("http") || undefined}>{f.href.startsWith("http") ? f.value : "Download"}</a> : f.href ? <a href={f.href} data-side>{f.value}</a> : <Value v={f.value} />}</dd></div>)}</dl>;

function Secret({ link }) {
  const [done, setDone] = useState(false);
  return <div className="note"><strong>Send this link to them privately</strong><p>Whoever opens it can set the password for this account. It works once, for 3 days.</p>
    <div className="copy"><input readOnly value={link} aria-label="Sign-in link" onFocus={(e) => e.target.select()} /><button type="button" className="btn" onClick={() => navigator.clipboard.writeText(link).then(() => setDone(true))}>{done ? "Copied" : "Copy"}</button></div></div>;
}

function Poll({ href, open, choices, units, results, total }) {
  return <section className="poll">
    {units.map(([id, name]) => <Form key={id} form={{ fields: [], errors: [] }} action={href} submit="Cast vote" extra={{ unit: id }}><fieldset><legend>Vote for {name}</legend>{choices.map((c) => <label key={c}><input type="radio" name="choice" value={c} required />{c}</label>)}</fieldset></Form>)}
    {results ? <><h2>{open ? "Results so far" : "Final results"}</h2><ul>{results.map(([c, n, pct]) => <li key={c}>{c}: {n} {n === 1 ? "vote" : "votes"}, {pct}%<Bar value={pct} /></li>)}</ul><p className="soft">{total} {total === 1 ? "unit" : "units"} voted.</p></>
      : !units.length && <p className="soft">Unit owners can vote on this. Results show when voting closes.</p>}</section>;
}
const Bar = ({ value }) => <span className="meter" aria-hidden="true"><i style={{ transform: `scaleX(${value / 100})` }} /></span>;

export function FormPage({ title, sub, note, form, submit, back, actions, problems }) {
  const { side } = usePlace();
  return <><Head title={title} sub={sub} actions={actions} />
    {problems && <div className="note error" role="alert"><strong>{problems.title}</strong><ul>{problems.rows.map((r) => <li key={r}>{r}</li>)}</ul>{problems.more > 0 && `and ${problems.more} more`}</div>}
    {note && <div className="note pre">{note}</div>}
    <Form form={form} submit={submit} cancel={back && !side ? () => visit(back) : undefined} /></>;
}

export function Dashboard({ actions, money, units, waiting, setup, events, leases }) {
  return <><Head title="Dashboard" actions={actions} />
    <dl className="figures">{money && <><div><dt>Collected in {money.month}</dt><dd>{money.collected}</dd></div><div><dt>Billed in {money.month}</dt><dd>{money.billed}</dd></div><div><dt>Total unpaid</dt><dd>{money.owed}</dd></div></>}<div><dt>Units</dt><dd>{units}</dd></div></dl>
    {setup && <section className="after"><h2>Finish setting up</h2><ul className="rows">{setup.map(([done, text, url]) => <li key={text}>{done ? <><span className="badge good">Done</span> {text}</> : <a href={url}>{text}</a>}</li>)}</ul></section>}
    <div className="cols">
      {money && <section><h2>Collection by month</h2><ul className="rows months">{money.months.map((m) => <li key={m.name}><div className="split"><strong>{m.name}</strong><span>{m.rate === null ? "Not billed" : `${m.collected} of ${m.billed}`}</span></div>{m.rate !== null && <Bar value={m.rate} />}</li>)}</ul></section>}
      <div><section><h2>Needs your attention</h2><ul className="rows">{waiting.map(([n, text, url]) => <li key={text} className="split"><a href={url}>{text}</a><strong>{n}</strong></li>)}{!waiting.length && <li className="soft">All caught up.</li>}</ul></section>
        {leases.length > 0 && <section><h2>Leases ending soon</h2><Links items={leases} /></section>}
        {events.length > 0 && <section><h2>Coming up</h2><Links items={events} /></section>}</div>
    </div></>;
}

export function Home({ name, units, news, events, passes, polls, pending, resident }) {
  return <><Head title={`Hi, ${name}`} actions={resident ? [{ label: "File a complaint", href: "/m/complaints/new/", kind: "quiet", panel: true }, { label: "Expect a visitor", href: "/m/passes/new/", kind: "quiet", panel: true }] : []} />
    {units.map((u) => <div key={u.id} className="due"><div>{u.name}<strong>{u.balance}</strong>{u.state > 0 ? "Total to pay" : u.state < 0 ? "Paid in advance" : "All paid. Thank you."}</div>
      <div className="actions"><a className="btn quiet" href={`/statement/${u.id}/`} data-side>See statement</a>{resident && <a className="btn" href={`/m/payments/new/?unit=${u.id}`} data-side>Send a payment</a>}</div></div>)}
    {pending.map((p, i) => <div key={i} className="note">{p}</div>)}
    <div className="cols gap"><section><h2>Announcements</h2><Links items={news} empty="No announcements yet." /></section>
      <div><section><h2>Expected visitors</h2><Links items={passes} empty="No visitors expected." /></section>
        {events.length > 0 && <section><h2>Coming up</h2><Links items={events} /></section>}
        {polls.length > 0 && <section><h2>Open for voting</h2><Links items={polls} /></section>}</div></div></>;
}

export function Statement({ title, sub, org, actions, rows, total, advance, howToPay }) {
  const cols = ["Date", "Details", "Charge", "Payment", "Balance"].map((label, i) => ({ label, num: i > 1 }));
  return <><PrintHead org={org} /><Head title={title} sub={sub} actions={actions} />
    {rows.length ? <Table columns={cols} rows={rows.map((r) => [null, r])} foot={["", advance ? "Paid in advance" : "Total to pay", "", "", total]} /> : <p className="empty">No charges or payments yet.</p>}
    {howToPay && <section className="gap"><h2>How to pay</h2><p className="pre">{howToPay}</p></section>}</>;
}

export const Inbox = ({ items }) => <><Head title="Messages" /><div className="thin"><Links items={items} empty="No messages yet." /></div></>;
export const Empty = ({ title, text }) => <><Head title={title} /><p className="empty">{text}</p></>;

export function Activity({ failed, rows, page, pages }) {
  return <><Head title="Activity log" sub="Every change people make. Nobody can edit this list." />
    {failed.length > 0 && <section className="after"><h2>Messages that failed to send</h2><Links items={failed.map((label) => ({ label }))} /></section>}
    <Links items={rows.map(([label, who, at]) => ({ label, note: `${who}, ${at}` }))} empty="No activity yet." /><Pager page={page} pages={pages} /></>;
}

export function Login({ heading, text, form, next, forgot }) {
  return <Narrow><h1>{heading}</h1><p>{text}</p><Form form={form} submit="Sign in" extra={{ next }} />{forgot && <p className="gap"><a href="/forgot/">Forgot your password?</a></p>}</Narrow>;
}

const ROLE_TEXT = {
  admin: "Everything, including settings and this list.", officer: "All records, money and reports. Can't change settings or staff.", cashier: "Takes payments at the office and prints receipts.",
  collector: "Goes house to house: sees who has a balance, takes payments, logs visits.", guard: "Logs visitors, collects entry fees, checks plates, writes incidents.", resident: "No longer on the staff. Keeps only their homeowner portal.",
};
const LEVELS = [["none", "No access"], ["read", "Can view"], ["create", "Can view and add"], ["manage", "Can view, add and edit"]];

export function Member({ title, email, role: saved, you, active, access, version, roles, defaults, modules, abilities }) {
  const [role, setRole] = useState(saved), [map, setMap] = useState(access);
  const pick = (r) => { setRole(r); setMap(r === saved ? access : defaults[r]); };
  useEffect(() => { setRole(saved); setMap(access); }, [saved, access]);
  const limited = role !== "admin" && role !== "resident", none = { fields: [], errors: [] };
  const groups = [...new Set(modules.map((m) => m[2]))];
  return <><Head title={title} sub={email} />
    {you ? <p className="note">This is you. Another administrator has to change your access.</p> : <>
      <Form form={none} submit="Save permissions" extra={{ what: "access", version }}>
        <fieldset className="roles"><legend>Role</legend>{roles.map(([v, l]) => <label key={v}><input type="radio" name="role" value={v} checked={role === v} onChange={() => pick(v)} /><span><strong>{l}</strong>{ROLE_TEXT[v]}</span></label>)}</fieldset>
        {limited && <div className="fade"><h2>What they can do</h2><p className="soft">Set by the role. Change anything for this person only.</p>
          {abilities.map(([k, l, text]) => <label key={k} className="toggle"><input type="checkbox" name={`access-${k}`} checked={!!map[k]} onChange={(e) => setMap({ ...map, [k]: e.target.checked })} /><span><strong>{l}</strong>{text}</span></label>)}
          <h2>Records they can open</h2>{groups.map((g) => <div key={g} className="levels"><h3>{g}</h3>{modules.filter((m) => m[2] === g).map(([k, l]) => <label key={k}><span>{l}</span>
            <select name={`access-${k}`} value={map[k] || "none"} onChange={(e) => setMap({ ...map, [k]: e.target.value })}>{LEVELS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>)}</div>)}</div>}
      </Form>
      {saved !== "admin" && <section className="gap"><h2>Set a new password</h2><Form form={{ errors: [], fields: [{ name: "password", label: "New password", type: "password", required: true, help: "At least 8 characters. Tell them in person.", errors: [], autocomplete: "new-password" }] }} submit="Set password" extra={{ what: "password" }} /></section>}
      <section className="gap"><h2>Access</h2><Actions items={[{ label: active ? "Remove access" : "Restore access", kind: active ? "danger" : "quiet", post: { what: "active" }, confirm: active ? `${title} won't be able to sign in. Continue?` : null }]} /></section></>}</>;
}
