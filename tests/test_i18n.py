"""Tout texte fixe de l'interface et du serveur a sa version anglaise."""

import re
from pathlib import Path

APP = Path(__file__).parent.parent / "app"
WORDS = (APP / "web/en.js").read_text(encoding="utf-8")
FRENCH = re.compile(r"[àâçéèêëîïôûùœÀÉ«]|\b(le|la|les|une?|des|vos|votre|pour|dans|avec|est|aucune?|offres?|page)\b", re.I)


def keys(source: str) -> set[str]:
    return {m.replace('\\"', '"') for m in re.findall(r'"((?:[^"\\]|\\.)*)": "', source)}


def test_interface_en_anglais():
    page = (APP / "web/index.html").read_text(encoding="utf-8").split("<script>")[1]
    page = re.sub(r"/\*.*?\*/|(?<=[;{}] {3})//[^\n]*|^\s*//[^\n]*", "", page, flags=re.S | re.M)
    texts = {t.replace('\\"', '"') for t in re.findall(r'"((?:[^"\\\n]|\\.)*)"', page)}
    # Phrases complètes ; les morceaux assemblés sont couverts par EN_PATTERNS.
    whole = {t for t in texts if re.match(r"[A-ZÀÉÊ]", t) and FRENCH.search(t) and not re.search(r"[ :]$", t)}
    missing = whole - keys(WORDS) - {"Passer en français", "Après lecture, cette annonce ne remplit pas tous les critères de vos filtres : elle sort de la liste"}
    assert not missing, missing


def test_messages_du_serveur_en_anglais():
    texts = set()
    for path in APP.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        texts |= set(re.findall(r'(?:HTTPException\(\d+, |FetchError\()"([^"{]+)"\)', source))
    missing = texts - keys(WORDS) - keys((APP / "extension/words.js").read_text(encoding="utf-8"))
    assert texts and not missing, missing
