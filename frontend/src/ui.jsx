import { createContext, useContext, useEffect, useRef, useState } from "react";
import { dropNote, live, note, openPanel, setDirty, submit, useStore } from "./store";

// Where a component is being shown: { side: true } inside the panel, plus the address its forms post to.
export const Place = createContext({ side: false, url: "/" });
export const usePlace = () => useContext(Place);
export const useShell = () => useStore().page.shell;

export const Logo = () => <svg viewBox="0 0 26 26" aria-hidden="true"><rect width="11" height="11" rx="2.5" fill="#1f7a4d" /><rect x="15" width="11" height="17" rx="2.5" fill="#f2b134" /><rect y="15" width="11" height="11" rx="2.5" fill="#0f4a34" /><rect x="15" y="21" width="11" height="5" rx="2.5" fill="#1f7a4d" /></svg>;

// Django sends plain text, or [text, tone] for a status.
export const Value = ({ v }) => Array.isArray(v) ? <span className={`badge ${v[1]}`}>{v[0]}</span> : v;

export function Head({ title, sub, actions, children }) {
  return <div className="head"><div><h1 tabIndex={-1}>{title}</h1>{sub && <p>{sub}</p>}</div><Actions items={actions} />{children}</div>;
}

export function Actions({ items, query = "" }) {
  const place = usePlace(), [busy, setBusy] = useState(null);
  if (!items?.length) return null;
  async function run(a) {
    if (a.confirm && !window.confirm(a.confirm)) return;
    setBusy(a.label);
    const body = new FormData();
    for (const k in a.post) body.set(k, a.post[k]);
    body.set("_", "1");
    try { await submit(a.href || place.url, body, { side: place.side, once: crypto.randomUUID?.() }); } catch (e) { note("error", e.message); }
    setBusy(null);
  }
  return <div className="actions">{items.map((a) => {
    const cls = a.kind === "primary" ? "btn" : `btn ${a.kind}`;
    if (a.print) return <button key={a.label} type="button" className={cls} onClick={() => window.print()}>{a.label}</button>;
    if (a.post) return <button key={a.label} type="button" className={cls} disabled={!!busy} onClick={() => run(a)}>{busy === a.label ? "Working…" : a.label}</button>;
    if (a.download) return <a key={a.label} className={cls} href={(a.href.startsWith("?") ? place.url.split("?")[0] : "") + a.href + (a.query ? query : "")} download={a.href.startsWith("?") || undefined} target={a.href.startsWith("http") ? "_blank" : undefined} rel="noopener">{a.label}</a>;
    return <a key={a.label} className={cls} href={(a.href.startsWith("?") ? place.url.split("?")[0] : "") + a.href} data-side={a.panel || undefined}>{a.label}</a>;
  })}</div>;
}

export function Field({ f, id }) {
  const wrong = f.errors.length > 0, props = {
    id, name: f.name, required: f.required && f.type !== "file", autoComplete: f.autocomplete, "aria-invalid": wrong || undefined, "aria-describedby": f.help || wrong ? `${id}-more` : undefined,
  };
  let input;
  if (f.type === "select") input = <select {...props} defaultValue={f.value}>{f.choices.map(([v, l]) => <option key={v} value={v}>{v ? l : "Choose…"}</option>)}</select>;
  else if (f.type === "textarea") input = <textarea {...props} rows={4} defaultValue={f.value} maxLength={f.maxlength} />;
  else if (f.type === "checkbox") input = <input {...props} type="checkbox" defaultChecked={!!f.value} />;
  else if (f.type === "file") input = <><input {...props} type="file" accept={f.accept} />{f.value && !f.required && <label className="inline"><input type="checkbox" name={`${f.name}-clear`} />Remove the current file</label>}</>;
  else input = <input {...props} type={f.type} defaultValue={f.value} maxLength={f.maxlength} min={f.min} max={f.max} step={f.step} inputMode={f.type === "number" ? "decimal" : undefined} autoCapitalize={f.type === "email" ? "none" : undefined} />;
  const more = (f.help || wrong) && <div id={`${id}-more`} className="more">{wrong && <span className="error">{f.errors.join(" ")}</span>}{f.help && <span className="hint">{f.help}</span>}</div>;
  if (f.type === "checkbox") return <div className="field check">{input}<label htmlFor={id}>{f.label}</label>{more}</div>;
  return <div className="field"><label htmlFor={id}>{f.label}{!f.required && <span className="hint"> (optional)</span>}</label>{input}{more}</div>;
}

const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);

// Any Django form. What was typed stays put when the signal drops, and sending again can't save it twice.
export function Form({ form, submit: label, action, extra, keep, cancel, skip = [], children, hidden }) {
  const place = usePlace(), box = useRef(null), once = useRef(null), typed = useRef(false), sending = useRef(false);
  const [busy, setBusy] = useState(false), [failed, setFailed] = useState(""), [shown, setShown] = useState({ form, v: 0, version: form.version });
  useEffect(() => {
    // Fresher data from the server replaces the fields only while nobody has touched them.
    // The version moves with them, or when the server has just answered this form, so stale typing is never passed off as fresh.
    const answered = form.errors.length > 0 || form.fields.some((f) => f.errors.length);
    setShown((s) => (s.form === form ? s : { form, v: typed.current ? s.v : s.v + 1, version: typed.current && !answered ? s.version : form.version }));
    if (answered) requestAnimationFrame(() => box.current?.querySelector("[aria-invalid], .note.error")?.focus());
  }, [form]);
  useEffect(() => () => { if (typed.current) setDirty(false); }, []);
  async function send(e) {
    e.preventDefault();
    if (sending.current) return; // state is too slow to stop a double tap
    sending.current = true;
    setBusy(true); setFailed("");
    once.current ||= newKey();
    try {
      const data = await submit(action || place.url, new FormData(e.currentTarget, e.nativeEvent.submitter), { side: place.side, once: once.current, keep });
      if (!hasErrors(data.props)) { once.current = null; typed.current = false; setDirty(false); setShown((s) => ({ ...s, v: s.v + 1, version: s.form.version })); }
    } catch (err) { setFailed(`${err.message} What you typed is still here.`); }
    sending.current = false;
    setBusy(false);
  }
  return <form ref={box} key={shown.v} className="form" onSubmit={send} onInput={() => { typed.current = true; setDirty(true); }}>
    {shown.form.errors.length > 0 && <div className="note error" role="alert" tabIndex={-1}>{shown.form.errors.join(" ")}</div>}
    {Object.entries(extra || {}).map(([k, v]) => <input key={k} type="hidden" name={k} value={v} />)}
    {shown.version && <input type="hidden" name="version" value={shown.version} />}
    {hidden}
    {shown.form.fields.filter((f) => !skip.includes(f.name)).map((f) => <Field key={f.name} f={f} id={`${place.side ? "p" : "f"}-${f.name}`} />)}
    {children}
    {failed && <div className="note error" role="alert">{failed}</div>}
    <div className="actions"><button className="btn" disabled={busy}>{busy ? "Saving…" : label}</button>{cancel && <button type="button" className="btn quiet" onClick={cancel}>Cancel</button>}</div>
  </form>;
}
const hasErrors = (props) => Object.values(props).some((v) => v && typeof v === "object" && ((v.fields && (v.errors.length || v.fields.some((f) => f.errors.length))) || (v.form?.fields && hasErrors(v))));

export function Search({ q, label, path, keepParams = {} }) {
  const timer = useRef(0);
  const go = (v) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      const p = new URLSearchParams(Object.entries({ ...keepParams, q: v }).filter(([, x]) => x));
      live(path + ([...p].length ? `?${p}` : ""));
    }, 260);
  };
  useEffect(() => () => clearTimeout(timer.current), []);
  return <form className="search" role="search" onSubmit={(e) => { e.preventDefault(); go(e.currentTarget.q.value); }}>
    <input type="search" name="q" defaultValue={q} aria-label={label} placeholder={label} autoComplete="off" onChange={(e) => go(e.target.value)} /></form>;
}

export function Table({ columns: given, rows, foot }) {
  const columns = given.map((c) => ({ ...c, label: c.label.charAt(0).toUpperCase() + c.label.slice(1) }));
  const open = (e, href) => { if (href && !e.target.closest("a, button") && !String(getSelection())) openPanel(href); };
  return <div className="scroll"><table><thead><tr>{columns.map((c, i) => <th key={i} scope="col" className={c.num ? "num" : undefined}>{c.label}</th>)}</tr></thead>
    <tbody>{rows.map(([href, cells], i) => <tr key={href || i} className={href ? "open" : undefined} onClick={(e) => open(e, href)}>
      {cells.map((c, j) => <td key={j} className={columns[j].num ? "num" : undefined} data-label={columns[j].label}>{j === 0 && href ? <a href={href} data-side>{c || "Open"}</a> : <Value v={c} />}</td>)}</tr>)}</tbody>
    {foot && <tfoot><tr>{foot.map((c, j) => <td key={j} className={columns[j].num ? "num" : undefined} data-label={columns[j].label}>{c}</td>)}</tr></tfoot>}</table></div>;
}

export const Links = ({ items, empty }) => <ul className="rows">{items.map((x, i) => <li key={x.href || i}><div className="split"><span>{x.href ? <a href={x.href} data-side>{x.new ? <strong>{x.label}</strong> : x.label}</a> : x.label}</span>
  {(x.note || x.badge) && <span className="aside">{x.note} {x.badge && <Value v={x.badge} />}</span>}</div>{x.text && <p>{x.text}</p>}</li>)}{!items.length && <li className="soft">{empty}</li>}</ul>;

export function Pager({ page, pages, params = {} }) {
  const place = usePlace();
  if (!(pages > 1)) return null;
  const to = (n) => `${place.url.split("?")[0]}?${new URLSearchParams(Object.entries({ ...params, page: n }).filter(([, v]) => v))}`;
  return <div className="actions pager">{page > 1 && <a className="btn quiet" href={to(page - 1)}>Previous</a>}<span>Page {page} of {pages}</span>{page < pages && <a className="btn quiet" href={to(page + 1)}>Next</a>}</div>;
}

export function Narrow({ children, home = "/" }) {
  const s = useShell();
  return <main className="narrow"><a className="logo" href={home}><Logo />{s.org || s.site}</a>{children}</main>;
}
export function Plain({ heading, text, form, submit: label }) {
  return <Narrow><h1>{heading}</h1><p>{text}</p><Form form={form} submit={label} /></Narrow>;
}
export function Message({ heading, text, link }) {
  return <Narrow><h1>{heading}</h1><p>{text}</p>{link && <a className="btn" href={link[0]}>{link[1]}</a>}</Narrow>;
}
export const Notes = () => {
  const { notes, online } = useStore();
  return <div className="toasts" role="status" aria-live="polite">{!online && <div className="toast error">You're offline. This page will catch up when the signal returns.</div>}
    {notes.map((n) => <div key={n.id} className={`toast ${n.tags}`}><span>{n.text}</span><button type="button" aria-label="Dismiss" onClick={() => dropNote(n.id)}>×</button></div>)}</div>;
};
export const Busy = () => <div className={useStore().busy ? "busy on" : "busy"} aria-hidden="true" />;
