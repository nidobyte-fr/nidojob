import re
import time

import pytest
from fastapi.testclient import TestClient

from app import generic, main, networks
from app.net import FetchError
from app.store import group_duplicates

HEAD = {"X-NidoJob": "1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA", tmp_path)
    with TestClient(main.app, headers=HEAD) as c:
        assert c.post("/api/login", json={"password": "motdepasse-test"}).status_code == 200
        yield c


def drain():
    while not main.engine.queue.empty():
        what, filters, targeted = main.engine.queue.get()
        main.engine.queued.discard(what)
        main.engine.run(what, filters, targeted)


def collect(client, *sources):
    client.post("/api/collect", json={"sources": list(sources) or None})
    drain()


def add_site(client, url, name):
    key = client.post("/api/analyses", json={"url": url}).json()["id"]
    for _ in range(200):
        job = client.get(f"/api/analyses/{key}").json()
        if job["done"]:
            break
        time.sleep(0.05)
    assert not job["error"], job
    return client.post("/api/sites", json={"analysis": key, "name": name}).json()["id"], job["result"]


def test_acces():
    with TestClient(main.app) as c:
        assert c.get("/api/state").status_code == 401
        assert c.post("/api/login", json={"password": "motdepasse-test"}).status_code == 403  # sans l'en-tête de l'application
        assert c.post("/api/login", json={"password": "non"}, headers=HEAD).status_code == 401
        assert c.get("/").status_code == 200 and "default-src 'none'" in c.get("/").headers["content-security-policy"]
    main._failures.clear()


def test_addon_ingress_ou_mot_de_passe(monkeypatch):
    monkeypatch.setattr(main, "ADDON", True)
    with TestClient(main.app, client=("172.30.32.2", 1)) as c:
        assert c.get("/api/state").status_code == 200
    with TestClient(main.app, client=("192.168.1.50", 1)) as c:
        assert c.get("/api/state").status_code == 401 and c.get("/").headers["x-frame-options"] == "DENY"
        assert c.post("/api/login", json={"password": "motdepasse-test"}, headers=HEAD).status_code == 200
        assert c.get("/api/state").status_code == 200
    # Port ouvert sans mot de passe : refusé, avec la marche à suivre. Ingress continue de fonctionner.
    monkeypatch.setattr(main, "PASSWORD", "")
    with TestClient(main.app, client=("192.168.1.50", 1)) as c:
        refused = c.post("/api/login", json={"password": ""}, headers=HEAD)
        assert refused.status_code == 403 and "admin_password" in refused.json()["detail"] and c.get("/api/state").status_code == 401
    with TestClient(main.app, client=("172.30.32.2", 1)) as c:
        assert c.get("/api/state").status_code == 200 and "x-frame-options" not in c.get("/").headers


def test_repere_de_la_branche_dev(client, monkeypatch):
    assert client.get("/api/state").json()["dev"] is False
    monkeypatch.setattr(main, "DEV", True)
    assert client.get("/api/state").json()["dev"] is True


def test_docker_ne_croit_pas_l_adresse_ingress():
    with TestClient(main.app, client=("172.30.32.2", 1)) as c:
        assert c.get("/api/state").status_code == 401


def test_parcours_complet(client, web):
    body = {"name": "IT Manche", "titles": ["chef projet"], "keywords": ["python", "planning"], "places": [{"type": "departement", "code": "50", "label": "Manche (50)"}],
            "contracts": ["CDI"], "exclude": ["senior"]}
    search = client.post("/api/searches", json=body).json()["id"]
    site, result = add_site(client, web.url + "/accueil", "Grand Groupe")
    assert result["total"] == 300 and result["read"] == 6
    # Rien n'est collecté sans demande : seules les offres de l'aperçu sont dans la photo.
    assert main.engine.queue.empty() and client.get("/api/state").json()["stored"] == 6
    collect(client, f"site:{site}")
    state = client.get("/api/state").json()
    assert state["sites"][0]["status"] == "ok" and state["sites"][0]["total"] == 300 and "config" not in state["sites"][0]
    offers = client.get("/api/offers").json()
    # Un chef de projet sur dix offres, dans la Manche une fois sur quatre, en CDI.
    assert offers and all(o["title"].startswith("Chef de projet") and o["contracts"] == ["CDI"] and o["location"] == "Manche, France" for o in offers)
    # Aucune fiche n'a été ouverte : le critère sur la description reste à vérifier.
    assert all(o["searches"] == {str(search): ["mots-clés"]} for o in offers)
    detail = client.get(f"/api/offers/{offers[0]['id']}").json()
    assert detail["description"] is None and detail["readable"]
    # Ouvrir l'annonce la lit une fois, et la garde.
    read = client.post(f"/api/offers/{offers[0]['id']}/read").json()
    assert "planning" in read["description"] and not read["left"]
    collect(client, f"site:{site}")
    kept = client.get(f"/api/offers/{offers[0]['id']}").json()
    assert "planning" in kept["description"] and not kept["readable"]
    first = next(o for o in client.get("/api/offers").json() if o["id"] == offers[0]["id"])
    assert first["searches"] == {str(search): []} and "La Hague" in first["location"]
    # Le statut choisi survit au passage suivant.
    client.post("/api/offers/status", json={"ids": [offers[0]["id"]], "status": "suivie"})
    collect(client)
    assert next(o for o in client.get("/api/offers").json() if o["id"] == offers[0]["id"])["status"] == "suivie"
    # Modifier la recherche reclasse tout de suite.
    assert client.put(f"/api/searches/{search}", json={**body, "places": [{"type": "departement", "code": "13", "label": "Bouches-du-Rhône (13)"}]}).status_code == 200
    # Seule l'offre suivie reste, hors filtre.
    assert [(o["id"], o["searches"]) for o in client.get("/api/offers").json()] == [(offers[0]["id"], {})]
    preview = client.post("/api/searches/preview", json=body).json()
    # Une seule fiche lue : les autres sont mises de côté, leurs mots-clés étant inconnus.
    assert (preview["count"], preview["blind"]) == (1, len(offers) - 1) and preview["total"] > preview["count"]
    assert client.delete(f"/api/sites/{site}").status_code == 200 and client.get("/api/state").json()["sites"] == []


def test_notifications_seulement_en_automatique(client, web, monkeypatch):
    from tests.fake_sites import STATE
    sent = []
    monkeypatch.setattr(main.engine, "send", lambda title, message, link=None: sent.append((title, message)))
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur", "magasinier", "dessinateur"]})
    STATE["petit"] = 2
    try:
        site, _ = add_site(client, web.url + "/petit/", "Petit")
        collect(client)
        assert client.get("/api/state").json()["sites"][0]["last_count"] == 2 and site
        STATE["petit"] = 3
        collect(client)
        assert sent == []
        STATE["petit"] = 5
        main.engine.run("auto")
        assert len(sent) == 1 and sent[0][0] == "1 nouvelle offre : Atelier" and "Dessinateur" in sent[0][1]
        main.engine.run("auto")
        assert len(sent) == 1
    finally:
        STATE["petit"] = 5


def test_aucune_collecte_automatique_par_defaut(client):
    # Un ancien réglage « every » ne relance rien.
    main.store.set("settings", {"every": 6, "notify_mode": "off"})
    assert client.get("/api/state").json()["settings"]["auto"] == 0


def test_collecte_ciblee_par_les_filtres_choisis(client, web):
    chef = client.post("/api/searches", json={"name": "Chef", "titles": ["chef projet"]}).json()["id"]
    achat = client.post("/api/searches", json={"name": "Achat", "titles": ["acheteur"]}).json()["id"]
    site, _ = add_site(client, web.url + "/grand/SearchJobs", "Grand")
    assert client.get("/api/state").json()["sites"][0]["can_target"]
    client.post("/api/collect", json={"sources": [f"site:{site}"], "filters": [chef], "targeted": [site]})
    drain()
    found = {s["id"]: s for s in client.get("/api/state").json()["searches"]}
    assert found[chef]["total"] == 30 and found[achat]["total"] < 30 and found[chef]["collected"] and not found[achat]["collected"]
    stored = client.get("/api/state").json()["stored"]
    assert stored < 60  # pas toute la liste
    # Modifier un filtre ne relance rien, mais signale qu'il reste à collecter.
    client.put(f"/api/searches/{chef}", json={"name": "Chef", "titles": ["chef projet"], "contracts": ["CDI"]})
    assert next(s for s in client.get("/api/state").json()["searches"] if s["id"] == chef)["collected"]
    client.put(f"/api/searches/{chef}", json={"name": "Chef", "titles": ["comptable"]})
    assert main.engine.queue.empty() and client.get("/api/state").json()["stored"] == stored
    assert not next(s for s in client.get("/api/state").json()["searches"] if s["id"] == chef)["collected"]
    # Sans ciblage, toute la liste est lue.
    collect(client, f"site:{site}")
    assert client.get("/api/state").json()["stored"] == 300


def test_mise_a_jour_d_une_base_existante(tmp_path):
    import sqlite3
    from app.store import Store
    path = str(tmp_path / "ancien.db")
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE searches (id INTEGER PRIMARY KEY, name TEXT NOT NULL, data TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
      notify INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL); INSERT INTO searches VALUES (1,'Ancien','{"titles": ["soudeur"]}',1,1,'2026-12-24');""")
    db.close()
    old = Store(path).searches()[0]
    assert old["titles"] == ["soudeur"] and old["companies"] == [] and old["collected"] is None


def test_annonce_ouverte_qui_ne_remplit_pas_les_criteres(client, web):
    client.post("/api/searches", json={"name": "Mots", "titles": ["soudeur"], "keywords": ["introuvable"]})
    add_site(client, web.url + "/petit/", "Petit")
    offer = client.get("/api/offers").json()[0]
    read = client.post(f"/api/offers/{offer['id']}/read").json()
    assert read["left"] and "atelier" in read["description"] and client.get("/api/offers").json() == []


def test_arret(client, web):
    add_site(client, web.url + "/petit/", "Petit")
    client.post("/api/collect", json={"sources": None})
    assert client.post("/api/collect/stop").status_code == 200
    assert main.engine.queue.empty() and main.engine.cancelled.is_set()
    main.engine.cancelled.clear()


def test_page_collee_puis_suivante(client):
    from tests.test_sites import COLLE
    url = "https://www.exemple.fr/fr/nous-rejoindre"
    client.post("/api/searches", json={"name": "Naval", "titles": ["mécanicien"]})
    key = client.post("/api/analyses/paste", json={"url": url, "html": COLLE}).json()["id"]
    site = client.post("/api/sites", json={"analysis": key, "name": "Exemple"}).json()["id"]
    assert [o["title"] for o in client.get("/api/offers").json()] == ["CDI - Mécanicien naval monteur-ajusteur - F/H"]
    again = COLLE.replace("2026-54913", "2026-60000").replace("Pilotage production", "Achats")
    assert client.post(f"/api/sites/{site}/paste", json={"url": url, "html": again}).json() == {"read": 2, "added": 1}
    collect(client)  # une page collée n'est jamais relue sur le site
    state = client.get("/api/state").json()["sites"][0]
    assert state["status"] == "ok" and state["offers"] == 3
    assert client.post("/api/analyses/paste", json={"url": url, "html": "<p>rien</p>"}).status_code == 400


def test_lecture_d_une_annonce_a_la_demande(client, web):
    client.post("/api/searches", json={"name": "Tout", "exclude": ["zzz"]})
    add_site(client, web.url + "/petit/", "Petit")
    offer = client.get("/api/offers").json()[0]
    assert client.get(f"/api/offers/{offer['id']}").json()["readable"]
    assert "atelier" in client.post(f"/api/offers/{offer['id']}/read").json()["description"]


def test_connecteurs(client, monkeypatch):
    assert not any(n["enabled"] for n in client.get("/api/state").json()["networks"])  # tout est désactivé au départ
    assert client.put("/api/networks/francetravail", json={"enabled": True}).status_code == 404
    calls = []

    def fake(key, term, place):
        calls.append((key, term, place and place["code"]))
        if term == "panne":
            raise FetchError("Indeed : accès refusé par le site")
        return [{"id": "1", "url": "https://exemple.fr/1", "title": "Développeur Python", "company": "Acme", "location": "Saint-Lô (50)", "description": "CDI"}]
    monkeypatch.setattr(networks, "run", fake)
    monkeypatch.setattr("app.engine.time.sleep", lambda _: None)
    place = {"type": "departement", "code": "50", "label": "Manche (50)"}
    client.post("/api/searches", json={"name": "Dev", "titles": ["développeur"], "places": [place]})
    client.post("/api/searches", json={"name": "Tout", "places": [place], "sites": []})
    client.put("/api/networks/indeed", json={"enabled": True})
    drain()
    assert calls == []  # activer un connecteur ne lance rien
    collect(client, "net:indeed")
    assert calls == [("indeed", "développeur", "50")]
    net = next(n for n in client.get("/api/state").json()["networks"] if n["key"] == "indeed")
    assert net["status"] == "ok" and net["last_count"] == 1 and "Tout" in net["message"]
    assert [o["title"] for o in client.get("/api/offers").json()] == ["Développeur Python"]
    main.engine.run("auto")
    assert len(calls) == 1  # délai minimum entre deux passages
    client.post("/api/searches", json={"name": "Panne", "titles": ["panne"]})
    main.engine.run("net:indeed")
    assert next(n for n in client.get("/api/state").json()["networks"] if n["key"] == "indeed")["status"] == "partiel"


def row(i, source, title="Dev Java (H/F)", company="Orange", location="Lannion (22)", **more):
    return {"id": i, "source": source, "title": title, "company": company, "location": location, "url": f"https://x.fr/{i}", "posted": None, "description": None,
            "first_seen": "2026-12-25", "closed": 0, "status": "nouvelle", "contracts": [], "direct": None, "searches": {1: []}, **more}


def places(out, i):
    return [p["source"] for p in next(o for o in out if o["id"] == i)["places"]]


def test_presence_d_une_meme_annonce():
    out = group_duplicates([row(3, "net:indeed", "CDI - Dev Java - F/H", "Orange SA"), row(1, "site:1"), row(2, "site:1"), row(4, "net:indeed", company="Free"),
                            row(5, "net:hellowork", location="Paris"), row(6, "net:hellowork", "Dev Java Lannion H/F")])
    assert sorted(o["id"] for o in out) == [1, 2, 4, 5]
    assert places(out, 1) == ["site:1", "net:indeed", "net:hellowork"] and places(out, 2) == ["site:1"]


def test_presence_titres_proches_et_lien_d_origine():
    long_title = "Ingénieur systèmes embarqués drones navals"
    out = group_duplicates([row(1, "site:1", long_title), row(2, "net:indeed", "Ingénieur systèmes embarqués pour drones navals (H/F)"),
                            row(3, "net:hellowork", "Ingénieur systèmes radio navals")])
    assert places(out, 1) == ["site:1", "net:indeed"] and places(out, 3) == ["net:hellowork"]
    # Titre différent, mais Indeed donne l'adresse de l'annonce d'origine.
    out = group_duplicates([row(1, "site:1", "Soudeur"), row(2, "net:indeed", "Opérateur soudage", direct="https://x.fr/1?utm_source=indeed")])
    assert places(out, 1) == ["site:1", "net:indeed"]
    out = group_duplicates([row(2, "net:indeed", direct="https://autre.fr/poste/9")])
    assert places(out, 2) == ["net:indeed", "origine"]
    # Contrats différents : deux annonces.
    out = group_duplicates([row(1, "site:1", contracts=["CDI"]), row(2, "net:indeed", contracts=["Stage"])])
    assert len(out) == 2


def test_valeurs_refusees(client):
    for body in ({"name": ""}, {"name": "x", "contracts": ["Autre"]}, {"name": "x", "places": [{"type": "region", "code": "999", "label": "?"}]}):
        assert client.post("/api/searches", json=body).status_code == 422
    assert client.put("/api/settings", json={"notify_mode": "ntfy", "notify_url": "file:///x"}).status_code == 422
    assert client.post("/api/collect", json={"sources": ["nimporte"]}).status_code == 422


def test_offre_masquee_retrouvee_ailleurs():
    # Masquée sur un site d'emploi, puis collectée sur le site de l'entreprise : elle reste masquée.
    out = group_duplicates([row(1, "net:indeed", status="ecartee"), row(2, "site:1")])
    assert len(out) == 1 and out[0]["source"] == "site:1" and out[0]["status"] == "ecartee"


def test_offre_masquee_le_reste_apres_une_collecte(client, web):
    client.post("/api/searches", json={"name": "Soudeur", "titles": ["soudeur"]})
    site, _ = add_site(client, web.url + "/petit/", "Petit")
    offer = client.get("/api/offers").json()[0]
    client.post("/api/offers/status", json={"ids": [offer["id"]], "status": "ecartee"})
    collect(client, f"site:{site}")
    assert next(o for o in client.get("/api/offers").json() if o["id"] == offer["id"])["status"] == "ecartee"


def test_suivi(client, web):
    search = client.post("/api/searches", json={"name": "Soudeur", "titles": ["soudeur"]}).json()["id"]
    add_site(client, web.url + "/petit/", "Petit")
    offer = client.get("/api/offers").json()[0]
    assert offer["events"] == [] and offer["due"] is None
    status = lambda value: client.post("/api/offers/status", json={"ids": [offer["id"]], "status": value}).json()["event"]  # noqa: E731
    assert status("vue") is None and status("postulee")["status"] == "postulee"
    assert status("postulee") is None  # Pas de doublon au journal.
    note = client.post("/api/events", json={"offer_id": offer["id"], "day": "2026-12-20", "text": "Réponse reçue"}).json()
    client.post("/api/offers/due", json={"ids": [offer["id"]], "due": "2027-01-04"})
    # Suivie : conservée avec son journal, même sans filtre correspondant.
    client.delete(f"/api/searches/{search}")
    kept = client.get("/api/offers").json()
    assert len(kept) == 1 and kept[0]["searches"] == {} and kept[0]["due"] == "2027-01-04"
    assert [e["text"] or e["status"] for e in kept[0]["events"]] == ["postulee", "Réponse reçue"]
    client.delete(f"/api/events/{note['id']}")
    assert len(client.get("/api/offers").json()[0]["events"]) == 1
    assert client.post("/api/events", json={"offer_id": 9999, "day": "2026-12-20", "text": "x"}).status_code == 404
    assert client.post("/api/events", json={"offer_id": offer["id"], "day": "hier", "text": "x"}).status_code == 422
    assert client.post("/api/events", json={"offer_id": offer["id"], "day": "2026-12-20", "text": "  "}).status_code == 422


def test_recherche_dans_la_liste(client, web):
    client.post("/api/searches", json={"name": "Tout", "titles": ["soudeur", "cariste", "comptable"]})
    add_site(client, web.url + "/petit/", "Petit")
    ids = {o["title"].split()[0]: o["id"] for o in client.get("/api/offers").json()}
    find = lambda text: client.post("/api/offers/find", json={"terms": text.split(", ")}).json()  # noqa: E731
    names = lambda text: {k for k, v in ids.items() if v in find(text)["found"]}  # noqa: E731
    assert names("soudeurs") == {"Soudeur"} and names("CARISTE magasinier") == {"Magasinier"}
    assert names("soud") == set() and names("soud*") == {"Soudeur"}
    assert names("soudeur, cariste") == {"Soudeur", "Magasinier"} and names('"cariste magasinier"') == set()
    # La description compte dès qu'elle est lue ; avant, l'offre est signalée comme non lue.
    assert names("atelier") == set() and ids["Soudeur"] in find("atelier")["unread"]
    client.post(f"/api/offers/{ids['Soudeur']}/read")
    assert names("atelier") == {"Soudeur"} and ids["Soudeur"] not in find("introuvable")["unread"]


def test_flux_rss(client, web):
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur", "magasinier"]})
    site, result = add_site(client, web.url + "/flux/offres.rss", "Boîte")
    assert result["method"] == "Flux RSS « Offres de la boîte »" and result["total"] == 2
    offers = {o["title"]: o for o in client.get("/api/offers").json()}
    assert set(offers) == {"Soudeur F/H", "Magasinier"}
    one, two = offers["Soudeur F/H"], offers["Magasinier"]
    assert (one["location"], one["contracts"], one["posted"]) == ("Cherbourg-en-Cotentin (50)", ["CDD"], "2026-12-24")
    assert (two["location"], two["contracts"]) == ("Caen - Normandie", ["CDI"])
    # Le flux ne donne qu'un extrait : l'annonce est lue à l'ouverture.
    assert client.get(f"/api/offers/{one['id']}").json()["readable"]
    assert "atelier" in client.post(f"/api/offers/{one['id']}/read").json()["description"]
    collect(client, f"site:{site}")
    assert client.get("/api/state").json()["sites"][0]["status"] == "ok"
    assert "atelier" in client.get(f"/api/offers/{one['id']}").json()["description"]


def test_flux_rss_qui_se_vide(client, web):
    """Une offre sortie du flux reste en base, sans être dite retirée du site."""
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur"]})
    site, _ = add_site(client, web.url + "/flux/offres.rss", "Boîte")
    collect(client, f"site:{site}")
    main.store.update_site(site, config={"list_url": web.url + "/flux/offres.rss?dep=99"})
    for _ in range(3):
        collect(client, f"site:{site}")
    assert client.get("/api/state").json()["sites"][0]["status"] == "ok"
    offers = client.get("/api/offers").json()
    assert len(offers) == 1 and not offers[0]["closed"]


def test_flux_rss_trouves_sur_une_page(client, web, monkeypatch):
    _, result = add_site(client, web.url + "/flux/tous-les-flux-rss.aspx", "Boîte")
    assert [f["label"] for f in result["feeds"]] == ["Tout", "Manche (50)", "Vide"] and result["total"] == 2
    _, result = add_site(client, result["feeds"][1]["url"], "Boîte 50")
    assert result["total"] == 1
    from app import sites
    from app.net import Client, FetchError
    with Client() as http:
        # Le flux d'offres est proposé en plus du plan du site, pas celui des actualités. Sans plan du site, il sert de secours.
        found = sites.analyse(http, web.url + "/flux/js")
        assert found["kind"] == "sitemap" and len(found["feeds"]) == 1
        monkeypatch.setattr(sites.generic, "from_sitemaps", lambda *_: [])
        found = sites.analyse(http, web.url + "/flux/js")
        assert found["kind"] == "rss" and [f["label"] for f in found["feeds"]] == ["Offres d'emploi"]
        atom = sites.analyse(http, web.url + "/flux/atom.xml")["offers"]
        assert [(o["title"], o["posted"]) for o in atom] == [("Comptable", "2026-12-10")] and atom[0]["url"].endswith("/petit/offre.php?id=104")
        with pytest.raises(FetchError, match="DTD"):
            sites.analyse(http, web.url + "/flux/bombe.rss")


def test_toute_la_base(client, web):
    client.post("/api/searches", json={"name": "Un seul", "titles": ["soudeur"]})
    add_site(client, web.url + "/petit/", "Petit")
    assert len(client.get("/api/offers").json()) == 1
    everything = client.get("/api/offers?everything=1").json()
    assert len(everything) == 5 and sum(bool(o["searches"]) for o in everything) == 1
    site = client.get("/api/state").json()["sites"][0]
    assert (site["offers"], site["kept"]) == (5, 1)
    find = lambda **more: client.post("/api/offers/find", json={"terms": ["cariste"], **more}).json()["found"]  # noqa: E731
    assert find() == [] and len(find(everything=True)) == 1


def test_cle_du_connecteur_retire_effacee(tmp_path):
    from app.store import Store
    path = str(tmp_path / "ancienne.db")
    Store(path).set("secret:francetravail", {"client_id": "moi", "client_secret": "tres-secret"})
    assert Store(path).get("secret:francetravail") is None


def test_site_a_plusieurs_employeurs(client, web, monkeypatch):
    """Le nom du site n'est pas celui de l'employeur ; il est lu dans la fiche, puis gardé."""
    from app import sites
    monkeypatch.setattr(sites.generic, "BOARDS", {"127.0.0.1"})
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur"]})
    site, _ = add_site(client, web.url + "/petit/", "Portail")
    offer = client.get("/api/offers").json()[0]
    assert offer["company"] is None
    # Le texte n'est pas dans la page : elle n'est jamais demandée.
    detail = client.get(f"/api/offers/{offer['id']}").json()
    assert detail["script"] and not detail["readable"] and not detail["again"]
    assert client.post(f"/api/offers/{offer['id']}/read?again=1").json()["description"] is None


def test_relire_une_annonce(client, web, monkeypatch):
    from app import sites
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur"]})
    add_site(client, web.url + "/petit/", "Petit")
    offer = client.get("/api/offers").json()[0]
    assert not client.get(f"/api/offers/{offer['id']}").json()["again"]
    assert client.post(f"/api/offers/{offer['id']}/read").json()["again"]
    read = sites.generic.read_detail
    monkeypatch.setattr(sites.generic, "read_detail", lambda *a: {**read(*a), "description": "Texte relu"})
    assert client.post(f"/api/offers/{offer['id']}/read").json()["description"] != "Texte relu"
    assert client.post(f"/api/offers/{offer['id']}/read?again=1").json()["description"] == "Texte relu"


def test_extrait_dans_les_mots_cles(client):
    from app.matching import evaluate
    search = {**main.SEARCH_DEFAULT, "keywords": ["python"]}
    offer = {"title": "Ingénieur", "company": None, "excerpt": "Vous codez en Python...", "description": None}
    assert evaluate(search, offer) == []
    assert evaluate(search, {**offer, "excerpt": "Vous codez..."}) == ["mots-clés"]  # la suite est inconnue
    assert evaluate(search, {**offer, "description": "Vous codez en Java"}) is None


def test_anciennes_fiches_france_travail_a_relire(tmp_path):
    from app.store import Store
    path = str(tmp_path / "ancienne.db")
    old = Store(path)
    old.save_offers("site:1", "Portail", [{"id": i, "url": u, "title": "Soudeur", "description": "Aide"} for i, u in enumerate(("https://candidat.francetravail.fr/offres/recherche/detail/1", "https://x.fr/1"))])
    with old.write() as db:
        db.execute("PRAGMA user_version=0")
    assert [(o["description"], o["company"]) for o in Store(path).offers()] == [(None, None), ("Aide", "Portail")]


def test_texte_non_lu_mis_de_cote(client, web):
    """Sans le texte, un mot-clé ne prouve rien : ces offres ne comptent pas comme trouvées."""
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur"], "keywords": ["atelier"]})
    add_site(client, web.url + "/petit/", "Petit")
    state = client.get("/api/state").json()
    assert (state["searches"][0]["total"], state["searches"][0]["fresh"], state["searches"][0]["blind"], state["sites"][0]["kept"]) == (0, 0, 1, 0)
    with main.store.write() as db:
        db.execute("UPDATE matches SET notified=0")
        db.execute("UPDATE searches SET notify=1")
    assert main.store.pending_notifications() == {}
    offer = client.get("/api/offers").json()[0]
    client.post(f"/api/offers/{offer['id']}/read")
    state = client.get("/api/state").json()
    assert (state["searches"][0]["total"], state["searches"][0]["blind"], state["sites"][0]["kept"]) == (1, 0, 1)


def test_progression_et_bilan(client, web):
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur"]})
    one, _ = add_site(client, web.url + "/petit/", "Petit")
    two, _ = add_site(client, web.url + "/public/offres?lieux=50D", "Public")
    seen, real = [], main.engine.store.save_offers

    def spy(source, *args):
        seen.append({**main.engine.progress, "revision": main.engine.revision})
        return real(source, *args)
    main.engine.store.save_offers = spy
    before = main.engine.revision
    try:
        collect(client)
    finally:
        main.engine.store.save_offers = real
    assert [(p["source"], p["index"], p["of"], p["read"], p["saving"], p["waiting"]) for p in seen] == [
        (f"site:{one}", 0, 2, 5, True, [f"site:{two}"]), (f"site:{two}", 1, 2, 58, True, [])]
    # Une source terminée est consultable avant la suivante.
    assert [p["revision"] - before for p in seen] == [0, 1] and seen[1]["total"] == 58
    state = client.get("/api/state").json()
    assert state["revision"] == before + 2 and not state["running"] and not state["stopping"]
    report = state["report"]
    assert (report["read"], report["sources"], report["problems"], report["stopped"]) == (63, 2, [], False) and report["new"] >= 38


def test_bilan_cite_les_sources_en_erreur(client, web):
    site, _ = add_site(client, web.url + "/petit/", "Petit")
    main.store.update_site(site, config={"list_url": web.url + "/nulle-part"})
    collect(client, f"site:{site}")
    assert client.get("/api/state").json()["report"]["problems"] == ["Petit"]


def send(client, url, html, **more):
    return client.post("/api/capture", json={"url": url, "html": html, **more})


LISTE = "<html><body><ul>" + "".join(f'<li><a href="https://emploi.exemple.fr/offres/{i}-poste"><h3>{t}</h3></a> Caen (14) CDI</li>' for i, t in enumerate(("Soudeur", "Cariste", "Acheteur"), 100)) + "</ul></body></html>"


def test_extension_liste(client):
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur"]})
    url = "https://emploi.exemple.fr/offres?page=1"
    first = send(client, url, LISTE).json()
    # Site inconnu : rien n'est enregistré avant que l'utilisateur ait confirmé et donné un nom.
    assert (first["kind"], first["company"], first["total"], first["sample"]) == ("new", "Exemple", 3, ["Soudeur", "Cariste", "Acheteur"])
    assert client.get("/api/state").json()["sites"] == []
    revision = client.get("/api/state").json()["revision"]
    done = send(client, url, LISTE, name="Exemple SA").json()
    assert (done["kind"], done["read"], done["added"], done["kept"]) == ("list", 3, 3, 1)
    state = client.get("/api/state").json()
    assert [(s["name"], s["kind"], s["offers"]) for s in state["sites"]] == [("Exemple SA", "import", 3)] and state["revision"] > revision
    # Page suivante du même site : plus de question, seules les nouvelles s'ajoutent.
    again = send(client, "https://emploi.exemple.fr/offres?page=2", LISTE.replace("102-poste", "103-poste")).json()
    assert (again["read"], again["added"]) == (3, 1) and len(client.get("/api/state").json()["sites"]) == 1


def test_extension_annonce(client):
    client.post("/api/searches", json={"name": "Atelier", "titles": ["soudeur"], "keywords": ["inox"]})
    send(client, "https://emploi.exemple.fr/offres", LISTE, name="Exemple SA")
    url = "https://emploi.exemple.fr/offres/100-poste"
    assert client.get("/api/state").json()["searches"][0]["total"] == 0
    listed = next(o for o in client.get("/api/offers?everything=1").json() if o["url"] == url)
    assert client.get(f"/api/offers/{listed['id']}").json()["sent"] is True
    empty = send(client, url, "<html><body><h1>Soudeur</h1></body></html>")
    assert empty.status_code == 400 and "pas encore affiché" in empty.json()["detail"]
    page = "<html><body><h1>Soudeur</h1><p>Vous assemblez des cuves en inox dans notre atelier de Caen, en équipe.</p></body></html>"
    assert send(client, url + "?utm_source=x", page).json()["kind"] == "offer"
    assert client.get("/api/state").json()["searches"][0]["total"] == 1
    offer = next(o for o in client.get("/api/offers").json() if o["url"] == url)
    assert "inox" in client.get(f"/api/offers/{offer['id']}").json()["description"]


def test_extension_annonce_inconnue(client):
    """Une annonce ouverte directement est ajoutée seule, sans les offres suggérées."""
    page = """<html><body><div itemscope itemtype="https://schema.org/JobPosting"><h1>Chef d'atelier</h1><div itemprop="description"><p>Vous dirigez un atelier de vingt personnes et suivez la qualité des pièces produites chaque jour.</p></div>
    <div itemprop="hiringOrganization"><span itemprop="name">Forge du Nord</span></div></div><ul><li><a href="/job/2222">Un autre poste</a></li><li><a href="/job/3333">Encore un autre</a></li></ul></body></html>"""
    url = "https://jobs.portail.fr/job/1111"
    first = send(client, url, page).json()
    assert (first["kind"], first["company"], first["sample"]) == ("new", "Forge du Nord", ["Chef d'atelier"])
    done = send(client, url, page, name="Forge du Nord").json()
    assert (done["kind"], done["added"]) == ("offer", 1)
    offers = client.get("/api/offers?everything=1").json()
    assert [(o["title"], o["company"]) for o in offers] == [("Chef d'atelier", "Forge du Nord")]


def test_extension_refus(client):
    assert send(client, "https://emploi.exemple.fr/", "<html><body>Bonjour</body></html>").status_code == 400
    assert send(client, "file:///etc/passwd", LISTE).status_code == 422
    assert client.post("/api/capture", json={"url": "https://a.fr/", "html": LISTE}, headers={"X-NidoJob": "0"}).status_code == 403


def test_extension_a_telecharger(client):
    import io
    import json as js
    import zipfile
    answer = client.get("/api/extension.zip")
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    manifest = js.loads(archive.read("nidojob-extension/manifest.json"))
    assert manifest["version"] == client.get("/api/state").json()["extension"] and manifest["version"] in answer.headers["content-disposition"]
    # Aucun accès permanent aux sites : seulement l'onglet cliqué, et l'adresse que l'utilisateur autorise.
    assert "host_permissions" not in manifest and "content_scripts" not in manifest and manifest["permissions"] == ["activeTab", "scripting", "storage"]
    for name in ("background.js", "page.js", "words.js", "popup.html", "popup.js", "icon.png"):
        assert f"nidojob-extension/{name}" in archive.namelist()


CARTES = "<html><body><nav><ul><li><a href='/groupe'>Le groupe</a></li></ul></nav><div class='liste'>" + "".join(
    f"<div class='bloc {'neuf' if i == 'a' else ''}'><h3>{t}</h3><p>Caen (14)</p><a href='/aide'>Aide</a><a href='/p/{i}'>Voir</a></div>" for i, t in zip("abc", ("Soudeur", "Cariste", "Acheteur"), strict=True)) + "</div></body></html>"
EXEMPLE = {"item": "div.liste > div.bloc", "title": "h3"}


def test_exemple_montre(client):
    url = "https://petit.exemple.fr/postes"
    assert send(client, url, CARTES).status_code == 400
    assert send(client, url, CARTES, rule=EXEMPLE).json()["sample"] == ["Soudeur", "Cariste", "Acheteur"]
    done = send(client, url, CARTES, rule=EXEMPLE, name="Petit").json()
    assert (done["kind"], done["read"], done["added"]) == ("list", 3, 3)
    offers = client.get("/api/offers?everything=1").json()
    # Le lien d'aide, commun à tous les blocs, n'est pas pris pour une offre.
    assert {(o["title"], o["url"], o["location"]) for o in offers} >= {("Cariste", "https://petit.exemple.fr/p/b", "Caen (14)")}
    # L'exemple est retenu : la page suivante se lit sans le montrer de nouveau.
    after = send(client, url + "?page=2", CARTES.replace("/p/a", "/p/d")).json()
    assert (after["kind"], after["read"], after["added"]) == ("list", 3, 1)
    assert "votre exemple" in client.get("/api/state").json()["sites"][0]["method"]


def test_exemple_refuse(client):
    url = "https://petit.exemple.fr/postes"
    for rule in ({"item": "div.liste > div.bloc", "title": "h4"}, {"item": "div[[", "title": ""}, {"item": "nav:inconnu(2)", "title": ""}):
        assert send(client, url, CARTES, rule=rule).status_code == 400
    assert send(client, url, CARTES, rule={"item": "x" * 700, "title": ""}).status_code == 422


def test_installable_sans_connexion():
    """Le navigateur demande le manifeste et les icônes avant toute connexion."""
    with TestClient(main.app) as c:
        page = c.get("/")
        assert 'rel="manifest"' in page.text and "manifest-src 'self'" in page.headers["content-security-policy"]
        manifest = c.get("/manifest.webmanifest")
        assert manifest.headers["content-type"].startswith("application/manifest+json") and manifest.json()["display"] == "standalone"
        for icon in [*(i["src"] for i in manifest.json()["icons"]), "icon.svg", "icon-180.png"]:
            assert c.get("/" + icon).status_code == 200, icon
        assert c.get("/api/state").status_code == 401 and c.get("/index.html").status_code == 401


def test_exemple_application_a_page_unique(client):
    """Les adresses ne diffèrent qu'après le #."""
    url = "https://rh.exemple.fr/portail#/offres"
    page = CARTES.replace("/p/", "https://rh.exemple.fr/portail#/offre/")
    assert send(client, url, page, rule=EXEMPLE, name="RH").json()["added"] == 3
    assert "https://rh.exemple.fr/portail#/offre/b" in {o["url"] for o in client.get("/api/offers?everything=1").json()}
    assert generic.canonical("https://a.fr/offre/1#contenu") == "https://a.fr/offre/1"


def test_exemple_sans_lien(client):
    """Offres ouvertes par un script : reconnues à leur titre, puis complétées quand leur fiche est affichée."""
    url = "https://rh.exemple.fr/portail"
    page = "<html><body><div class='l'>" + "".join(f"<div class='c'><h3>{t}</h3><p>Caen (14)</p><a href='/aide'>Aide</a></div>" for t in ("Soudeur", "Cariste", "Acheteur")) + "</div></body></html>"
    rule = {"item": "div.l > div.c", "title": "h3"}
    assert send(client, url, page, rule=rule, name="RH").json()["added"] == 3
    again = send(client, url, page).json()
    assert (again["kind"], again["read"], again["added"]) == ("list", 3, 0)
    sheet = "<html><body><h1>Cariste</h1><p>Vous conduisez un chariot élévateur dans notre entrepôt de Caen.</p></body></html>"
    done = send(client, url, sheet).json()
    assert (done["kind"], done["title"], done["added"]) == ("offer", "Cariste", 0)
    offer = next(o for o in client.get("/api/offers?everything=1").json() if o["title"] == "Cariste")
    assert "chariot" in client.get(f"/api/offers/{offer['id']}").json()["description"]


MENU = "<div class='haut'><a href='/a'>Accueil</a><div>Suivez nous</div><div>Ma recherche, mon alerte</div><div>Bonjour</div><div>CAMILLE EXEMPLE</div><div>Mes pièces jointes</div><div>Déconnecter</div></div>"
TEXTE = "<div><h3>Missions</h3><p>Vous assemblez des cuves en inox dans notre atelier de Caen, en équipe de jour, et contrôlez vos soudures.</p></div><div><h3>Profil</h3><p>CAP soudure et première expérience.</p></div>"


@pytest.mark.parametrize("fiche", [
    f"<html><body>{MENU}<form id='page'><div><h1>Soudeur</h1>{TEXTE}</div></form></body></html>",
    f"<html><body><form id='page'>{MENU}<div><h2>Soudeur</h2>{TEXTE}</div></form></body></html>",
    f"<html><body>{MENU}<div class='fil'>Offres</div><div><span>Soudeur</span></div>{TEXTE}</body></html>",
])
def test_extension_annonce_sans_les_menus(client, fiche):
    """Page entière dans un formulaire, ou menus sans balise dédiée : seul le texte de l'annonce est gardé."""
    send(client, "https://emploi.exemple.fr/offres", LISTE, name="Exemple SA")
    url = "https://emploi.exemple.fr/offres/100-poste"
    assert send(client, url, fiche).json()["kind"] == "offer"
    offer = next(o for o in client.get("/api/offers?everything=1").json() if o["url"] == url)
    text = client.get(f"/api/offers/{offer['id']}").json()["description"]
    assert "inox" in text and "CAP soudure" in text and "CAMILLE" not in text and "Mes pièces jointes" not in text and "debut-annonce" not in text


def test_extension_page_sans_l_annonce(client):
    send(client, "https://emploi.exemple.fr/offres", LISTE, name="Exemple SA")
    answer = send(client, "https://emploi.exemple.fr/offres/100-poste", f"<html><body>{MENU}<p>Ma recherche : 12</p></body></html>")
    assert answer.status_code == 400 and "pas été trouvé" in answer.json()["detail"]


def test_vider_une_source(client):
    send(client, "https://emploi.exemple.fr/offres", LISTE, name="Exemple SA")
    send(client, "https://autre.exemple.org/offres", LISTE.replace("emploi.exemple.fr", "autre.exemple.org"), name="Autre")
    every = lambda: client.get("/api/offers?everything=1").json()  # noqa: E731
    site = next(s for s in client.get("/api/state").json()["sites"] if s["name"] == "Exemple SA")
    source = f"site:{site['id']}"
    mine = {o["title"]: o["id"] for o in every() if o["source"] == source}
    client.post("/api/offers/status", json={"ids": [mine["Soudeur"]], "status": "postulee"})
    client.post("/api/offers/status", json={"ids": [mine["Cariste"]], "status": "ecartee"})
    assert client.get("/api/stock", params={"source": source}).json() == {"tracked": 1, "hidden": 1, "others": 1}
    assert client.post("/api/empty", json={"source": source}).json() == {"removed": 1}
    assert client.get("/api/stock", params={"source": source}).json() == {"tracked": 1, "hidden": 1, "others": 0}
    assert client.post("/api/empty", json={"source": source, "tracked": True, "hidden": True}).json() == {"removed": 2}
    # La source reste, l'autre n'est pas touchée, et un nouvel envoi remet les offres.
    state = client.get("/api/state").json()
    assert {s["name"]: s["offers"] for s in state["sites"]} == {"Exemple SA": 0, "Autre": 3}
    assert send(client, "https://emploi.exemple.fr/offres", LISTE).json()["added"] == 3
    assert client.post("/api/empty", json={"source": "tout"}).status_code == 422


def test_a_propos_cite_chaque_bibliotheque():
    """§10 du cahier des charges : la page nomme les bibliothèques installées."""
    from pathlib import Path
    root = Path(main.__file__).parent.parent
    listed = re.sub(r"[^a-z0-9]", "", re.search(r"const LIBRARIES = .*", (root / "app/web/index.html").read_text(encoding="utf-8"))[0].lower())
    names = [re.split(r"[=\[]", line)[0].strip() for line in (root / "requirements.txt").read_text().splitlines() if line.strip() and not line.startswith("#")]
    assert names and all(re.sub(r"python-|4$", "", n) in listed for n in names), names


def test_sauvegarde(client, tmp_path, monkeypatch):
    store = main.store
    one = store.add_site("Alpha", "https://alpha.example/jobs", "page", "Lecture de la page", {"list_url": "https://alpha.example/jobs"})
    two = store.add_site("Beta", "https://beta.example", "import", "Pages envoyées depuis votre navigateur", {"list_url": "https://beta.example/x"})
    store.update_site(one, enabled=False)
    store.save_offers(f"site:{one}", "Alpha", [{"id": "1", "title": "Offre secrète", "url": "https://alpha.example/1"}])
    client.post("/api/offers/status", json={"ids": [store.offers()[0]["id"]], "status": "ecartee"})
    # Suivies : une sur le site d'une entreprise, une sur un connecteur, avec note et échéance.
    store.save_offers(f"site:{two}", "Beta", [{"id": "b", "title": "Chef d'atelier", "url": "https://beta.example/b", "description": "Texte lu"}, {"id": "v", "title": "Déjà vue", "url": "https://beta.example/v"}])
    store.save_offers("net:indeed", None, [{"id": "i", "title": "Chef de quai", "url": "https://indeed.example/i", "company": "Gamma"}])
    at = {o["ext_id"]: o["id"] for o in store.offers()}
    client.post("/api/offers/status", json={"ids": [at["v"]], "status": "vue"})
    client.post("/api/offers/status", json={"ids": [at["b"]], "status": "postulee"})
    client.post("/api/offers/status", json={"ids": [at["i"]], "status": "suivie"})
    client.post("/api/offers/due", json={"ids": [at["b"]], "due": "2027-01-15"})
    client.post("/api/events", json={"offer_id": at["b"], "day": "2026-12-30", "text": "Appelé"})
    client.post("/api/searches", json={"name": "Chef", "titles": ["chef"], "sites": [two], "networks": ["indeed"], "notify": False})
    client.put("/api/networks/indeed", json={"enabled": True})
    client.put("/api/settings", json={"auto": 24, "notify_mode": "ntfy", "notify_url": "https://ntfy.example/a"})
    answer = client.get("/api/backup")
    assert "nidojob-" in answer.headers["content-disposition"] and "Offre secrète" not in answer.text and "Déjà vue" not in answer.text and "cookie_key" not in answer.text
    saved = answer.json()

    # Sur la même installation : rien en double, l'offre masquée le reste.
    assert client.post("/api/backup?apply=true", json=saved).json() | {"networks": 0} == {"filters": 0, "replaced": 1, "sites": 0, "known": 2, "networks": 0, "auto": 24, "tracked": 0, "followed": 2}
    assert len(store.sites()) == 2 and len(store.searches()) == 1 and store.offers()[0]["status"] == "ecartee" and len(store.offers()) == 4
    assert client.get("/api/backup").json() == saved

    # Sur une autre, où les numéros diffèrent. L'aperçu ne change rien.
    monkeypatch.setattr(main, "DATA", tmp_path / "autre")
    with TestClient(main.app, headers=HEAD) as other:
        other.post("/api/login", json={"password": "motdepasse-test"})
        main.store.add_site("Autre", "https://autre.example", "page", "", {"list_url": "https://autre.example"})
        assert other.post("/api/backup", json=saved).json()["sites"] == 2 and len(main.store.sites()) == 1
        assert other.post("/api/backup?apply=true", json=saved).status_code == 200
        named = {s["name"]: s for s in main.store.sites()}
        search = main.store.searches()[0]
        assert search["sites"] == [named["Beta"]["id"]] and search["networks"] == ["indeed"] and not search["notify"]
        assert named["Alpha"]["enabled"] == 0 and main.engine.enabled_networks() == ["indeed"]
        assert main.engine.settings()["auto"] == 24 and main.engine.settings()["notify_url"] == "https://ntfy.example/a"
        kept = {o["title"]: o for o in main.store.matched() if o["status"] != "nouvelle"}
        assert set(kept) == {"Chef d'atelier", "Chef de quai"} and len(main.store.offers()) == 2
        job = kept["Chef d'atelier"]
        assert (job["source"], job["status"], job["due"], job["description"]) == (f"site:{named['Beta']['id']}", "postulee", "2027-01-15", "Texte lu")
        assert [e["text"] for e in job["events"]] == ["", "Appelé"] and kept["Chef de quai"]["source"] == "net:indeed"
        # Suivi modifié ici : un second import ne l'écrase pas. Simplement vue ici : elle reprend son suivi.
        main.store.set_status([job["id"]], "entretien")
        main.store.set_status([kept["Chef de quai"]["id"]], "vue")
        again = other.post("/api/backup?apply=true", json=saved).json()
        assert (again["tracked"], again["followed"]) == (1, 1)
        assert {o["title"]: o["status"] for o in main.store.offers()} == {"Chef d'atelier": "entretien", "Chef de quai": "suivie"}
        # Fichiers refusés, sans rien changer.
        bad = {**saved, "sites": [{**saved["sites"][0], "url": "javascript:alert(1)"}]}
        for content in ({}, {**saved, "app": "x"}, {**saved, "format": 99}, bad, {**saved, "offers": [{**saved["offers"][0], "url": "javascript:alert(1)"}]}, {**saved, "offers": [{**saved["offers"][0], "source": "site:9"}]}, {**saved, "sites": []}, {**saved, "sites": [{**s, "kind": "ats:x"} for s in saved["sites"]]}):
            assert other.post("/api/backup?apply=true", json=content).status_code == 422
        assert len(main.store.sites()) == 3
