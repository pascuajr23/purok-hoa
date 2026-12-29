import { createRoot, hydrateRoot } from "react-dom/client";
import "./base.css";
import "./landing.css";
import { registry, start, useStore } from "./store";
import { Busy, Message, Narrow, Notes, Place, Plain, useShell } from "./ui";
import { Landing } from "./landing";

// Goes to another subdomain, so the browser submits it the ordinary way.
function Find({ error }) {
  const s = useShell();
  return <Narrow><h1>Find your association</h1><p>Each association signs in at its own address.</p><form method="post" action="/find/"><input type="hidden" name="csrfmiddlewaretoken" value={s.csrf} />
    <div className="field"><label htmlFor="slug">Association address</label><div className="address"><input id="slug" name="slug" required autoFocus autoCapitalize="none" spellCheck={false} /><span>.{s.root}</span></div>{error && <span className="error" role="alert">{error}</span>}</div><button className="btn">Continue to sign in</button></form></Narrow>;
}
Object.assign(registry, { Landing, Plain, Message, Find });

export function Site() {
  const { page } = useStore(), C = registry[page.component];
  return <Place.Provider value={{ side: false, url: page.url }}><Busy /><C key={page.component} {...page.props} /><Notes /></Place.Provider>;
}

if (typeof document !== "undefined") {
  start(JSON.parse(document.getElementById("page").textContent));
  const root = document.getElementById("root");
  // The main page arrives already drawn, so it can be read before any script has loaded.
  root.firstChild ? hydrateRoot(root, <Site />) : createRoot(root).render(<Site />);
}
