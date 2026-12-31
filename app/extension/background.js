"use strict";
importScripts("words.js");
/* L'extension ne demande rien aux sites d'emploi : elle copie la page déjà affichée, seulement
   quand vous cliquez, et la remet à l'onglet NidoJob ouvert dans ce navigateur. */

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
    await inject(tabId);
    const words = Object.fromEntries(Object.entries(WORDS).map(([k, v]) => [k, T(v)]));
    await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: w => { if (document.body) nidojobPick(w); }, args: [words] });
    return { ok: true };
  },
  /* Ferme le bandeau des autres cadres de la page. */
  async alone(_, sender) {
    const frames = await chrome.scripting.executeScript({ target: { tabId: sender.tab.id, allFrames: true }, func: () => !!window.__nidojobPick });
    const frameIds = frames.filter(f => f.result && f.frameId !== sender.frameId).map(f => f.frameId);
    if (frameIds.length) await chrome.scripting.executeScript({ target: { tabId: sender.tab.id, frameIds }, func: () => window.__nidojobPick && window.__nidojobPick() });
    return { ok: true };
  },
  /* Réponse du bandeau affiché dans la page. */
  picked: async ({ rule, name }, sender) => { const r = await actions.send({ tabId: sender.tab.id, frameId: sender.frameId, name, rule }); return r.error ? { error: T(r.error) } : r; },
  async send({ tabId, frameId, name, rule }) {
    await inject(tabId);
    const chosen = Number.isInteger(frameId), page = (await chrome.tabs.get(tabId)).url;
    const read = await chrome.scripting.executeScript({ target: chosen ? { tabId, frameIds: [frameId] } : { tabId, allFrames: true }, func: () => nidojobCapture() });
    const all = read.filter(x => x.result).map(x => ({ frameId: x.frameId, ...x.result, url: /^https?:/.test(x.result.url) ? x.result.url : page }));
    // La page d'abord, puis ses cadres, du plus fourni au moins fourni.
    const shots = chosen ? all : all.filter(x => x.frameId === 0 || x.text > 60).sort((a, b) => (b.frameId === 0) - (a.frameId === 0) || b.text - a.text).slice(0, 5);
    const frame = await reachNidojob();
    if (!frame) return { error: "NidoJob ne s'est pas ouvert. Connectez-vous à Home Assistant dans un onglet, puis réessayez." };
    let first = null;
    for (const { url, html, frameId: from } of shots) {
      const [answer] = await chrome.scripting.executeScript({ target: { tabId: frame.tabId, frameIds: [frame.frameId] }, func: deliver, args: [{ url, html, name: name || null, rule: rule || null }] });
      const result = answer.result || { error: "NidoJob n'a pas répondu. Rechargez son onglet, puis réessayez." };
      if (!result.error) return { ...result, frameId: from };
      first = first || result;
    }
    const open = new Set(all.map(x => new URL(x.url).origin)), closed = [...new Set(all.flatMap(x => x.frames))].filter(o => !open.has(o)).slice(0, 3);
    // Des nombres seulement, pour comprendre un échec sans rien montrer de la page.
    return { ...(first || { error: "Chrome ne permet pas de lire cette page." }), closed, facts: [all.length, closed.length, all.reduce((n, x) => n + x.links, 0), all.reduce((n, x) => n + x.text, 0)] };
  },
};
const inject = tabId => chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files: ["page.js"] });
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
