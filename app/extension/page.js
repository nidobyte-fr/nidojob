"use strict";
/* Exécuté dans la page d'offres affichée, et dans ses cadres accessibles, seulement quand vous cliquez. */

/* Contenu d'un composant séparé, même fermé. */
function nidojobShadow(node) { try { return chrome.dom.openOrClosedShadowRoot(node); } catch { return node.shadowRoot; } }

/* Copie de la page : { doc, twin (élément -> copie), back (copie -> élément) }. */
function nidojobCopy() {
  const SKIP = new Set(["NIDOJOB-PICK", "SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "IFRAME", "OBJECT", "EMBED", "SVG", "CANVAS", "VIDEO", "AUDIO", "IMG", "PICTURE", "LINK", "META", "BASE",
    // Rien de ce qui est saisi dans un formulaire ne quitte la page.
    "INPUT", "TEXTAREA", "SELECT"]);
  const KEEP = ["class", "id", "title", "datetime", "content", "itemprop", "itemtype", "itemscope", "role"];
  const out = document.implementation.createHTMLDocument(""), twin = new Map(), back = new Map();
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
    into.append(made); twin.set(node, made); back.set(made, node);
    // Certains sites affichent leurs offres dans des composants séparés : leur contenu est déplié.
    const shadow = nidojobShadow(node);
    if (shadow) shadow.childNodes.forEach(n => copy(n, made));
    node.childNodes.forEach(n => copy(n, made));
  };
  out.title = document.title;
  if (document.head) document.head.querySelectorAll('script[type="application/ld+json"]').forEach(n => copy(n, out.head));
  if (document.body) { twin.set(document.body, out.body); document.body.childNodes.forEach(n => copy(n, out.body)); }
  return { doc: out, twin, back };
}

/* Page à remettre à NidoJob. frames : adresses des grands cadres visibles, que l'extension n'a peut-être pas le droit de lire. */
function nidojobCapture() {
  const { doc, twin } = nidojobCopy(), frames = [];
  for (const node of twin.keys()) for (const f of (nidojobShadow(node) || node).children) if (f.tagName === "IFRAME" || f.tagName === "FRAME") {
    const r = f.getBoundingClientRect(); if (r.width > 250 && r.height > 150 && /^https?:/.test(f.src)) frames.push(new URL(f.src).origin);
  }
  return { url: location.href, html: "<!DOCTYPE html>" + doc.documentElement.outerHTML, text: doc.body.textContent.trim().length, links: doc.querySelectorAll("a[href]").length, frames };
}

/* --- Exécuté dans la page d'offres : l'utilisateur montre une offre ----- */
function nidojobPick(words) {
  if (window.__nidojobPick) window.__nidojobPick();
  const parts = (e, among) => e.tagName.toLowerCase() + [...e.classList].filter(c => !among || among.every(x => x.classList.contains(c))).map(c => "." + CSS.escape(c)).join("");
  // Une application à page unique distingue ses offres après le # : ces adresses-là comptent.
  const key = u => { const [base, ...rest] = u.split("#"), hash = rest.join("#"); return /[/=?]/.test(hash) && !hash.startsWith(":~:") ? base + "#" + hash : base; };
  const http = a => key(a.getAttribute("href")) !== key(location.href);
  const linkIn = e => (e.matches("a[href]") && http(e)) || [...e.querySelectorAll("a[href]")].some(http);
  const parent = e => e.parentElement;
  /* Tout se calcule sur la copie envoyée à NidoJob, où les composants séparés sont dépliés. */
  let page = nidojobCopy(), made = Date.now();
  const twin = e => { for (let x = e; x; x = x.parentElement || x.getRootNode().host) if (page.twin.has(x)) return page.twin.get(x); return null; };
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
  function ruleFor(clicked, linked) {
    const title = titleOf(clicked), tag = title.tagName.toLowerCase();
    let best = null;
    // Le bon bloc est celui dont le modèle retrouve le plus de titres différents dans toute la page.
    for (let card = title; card && !["BODY", "HTML", "MAIN"].includes(card.tagName); card = parent(card)) {
      if (linked && !linkIn(card) && !card.closest("a[href]")) continue;
      const own = card === title, wide = /^h[1-6]$/.test(tag) ? tag : parts(title);
      const peers = [...card.parentNode.children].filter(x => x.tagName === card.tagName && (own || count(x, wide) || count(x, tag)) && (!linked || linkIn(x) || x.closest("a[href]"))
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
      const found = { rule: { item: pathTo(card, peers), title: inside } }, all = matches(found);
      const names = new Set(all.map(e => e.textContent.trim())), score = 2 * names.size - all.length;
      if (names.size > 1 && (!best || score >= best.score)) best = { ...found, score };
    }
    return best;
  }
  const matches = ({ rule }) => [...page.doc.querySelectorAll(rule.item)].map(c => rule.title ? c.querySelector(rule.title) : c).filter(Boolean);

  const inner = window !== top;
  /* Le bandeau vit dans un composant fermé : le style de la page ne l'atteint pas, et il n'est pas copié. */
  const host = document.createElement("nidojob-pick"), box = host.attachShadow({ mode: "closed" });
  host.style.cssText = "all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none";
  const make = (tag, props, ...kids) => { const e = document.createElement(tag); Object.assign(e, props); e.append(...kids.filter(Boolean)); return e; };
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(`[hidden] { display:none !important; } .bar { pointer-events:auto; position:fixed; bottom:12px; left:50%; transform:translateX(-50%); box-sizing:border-box; width:min(560px, calc(100vw - 24px)); max-height:60vh; overflow:auto; padding:14px 16px; border-radius:12px; background:#fff; color:#1b2420; border:1px solid #d8dfdb; box-shadow:0 8px 30px #0004; font:14px/1.45 system-ui,sans-serif; }
    b { font-size:15px; } p { margin:4px 0 0; color:#5d6b65; } p.err { color:#a3341f; } .row { display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; }
    button { padding:8px 14px; border:1px solid #d8dfdb; border-radius:8px; background:transparent; color:inherit; font:inherit; font-weight:600; cursor:pointer; } button.main { background:#0f6b52; border-color:#0f6b52; color:#fff; } button:focus-visible, input:focus-visible { outline:2px solid #0f6b52; outline-offset:2px; }
    label { display:block; margin-top:10px; font-weight:600; } input { box-sizing:border-box; width:100%; margin-top:4px; padding:8px 10px; border:1px solid #d8dfdb; border-radius:8px; background:transparent; color:inherit; font:inherit; } ul { margin:6px 0 0; padding-left:18px; }
    .mark { position:fixed; box-sizing:border-box; border:2px solid #0f6b52; border-radius:4px; background:#0f6b5222; } .mark.hover { border-style:dashed; }
    @media (prefers-color-scheme:dark) { .bar { background:#19201d; color:#e6ece9; border-color:#33403a; } p { color:#9aa8a2; } p.err { color:#f0987f; } button, input { border-color:#33403a; } button.main { background:#5ccaa3; border-color:#5ccaa3; color:#0d1a15; } }`);
  box.adoptedStyleSheets = [sheet];
  const marks = make("div", {}), bar = make("div", { className: "bar" }); bar.setAttribute("role", "dialog"); bar.setAttribute("aria-label", "NidoJob"); box.append(marks, bar);
  document.documentElement.append(host);
  let hover = null, chosen = null, timer = 0;
  const outline = (e, name) => { if (!e) return; const r = e.getBoundingClientRect(); if (r.width && r.bottom > 0 && r.top < innerHeight) { const m = make("div", { className: name }); m.style.cssText = `left:${r.left - 3}px;top:${r.top - 3}px;width:${r.width + 6}px;height:${r.height + 6}px`; marks.append(m); } };
  const paint = () => { cancelAnimationFrame(timer); timer = requestAnimationFrame(() => { marks.replaceChildren(); if (chosen) matches(chosen).forEach(e => outline(page.back.get(e), "mark")); else if (hover) outline(hover, "mark hover"); }); };
  const mine = e => e.composedPath().includes(host), under = e => {
    let t = e.composedPath()[0]; if (!(t instanceof Element)) return null;
    // Un composant fermé ne dit pas où l'on a cliqué : on le demande à son contenu.
    for (let root = nidojobShadow(t); root && (e.clientX || e.clientY); root = nidojobShadow(t)) { const deeper = root.elementFromPoint(e.clientX, e.clientY); if (!deeper || deeper === t) break; t = deeper; }
    return t;
  };
  const button = (text, run, main) => make("button", { type: "button", className: main ? "main" : "", textContent: text, onclick: run });
  const say = (...kids) => { bar.replaceChildren(...kids.filter(Boolean)); place(); };
  const listen = { mousemove: e => { if (chosen) return; const t = mine(e) ? null : under(e); if (t && !page.twin.has(t) && Date.now() - made > 700) { page = nidojobCopy(); made = Date.now(); }
      const seen = t && twin(t); hover = seen && seen.tagName !== "BODY" ? page.back.get(titleOf(seen)) : null; paint(); },
    keydown: e => { if (e.key === "Escape") { e.preventDefault(); quit(); } }, scroll: paint, resize: paint };
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "auxclick", "dblclick"]) listen[type] = e => { if (!mine(e)) { e.preventDefault(); e.stopImmediatePropagation(); } };
  listen.click = e => {
    if (mine(e)) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const t = under(e); if (t && !chosen) { at = e.clientY; choose(t); }
  };
  for (const [type, run] of Object.entries(listen)) addEventListener(type, run, { capture: true, passive: false });
  function stop() { for (const [type, run] of Object.entries(listen)) removeEventListener(type, run, { capture: true }); cancelAnimationFrame(timer); host.remove(); delete window.__nidojobPick; }
  window.__nidojobPick = stop;
  /* Le bandeau est ouvert dans chaque cadre de la page : les autres se ferment quand celui-ci prend la main. */
  const alone = () => chrome.runtime.sendMessage({ do: "alone" }).catch(() => null);
  const quit = () => { stop(); alone(); };
  let at = 0;
  // Un cadre peut être bien plus haut que l'écran : son bandeau se place près de l'endroit cliqué.
  const place = () => { bar.hidden = inner && !at; if (inner && at) { bar.style.bottom = "auto"; bar.style.top = Math.max(8, Math.min(at + 28, innerHeight - bar.offsetHeight - 8)) + "px"; } };
  function begin(problem) {
    chosen = hover = null; paint();
    say(make("b", { textContent: words.show }), make("p", { textContent: problem || words.showHelp, className: problem ? "err" : "" }), make("div", { className: "row" }, button(words.cancel, quit)));
  }
  function choose(t) {
    alone(); page = nidojobCopy(); made = Date.now();
    const start = twin(t), found = start && start.tagName !== "BODY" ? ruleFor(start, true) || ruleFor(start, false) : null;
    if (!found) { begin(words.alone); return; }
    chosen = found; paint();
    const n = matches(found).length;
    say(make("b", { textContent: words.found.replace("{n}", n) }), make("p", { textContent: words.check }), make("div", { className: "row" }, button(words.send, () => deliverIt(), true), button(words.again, () => begin()), button(words.cancel, quit)));
    bar.querySelector("button").focus({ preventScroll: true });
  }
  async function deliverIt(name) {
    say(make("b", { textContent: words.sending }));
    const r = await chrome.runtime.sendMessage({ do: "picked", rule: chosen.rule, name }).catch(() => null);
    if (!r || r.error) { say(make("b", { textContent: words.failed }), make("p", { className: "err", textContent: (r && r.error) || words.noAnswer }), make("div", { className: "row" }, button(words.again, () => begin()), button(words.close, quit))); return; }
    if (r.kind === "new") {
      const input = make("input", { value: r.company || "", maxLength: 80, onkeydown: e => { if (e.key === "Enter") go(); } }), go = () => input.value.trim() ? deliverIt(input.value.trim()) : input.focus();
      say(make("b", { textContent: words.found.replace("{n}", r.total) }), make("ul", {}, ...r.sample.map(t => make("li", { textContent: t }))), make("label", {}, words.name, input), make("div", { className: "row" }, button(words.add, go, true), button(words.again, () => begin()), button(words.cancel, quit)));
      input.select(); return;
    }
    say(make("b", { textContent: words.done.replace("{n}", r.read).replace("{new}", r.added) }), make("p", { textContent: words.kept }), make("div", { className: "row" }, button(words.close, quit, true)));
  }
  begin();
}

