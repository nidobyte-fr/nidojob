"use strict";
document.documentElement.lang = ENGLISH ? "en" : "fr";
/* Le texte venu des pages est toujours inséré comme du texte, jamais comme du HTML. */
const view = document.getElementById("view");
function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) if (k !== "raw") k.startsWith("on") ? e.addEventListener(k.slice(2), v) : k in e && k !== "list" ? e[k] = v : e.setAttribute(k, v);
  e.append(...kids.flat().filter(x => x !== null && x !== undefined && x !== "").map(x => props && props.raw ? x : T(x)));
  return e;
}
const show = (...kids) => view.replaceChildren(...kids.flat().filter(Boolean));
const wait = text => show(el("p", {}, el("span", { className: "spin" }), text));
const plural = (n, one, many) => `${n} ${n > 1 ? many || one + "s" : one}`;
const ask = message => chrome.runtime.sendMessage(message);

let tab;
async function send(name, frameId) {
  wait("Envoi à NidoJob");
  const r = await ask({ do: "send", tabId: tab.id, name, frameId });
  if (!r || r.error) {
    const closed = (r && r.closed) || [], f = r && r.facts;
    show(el("p", { className: "err" }, (r && r.error) || "L'envoi n'a pas abouti."),
      closed.map(origin => [el("p", {}, `Cette page contient un cadre venant de ${new URL(origin).host}, que Chrome ne laisse pas lire. Les offres y sont peut-être.`), el("button", { onclick: () => allow(origin) }, "Autoriser ce cadre")]).flat(),
      el("button", { className: closed.length ? "plain" : "", onclick: () => send(name, frameId) }, "Réessayer"), example("Montrer une offre sur la page"),
      f ? el("p", { className: "muted" }, `Diagnostic : ${f[0]} cadre(s) lu(s), ${f[1]} non lu(s), ${f[2]} lien(s), ${f[3]} caractère(s).`) : null);
    return;
  }
  const update = r.extension && newer(r.extension, chrome.runtime.getManifest().version) ? el("p", { className: "muted" }, `Une nouvelle version de l'extension (${r.extension}) est à télécharger dans NidoJob.`) : null;
  if (r.kind === "new") {
    const input = el("input", { id: "name", value: r.company || "", maxLength: 80, onkeydown: e => { if (e.key === "Enter" && input.value.trim()) send(input.value.trim(), r.frameId); } });
    show(el("h1", {}, plural(r.total, "offre trouvée", "offres trouvées")), el("ul", {}, r.sample.map(t => el("li", { raw: true }, t))),
      el("p", { className: "muted" }, "Première page de ce site : vérifiez que ce sont bien des offres."), el("label", { htmlFor: "name" }, "Nom de l'entreprise ou du site"), input,
      el("button", { onclick: () => { if (input.value.trim()) send(input.value.trim(), r.frameId); else input.focus(); } }, "Ajouter à NidoJob"), example("Ce ne sont pas les offres ? Montrez-en une"));
    input.select(); return;
  }
  if (r.kind === "offer") { show(el("h1", {}, r.added ? "Annonce ajoutée" : "Texte de l'annonce enregistré"), el("p", { raw: true }, r.title), update); return; }
  show(el("h1", {}, r.added ? plural(r.added, "nouvelle offre ajoutée", "nouvelles offres ajoutées") : "Aucune nouvelle offre"),
    el("p", {}, `${plural(r.read, "offre lue", "offres lues")} sur cette page` + (r.kept ? `, ${plural(r.kept, "retenue", "retenues")} par vos filtres.` : ".")),
    el("p", { className: "muted" }, "Page suivante : affichez-la, puis recommencez."), example("Il manque des offres ? Montrez-en une"), update);
}
/* Chrome peut fermer ce menu en posant sa question : il suffit alors de recommencer. */
const allow = origin => chrome.permissions.request({ origins: [origin + "/*"] }).then(ok => { if (ok) send(); });
/* Le menu se ferme : la suite se passe dans la page, où l'utilisateur clique sur le titre d'une offre. */
const example = text => el("button", { className: "plain", onclick: async () => { const r = await ask({ do: "pick", tabId: tab.id }); if (r && r.ok) close(); else show(el("p", { className: "err" }, (r && r.error) || "Chrome ne permet pas de lire cette page.")); } }, text);
const newer = (a, b) => { const [x, y] = [a, b].map(v => v.split(".").map(Number)); for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); return false; };

function link() {
  const { origin } = new URL(tab.url);
  // Enregistré avant la demande : Chrome peut fermer ce menu en affichant la sienne. Sans accord, l'adresse reste sans effet.
  chrome.storage.local.get("links").then(({ links = [] }) => chrome.storage.local.set({ links: [{ origin, url: tab.url }, ...links.filter(l => l.origin !== origin)].slice(0, 4) }));
  chrome.permissions.request({ origins: [origin + "/*"] }).then(ok => ok ? linked() : show(el("p", {}, "Sans cette autorisation, l'extension ne peut pas joindre NidoJob."), el("button", { onclick: link }, "Réessayer")));
}
const linked = () => show(el("h1", {}, "NidoJob est relié"), el("p", {}, "Ouvrez une page d'offres d'emploi, puis cliquez sur l'icône de l'extension."), el("p", { className: "muted" }, "Raccourci : Alt + Maj + J"));

async function start() {
  [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const s = tab ? await ask({ do: "look", tabId: tab.id, url: tab.url }) : {};
  if (s.here) {
    if (s.known) { linked(); return; }
    show(el("h1", {}, "Relier l'extension à NidoJob"), el("p", {}, "Chrome va vous demander l'accès à " + new URL(tab.url).host + " : choisissez Autoriser. Une coche apparaît alors sur l'icône."), el("p", { className: "muted" }, "L'extension s'en sert seulement pour remettre les pages à NidoJob, avec votre connexion actuelle."), el("button", { onclick: link }, "Relier"));
  } else if (!s.linked) {
    show(el("h1", {}, "Reliez d'abord NidoJob"), el("p", {}, "Affichez votre page NidoJob dans cet onglet, puis cliquez de nouveau sur l'icône de l'extension."));
  } else if (!s.readable) {
    show(el("p", {}, "Affichez une page d'offres d'emploi, puis recommencez."));
  } else {
    show(el("h1", {}, "Envoyer cette page à NidoJob"), el("p", { className: "muted" }, new URL(tab.url).host + " : la liste d'offres ou l'annonce affichée. Les champs de formulaire ne sont pas copiés."), el("button", { onclick: () => send(), autofocus: true }, "Envoyer"));
    view.querySelector("button").focus();
  }
}
start();
