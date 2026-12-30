# NidoJob (add-on Home Assistant)

Surveille les offres d'emploi à votre place : pages emploi des entreprises que
vous ajoutez, et sites d'emploi que vous activez. Vos filtres trient le
tout, sur une copie locale des annonces, collectée quand vous le demandez.

*Self-hosted job offer monitor for company career pages and French job boards.*

- **Entreprises** : collez l'adresse d'une page emploi, l'outil trouve comment la lire
- **Connecteurs** : Indeed, HelloWork, LinkedIn
- **Filtres** : titre, mots-clés, exclusions, lieu et rayon, contrat, télétravail
- Chacun l'héberge chez soi : aucun compte, aucun serveur central

**Version bêta** : l'app fonctionne, mais peut encore changer.

**Avant d'activer un connecteur** : Indeed, HelloWork et LinkedIn sont lus de façon
non officielle, ce qui peut s'interrompre à tout moment. LinkedIn interdit la lecture
automatique dans ses conditions d'utilisation et peut bloquer votre adresse IP. Tous
sont désactivés au départ. NidoJob est prévu pour un usage personnel et modéré.

Architectures : `amd64`, `aarch64`. Fonctionne aussi en Docker sans Home
Assistant. Voir [DOCS.md](DOCS.md).
