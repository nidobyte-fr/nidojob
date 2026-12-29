"use strict";
importScripts("words.js");
/* L'extension ne demande rien aux sites d'emploi : elle copie la page déjà affichée, seulement
   quand vous cliquez, et la remet à l'onglet NidoJob ouvert dans ce navigateur. */

/* --- Exécuté dans la page d'offres ------------------------------------- */
function capturePage() {
  const SKIP = new Set(["NIDOJOB-PICK", "SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "IFRAME", "OBJECT", "EMBED", "SVG", "CANVAS", "VIDEO", "AUDIO", "IMG", "PICTURE", "LINK", "META", "BASE",
    // Rien de ce qui est saisi dans un formulaire ne quitte la page.
    "INPUT", "TEXTAREA", "SELECT"]);
  const KEEP = ["class", "id", "title", "datetime", "content", "itemprop", "itemtype", "itemscope", "role"];
  const out = document.implementation.createHTMLDocument("");
  const copy = (node, into) => {
    if (node.nodeType === Node.TEXT_NODE) { into.append(out.createTextNode(node.data)); return; }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const tag = node.tagName.toUpperCase();
    if (tag === "SCRIPT" && node.type === "application/ld+json") {
      const data = out.createElement("script"); data.type = node.type; data.textContent = node.textContent; into.append(data); return;
    }
    if (tag === "META" && node.hasAttribute("itemprop")) { /* donnée de l'annonce */ } else if (SKIP.has(tag)) return;
    let made;
    try { made = out.createElement(tag.toLowerCase()); } catch { made = out.createElement("div"); }
    for (const name of KEEP) if (node.hasAttribute(name)) made.setAttribute(name, node.getAttribute(name));
    if (tag === "A" && typeof node.href === "string" && /^https?:/.test(node.href)) made.setAttribute("href", node.href);
    into.append(made);
    // Certains sites affichent l'annonce dans un composant séparé.
    if (node.shadowRoot) node.shadowRoot.childNodes.forEach(n => copy(n, made));
    node.childNodes.forEach(n => copy(n, made));
  };
  out.title = document.title;
  document.head.querySelectorAll('script[type="application/ld+json"]').forEach(n => copy(n, out.head));
  document.body.childNodes.forEach(n => copy(n, out.body));
  return { url: location.href, html: "<!DOCTYPE html>" + out.documentElement.outerHTML };
}

/* --- Exécuté dans la page d'offres : l'utilisateur montre une offre ----- */
function pickExample(words) {
  if (window.__nidojobPick) window.__nidojobPick();
  const parts = (e, among) => e.tagName.toLowerCase() + [...e.classList].filter(c => !among || among.every(x => x.classList.contains(c))).map(c => "." + CSS.escape(c)).join("");
  const http = a => /^https?:/.test(a.href || "") && a.href.split("#")[0] !== location.href.split("#")[0];
  const linkIn = e => (e.matches("a[href]") && http(e)) || [...e.querySelectorAll("a[href]")].some(http);
  const parent = e => e.parentElement;   // ne sort pas d'un composant séparé
  /* Titre visé : l'intertitre, ou le lien s'il porte lui-même le texte. Dans une carte entièrement cliquable, le morceau cliqué. */
  const titleOf = e => {
    const head = e.closest("h1,h2,h3,h4,h5,h6"), a = e.closest("a[href]"); if (head) return head;
    if (a && [...a.childNodes].some(n => n.nodeType === Node.TEXT_NODE && n.data.trim())) return a;
    while (parent(e) && parent(e).textContent.trim() === e.textContent.trim() && !e.matches("a[href]")) e = parent(e);
    return e;
  };
  const count = (e, sel) => { try { return e.querySelectorAll(sel).length; } catch { return 0; } };
  /* Adresse d'un bloc : ses classes, complétées par ses parents jusqu'à un repère. */
  function pathTo(card, peers) {
    let out = parts(card, peers), up = parent(card), marked = out.includes(".");
    for (let i = 0; up && !["BODY", "HTML"].includes(up.tagName) && i < 6 && !(marked && i > 0); i++, up = parent(up)) {
      const id = up.id && !/\d/.test(up.id) ? "#" + CSS.escape(up.id) : "";
      const mark = up.tagName.toLowerCase() + id + (id ? "" : [...up.classList].map(c => "." + CSS.escape(c)).join(""));
      out = mark + " > " + out; marked = marked || /[.#]/.test(mark);
    }
    return out;
  }
  function ruleFor(clicked) {
    const title = titleOf(clicked), root = title.getRootNode(), tag = title.tagName.toLowerCase();
    let best = null;
    // Le bon bloc est celui dont le modèle retrouve le plus de titres différents dans toute la page.
    for (let card = title; card && !["BODY", "HTML", "MAIN"].includes(card.tagName); card = parent(card)) {
      if (!linkIn(card) && !card.closest("a[href]")) continue;
      const own = card === title, wide = /^h[1-6]$/.test(tag) ? tag : parts(title);
      const peers = [...card.parentNode.children].filter(x => x.tagName === card.tagName && (own || count(x, wide) || count(x, tag)) && (linkIn(x) || x.closest("a[href]"))
        && (!card.classList.length || !x.classList.length || [...card.classList].some(c => x.classList.contains(c))));
      let inside = "";
      if (!own) {
        // Ne garde du titre que les classes présentes dans la plupart des blocs : « nouveau » ou « vu » varient.
        const common = [...title.classList].filter(c => peers.filter(p => count(p, tag + "." + CSS.escape(c))).length >= peers.length * 0.8);
        const options = [tag, tag + common.map(c => "." + CSS.escape(c)).join("")];
        if (["a", "div", "span", "p"].includes(tag)) options.reverse();
        let chain = parts(title), up = parent(title);
        while (up && up !== card) { chain = parts(up) + " > " + chain; up = parent(up); }
        inside = [...options, chain].find(sel => card.querySelector(sel) === title);
        if (!inside) continue;
      }
      const found = { root, rule: { item: pathTo(card, peers), title: inside } }, all = matches(found);
      const names = new Set(all.map(e => e.textContent.trim())), score = 2 * names.size - all.length;
      if (names.size > 1 && (!best || score > best.score)) best = { ...found, score };
    }
    return best;
  }
  const matches = ({ root, rule }) => [...root.querySelectorAll(rule.item)].map(c => rule.title ? c.querySelector(rule.title) : c).filter(Boolean);

  /* Le bandeau vit dans un composant fermé : le style de la page ne l'atteint pas, et il n'est pas copié. */
  const host = document.createElement("nidojob-pick"), box = host.attachShadow({ mode: "closed" });
  host.style.cssText = "all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none";
  const make = (tag, props, ...kids) => { const e = document.createElement(tag); Object.assign(e, props); e.append(...kids.filter(Boolean)); return e; };
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(`.bar { pointer-events:auto; position:fixed; bottom:12px; left:50%; transform:translateX(-50%); box-sizing:border-box; width:min(560px, calc(100vw - 24px)); max-height:60vh; overflow:auto; padding:14px 16px; border-radius:12px; background:#fff; color:#1b2420; border:1px solid #d8dfdb; box-shadow:0 8px 30px #0004; font:14px/1.45 system-ui,sans-serif; }
    b { font-size:15px; } p { margin:4px 0 0; color:#5d6b65; } p.err { color:#a3341f; } .row { display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; }
    button { padding:8px 14px; border:1px solid #d8dfdb; border-radius:8px; background:transparent; color:inherit; font:inherit; font-weight:600; cursor:pointer; } button.main { background:#0f6b52; border-color:#0f6b52; color:#fff; } button:focus-visible, input:focus-visible { outline:2px solid #0f6b52; outline-offset:2px; }
    label { display:block; margin-top:10px; font-weight:600; } input { box-sizing:border-box; width:100%; margin-top:4px; padding:8px 10px; border:1px solid #d8dfdb; border-radius:8px; background:transparent; color:inherit; font:inherit; } ul { margin:6px 0 0; padding-left:18px; }
    .mark { position:fixed; box-sizing:border-box; border:2px solid #0f6b52; border-radius:4px; background:#0f6b5222; } .mark.hover { border-style:dashed; }
    @media (prefers-color-scheme:dark) { .bar { background:#19201d; color:#e6ece9; border-color:#33403a; } p { color:#9aa8a2; } p.err { color:#f0987f; } button, input { border-color:#33403a; } button.main { background:#5ccaa3; border-color:#5ccaa3; color:#0d1a15; } }`);
  box.adoptedStyleSheets = [sheet];
  const marks = make("div", {}), bar = make("div", { className: "bar" }); bar.setAttribute("role", "dialog"); bar.setAttribute("aria-label", "NidoJob"); box.append(marks, bar);
  document.documentElement.append(host);
  let hover = null, chosen = null, timer = 0;
  const outline = (e, name) => { const r = e.getBoundingClientRect(); if (r.width && r.bottom > 0 && r.top < innerHeight) { const m = make("div", { className: name }); m.style.cssText = `left:${r.left - 3}px;top:${r.top - 3}px;width:${r.width + 6}px;height:${r.height + 6}px`; marks.append(m); } };
  const paint = () => { cancelAnimationFrame(timer); timer = requestAnimationFrame(() => { marks.replaceChildren(); if (chosen) matches(chosen).forEach(e => outline(e, "mark")); else if (hover) outline(hover, "mark hover"); }); };
  const mine = e => e.composedPath().includes(host), under = e => { const t = e.composedPath()[0]; return t instanceof Element ? t : null; };
  const button = (text, run, main) => make("button", { type: "button", className: main ? "main" : "", textContent: text, onclick: run });
  const say = (...kids) => bar.replaceChildren(...kids.filter(Boolean));
  const listen = { mousemove: e => { if (chosen) return; const t = mine(e) ? null : under(e); hover = t && titleOf(t); paint(); },
    keydown: e => { if (e.key === "Escape") { e.preventDefault(); stop(); } }, scroll: paint, resize: paint };
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "auxclick", "dblclick"]) listen[type] = e => { if (!mine(e)) { e.preventDefault(); e.stopImmediatePropagation(); } };
  listen.click = e => {
    if (mine(e)) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const t = under(e); if (t && !chosen) choose(t);
  };
  for (const [type, run] of Object.entries(listen)) addEventListener(type, run, { capture: true, passive: false });
  function stop() { for (const [type, run] of Object.entries(listen)) removeEventListener(type, run, { capture: true }); cancelAnimationFrame(timer); host.remove(); delete window.__nidojobPick; }
  window.__nidojobPick = stop;
  function begin(problem) {
    chosen = hover = null; paint();
    say(make("b", { textContent: words.show }), make("p", { textContent: problem || words.showHelp, className: problem ? "err" : "" }), make("div", { className: "row" }, button(words.cancel, stop)));
  }
  function choose(t) {
    const found = ruleFor(t);
    if (!found) { begin(words.alone); return; }
    chosen = found; paint();
    const n = matches(found).length;
    say(make("b", { textContent: words.found.replace("{n}", n) }), make("p", { textContent: words.check }), make("div", { className: "row" }, button(words.send, () => deliverIt(), true), button(words.again, () => begin()), button(words.cancel, stop)));
    bar.querySelector("button").focus({ preventScroll: true });
  }
  async function deliverIt(name) {
    say(make("b", { textContent: words.sending }));
    const r = await chrome.runtime.sendMessage({ do: "picked", rule: chosen.rule, name }).catch(() => null);
    if (!r || r.error) { say(make("b", { textContent: words.failed }), make("p", { className: "err", textContent: (r && r.error) || words.noAnswer }), make("div", { className: "row" }, button(words.again, () => begin()), button(words.close, stop))); return; }
    if (r.kind === "new") {
      const input = make("input", { value: r.company || "", maxLength: 80, onkeydown: e => { if (e.key === "Enter") go(); } }), go = () => input.value.trim() ? deliverIt(input.value.trim()) : input.focus();
      say(make("b", { textContent: words.found.replace("{n}", r.total) }), make("ul", {}, ...r.sample.map(t => make("li", { textContent: t }))), make("label", {}, words.name, input), make("div", { className: "row" }, button(words.add, go, true), button(words.again, () => begin()), button(words.cancel, stop)));
      input.select(); return;
    }
    say(make("b", { textContent: words.done.replace("{n}", r.read).replace("{new}", r.added) }), make("p", { textContent: words.kept }), make("div", { className: "row" }, button(words.close, stop, true)));
  }
  begin();
}

/* --- Exécuté dans l'onglet NidoJob ------------------------------------- */
const isNidojob = () => document.documentElement.hasAttribute("data-nidojob");
async function deliver(page) {
  if (!document.documentElement.hasAttribute("data-nidojob")) return null;
  try {
    const r = await fetch(new URL("api/capture", location.href), { method: "POST", headers: { "Content-Type": "application/json", "X-NidoJob": "1" }, body: JSON.stringify(page) });
    const data = await r.json().catch(() => ({}));
    if (r.ok) return data;
    if (r.status === 401) return { error: "Connectez-vous d'abord à NidoJob dans son onglet." };
    if (r.status === 404) return { error: "Mettez NidoJob à jour : cette version ne reçoit pas encore les pages." };
    return { error: typeof data.detail === "string" ? data.detail : r.status === 422 || r.status === 413 ? "Cette page est trop volumineuse." : "NidoJob a répondu par une erreur " + r.status };
  } catch { return { error: "NidoJob ne répond pas. Rechargez son onglet, puis réessayez." }; }
}

/* --- Liaison avec NidoJob ---------------------------------------------- */
const pattern = origin => origin + "/*";
async function frameOf(tabId) {
  try {
    const found = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: isNidojob });
    const hit = found.find(f => f.result);
    return hit ? { tabId, frameId: hit.frameId } : null;
  } catch { return null; }   // onglet fermé, en veille ou non autorisé
}
/* Adresses reliées et toujours autorisées, la plus récente d'abord. */
async function links() {
  const { links: all = [] } = await chrome.storage.local.get("links");
  const ok = await Promise.all(all.map(l => chrome.permissions.contains({ origins: [pattern(l.origin)] })));
  return all.filter((_, i) => ok[i]);
}
async function openNidojob(known) {
  for (const { origin } of known) {
    for (const tab of await chrome.tabs.query({ url: pattern(origin) })) {
      const frame = tab.discarded ? null : await frameOf(tab.id);
      if (frame) return frame;
    }
  }
  return null;
}
async function reachNidojob() {
  const known = await links();
  if (!known.length) return null;
  const ready = await openNidojob(known);
  if (ready) return ready;
  // Aucun onglet NidoJob : on l'ouvre à côté, sans quitter la page d'offres.
  const tab = await chrome.tabs.create({ url: known[0].url, active: false });
  for (let i = 0; i < 40; i++) {
    await new Promise(z => setTimeout(z, 500));
    const frame = await frameOf(tab.id);
    if (frame) return frame;
  }
  return null;
}

const WORDS = {
  show: "Cliquez sur le titre d'une offre", showHelp: "NidoJob retrouvera les autres offres présentées de la même façon. Échap pour annuler.",
  alone: "Aucune autre offre n'est présentée comme cet élément. Cliquez sur le titre d'une offre, dans une liste d'au moins deux offres.",
  found: "{n} offres repérées", check: "Vérifiez les cadres verts : ils doivent entourer les titres des offres, et rien d'autre.", send: "Envoyer", again: "Recommencer", cancel: "Annuler", close: "Fermer",
  sending: "Envoi à NidoJob", failed: "L'envoi n'a pas abouti", noAnswer: "NidoJob n'a pas répondu. Rechargez cette page, puis réessayez.", name: "Nom de l'entreprise ou du site", add: "Ajouter à NidoJob",
  done: "{n} offres lues, dont {new} nouvelles", kept: "NidoJob retient cet exemple. La prochaine fois, le bouton Envoyer suffira pour ce site.",
};
const actions = {
  /* État de l'onglet affiché, pour le menu de l'extension. */
  async look({ tabId, url }) {
    const here = await frameOf(tabId), known = await links(), origin = /^https?:/.test(url || "") ? new URL(url).origin : null;
    return { here: !!here, linked: known.length > 0, known: known.some(l => l.origin === origin), readable: !!origin };
  },
  async pick({ tabId }) {
    const [{ result: ready }] = await chrome.scripting.executeScript({ target: { tabId }, func: () => !!document.body });
    if (ready) await chrome.scripting.executeScript({ target: { tabId }, func: pickExample, args: [Object.fromEntries(Object.entries(WORDS).map(([k, v]) => [k, T(v)]))] });
    return { ok: ready };
  },
  /* Réponse du bandeau affiché dans la page. */
  picked: async ({ rule, name }, sender) => { const r = await actions.send({ tabId: sender.tab.id, name, rule }); return r.error ? { error: T(r.error) } : r; },
  async send({ tabId, name, rule }) {
    const [shot] = await chrome.scripting.executeScript({ target: { tabId }, func: capturePage });
    const frame = await reachNidojob();
    if (!frame) return { error: "NidoJob ne s'est pas ouvert. Connectez-vous à Home Assistant dans un onglet, puis réessayez." };
    const [answer] = await chrome.scripting.executeScript({ target: { tabId: frame.tabId, frameIds: [frame.frameId] }, func: deliver, args: [{ ...shot.result, name: name || null, rule: rule || null }] });
    return answer.result || { error: "NidoJob n'a pas répondu. Rechargez son onglet, puis réessayez." };
  },
};
/* Chrome ferme le menu en demandant l'accord : la coche sur l'icône confirme la liaison. */
chrome.permissions.onAdded.addListener(() => {
  chrome.action.setBadgeBackgroundColor({ color: "#0f6b52" }); chrome.action.setBadgeText({ text: "✓" });
  setTimeout(() => chrome.action.setBadgeText({ text: "" }), 8000);
});
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !actions[message.do]) return false;
  Promise.resolve(actions[message.do](message, sender)).then(reply, () => reply({ error: "Chrome ne permet pas de lire cette page." }));
  return true;
});
