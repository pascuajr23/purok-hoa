import { Component, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./base.css";
import "./app.css";
import { closePanel, registry, retryPanel, set, start, useStore } from "./store";
import { Busy, Logo, Message, Notes, Place, Plain } from "./ui";
import * as P from "./pages";
import * as D from "./desk";
import { Linked } from "./links";

const BARE = { Login: P.Login, Plain, Message };
Object.assign(registry, BARE, {
  List: P.List, Table: P.TablePage, Detail: P.Detail, Form: P.FormPage, Dashboard: P.Dashboard, Home: P.Home, Statement: P.Statement, Inbox: P.Inbox, Empty: P.Empty, Activity: P.Activity, Member: P.Member,
  Collect: D.Collect, Route: D.Route, Pay: D.Pay, Receipt: D.Receipt, Cash: D.Cash, Gate: D.Gate, GatePass: D.GatePass, Links: Linked,
});

class Safe extends Component {
  state = { broken: false };
  static getDerivedStateFromError() { return { broken: true }; }
  render() { return this.state.broken ? <p className="note error" role="alert">This part couldn't be shown. <button type="button" className="link" onClick={() => location.reload()}>Reload the page</button></p> : this.props.children; }
}
function Show({ data, side }) {
  const C = registry[data.component];
  return <Safe key={data.component + data.url.split("?")[0]}><Place.Provider value={{ side: !!side, url: data.url }}><C {...data.props} /></Place.Provider></Safe>;
}

function Side() {
  const { panel } = useStore(), [last, setLast] = useState(panel), box = useRef(null), open = !!panel;
  if (panel && panel !== last) setLast(panel);
  // After sliding out, forget what it showed.
  useEffect(() => { if (open) return; const t = setTimeout(() => setLast(null), 260); return () => clearTimeout(t); }, [open]);
  useEffect(() => { if (open) { box.current.scrollTop = 0; box.current.querySelector("h1, button")?.focus({ preventScroll: true }); } }, [open, panel?.url, !!panel?.data]);
  return <aside className={open ? "panel on" : "panel"} role="dialog" aria-label={last?.data?.title || "Details"} inert={!open} data-side>
    <div className="panel-bar">{history.state?.depth > 1 && <button type="button" className="link" onClick={() => history.back()}>Back</button>}<button type="button" className="shut" aria-label="Close panel" onClick={closePanel}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg></button></div>
    <div className="panel-body" ref={box}>{last?.data ? <div className="fade" key={last.data.url.split("?")[0] + last.data.component}><Show data={last.data} side /></div>
      : last?.error ? <><p className="note error" role="alert">{last.error}</p><button type="button" className="btn" onClick={retryPanel}>Try again</button></>
        : last && <div className="bones" aria-label="Loading"><i /><i /><i /><i /><i /></div>}</div></aside>;
}

const at = (url, here) => here === url || (url !== "/" && url !== "/platform/" && here.startsWith(url)) || (url === "/platform/" && here.startsWith("/platform/orgs/"));

// Screen readers and keyboards start at the new page's heading.
let first = true;
const arrived = (el) => { if (!el) return; if (!first) el.querySelector("h1")?.focus({ preventScroll: true }); first = false; };

function App() {
  const { page, panel, menu } = useStore(), s = page.shell, here = page.url.split("?")[0], bare = BARE[page.component] || !s.nav;
  if (bare) return <><Busy /><Show data={page} /><Notes /></>;
  return <div className={panel ? "shell with-panel" : "shell"}><Busy />
    <nav className={menu ? "side on" : "side"} aria-label="Main" id="menu"><a className="logo" href={s.logout ? "/platform/" : "/"}><Logo />{s.org}</a>
      <div className="groups">{s.nav.map(([group, links]) => <div key={group}><h2>{group}</h2>{links.map(([url, label]) => <a key={url} href={url} aria-current={at(url, here) ? "page" : undefined}>{label}</a>)}</div>)}</div></nav>
    <button type="button" className="veil" aria-label="Close menu" tabIndex={menu ? 0 : -1} onClick={() => set({ menu: false })} />
    <main><div className="top"><button type="button" className="btn quiet burger" aria-expanded={menu} aria-controls="menu" onClick={() => set({ menu: !menu })}>Menu</button>
      {!s.logout && <a href="/inbox/">Messages{s.unread > 0 && <span className="count">{s.unread}</span>}</a>}<span className="me">{s.user}</span>
      <form method="post" action={s.logout || "/logout/"}><input type="hidden" name="csrfmiddlewaretoken" value={s.csrf} /><button className="link">Sign out</button></form></div>
      <div className="stage fade" key={here + page.component} ref={arrived}><Show data={page} /></div></main>
    <Side /><Notes /></div>;
}

start(JSON.parse(document.getElementById("page").textContent));
createRoot(document.getElementById("root")).render(<App />);
