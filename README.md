# NidoJob

Les offres d'emploi des entreprises qui vous intéressent et des sites d'emploi au même endroit,
collectées quand vous le demandez et triées par vos filtres. **Bêta.**

*Self-hosted job offer monitor for company career pages and French job boards.*

- **Entreprises** : collez l'adresse d'une page emploi, l'app trouve comment la lire
- **Connecteurs** : Indeed, HelloWork, LinkedIn
- **Filtres** : titre, mots-clés, exclusions, lieu et rayon, contrat, télétravail
- **Suivi** de vos candidatures : étapes, notes et échéances
- **Extension Chrome** pour les pages que l'app ne peut pas lire seule

**Avant d'activer un connecteur** : Indeed, HelloWork et LinkedIn sont lus de façon non officielle, ce
qui peut s'interrompre à tout moment. LinkedIn interdit la lecture automatique dans ses conditions
d'utilisation et peut bloquer votre adresse IP. Tous sont désactivés au départ. NidoJob est prévu pour
un usage personnel et modéré.

## Installer

À héberger chez soi, de trois façons, avec les mêmes fonctions et les mêmes données :

| | |
|---|---|
| **Add-on Home Assistant** | dépôt [hassio-addons](https://github.com/nidobyte-fr/hassio-addons) |
| **Docker** | `docker compose up -d`, image `ghcr.io/nidobyte-fr/nidojob` (`amd64`, `aarch64`) |
| **Votre serveur** | `python start.py`, avec Python 3.11 ou plus récent |

Le détail, les réglages et la mise à jour sont dans [DOCS.md](DOCS.md).

Licence [MIT](LICENSE), © Nidobyte.
