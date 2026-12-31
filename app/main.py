"""Serveur web : API JSON et page unique."""

from __future__ import annotations

import functools
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import time
import zipfile
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from . import VERSION, ats, geo, networks, sites
from .engine import Engine
from .matching import evaluate, has
from .net import FetchError
from .store import SEARCH_DEFAULT, STATUSES, TRACKED, Store
from .text import CONTRACTS, norm

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(), format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
logging.getLogger("httpx").setLevel(logging.WARNING)

DATA = Path(os.environ.get("NIDOJOB_DATA", "/data"))
WEB = Path(__file__).parent / "web"
EXTENSION = Path(__file__).parent / "extension"
EXTENSION_VERSION = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))["version"]
INGRESS_PEER = "172.30.32.2"
ADDON = bool(os.environ.get("SUPERVISOR_TOKEN"))
# L'image est la même sur dev et main : la configuration de dev annonce la branche.
DEV = os.environ.get("NIDOBYTE_BRANCH") == "dev"
PASSWORD = os.environ.get("NIDOJOB_PASSWORD", "")

store: Store
engine: Engine
_failures: list[float] = []
ASSETS = {"/manifest.webmanifest": "application/manifest+json", "/icon.svg": "image/svg+xml", **{f"/{p.name}": "image/png" for p in WEB.glob("icon-*.png")}}


@asynccontextmanager
async def lifespan(_app):
    global store, engine
    DATA.mkdir(parents=True, exist_ok=True)
    store = Store(str(DATA / "nidojob.db"))
    if not store.get("cookie_key"):
        store.set("cookie_key", secrets.token_hex(32))
    engine = Engine(store)
    if os.environ.get("NIDOJOB_NO_WORKER") != "1":
        engine.start()
    logging.info("NidoJob %s démarré", VERSION)
    if not ADDON and not PASSWORD:
        logging.warning("NIDOJOB_PASSWORD n'est pas défini : l'accès est refusé. Définissez un mot de passe et redémarrez.")
    yield


app = FastAPI(title="NidoJob", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@functools.lru_cache(maxsize=1)
def _signature(key: str, password: str) -> str:
    # Calcul volontairement lent, fait une seule fois : un cookie volé n'aide pas à retrouver le mot de passe.
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(key), n=2**14, r=8, p=1, dklen=32).hex()


def _cookie() -> str:
    # Le mot de passe entre dans la signature : le changer déconnecte tout le monde.
    return _signature(store.get("cookie_key"), PASSWORD)


def _ingress(request: Request) -> bool:
    """Requête du proxy Ingress, que Home Assistant a déjà authentifiée. En Docker, cette adresse ne prouve rien."""
    return ADDON and bool(request.client) and request.client.host == INGRESS_PEER


def _allowed(request: Request) -> bool:
    if _ingress(request):
        return True
    return bool(PASSWORD) and hmac.compare_digest(request.cookies.get("nidojob", ""), _cookie())


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    public = path in ("/", "/en.js", *ASSETS, "/api/login", "/api/health")
    if not public and not _allowed(request):
        return JSONResponse({"detail": "Connexion nécessaire"}, 401)
    # Un formulaire d'un autre site ne peut pas ajouter cet en-tête.
    if request.method != "GET" and request.headers.get("x-nidojob") != "1":
        return JSONResponse({"detail": "Requête refusée"}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    if not _ingress(request):
        response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                                                   "connect-src 'self'; img-src 'self' data:; manifest-src 'self'; base-uri 'none'; form-action 'none'")
    return response


@app.exception_handler(FetchError)
async def fetch_error(_request, err):
    return JSONResponse({"detail": str(err)}, 400)


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", media_type="text/html")


@app.get("/en.js")
def english():
    return FileResponse(WEB / "en.js", media_type="text/javascript")


@app.get("/{name}", include_in_schema=False)
def asset(name: str):
    """Icônes et manifeste, qui permettent d'installer NidoJob sur un téléphone."""
    # Le nom du fichier vient de la liste, jamais de l'adresse demandée.
    for path, kind in ASSETS.items():
        if path == "/" + name:
            return FileResponse(WEB / path[1:], media_type=kind)
    raise HTTPException(404, "Page introuvable")


@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


class Login(BaseModel):
    password: str = Field(max_length=500)


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    if _ingress(request):
        return {"ok": True}
    _failures[:] = [t for t in _failures if time.time() - t < 300]
    if len(_failures) >= 10:
        raise HTTPException(429, "Trop d'essais, réessayez dans quelques minutes")
    if not PASSWORD:
        if ADDON:
            raise HTTPException(403, "Accès direct fermé : définissez l'option admin_password de l'add-on, ou ouvrez la page depuis Home Assistant")
        raise HTTPException(403, "Aucun mot de passe défini sur le serveur (NIDOJOB_PASSWORD)")
    if not hmac.compare_digest(body.password.encode(), PASSWORD.encode()):
        _failures.append(time.time())
        raise HTTPException(401, "Mot de passe incorrect")
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie("nidojob", _cookie(), httponly=True, samesite="strict", secure=secure, max_age=90 * 86400)
    return {"ok": True}


# --- Modèles ------------------------------------------------------------------
Term = Field(max_length=100)


class Place(BaseModel):
    type: Literal["commune", "departement", "region", "pays"]
    code: str = Field(max_length=5)
    label: str = Field(max_length=100)
    nom: str | None = Field(None, max_length=100)
    insee: str | None = Field(None, max_length=5)
    lat: float | None = None
    lon: float | None = None
    rayon: int = Field(0, ge=0, le=200)


class Search(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    titles: list[str] = Field([], max_length=20)
    companies: list[str] = Field([], max_length=20)
    keywords: list[str] = Field([], max_length=30)
    exclude: list[str] = Field([], max_length=40)
    places: list[Place] = Field([], max_length=10)
    contracts: list[Literal["CDI", "CDD", "Intérim", "Alternance", "Stage", "Freelance"]] = []
    remote: bool = False
    max_age: int = Field(0, ge=0, le=365)
    sites: list[int] | None = None
    networks: list[str] | None = None
    enabled: bool = True
    notify: bool = True

    def data(self) -> dict:
        data = self.model_dump(include=set(SEARCH_DEFAULT))
        for key in ("titles", "companies", "keywords", "exclude"):
            data[key] = list(dict.fromkeys(t.strip()[:100] for t in data[key] if t.strip()))
        _, _, deps, _, regions, _ = geo._data()
        for place in data["places"]:
            known = {"region": regions, "pays": {"FR": 1}}.get(place["type"], deps)
            if place["code"] not in known or (place["type"] == "commune" and (place["lat"] is None or place["lon"] is None or not place["nom"])):
                raise HTTPException(422, f"Lieu inconnu : {place['label']}")
        return data


class NewSite(BaseModel):
    analysis: str = Field(max_length=64)
    name: str = Field(min_length=1, max_length=80)


class SiteChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    enabled: bool | None = None


class Paste(BaseModel):
    url: str = Field(min_length=4, max_length=2000)
    html: str = Field(min_length=1, max_length=8_000_000)


class Rule(BaseModel):
    """Exemple d'offre montré par l'utilisateur, en sélecteurs CSS."""
    item: str = Field(min_length=1, max_length=600)
    title: str = Field(max_length=600)


class Empty(BaseModel):
    source: str = Field(pattern=r"^(site:\d+|net:[a-z]+)$")
    tracked: bool = False
    hidden: bool = False


class Capture(BaseModel):
    url: str = Field(pattern=r"^https?://", max_length=2000)
    html: str = Field(min_length=1, max_length=8_000_000)
    name: str | None = Field(None, max_length=80)
    rule: Rule | None = None


class Collect(BaseModel):
    sources: list[str] | None = Field(None, max_length=500)
    filters: list[int] | None = Field(None, max_length=200)
    targeted: list[int] = Field([], max_length=500)


class Url(BaseModel):
    url: str = Field(min_length=4, max_length=2000)


class Status(BaseModel):
    ids: list[int] = Field(max_length=2000)
    status: Literal[STATUSES]


class Find(BaseModel):
    terms: list[str] = Field(max_length=20)
    everything: bool = False


class DueIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=50)
    due: date | None = None


class EventIn(BaseModel):
    offer_id: int
    day: date
    text: str = Field(min_length=1, max_length=2000, pattern=r"\S")


class Network(BaseModel):
    enabled: bool | None = None


class Settings(BaseModel):
    auto: int = Field(0, ge=0, le=720)
    notify_mode: Literal["ha", "ntfy", "webhook", "off"] = "ha"
    notify_service: str = Field("", pattern=r"^[a-z0-9_]*$", max_length=120)
    notify_url: str = Field("", max_length=500)


# --- Offres -------------------------------------------------------------------
@app.get("/api/state")
def state():
    settings = engine.settings()
    return {"version": VERSION, "extension": EXTENSION_VERSION, "addon": ADDON, "dev": DEV, "running": engine.busy(), "step": engine.state["step"],
            "progress": {k: v for k, v in engine.progress.items() if k not in ("done", "problems")}, "stopping": engine.busy() and engine.cancelled.is_set(),
            "revision": engine.revision, "report": engine.report,
            "last_run": engine.state["last_run"], "next_run": engine.state["next_run"], "searches": store.searches(),
            "sites": [{**{k: v for k, v in s.items() if k != "config"}, "pages": s["config"].get("pages"), "can_target": bool(s["config"].get("search"))}
                      for s in store.sites()],
            "networks": [{"key": k, **{x: networks.NETWORKS[k][x] for x in ("name", "note")}, **v, "offers": sum(store.stock(f"net:{k}").values())}
                         for k, v in engine.network_config().items()],
            "settings": settings, "contracts": CONTRACTS, "stored": store.db.execute("SELECT COUNT(*) FROM offers WHERE closed=0").fetchone()[0], "notify_error": store.get("notify_error")}


@app.get("/api/offers")
def offers(everything: bool = False):
    out = [dict(o) for o in store.matched(everything)]
    for offer in out:
        offer.pop("description")
    out.sort(key=lambda o: (o["posted"] or o["first_seen"][:10], o["id"]), reverse=True)
    return out


@app.post("/api/offers/find")
def offers_find(body: Find):
    """Recherche dans la liste, avec les règles des mots-clés d'un filtre : un des termes suffit."""
    terms = [t[:100] for t in body.terms]
    found, unread = [], []
    for offer in store.matched(body.everything):
        words = norm(" ".join(filter(None, (offer["title"], offer["company"], offer["location"])))).split() + norm(offer["description"] or offer["excerpt"]).split()
        if any(has(t, words) for t in terms):
            found.append(offer["id"])
        elif not offer["description"]:
            unread.append(offer["id"])
    return {"found": found, "unread": unread}


@app.get("/api/offers/{offer_id}")
def offer_detail(offer_id: int):
    found = store.offers("id=?", (offer_id,))
    if not found:
        raise HTTPException(404, "Offre introuvable")
    return _detail(found[0])


def _detail(offer: dict) -> dict:
    kind = next((s["kind"] for s in store.sites() if offer["source"] == f"site:{s['id']}"), "")
    source = kind in ("page", "sitemap", "rss") or offer["source"] == "net:hellowork" or bool(offer["raw"].get("detail"))
    # Leur page ne contient pas le texte : un script du site le charge dans le navigateur. Inutile de la demander.
    script = sites.is_board(offer["url"])
    source = source and not script
    return {"description": offer["description"], "excerpt": offer["excerpt"], "script": script, "sent": kind == "import", "last_seen": offer["last_seen"], "readable": source and not offer["description"], "again": source and bool(offer["description"])}


@app.post("/api/offers/{offer_id}/read")
def offer_read(offer_id: int, again: bool = False):
    found = store.offers("id=?", (offer_id,))
    if not found:
        raise HTTPException(404, "Offre introuvable")
    kept = lambda: any(offer_id in (o["id"], *(a["id"] for a in o["also"])) for o in store.matched() if o["searches"])  # noqa: E731
    before = kept()
    state = _detail(found[0])
    if state["readable"] or (again and state["again"]):
        engine.read_offer(found[0])
    # La description peut montrer qu'un critère (mots-clés, ville, contrat) n'est finalement pas rempli.
    return {**_detail(store.offers("id=?", (offer_id,))[0]), "left": before and not kept()}


@app.post("/api/offers/status")
def offers_status(body: Status):
    return {"event": store.set_status(body.ids, body.status)}


@app.post("/api/offers/due")
def set_due(body: DueIn):
    store.set_due(body.ids, body.due.isoformat() if body.due else None)
    return {"ok": True}


@app.post("/api/events")
def add_event(body: EventIn):
    if not store.offers("id=?", (body.offer_id,)):
        raise HTTPException(404, "Offre introuvable")
    return store.add_event(body.offer_id, body.day.isoformat(), body.text.strip())


@app.delete("/api/events/{event_id}")
def delete_event(event_id: int):
    store.delete_event(event_id)
    return {"ok": True}


# --- Recherches ---------------------------------------------------------------
@app.post("/api/searches")
def search_create(body: Search):
    search_id = store.save_search(None, body.name.strip(), body.data(), body.enabled, body.notify)
    return {"id": search_id}


@app.put("/api/searches/{search_id}")
def search_update(search_id: int, body: Search):
    if search_id not in {s["id"] for s in store.searches()}:
        raise HTTPException(404, "Filtre introuvable")
    store.save_search(search_id, body.name.strip(), body.data(), body.enabled, body.notify)
    return {"id": search_id}


@app.delete("/api/searches/{search_id}")
def search_delete(search_id: int):
    store.delete_search(search_id)
    return {"ok": True}


@app.post("/api/searches/preview")
def search_preview(body: Search):
    """Offres déjà collectées qui correspondraient à ces critères."""
    search, total, found, blind = {**SEARCH_DEFAULT, **body.data()}, 0, [], 0
    for offer in store.offers("closed=0"):
        if not store.wants(search, offer["source"]):
            continue
        total += 1
        doubts = evaluate(search, offer)
        if doubts is not None and "mots-clés" in doubts:
            blind += 1  # texte non lu : ses mots-clés sont inconnus
        elif doubts is not None:
            found.append({"title": offer["title"], "company": offer["company"], "location": offer["location"], "doubts": doubts})
    return {"total": total, "count": len(found), "blind": blind, "sample": found[:6]}


@app.get("/api/places")
def places(q: str = ""):
    return geo.suggest(q[:80])


# --- Sites --------------------------------------------------------------------
@app.post("/api/analyses")
def analysis_start(body: Url):
    return {"id": engine.analyse(body.url)}


@app.get("/api/analyses/{key}")
def analysis_get(key: str):
    job = engine.analyses.get(key)
    if not job:
        raise HTTPException(404, "Analyse expirée")
    out = {"done": job["done"], "step": job["step"], "error": job.get("error"), "protected": bool(job.get("protected"))}
    if job.get("result"):
        result = job["result"]
        out["result"] = {k: result[k] for k in ("method", "total", "company", "warning", "complete")}
        out["result"] |= {"feeds": result.get("feeds") or [], "feed": result.get("feed")}
        out["result"]["read"] = len(result["offers"])
        out["result"]["sample"] = [{k: o.get(k) for k in ("title", "location", "contract", "posted", "url")} for o in result["offers"][:8]]
    return out


@app.post("/api/sites")
def site_create(body: NewSite):
    job = engine.analyses.get(body.analysis)
    if not job or not job.get("result"):
        raise HTTPException(400, "Analysez d'abord l'adresse")
    result = job["result"]
    if any(s["kind"] == result["kind"] and s["config"] == result["config"] for s in store.sites()):
        raise HTTPException(409, "Ce site est déjà dans la liste")
    site_id = store.add_site(body.name.strip(), job["url"] if job["url"].startswith("http") else "https://" + job["url"],
                             result["kind"], result["method"], result["config"])
    # Les offres de l'aperçu rejoignent la base locale ; le reste vient avec la première collecte.
    engine.add_offers(site_id, result["offers"])
    return {"id": site_id}


@app.post("/api/capture")
def capture(body: Capture):
    """Page affichée dans le navigateur de l'utilisateur et envoyée par l'extension."""
    return {**engine.capture(body.url, body.html, body.name, body.rule.model_dump() if body.rule else None), "extension": EXTENSION_VERSION}


@app.get("/api/extension.zip")
def extension():
    """Extension Chrome, prête à être décompressée puis chargée."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(EXTENSION.iterdir()):
            archive.write(path, f"nidojob-extension/{path.name}")
    return Response(data.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="nidojob-extension-{EXTENSION_VERSION}.zip"'})


@app.post("/api/analyses/paste")
def analysis_paste(body: Paste):
    return {"id": engine.paste(body.html, body.url)}


@app.post("/api/sites/{site_id}/paste")
def site_paste(site_id: int, body: Paste):
    """Page suivante d'une entreprise suivie par copier-coller."""
    site = store.site(site_id)
    if not site or site["kind"] != "import":
        raise HTTPException(404, "Site introuvable")
    offers = engine.analyses[engine.paste(body.html, body.url)]["result"]["offers"]
    before = site["offers"]
    engine.add_offers(site_id, offers)
    return {"read": len(offers), "added": store.site(site_id)["offers"] - before}


@app.put("/api/sites/{site_id}")
def site_update(site_id: int, body: SiteChange):
    values = {k: v for k, v in body.model_dump().items() if v is not None}
    if not store.site(site_id):
        raise HTTPException(404, "Site introuvable")
    if values:
        store.update_site(site_id, **values)
    return {"ok": True}


@app.delete("/api/sites/{site_id}")
def site_delete(site_id: int):
    store.delete_site(site_id)
    return {"ok": True}


@app.get("/api/stock")
def stock(source: str):
    return store.stock(source)


@app.post("/api/empty")
def empty(body: Empty):
    """Vide la base locale pour une entreprise ou un connecteur, sans le supprimer."""
    if engine.busy():
        raise HTTPException(409, "Une collecte est en cours : attendez sa fin ou arrêtez-la")
    removed = store.empty(body.source, body.tracked, body.hidden)
    engine.revision += 1
    return {"removed": removed}


# --- Connecteurs, réglages, passages --------------------------------------------
@app.put("/api/networks/{key}")
def network_update(key: str, body: Network):
    if key not in networks.NETWORKS:
        raise HTTPException(404, "Connecteur inconnu")
    if body.enabled is not None:
        engine.update_network(key, enabled=body.enabled)
    return {"ok": True}


@app.post("/api/collect")
def collect(body: Collect):
    if body.sources is None:
        return {"queued": engine.ask("all", body.filters, body.targeted)}
    if not body.sources or not all(re.fullmatch(r"site:\d+|net:[a-z]+", s) for s in body.sources):
        raise HTTPException(422, "Choisissez au moins une source")
    return {"queued": engine.ask(",".join(sorted(set(body.sources))), body.filters, body.targeted)}


@app.post("/api/collect/stop")
def collect_stop():
    engine.cancel()
    return {"ok": True}


@app.get("/api/notify-services")
def notify_services():
    return engine.ha_services()


@app.put("/api/settings")
def settings_update(body: Settings):
    _check_settings(body)
    store.set("settings", body.model_dump())
    return {"ok": True}


def _check_settings(body: Settings) -> None:
    if body.notify_mode in ("ntfy", "webhook") and not re.match(r"https?://", body.notify_url):
        raise HTTPException(422, "Indiquez l'adresse d'envoi (http ou https)")


@app.post("/api/notify-test")
def notify_test():
    engine.send("NidoJob", "Les notifications fonctionnent.")
    return {"ok": True}


# --- Sauvegarde ---------------------------------------------------------------
# Filtres, entreprises, connecteurs, réglages et offres suivies avec leur journal. Les autres offres reviennent à la collecte suivante.
BACKUP_FORMAT = 1
NOT_A_BACKUP = "Ce fichier n'est pas une sauvegarde de NidoJob, ou il est abîmé"


class SavedSite(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(pattern=r"^https?://", max_length=2000)
    kind: str = Field(max_length=40)
    method: str | None = Field(None, max_length=300)
    config: dict
    enabled: bool = True


class SavedSearch(Search):
    # Rang de chaque entreprise dans la liste du fichier : son numéro change d'une installation à l'autre.
    sites: list[int] | None = Field(None, max_length=500)


class SavedEvent(BaseModel):
    day: date
    status: Literal[TRACKED] | None = None
    text: str = Field("", max_length=2000)


class SavedOffer(BaseModel):
    # « site:0 » : première entreprise du fichier. « net:indeed » : connecteur.
    source: str = Field(pattern=r"^(site:\d+|net:[a-z]+)$", max_length=40)
    ext_id: str = Field(max_length=2000)
    url: str = Field(pattern=r"^https?://", max_length=4000)
    title: str = Field(min_length=1, max_length=1000)
    company: str | None = Field(None, max_length=500)
    location: str | None = Field(None, max_length=1000)
    contracts: list[str] = Field([], max_length=20)
    remote: bool = False
    posted: date | None = None
    description: str | None = None
    excerpt: str | None = None
    terms: list[str] = Field([], max_length=500)
    raw: dict = {}
    detailed: bool = False
    status: Literal[TRACKED]
    closed: bool = False
    first_seen: datetime
    last_seen: datetime
    due: date | None = None
    events: list[SavedEvent] = Field([], max_length=2000)

    def row(self, source: str) -> dict:
        row = {**self.model_dump(mode="json"), "source": source}
        return {**row, **{k: getattr(self, k).isoformat(timespec="seconds") for k in ("first_seen", "last_seen")}}


class Backup(BaseModel):
    app: Literal["nidojob"]
    format: int
    filters: list[SavedSearch] = Field([], max_length=200)
    sites: list[SavedSite] = Field([], max_length=500)
    networks: list[str] = Field([], max_length=20)
    offers: list[SavedOffer] = Field([], max_length=20_000)
    settings: Settings


@app.get("/api/backup")
def backup_export():
    known = store.sites()
    rank = {s["id"]: i for i, s in enumerate(known)}
    filters = []
    for search in store.searches():
        kept = {k: search[k] for k in ("name", "enabled", "notify", *SEARCH_DEFAULT)}
        if kept["sites"] is not None:
            kept["sites"] = [rank[i] for i in kept["sites"] if i in rank]
        filters.append(kept)
    tracked = store.tracked()
    for offer in tracked:
        kind, _, key = offer["source"].partition(":")
        if kind == "site":
            offer["source"] = f"site:{rank[int(key)]}"
    content = {"app": "nidojob", "format": BACKUP_FORMAT, "version": VERSION, "date": date.today().isoformat(), "filters": filters,
               "sites": [{k: bool(s[k]) if k == "enabled" else s[k] for k in SavedSite.model_fields} for s in known],
               "networks": engine.enabled_networks(), "offers": tracked, "settings": {k: engine.settings()[k] for k in Settings.model_fields}}
    return Response(json.dumps(content, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="nidojob-{content["date"]}.json"'})


def _same_site(site: dict) -> tuple:
    if site["kind"] == "import":  # une page envoyée ou collée : le site compte, pas l'adresse exacte
        return "import", urlsplit(site["url"]).hostname, norm(site["name"])
    return site["kind"], site["config"].get("list_url") or site["url"], site["config"].get("token")


@app.post("/api/backup")
def backup_import(body: dict, apply: bool = False):
    """Ajoute le contenu d'une sauvegarde à ce qui existe. Sans `apply`, dit seulement ce qui changerait."""
    if body.get("app") == "nidojob" and isinstance(body.get("format"), int) and body["format"] > BACKUP_FORMAT:
        raise HTTPException(422, "Cette sauvegarde vient d'une version plus récente de NidoJob : mettez d'abord NidoJob à jour")
    try:
        saved = Backup.model_validate(body)
    except ValidationError:
        raise HTTPException(422, NOT_A_BACKUP) from None
    kinds = {"page", "sitemap", "rss", "import", *(f"ats:{key}" for key in ats.NAMES)}
    if any(s.kind not in kinds for s in saved.sites) or any(i not in range(len(saved.sites)) for f in saved.filters for i in f.sites or []):
        raise HTTPException(422, NOT_A_BACKUP)
    places = [(o, *o.source.split(":")) for o in saved.offers]
    if any(int(key) >= len(saved.sites) if kind == "site" else key not in networks.NETWORKS for _, kind, key in places):
        raise HTTPException(422, NOT_A_BACKUP)
    _check_settings(saved.settings)
    searches = [(f, f.data()) for f in saved.filters]
    present = {_same_site(s): s["id"] for s in store.sites()}
    names = {norm(s["name"]): s["id"] for s in store.searches()}
    active = [k for k in networks.NETWORKS if k in saved.networks]
    fresh = {_same_site(s.model_dump()) for s in saved.sites} - set(present)
    replaced = {norm(f.name) for f in saved.filters} & set(names)
    summary = {"filters": len({norm(f.name) for f in saved.filters} - set(names)), "replaced": len(replaced), "sites": len(fresh),
               "known": len({_same_site(s.model_dump()) for s in saved.sites}) - len(fresh), "networks": [networks.NETWORKS[k]["name"] for k in active],
               "auto": saved.settings.auto}
    here = [present.get(_same_site(s.model_dump())) for s in saved.sites]
    followed = sum(store.is_tracked(f"site:{here[int(key)]}" if kind == "site" else o.source, o.ext_id) for o, kind, key in places)
    summary |= {"tracked": len(places) - followed, "followed": followed}
    if not apply:
        return summary
    if engine.busy():
        raise HTTPException(409, "Une collecte est en cours : attendez sa fin ou arrêtez-la")
    ids = []
    for site in saved.sites:
        key = _same_site(site.model_dump())
        if key not in present:
            present[key] = store.add_site(site.name.strip(), site.url, site.kind, site.method or "", site.config)
            store.update_site(present[key], enabled=site.enabled)
        ids.append(present[key])
    store.restore([o.row(f"site:{ids[int(key)]}" if kind == "site" else o.source) for o, kind, key in places])
    for search, data in searches:
        if data["sites"] is not None:
            data["sites"] = sorted({ids[i] for i in data["sites"]})
        if data["networks"] is not None:
            data["networks"] = [k for k in data["networks"] if k in networks.NETWORKS]
        names[norm(search.name)] = store.save_search(names.get(norm(search.name)), search.name.strip(), data, search.enabled, search.notify)
    for key in networks.NETWORKS:
        engine.update_network(key, enabled=key in active)
    store.set("settings", saved.settings.model_dump())
    engine.revision += 1
    return summary
