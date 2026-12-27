"use strict";
/* L'extension ne demande rien aux sites d'emploi : elle copie la page déjà affichée, seulement
   quand vous cliquez, et la remet à l'onglet NidoJob ouvert dans ce navigateur. */

/* --- Exécuté dans la page d'offres ------------------------------------- */
function capturePage() {
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "IFRAME", "OBJECT", "EMBED", "SVG", "CANVAS", "VIDEO", "AUDIO", "IMG", "PICTURE", "LINK", "META", "BASE",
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

const actions = {
  /* État de l'onglet affiché, pour le menu de l'extension. */
  async look({ tabId, url }) {
    const here = await frameOf(tabId), known = await links(), origin = /^https?:/.test(url || "") ? new URL(url).origin : null;
    return { here: !!here, linked: known.length > 0, known: known.some(l => l.origin === origin), readable: !!origin };
  },
  async send({ tabId, name }) {
    const [shot] = await chrome.scripting.executeScript({ target: { tabId }, func: capturePage });
    const frame = await reachNidojob();
    if (!frame) return { error: "NidoJob ne s'est pas ouvert. Connectez-vous à Home Assistant dans un onglet, puis réessayez." };
    const [answer] = await chrome.scripting.executeScript({ target: { tabId: frame.tabId, frameIds: [frame.frameId] }, func: deliver, args: [{ ...shot.result, name: name || null }] });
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
  actions[message.do](message).then(reply, () => reply({ error: "Chrome ne permet pas de lire cette page." }));
  return true;
});
