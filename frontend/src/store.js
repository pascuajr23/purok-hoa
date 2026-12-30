// Moves between pages without reloading. Django decides what each address returns; this only fetches and shows it.
import { useSyncExternalStore } from "react";

let state = { page: null, panel: null, busy: 0, notes: [], online: true, menu: false };
const listeners = new Set();
export const get = () => state;
export function set(patch) { state = { ...state, ...patch }; listeners.forEach((f) => f()); }
export const useStore = () => useSyncExternalStore((f) => (listeners.add(f), () => listeners.delete(f)), get, get);

// Components this bundle can draw. Anything else is loaded as a normal page.
export const registry = {};
// Pages that make sense beside another page. Anything else takes the full width.
export const SIDE = new Set(["Detail", "Form", "Pay", "Receipt", "Statement", "GatePass", "Member"]);

const pages = new Map(); // url -> { at, data } so going back is instant
let csrf = "", turn = 0, panelTurn = 0, dirty = false, noteId = 0, opener = null;
export const setDirty = (v) => { dirty = v; };
const leaveOk = () => !dirty || (window.confirm("Leave without saving? What you typed will be lost.") && !(dirty = false));

const local = (url) => {
  const u = new URL(url, location.origin);
  if (u.origin !== location.origin) throw new Error("That address is on another site.");
  return u.pathname + u.search;
};
const here = () => location.pathname + location.search;
const hashUrl = () => {
  try { const h = decodeURI(location.hash.slice(1)); return h.startsWith("/") && !h.startsWith("//") ? h : ""; } catch { return ""; }
};

export function note(tags, text) {
  const id = ++noteId;
  set({ notes: [...state.notes.slice(-3), { id, tags, text }] });
  if (!tags.includes("error")) setTimeout(() => dropNote(id), 5000);
}
export const dropNote = (id) => set({ notes: state.notes.filter((n) => n.id !== id) });

async function send(url, { body, once, prefetch } = {}) {
  const headers = { "X-Purok": "1" };
  if (body) headers["X-CSRFToken"] = csrf;
  if (once) headers["X-Once"] = once;
  if (prefetch) headers["X-Prefetch"] = "1";
  let res;
  try {
    res = await fetch(local(url), { method: body ? "POST" : "GET", headers, body, signal: AbortSignal.timeout?.(45000) });
  } catch {
    throw new Error("Couldn't reach the server. Check your signal and try again.");
  }
  if (!res.headers.get("content-type")?.includes("json"))
    throw new Error(res.status === 403 ? "Your session changed. Reload the page and try again." : res.status === 413 ? "That file is too large." : "Something went wrong on our side. Try again in a moment.");
  const data = await res.json();
  if (data.error) throw new Error(data.error);
  if (!prefetch) csrf = data.shell.csrf;
  return data;
}

async function load(url) {
  const data = await send(url);
  pages.set(url, { at: Date.now(), data });
  if (pages.size > 60) pages.delete(pages.keys().next().value);
  return data;
}

const waiting = new Map();
export function prefetch(url) {
  const c = navigator.connection;
  if (c?.saveData || /2g/.test(c?.effectiveType || "") || waiting.has(url) || url.startsWith("/inbox") || Date.now() - (pages.get(url)?.at || 0) < 15000) return;
  waiting.set(url, send(url, { prefetch: true }).then((data) => pages.set(url, { at: Date.now(), data }), () => {}).finally(() => waiting.delete(url)));
}
const fresh = async (url) => { await waiting.get(url); const hit = pages.get(url); return hit && Date.now() - hit.at < 4000 ? hit.data : load(url); };

function showPage(data, patch = {}) {
  if (!registry[data.component]) return location.assign(data.url);
  data.flash.forEach(([tags, text]) => note(tags, text));
  document.title = [data.title, data.shell.org || data.shell.site].filter(Boolean).join(" | ");
  set({ page: data, ...patch });
}
async function working(job) {
  set({ busy: state.busy + 1 });
  try { return await job(); } finally { set({ busy: state.busy - 1 }); }
}

// --- the page ---

export async function visit(to, { replace = false } = {}) {
  if (!leaveOk()) return;
  const url = local(to), mine = ++turn, saved = pages.get(url)?.data;
  panelTurn++;
  const go = () => { history[replace ? "replaceState" : "pushState"]({}, "", url); scrollTo(0, 0); };
  if (saved) { go(); showPage({ ...saved, flash: [] }, { panel: null, menu: false }); }
  try {
    const data = await working(() => fresh(url));
    if (mine !== turn) return;
    if (!saved) go();
    if (data.url !== url) history.replaceState({}, "", data.url);
    if (data !== saved) showPage(data, saved ? {} : { panel: null, menu: false });
  } catch (e) { if (mine === turn) note("error", e.message); }
}

// Search as you type: same page, new results, no history entry and no movement.
export async function live(url) {
  const mine = ++turn;
  try {
    const data = await working(() => load(url));
    if (mine !== turn) return;
    history.replaceState(history.state, "", url + location.hash);
    showPage(data);
  } catch (e) { if (mine === turn) note("error", e.message); }
}

export async function refresh() {
  const url = here(), mine = ++turn;
  try { const data = await load(url); if (mine === turn && url === here()) showPage(data); } catch { /* the page still shows what it had */ }
}

// --- the side panel ---

async function fillPanel(url) {
  const mine = ++panelTurn, saved = pages.get(url)?.data;
  set({ panel: { url, data: saved && SIDE.has(saved.component) ? saved : null } });
  try {
    const data = await fresh(url);
    if (mine !== panelTurn) return;
    if (!SIDE.has(data.component)) return showPage(data, { panel: null });
    data.flash.forEach(([t, x]) => note(t, x));
    set({ panel: { url, data: { ...data, flash: [] } } });
  } catch (e) { if (mine === panelTurn) set({ panel: { url, data: null, error: e.message } }); }
}
export function openPanel(to, from = document.activeElement) {
  if (!leaveOk()) return;
  const url = local(to);
  if (!state.panel) opener = from;
  if (state.panel?.url === url) return;
  history.pushState({ depth: (history.state?.depth || 0) + 1 }, "", here() + "#" + url);
  fillPanel(url);
}
export function closePanel() {
  if (!state.panel || !leaveOk()) return;
  const depth = history.state?.depth;
  panelTurn++;
  set({ panel: null });
  depth ? history.go(-depth) : history.replaceState({}, "", here());
  opener?.isConnected && opener.focus({ preventScroll: true });
}
export const retryPanel = () => fillPanel(state.panel.url);

// --- sending ---

// Resolves to the page Django answered with. `keep(data)` may return true to handle it in place, as an open edit form does with errors.
export async function submit(url, body, { side, once, keep } = {}) {
  const data = await working(() => send(url, { body, once }));
  pages.clear();
  if (keep?.(data)) return data;
  dirty = false;
  if (!side) {
    if (data.url !== here()) history.pushState({}, "", data.url);
    showPage(data);
    return data;
  }
  if (SIDE.has(data.component)) {
    data.flash.forEach(([t, x]) => note(t, x));
    set({ panel: { url: data.url, data: { ...data, flash: [] } } });
    history.replaceState(history.state, "", here() + "#" + data.url);
    refresh();
  } else if (data.url.split("?")[0] === location.pathname) {
    closePanel();
    showPage(data);
  } else if (data.component === "Login") {
    location.assign(data.url);
  } else {
    data.flash.forEach(([t, x]) => note(t, x));
    closePanel();
    refresh();
  }
  return data;
}

export function start(first) {
  csrf = first.shell.csrf;
  pages.set(first.url, { at: Date.now(), data: { ...first, flash: [] } });
  set({ page: first });
  first.flash.forEach(([t, x]) => note(t, x));
  const panel = hashUrl();
  if (panel) fillPanel(panel);

  addEventListener("popstate", () => {
    if (!leaveOk()) {
      const { page, panel } = state; // the browser has already moved, so put the entry back
      return history.pushState(panel ? { depth: (history.state?.depth || 0) + 1 } : {}, "", page.url + (panel ? "#" + panel.url : ""));
    }
    const url = here(), side = hashUrl();
    if (url !== state.page.url) {
      const mine = ++turn, saved = pages.get(url)?.data;
      if (saved) showPage({ ...saved, flash: [] });
      working(() => load(url)).then((d) => mine === turn && showPage(d), () => saved || location.reload());
    }
    if (!side) { panelTurn++; state.panel && set({ panel: null }); } else if (side !== state.panel?.url) fillPanel(side);
  });
  addEventListener("beforeunload", (e) => dirty && e.preventDefault());
  addEventListener("online", () => { set({ online: true }); dirty || refresh(); });
  addEventListener("offline", () => set({ online: false }));
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !e.defaultPrevented) state.menu ? set({ menu: false }) : closePanel(); });

  const linkOf = (e) => {
    const a = e.target.closest?.("a[href]");
    if (!a || a.target || a.hasAttribute("download") || a.origin !== location.origin || (a.hash && a.pathname === location.pathname)) return null;
    return a;
  };
  document.addEventListener("click", (e) => {
    const a = !e.defaultPrevented && e.button === 0 && !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) && linkOf(e);
    if (!a) return;
    e.preventDefault();
    const url = a.pathname + a.search;
    a.closest("[data-side]") ? openPanel(url, a) : visit(url);
  });
  let timer;
  const soon = (e) => { clearTimeout(timer); const a = linkOf(e); if (a) timer = setTimeout(() => prefetch(a.pathname + a.search), e.type === "touchstart" ? 0 : 70); };
  document.addEventListener("pointerover", soon, { passive: true });
  document.addEventListener("touchstart", soon, { passive: true });
}
