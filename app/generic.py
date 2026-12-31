"""Lecture d'une page emploi inconnue, sans règle propre au site.

Principe : sur une liste d'offres, les liens vers les offres se ressemblent
(même forme d'adresse) et sont répétés. On regroupe les liens par forme, on note
chaque groupe et on lit la fiche autour de chaque lien du meilleur.
"""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag
from soupsieve import SelectorSyntaxError

from . import ats, geo
from .net import Client, FetchError
from .text import clean_title, contracts_in, html_to_text, norm, parse_date, sane_date, squash

JOB_WORDS = re.compile(r"(offre|job|emploi|poste|vacan|career|carriere|recrut|annonce|position|opening|opportunit|metier|stelle|requisition)")
BAD_WORDS = re.compile(r"(actualit|news|blog|article|press|event|evenement|legal|mention|cookie|privacy|confidential|login|connexion|"
                       r"register|inscription|contact|faq|talentcommunity|share|partage|mailto|category|categorie|produit|product|temoign|"
                       r"applicationmethod|/apply|postuler|candidature-spontanee)")
GENERIC_TEXT = re.compile(r"^(postuler|apply( now)?|voir( l offre| plus| le poste| le detail)?|en savoir plus|lire( la suite)?|decouvrir.*|details?|"
                          r"view( job| more)?|learn more|read more|consulter.*|je postule|partager|share|\d+|suiv.*|prec.*|next|prev.*)$")
LIST_LINK = re.compile(r"(nos offres|offres d emploi|toutes (nos |les )?offres|offres (a pourvoir|disponibles)|voir les offres|postes ouverts|"
                       r"open positions|all jobs|search jobs|see (all )?(jobs|positions)|view (all )?jobs|job openings|current openings|"
                       r"nos (postes|recrutements)|rejoignez nous|nous rejoindre|carrieres?|careers?|recrutement|jobs)")
NEXT_TEXT = re.compile(r"^(suiv\w*|next( page)?|page suivante|plus d offres|load more|(show|load|see) more( jobs| results)?|(afficher|voir|charger) (les )?(\d+ )?(offres|resultats|annonces) suivant\w*|(afficher|voir|charger) (plus|la suite)( (d |de )?(offres|resultats|annonces))?)$")
TRACKING = re.compile(r"^(utm_\w+|source|src|ref|gclid|fbclid|origin|tracking|lang|locale|sessionid|jsessionid)$", re.I)
SEARCH_NAMES = ["search", "q", "query", "keyword", "keywords", "k", "s", "motcle", "motscles", "mots_cles", "text", "recherche", "searchtext", "what"]
FH = re.compile(r"(?i)\b(h\s*/\s*f|f\s*/\s*h|m\s*/\s*[wf]\s*/\s*d|m\s*/\s*f)\b")


def soup_of(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html, "html.parser")
    return soup


# Marques laissées par les pages de contrôle des protections courantes.
_CHALLENGE = re.compile(r"(cf-chl-|/cdn-cgi/challenge-platform|_Incapsula_Resource|captcha-delivery\.com|px-captcha|awswaf\.com|"
                        r"<title>\s*(just a moment|un instant|access denied|attention required))", re.I)


# Aucun motif ne franchit un « < » : le temps de lecture reste proportionnel à la taille de la page.
_BLOCK = re.compile(r"<(/?)(script|style|noscript|title)\b([^<>]*)>", re.I)
_TAG = re.compile(r"<[^<>]+>")


def _blocks(html: str) -> tuple[str, int, bool]:
    """Page sans ses scripts ni ses styles, taille du plus gros script écrit dans la page, présence d'un titre."""
    kept, position, inline, title, opened = [], 0, 0, False, None
    for tag in _BLOCK.finditer(html):
        closing, name = bool(tag[1]), tag[2].lower()
        if opened is None:
            if not closing:
                opened = (name, tag)
        elif closing and name == opened[0]:
            start = opened[1]
            content = html[start.end():tag.start()]
            if name == "title":
                title = title or bool(content.strip())
            else:
                kept.append(html[position:start.start()])
                position = tag.end()
                attributes = start[3].lower()
                if name == "script" and "src=" not in attributes and "json" not in attributes:
                    inline = max(inline, len(content))
            opened = None
    kept.append(html[position:])
    return " ".join(kept), inline, title


def is_challenge(html: str) -> bool:
    """Page de contrôle anti-robot servie à la place du contenu, souvent avec un code 200."""
    text, inline, title = _blocks(html)
    words = len(_TAG.sub(" ", text).split())
    if words > 120:
        return False
    if _CHALLENGE.search(html):
        return True
    # Presque aucun texte, pas de titre, et un gros script illisible dans la page elle-même.
    return words < 15 and not title and inline > 20000


NO_LINK = "nidojob="
ROUTE = re.compile(r"^(?!:~:).*[/=?]")


def canonical(url: str) -> str:
    """Adresse stable d'une offre : sans suivi ni ancre.

    Une application à page unique distingue ses pages après le # ("#/offre/12") : cette partie reste."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if not TRACKING.match(k)]
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/") or "/", urlencode(query), parts.fragment if ROUTE.search(parts.fragment) else ""))


def _shape(url: str) -> str | None:
    """Forme d'une adresse : les parties propres à une offre deviennent « * »."""
    parts = urlsplit(url)
    segments = [unquote(s) for s in parts.path.split("/") if s]
    out, variable = [], False
    for index, segment in enumerate(segments):
        last = index >= len(segments) - 2
        if re.search(r"\d{3,}", segment) or segment.count("-") >= 2 or segment.count("_") >= 2 or (last and segment.isdigit()):
            out.append("*")
            variable = True
        else:
            out.append(segment.lower())
    # /offre/titre-du-poste/12345 et /offre/comptable/12345 ont la même forme.
    if len(out) >= 2 and out[-1] == "*" and variable and not JOB_WORDS.search(out[-2]):
        # Un mot fixe comme /detail/ n'est pas un titre : /detail/12345 et /detail/217ABCD vont ensemble.
        if re.fullmatch(r"\d+", segments[-1]) and not re.fullmatch(r"(details?|view|show|fiche|id|item|page|p)", out[-2]):
            out[-2] = "*"
    keys = []
    for key, value in parse_qsl(parts.query):
        if TRACKING.match(key):
            continue
        if re.search(r"\d{2,}", value) or re.search(r"(id|ref|job|offre|slug)$", key, re.I):
            keys.append(f"{key}=*")
            variable = True
        else:
            keys.append(f"{key}={value}")
    if not variable:
        # Dernier recours : /jobs/comptable, où seul le dernier segment change.
        if len(out) >= 2 and JOB_WORDS.search(out[-2]):
            out[-1] = "*"
        else:
            return None
    return f"{parts.netloc.lower()}/{'/'.join(out)}?{'&'.join(sorted(keys))}"


def _card(link: Tag, group: set[str], base: str) -> Tag:
    """Plus grand bloc autour du lien qui ne contient que cette offre."""
    own = canonical(urljoin(base, link["href"]))
    card = link
    for parent in link.parents:
        if not isinstance(parent, Tag) or parent.name in ("body", "html", "main", "[document]"):
            break
        others = {canonical(urljoin(base, a["href"])) for a in parent.find_all("a", href=True)} & group
        if others - {own}:
            break
        card = parent
        if parent.name in ("article", "li", "tr"):
            break
    return card


def _title(link: Tag, card: Tag) -> str:
    text = clean_title(link.get_text(" ", strip=True))
    heading = link.find(re.compile(r"^h[1-6]$")) or card.find(re.compile(r"^h[1-6]$"))
    marked = card.find(class_=re.compile(r"(?i)(job|offer|offre|poste|position)?[-_]*(title|titre|intitule)"))
    heading_text = clean_title(heading.get_text(" ", strip=True)) if heading else ""
    marked_text = clean_title(marked.get_text(" ", strip=True)) if marked else ""
    for candidate in (heading_text, marked_text) if len(text) > 90 or GENERIC_TEXT.match(norm(text)) or not text else ():
        if 3 < len(candidate) < 200 and not GENERIC_TEXT.match(norm(candidate)):
            return candidate
    label = clean_title(link.get("title") or link.get("aria-label") or "")
    if (not text or GENERIC_TEXT.match(norm(text))) and label and not GENERIC_TEXT.match(norm(label)):
        return label
    return "" if GENERIC_TEXT.match(norm(text)) else text[:200]


def _leaves(card: Tag) -> list[tuple[str, str]]:
    """(classes, texte) de chaque petit morceau de texte de la fiche."""
    out = []
    for node in card.find_all(string=True):
        parent = node.parent
        if parent is None or parent.name in ("script", "style", "noscript", "svg", "option"):
            continue
        text = squash(node)
        if not text or len(text) > 160:
            continue
        chain = [parent, *list(parent.parents)[:2]]
        classes = " ".join(" ".join(p.get("class") or []) + f" {p.get('itemprop') or ''} {p.get('data-label') or ''}"
                           for p in chain if isinstance(p, Tag) and p is not card).lower()
        for piece in re.split(r"\s[•|·]\s|\s\|\s", text):
            out.append((classes, piece.strip(" •|·")))
    return out


_PLACE_CLASS = re.compile(r"(location|localisation|localite|lieu|ville|city|place|address|region)")


def _details(card: Tag, title: str) -> dict:
    """Lieu, contrat et date lus dans la fiche."""
    location = contract = posted = None
    guess = None
    for classes, text in _leaves(card):
        plain = norm(text)
        if not plain or plain == norm(title) or GENERIC_TEXT.match(plain):
            continue
        if not location and _PLACE_CLASS.search(classes) and len(text) < 120 and plain not in ("lieu", "localisation", "location", "ville"):
            location = re.sub(r"(?i)^(lieu|localisation|location|ville)\s*:\s*", "", text)
        if not contract and len(text) < 60:
            contract = text if contracts_in(text) else None
        if not posted and len(text) < 60 and re.search(r"\d", text) or plain in ("aujourd hui", "hier", "today", "yesterday"):
            posted = posted or sane_date(parse_date(text))
        if not guess and len(text) < 70 and not contracts_in(text) and not parse_date(text):
            spots = geo.parse(text)
            if spots and any(s.dep or s.region for s in spots) and (re.search(r"[(,\d-]", text) or len(plain.split()) <= 3):
                guess = text
    if location and not geo.parse(location) and guess:
        location = guess
    return {"location": location or guess, "contract": contract, "posted": posted}


def _summary(card: Tag) -> str | None:
    """Extrait de l'annonce affiché dans la liste."""
    tag = card.find(class_=re.compile(r"(^|[-_])(description|excerpt|extrait|resume|summary|snippet)($|[-_])", re.I))
    text = squash(tag.get_text(" ")) if tag else ""
    return text[:600] if len(text) >= 40 else None


def _employer(card: Tag) -> str | None:
    """Employeur d'une carte « Employeur - <span>lieu</span> » (France Travail)."""
    line = card.find(class_="subtext")
    name = squash("".join(str(n) for n in line.contents if not isinstance(n, Tag))) if line else ""
    return name.rstrip(" -") or None


def offers_in(html: str, url: str, soup: BeautifulSoup | None = None) -> tuple[list[dict], str | None]:
    """Offres trouvées dans une page et forme des adresses retenue."""
    soup = soup or soup_of(html)
    groups: dict[str, OrderedDict[str, list[Tag]]] = {}
    here = canonical(url)
    for link in soup.find_all("a", href=True):
        href = link["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        full = urljoin(url, href)
        if urlsplit(full).scheme not in ("http", "https") or canonical(full) == here:
            continue
        shape = _shape(full)
        if shape:
            groups.setdefault(shape, OrderedDict()).setdefault(canonical(full), []).append(link)
    best, best_score = None, 0.0
    for shape, links in groups.items():
        urls = set(links)
        rows = []
        for target, tags in links.items():
            options = [(t, _card(t, urls, url)) for t in tags]
            titled = [(t, c, _title(t, c)) for t, c in options]
            tag, card, title = max(titled, key=lambda r: min(len(r[2]), 40))
            rows.append((target, card, title))
        titles = [t for _, _, t in rows if len(t) >= 4]
        if not titles or len(titles) < len(rows) * 0.5:
            continue
        distinct = len({norm(t) for t in titles}) / len(titles)
        path = norm(shape).replace(" ", "")
        score = min(len(rows), 20) ** 0.5
        score += 2.5 if JOB_WORDS.search(path) else 0
        score -= 4 if BAD_WORDS.search(shape.lower()) else 0
        fh = sum(bool(FH.search(t)) for t in titles) / len(titles)
        info = [_details(c, t) for _, c, t in rows[:12]]
        known = sum(bool(i["contract"]) + bool(i["location"] and geo.parse(i["location"])) for i in info) / (2 * len(info))
        score += 4 * fh + 4 * known + (1 if distinct > 0.6 else -2)
        # Un menu : titres très courts, sans aucun détail d'offre autour.
        if not fh and not known and sum(len(t.split()) for t in titles) / len(titles) < 2.5:
            score -= 3
        in_nav = sum(any(p.name in ("nav", "footer", "header") for p in links[u][0].parents) for u in urls) / len(urls)
        score -= 4 * in_nav
        if score > best_score:
            best, best_score = (shape, rows), score
    if not best or best_score < 4:
        return [], None
    shape, rows = best
    return [{"id": target, "url": target, "title": title, "excerpt": _summary(card), "company": _employer(card) if urlsplit(url).hostname in BOARDS else None, **_details(card, title)}
            for target, card, title in rows if len(title) >= 3], shape


def offers_like(soup: BeautifulSoup, url: str, rule: dict) -> list[dict]:
    """Offres repérées avec l'exemple montré par l'utilisateur : {"item": bloc d'une offre, "title": son titre}."""
    try:
        cards = soup.select(rule["item"])
        found = [(card, card if not rule["title"] else card.select_one(rule["title"])) for card in cards]
    except (SelectorSyntaxError, NotImplementedError, ValueError):
        return []
    rows = []
    for card, head in found:
        if head is None:
            continue
        around = head if head.name == "a" else head.find_parent("a")
        links = [around] if around is not None and around.get("href") else [head.find("a", href=True), *card.find_all("a", href=True)]
        rows.append((card, head, [canonical(urljoin(url, a["href"])) for a in links if a is not None and re.match(r"https?:|/|[\w?.#]", a.get("href") or "") and not re.match(r"(mailto|tel|javascript|data):", a["href"])]))
    # Un lien présent dans plusieurs blocs (aide, connexion) ne mène pas à une offre.
    seen: dict[str, int] = {}
    for _, _, links in rows:
        for link in set(links):
            seen[link] = seen.get(link, 0) + 1
    out: dict[str, dict] = {}
    for card, head, links in rows:
        target = next((x for x in links if seen[x] == 1), links[0] if links and head.find_parent("a") or links and head.name == "a" else None)
        title = clean_title(head.get_text(" ", strip=True))[:200]
        if target and target != canonical(url) and len(title) >= 3 and target not in out:
            out[target] = {"id": target, "url": target, "title": title, "excerpt": _summary(card),
                           "company": _employer(card) if urlsplit(url).hostname in BOARDS else None, **_details(card, title)}
    if not out:
        # Offres ouvertes par un script, sans adresse à elles : reconnues à leur titre et à leur lieu.
        for card, head, _ in rows:
            title = clean_title(head.get_text(" ", strip=True))[:200]
            if len(title) >= 3:
                offer = {"title": title, "excerpt": _summary(card), "company": None, **_details(card, title)}
                target = canonical(url).split("#")[0] + "#" + NO_LINK + quote(norm(f"{title} {offer.get('location') or ''}").strip().replace(" ", "-"))
                out.setdefault(target, {**offer, "id": target, "url": target})
    return list(out.values())


# --- Données structurées ---------------------------------------------------

def _walk(value, depth=0):
    if depth > 12:
        return
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child, depth + 1)
    elif isinstance(value, list):
        for child in value[:3000]:
            yield from _walk(child, depth + 1)


def _json_scripts(soup: BeautifulSoup, kinds: tuple[str, ...]):
    for tag in soup.find_all("script"):
        if (tag.get("type") or "").lower() in kinds and tag.string:
            try:
                yield json.loads(tag.string.strip(), strict=False)
            except ValueError:
                continue


def job_postings(soup: BeautifulSoup) -> list[dict]:
    out = []
    for data in _json_scripts(soup, ("application/ld+json",)):
        for node in _walk(data):
            kind = node.get("@type")
            if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                out.append(node)
    return out


def from_posting(post: dict, url: str) -> dict:
    kinds = post.get("employmentType")
    org = post.get("hiringOrganization")
    return {
        "title": clean_title(str(post.get("title") or post.get("name") or "")), "url": urljoin(url, str(post.get("url") or url)),
        "location": ats.jsonld_location(post), "posted": sane_date(parse_date(post.get("datePosted"))),
        "contract": " ".join(map(str, kinds)) if isinstance(kinds, list) else kinds,
        "remote": post.get("jobLocationType") == "TELECOMMUTE",
        "description": html_to_text(str(post.get("description") or "")),
        "company": org.get("name") if isinstance(org, dict) else org if isinstance(org, str) else None,
    }


def offers_in_json(soup: BeautifulSoup, url: str) -> list[dict]:
    """Offres présentes dans les données de la page : JSON-LD puis JSON d'application (Next.js...)."""
    posts = [from_posting(p, url) for p in job_postings(soup)]
    posts = [p for p in posts if p["title"] and canonical(p["url"]) != canonical(url)]
    if len(posts) >= 2:
        return [{"id": canonical(p["url"]), **p} for p in posts]
    best: list[dict] = []
    for data in _json_scripts(soup, ("application/json", "application/ld+json")):
        lists: dict[tuple, dict[str, dict]] = {}
        for node in _walk(data):
            title = next((node[k] for k in ("title", "jobTitle", "intitule", "name", "titre", "label") if isinstance(node.get(k), str)), None)
            link = next((node[k] for k in ("url", "absolute_url", "jobUrl", "applyUrl", "link", "href", "path", "permalink")
                         if isinstance(node.get(k), str) and re.match(r"(https?://|/)", node[k])), None)
            if not title or not link or len(title) < 4:
                continue
            place = next((node[k] for k in ("location", "city", "ville", "lieu", "localisation") if node.get(k)), None)
            if isinstance(place, dict):
                place = next((place[k] for k in ("name", "city", "label", "ville") if isinstance(place.get(k), str)), None)
            contract = next((node[k] for k in ("contractType", "contract", "contract_type", "typeContrat", "employmentType")
                             if isinstance(node.get(k), str)), None)
            posted = next((node[k] for k in ("publishedAt", "published_at", "datePosted", "date", "createdAt", "created_at")
                           if node.get(k) and not isinstance(node[k], (dict, list))), None)
            target = canonical(urljoin(url, link))
            shape = (tuple(sorted(node))[:40],)
            lists.setdefault(shape, {})[target] = {
                "id": target, "url": target, "title": clean_title(title), "location": place if isinstance(place, str) else None,
                "contract": contract, "posted": sane_date(parse_date(posted)),
                "description": html_to_text(node["description"]) if isinstance(node.get("description"), str) else None}
        for rows in lists.values():
            items = list(rows.values())
            hint = sum(bool(i["contract"]) + bool(i["location"]) for i in items) / max(1, 2 * len(items))
            words = sum(bool(JOB_WORDS.search(i["url"].lower())) for i in items) / max(1, len(items))
            if len(items) >= 2 and len(items) > len(best) and hint + words >= 0.75 and not BAD_WORDS.search(items[0]["url"].lower()):
                best = items
    return best


# --- Navigation -------------------------------------------------------------

def total_in(soup: BeautifulSoup) -> int | None:
    """Total annoncé par la page : « 1-6 de 754 résultats », « 128 offres »."""
    text = squash(soup.get_text(" "))
    for pattern in (r"(?:offres?|résultats?|postes?|jobs?|results?)\s+(?:sur|of)\s+(\d[\d\s\u202f]*)", r"\d+\s*[-–à]\s*\d+\s*(?:de|sur|of)\s*(\d[\d\s\u202f.,]*)", r"(\d[\d\s\u202f]*)\s*(?:offres?|résultats?|postes?|jobs?|results?|emplois?)\b"):
        match = re.search(pattern, text, re.I)
        if match:
            number = re.sub(r"\D", "", match[1])
            if number and 0 < int(number) < 100000:
                return int(number)
    return None


def next_page(soup: BeautifulSoup, url: str, visited: set[str]) -> str | None:
    """Page suivante : rel=next, lien « Suivant », ou numéro de page qui suit."""
    host = urlsplit(url).netloc

    def usable(href):
        if not href or href.startswith(("#", "javascript:")):
            return None
        full = urljoin(url, href)
        same = urlsplit(full).netloc == host
        return full if same and canonical(full) not in visited else None

    for tag in soup.find_all(["a", "link"], href=True):
        if "next" in (tag.get("rel") or []) and usable(tag["href"]):
            return usable(tag["href"])
    links = [(norm(a.get_text(" ")), norm(a.get("aria-label") or a.get("title")), a) for a in soup.find_all("a", href=True)]
    for text, label, tag in links:
        symbol = squash(tag.get_text()) in ("›", "»", ">", ">>", "→")
        if (NEXT_TEXT.match(text) or NEXT_TEXT.match(label) or symbol) and usable(tag["href"]):
            return usable(tag["href"])
    numbers = [(int(t), usable(a["href"])) for t, _, a in links if t.isdigit() and len(t) < 4 and usable(a["href"])]
    numbers = [(n, u) for n, u in numbers if n >= 2 and re.search(r"\d", urlsplit(u).path + urlsplit(u).query)]
    return min(numbers)[1] if numbers else None


def search_urls(soup: BeautifulSoup, url: str) -> list[str]:
    """Modèles d'adresse de la recherche du site ({} = mots cherchés)."""
    out = []
    for form in soup.find_all("form"):
        for field in form.find_all("input"):
            name = field.get("name") or ""
            if (field.get("type") or "text").lower() not in ("text", "search") or norm(name).replace(" ", "") not in [n.replace("_", "") for n in SEARCH_NAMES]:
                continue
            action = urljoin(url, form.get("action") or url)
            if urlsplit(action).netloc != urlsplit(url).netloc:
                continue
            out.append(_with_query(action, name))
    return list(dict.fromkeys(out))[:3]


def _with_query(url: str, name: str) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != name]
    base = urlencode(query)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, (base + "&" if base else "") + f"{name}={{}}", ""))


def list_links(soup: BeautifulSoup, url: str) -> list[str]:
    """Liens d'une page d'accueil qui mènent probablement à la liste d'offres."""
    found: dict[str, int] = {}
    for link in soup.find_all("a", href=True):
        full = urljoin(url, link["href"].strip())
        if urlsplit(full).scheme not in ("http", "https") or canonical(full) == canonical(url):
            continue
        text = norm(link.get_text(" ") or link.get("aria-label"))
        path = norm(urlsplit(full).path)
        score = 0
        if len(text) < 60 and re.search(r"\b(offres?|jobs?|postes?|positions?|openings?|emplois?|vacancies)\b", text):
            score += 3
        if len(text) < 60 and LIST_LINK.search(text):
            score += 2
        if re.search(r"(search ?jobs|offres?|jobs?|emplois?|vacanc|openings|positions)", path):
            score += 2
        elif re.search(r"(recrut|career|carriere|rejoi)", path):
            score += 1
        same = urlsplit(full).netloc.split(".")[-2:] == urlsplit(url).netloc.split(".")[-2:]
        score += 0 if same else -1
        if ats.detect(full):
            score += 6
        if BAD_WORDS.search(full.lower()) or re.search(r"(linkedin|facebook|instagram|twitter|youtube|indeed|glassdoor)\.", full):
            score = 0
        if score >= 2:
            key = full.split("#")[0]
            found[key] = max(found.get(key, 0), score)
    return [u for u, _ in sorted(found.items(), key=lambda x: -x[1])][:5]


def from_sitemaps(client: Client, url: str) -> list[dict]:
    """Offres listées dans le sitemap : l'adresse et un titre déduit de l'adresse."""
    robots = client.robots_for(url)
    parts = urlsplit(url)
    queue = [s for s in robots.sitemaps if urlsplit(s).netloc == parts.netloc] or [f"{parts.scheme}://{parts.netloc}/sitemap.xml"]
    urls, seen = [], set()
    while queue and len(seen) < 8:
        target = queue.pop(0)
        if target in seen:
            continue
        seen.add(target)
        try:
            text = client.fetch(target).text
        except FetchError:
            continue
        locs = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", text)
        if "<sitemapindex" in text:
            queue = sorted(locs, key=lambda u: -bool(JOB_WORDS.search(u.lower()))) + queue
        else:
            urls += locs
    groups: dict[str, dict[str, str]] = {}
    for target in urls:
        if urlsplit(target).netloc != parts.netloc:
            continue
        shape = _shape(target)
        if shape and JOB_WORDS.search(shape) and not BAD_WORDS.search(shape):
            segments = [unquote(s) for s in urlsplit(target).path.split("/") if s]
            words = max(segments[-2:], key=lambda s: len(re.sub(r"[\d]", "", s)))
            title = clean_title(re.sub(r"[-_+]+", " ", re.sub(r"\.\w{3,4}$", "", re.sub(r"(^\d+[-_])|([-_]\d+)", "", words))))
            if len(title) >= 4:
                groups.setdefault(shape, {})[canonical(target)] = title[:1].upper() + title[1:]
    if not groups:
        return []
    best = max(groups.values(), key=len)
    return [{"id": u, "url": u, "title": t, "rough": True} for u, t in list(best.items())[:3000]] if len(best) >= 2 else []


# --- Page d'une offre -------------------------------------------------------

_LABELS = {
    "location": ("ville", "lieu", "localisation", "lieu de travail", "location", "city", "localisation du poste", "site"),
    "region": ("region", "departement"), "country": ("pays", "country"),
    "contract": ("type de contrat", "contrat", "contract type", "contract", "employment type", "type d emploi"),
    "posted": ("date de publication", "publie le", "publiee le", "date posted", "posted", "date de mise en ligne"),
}


# Sites qui publient les offres de nombreux employeurs : leur nom n'est pas celui de l'entreprise.
BOARDS = {"candidat.francetravail.fr", "www.leboncoin.fr"}
# Boutons et mentions qui entourent l'annonce, sans rapport avec le poste.
_ACTION = re.compile(r"^(aide|retour( .*)?|postuler( (a|en|sur|avec|maintenant|directement)\b.{0,160})?|je postule|apply( now)?|(ajouter|enregistrer|sauvegarder) .*(selection|favoris?|offre)( .*)?|offre ajoutee .*|"
                     r"envoyer (a|par) .{0,30}|partager( .{0,40})?|share|voir plus d options de partage|imprimer|signaler( .{0,40})?|localiser|deja vu|"
                     r"le (detail|lieu de travail) de l offre .*|copier le lien|afficher plus d offres|voir plus d offres|facebook|linkedin|twitter|x|whatsapp|e mail)$")
_OTHERS = re.compile(r"^(d autres offres|offres similaires|(ces|autres) offres|offres (qui|susceptibles)|vous aimerez|similar jobs|decouvrez d autres|nos autres offres)\b")


def _only_the_job(root: Tag, url: str) -> None:
    """Retire d'une page les boutons et les cartes d'autres offres : elles fausseraient la recherche par mots-clés."""
    for button in root.find_all(["a", "button"]):
        if not button.decomposed and _ACTION.match(norm(button.get_text(" "))):
            button.decompose()
    shape, here = _shape(url), canonical(url)
    if not shape:
        return
    links = [a for a in root.find_all("a", href=True) if canonical(urljoin(url, a["href"])) != here and _shape(urljoin(url, a["href"])) == shape]
    group = {canonical(urljoin(url, a["href"])) for a in links}
    if len(group) == 1:
        # Une seule suggestion : sa carte est l'élément de liste qui la porte.
        for link in links:
            if not link.decomposed:
                (link.find_parent(["li", "article", "tr"]) or link).decompose()
        return
    cards = []
    for link in links:
        card = link
        # La carte s'arrête avant le bloc commun à toutes les offres, ou avant un texte trop long pour être une carte.
        while isinstance(card.parent, Tag) and card.parent is not root and len(card.parent.get_text(" ", strip=True)) < 1500:
            around = {canonical(urljoin(url, a["href"])) for a in card.parent.find_all("a", href=True)}
            if len(around & group) > 1 or card.parent.find(["h1", "main"]) or card.parent.find(attrs={"itemprop": "description"}):
                break
            card = card.parent
        cards.append(card)
    for card in cards:
        if not card.decomposed:
            card.decompose()


def _clean_lines(text: str, title: str | None) -> str:
    """Enlève les libellés de boutons, le titre répété et les puces vides."""
    out, name = [], norm(title)
    for line in text.splitlines():
        plain = norm(line)
        if line.strip() and (not plain or plain == name or len(line) < 200 and not line.rstrip().endswith(".") and (_ACTION.match(plain) or _OTHERS.match(plain))):
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _microdata(soup: BeautifulSoup) -> dict:
    """Annonce décrite par des attributs itemprop (schema.org), sans bloc JSON."""
    scope = soup.find(attrs={"itemtype": re.compile(r"schema\.org/JobPosting", re.I)})
    if not scope:
        return {}

    def value(name: str, where: Tag = scope) -> str | None:
        tag = where.find(attrs={"itemprop": name})
        return squash(tag.get("content") or tag.get("datetime") or tag.get_text(" ")) or None if tag else None
    employer = scope.find(attrs={"itemprop": "hiringOrganization"})
    return {"scope": scope, "title": value("title"), "posted": sane_date(parse_date(value("datePosted"))), "contract": value("employmentType"),
            "company": ((value("name", employer) or squash(employer.get("content") or employer.get_text(" "))) or None) if employer else None}


def has_microdata(soup: BeautifulSoup) -> bool:
    return len(soup.find_all(attrs={"itemtype": re.compile(r"schema\.org/JobPosting", re.I)})) == 1


_START = "[[debut-annonce]]"


def _title_in(soup: BeautifulSoup, title: str) -> Tag | None:
    """Élément qui affiche le titre de l'offre : un intertitre de préférence, sinon le plus petit bloc au même texte."""
    name = norm(clean_title(title))
    if not name:
        return None
    heads = [h for h in soup.find_all(["h1", "h2", "h3", "h4"]) if name in norm(h.get_text(" "))]
    if heads:
        return heads[0]
    same = [t for t in soup.find_all(["div", "p", "span", "strong", "b", "td", "dd"]) if norm(clean_title(t.get_text(" ", strip=True))) == name]
    return same[-1] if same else None


def shows(html: str, title: str) -> bool:
    """La page parle-t-elle de cette offre ? Le titre peut varier un peu entre la liste et la fiche."""
    words = {w for w in norm(title).split() if len(w) > 2}
    page = set(norm(soup_of(html).get_text(" ")).split())
    return not words or len(words & page) >= 0.6 * len(words)


def read_detail(html: str, url: str, title: str | None = None) -> dict:
    """Description et informations d'une page d'offre. title : titre connu, pour écarter ce qui le précède (menus, compte)."""
    soup = soup_of(html)
    start = _title_in(soup, title) if title else None
    posts = job_postings(soup)
    post = from_posting(posts[0], url) if posts else {}
    micro = _microdata(soup)
    heading = soup.find("h1")
    for tag in soup.find_all(["script", "style", "nav", "header", "footer", "noscript", "form", "svg"]):
        if tag.decomposed:
            continue
        # Certains sites mettent toute la page dans un formulaire : seuls les vrais formulaires partent.
        if tag.name == "form" and (tag.find("h1") or (start is not None and start in tag.descendants) or len(tag.get_text(" ", strip=True)) > 1500):
            tag.unwrap()
        else:
            tag.decompose()
    body = soup.find("main") or soup.find("article") or soup.body or soup
    if body.name == "article" and len(soup.find_all("article")) > 1:
        body = soup.body or soup
    body = micro.get("scope") or body
    title = clean_title(heading.get_text(" ", strip=True)) if heading else post.get("title") or micro.get("title")
    _only_the_job(body, url)
    text = html_to_text(str(body))
    if start is not None and not start.decomposed and body in start.parents:
        start.insert_before("\n" + _START + "\n")
        after = html_to_text(str(body)).partition(_START)[2].strip()
        if len(after) >= 80:
            text = after
    lines = [line for line in text.splitlines() if line]
    fields: dict[str, str] = {}
    for index, line in enumerate(lines[:400]):
        label, _, value = line.partition(":")
        key = norm(label)
        for name, words in _LABELS.items():
            if key in words and name not in fields:
                value = value.strip() or (lines[index + 1] if index + 1 < len(lines) else "")
                if 1 < len(value) < 120 and norm(value) not in sum(_LABELS.values(), ()):
                    fields[name] = value
    place = ", ".join(fields[k] for k in ("location", "region", "country") if fields.get(k))
    description = post.get("description") or ""
    main_text = body.find(attrs={"itemprop": "description"}) if len(description) <= 200 else None
    if main_text and len(main_text.get_text(" ", strip=True)) > 80:
        # Le texte de l'annonce d'abord, puis le reste de sa fiche (profil, contrat, salaire).
        description = html_to_text(str(main_text))
        main_text.decompose()
        if micro:
            description += "\n\n" + _clean_lines(html_to_text(str(body)), title)
    text = _clean_lines(text, title)
    return {
        "title": title, "company": post.get("company") or micro.get("company"),
        # Ce que la page affiche passe avant les balises, parfois fausses ou vides.
        "location": place if fields.get("location") else post.get("location") or place or None,
        "contract": fields.get("contract") or post.get("contract") or micro.get("contract"),
        "posted": sane_date(parse_date(fields.get("posted"))) or post.get("posted") or micro.get("posted"),
        "remote": post.get("remote"), "description": (description if len(description) > (80 if main_text else 200) else text)[:20000],
    }
