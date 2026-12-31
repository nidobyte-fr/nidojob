# NidoJob

## Installer

Les réglages sont les mêmes partout : des variables d'environnement, décrites dans
[.env.example](.env.example). `NIDOJOB_PASSWORD` est obligatoire hors Home Assistant.

### Add-on Home Assistant

Ajoutez le dépôt [nidobyte-fr/hassio-addons](https://github.com/nidobyte-fr/hassio-addons) à la boutique,
puis installez NidoJob. La page s'ouvre depuis le panneau latéral, sans mot de passe. Pour l'ouvrir
aussi par une adresse à part, définissez **admin_password** dans la configuration, puis donnez un numéro
au port 8099 dans la partie **Réseau**.

### Docker

1. Récupérez `docker-compose.yml` et `.env.example`.
2. Copiez `.env.example` sous le nom `.env`, puis indiquez le mot de passe.
3. Lancez `docker compose up -d`. La page est sur le port 8101.

### Sur votre serveur, sans conteneur

NidoJob est une application web Python (ASGI). Elle ne vise aucun système en particulier ; il faut
Python 3.11 ou plus récent, et aucun autre outil.

1. Téléchargez une [version publiée](https://github.com/nidobyte-fr/nidojob/releases), ou clonez le dépôt.
2. Copiez `.env.example` sous le nom `.env`, puis indiquez le mot de passe.
3. Lancez `python start.py` : il installe les dépendances dans `.venv`, puis démarre la page sur
   `http://127.0.0.1:8101`.

Le démarrage automatique, l'utilisateur système et le proxy restent à votre choix. Pour un gestionnaire de
services, la commande est `python start.py`, à lancer dans n'importe quel dossier. Pour utiliser votre
propre serveur ASGI, le module est `app.main:app`, avec **un seul** processus ; `python start.py --prepare`
installe sans démarrer et affiche la commande complète.

### Accès depuis Internet

Passez par un proxy HTTPS, jamais par le port directement. Les liens de la page sont relatifs : un
sous-dossier convient aussi. Dix mots de passe faux en cinq minutes bloquent la connexion.

## Mettre à jour

- **Add-on** : depuis la boutique.
- **Docker** : récupérez le nouveau `docker-compose.yml`, puis `docker compose up -d`.
- **Serveur** : remplacez les fichiers par ceux de la nouvelle version, en gardant `.env` et `data`, puis
  relancez `python start.py`. Les dépendances sont mises à jour si besoin.

## Sauvegarder

Tout tient dans un seul dossier : `/data` dans l'add-on, inclus dans les sauvegardes de Home Assistant,
`data` en Docker et sur un serveur (`NIDOJOB_DATA` pour en changer). Arrêtez l'app avant de le copier. Il
passe d'une installation à l'autre.

**Réglages > Sauvegarde** exporte un fichier avec vos filtres, vos entreprises, vos
connecteurs activés, vos réglages et les annonces que vous suivez, avec leur étape, leurs
notes et leurs échéances. Il s'importe dans une autre installation. Les annonces nouvelles,
déjà vues ou masquées n'y sont pas. À l'import, un filtre de même nom est remplacé, une
entreprise déjà présente ou une annonce déjà suivie est gardée telle quelle, les connecteurs
et réglages sont remplacés. Le fichier est personnel et contient l'adresse d'envoi des
notifications : ne le partagez pas.

## Démarrer

1. Ouvrez la page de **NidoJob**.
2. **Filtres > Nouveau filtre** : donnez au moins un titre de poste, puis
   un lieu et un contrat si vous le souhaitez.
3. **Entreprises > Ajouter une entreprise** : collez l'adresse d'une page emploi,
   vérifiez l'aperçu, ajoutez. Ou activez un site dans **Connecteurs**.
4. Cliquez sur **Collecter les annonces** et choisissez les sources.

## Collecte et base locale

Rien n'est lu sur les sites sans votre accord : une collecte copie les annonces sur
votre installation, puis les filtres travaillent sur cette copie. Vous pouvez créer ou
modifier des filtres autant que vous voulez sans retourner sur les sites.

Au moment de collecter, vous choisissez les sources et les filtres qui ciblent la collecte :

- **connecteurs** : toujours ciblés par les filtres ;
- **entreprises** : toutes les offres, ou seulement selon les filtres quand la liste dépasse
  20 pages et que le site a une recherche utilisable.

- Une liste longue prend du temps : environ une seconde et demie par page. Le bouton
  **Arrêter** interrompt la collecte.
- La collecte ne lit que les listes d'offres, jamais les annonces une par une. La
  description est lue quand vous ouvrez une annonce, puis gardée dans la base locale.
  Un critère qui dépend de la description (mots-clés, parfois la ville) reste donc
  signalé comme inconnu jusque-là (voir [Filtres](#filtres)).
- Une collecte ciblée ne rapporte que ce que demandent les filtres choisis. Si vous changez
  ensuite un titre, une entreprise, un mot-clé ou un lieu, le filtre est signalé
  **À collecter** : rien ne se relance tout seul.
- Une collecte automatique (jour, 3 jours, semaine) peut être activée dans les réglages.

## Où une annonce est publiée

Une même annonce vue sur plusieurs sites n'apparaît qu'une fois, avec la liste des sites,
un lien et une date pour chacun. Le rapprochement se fait par le lien d'origine quand le
site d'emploi le donne, sinon par le titre, l'entreprise, le lieu et le contrat. Seuls les
sites collectés sont connus.

## Vider les annonces d'une source

Dans **Entreprises** et **Connecteurs**, le bouton **Vider** retire de la base locale les annonces
de cette source, sans la supprimer. Les offres suivies (avec leurs notes) et masquées sont gardées,
sauf si vous cochez leur case. Une nouvelle collecte ou un nouvel envoi remettra les annonces
encore en ligne ; une offre masquée puis supprimée reviendra alors comme nouvelle.

## Extension Chrome

Pour les sites que NidoJob ne peut pas lire seul. Vous ouvrez la page dans Chrome, un clic
l'envoie à NidoJob : une liste d'offres, ou une annonce avec son texte complet. Dans l'onglet
**Entreprises**, le bouton **Extension Chrome** permet de la télécharger et explique comment
l'installer. Elle fonctionne sur un ordinateur, pas sur Chrome pour Android.

- Elle n'agit que quand vous cliquez, sur l'onglet affiché. Elle ne demande rien au site et ne
  tourne pas les pages : affichez la suivante, puis recommencez.
- Elle remet la page à votre onglet NidoJob, qui l'enregistre avec votre session. S'il est fermé,
  elle l'ouvre à côté. NidoJob n'ouvre aucun accès supplémentaire.
- Si elle ne reconnaît pas les offres, choisissez **Montrer une offre sur la page**, puis cliquez
  sur le titre d'une offre. Les autres sont encadrées en vert : vérifiez, puis envoyez. NidoJob
  retient cet exemple pour le site, le bouton **Envoyer** suffit ensuite. Si le site change de
  présentation, montrez un nouvel exemple. Si les offres n'ont pas de lien,
  elles sont enregistrées quand même : « Voir l'annonce » ouvre alors la liste du site. Pour ajouter
  le texte de l'une d'elles, affichez sa fiche et envoyez-la.
- Certains sites affichent leurs offres dans un cadre venant d'une autre adresse. L'extension vous
  propose alors de l'autoriser. Chrome garde cet accès : vous pouvez le retirer dans
  `chrome://extensions`, détails de NidoJob.
- Elle ne copie ni les champs de formulaire, ni les images, ni les scripts.
- Chrome ne lui donne un accès durable qu'aux adresses que vous autorisez : celle de votre NidoJob,
  et les cadres que vous acceptez.

## Filtres

| Critère | Effet |
|---|---|
| Titre du poste | Un des titres doit être présent. `chef projet` trouve « Chef de projet ». `"chef de projet"` entre guillemets : expression exacte. `dévelop*` : début de mot. Accents, majuscules et pluriels sont ignorés. |
| Entreprise | Le nom de l'entreprise doit contenir un de ces noms. Suffit, seul, pour interroger les connecteurs. |
| Mots-clés | L'annonce doit en citer au moins un, dans le titre, l'extrait ou le texte. |
| Exclure | Écarte l'offre si le titre ou le nom de l'entreprise contient le mot. |
| Lieu | Commune avec rayon, département, région ou France entière. Plusieurs lieux possibles. |
| Contrat | CDI, CDD, intérim, alternance, stage, freelance. |

Quand il manque une information pour juger un critère (« Normandie » pour une
recherche autour de Caen, contrat absent), l'offre est gardée plutôt que perdue, avec une
étiquette : **Lieu imprécis**, **Contrat non indiqué** ou **Entreprise non indiquée**. La case
**Infos manquantes** permet de ne pas les afficher.

Les **mots-clés** sont plus stricts : si aucun n'apparaît dans le titre ou l'extrait et que le
texte de l'annonce n'est pas encore lu, l'offre est mise de côté. La liste indique combien le
sont, avec un bouton pour les afficher (case **Texte non lu**). Ouvrir une annonce lit son texte
et tranche.

Une offre pas encore ouverte a un point vert et un titre en gras. Une fois ouverte, elle est
grisée et marquée **Déjà vue**.

**Masquer** retire de la liste une offre qui ne vous intéresse pas, même si elle correspond à
un filtre. Elle reste masquée aux collectes suivantes, y compris si elle paraît sur un autre
site. Le bouton **Réafficher** la remet dans la liste.

Le champ **Mots-clés**, au-dessus de la liste, suit les mêmes règles que les mots-clés d'un
filtre : un seul suffit, `"expression exacte"`, `début*`. Il cherche aussi dans l'entreprise et
le lieu, sans rien demander aux sites.

La liste ne montre que les offres retenues par vos filtres. Pour voir toute la base locale,
choisissez **Toutes les annonces, même hors filtres** dans la liste des filtres.

Les cases au-dessus de la liste choisissent ce qui est affiché : nouvelles, déjà vues, suivies,
masquées, retirées du site. Ce choix est retenu par le navigateur.

## Suivi

**Suivre** range une offre dans l'onglet **Suivi**. Elle y reste même si vous changez vos
filtres ou si elle est retirée du site. Pour chaque offre :

- une **étape** : suivie, candidature envoyée, entretien, proposition reçue, refus, sans suite ;
- un **journal** daté : les changements d'étape s'y inscrivent, vous y ajoutez vos notes ;
- une **prochaine échéance** : l'onglet affiche le nombre d'échéances atteintes.

Supprimer une entreprise supprime aussi ses offres suivies et leur journal.

## Entreprises

L'adresse est essayée dans cet ordre :

1. **Outil de recrutement connu**, par son flux public : Greenhouse, Lever, Ashby,
   Workable, Recruitee, Personio, Teamtailor, Workday.
2. **Lecture de la page** : les liens d'offres sont reconnus à leur ressemblance, sans
   règle propre au site. Les données structurées (JSON-LD, Next.js) sont aussi lues.
3. **Liens vers la liste d'offres**, si l'adresse est une page d'accueil.
4. **Plan du site** (sitemap).

Vous pouvez aussi donner l'adresse d'un **flux RSS** ou Atom d'offres, ou celle d'une page qui
énumère des flux (par métier, par département). NidoJob propose les flux qu'il trouve sur un
site. Un flux se lit en une seule requête, mais ne contient souvent que les offres récentes :
une offre qui en sort reste dans votre base et n'est pas marquée « Retirée du site ». Quand le
flux ne donne qu'un extrait, l'annonce est lue à l'ouverture.

Une liste de plus de 200 pages n'est pas lue en entier : les titres de vos filtres
sont envoyés à la recherche du site, si elle fonctionne.

Si une page qui donnait des offres n'en donne plus aucune, elle passe **en erreur** et les
offres connues sont conservées. Une offre est marquée « Retirée du site » après deux
collectes complètes où elle est absente.

Limites :

- une page construite uniquement en JavaScript, sans données lisibles, est refusée avec
  un message. Il n'y a pas de navigateur intégré ;
- les pages interdites par le `robots.txt` du site ne sont pas lues, ce qui exclut
  SmartRecruiters ;
- un site protégé contre les robots (page de contrôle à la place du contenu) n'est pas lu :
  collez la page depuis votre navigateur (bouton proposé après l'analyse), ou suivez
  l'entreprise avec le critère « Entreprise » et un connecteur ;
- les adresses du réseau local sont refusées.

## Connecteurs

Tous sont désactivés au départ. Chaque collecte envoie au plus 4 titres et 3 lieux par
filtre. Un filtre sans titre, mot-clé ni entreprise n'est pas envoyé.

| Connecteur | Accès |
|---|---|
| Indeed, HelloWork | Lecture non officielle par [JobSpy](https://github.com/speedyapply/JobSpy). Peut s'interrompre si le site change. |
| LinkedIn | Comme ci-dessus, sans compte. LinkedIn interdit la lecture automatique dans ses conditions d'utilisation et peut bloquer votre adresse IP. |

**France Travail** n'a pas de connecteur : les règles de son API excluent la recherche d'emploi
personnelle. Vous pouvez faire une recherche précise sur candidat.francetravail.fr (lieu,
domaine, date de création, sans mot-clé) et ajouter son adresse dans **Entreprises**.
NidoJob y lit l'employeur et un extrait ; le texte complet s'ouvre avec **Voir l'annonce**.

Vous êtes responsable du respect des conditions d'utilisation des sites que vous
activez. L'outil est prévu pour un usage personnel, à faible volume.

## Notifications

Dans **Réglages** : Home Assistant (service `notify` au choix, ou notification dans
l'interface), ntfy, ou webhook (JSON `title`, `message`, `url`). Elles ne concernent que la
collecte automatique.

## Installer sur un téléphone

Avec un accès direct en HTTPS, ouvrez NidoJob dans Chrome, puis menu à trois points et
**Installer l'application** (ou **Ajouter à l'écran d'accueil**). Il s'ouvre alors en plein écran.
NidoJob a besoin de joindre votre serveur : il ne fonctionne pas hors connexion.

## Données

Les offres retirées des sites et non suivies sont oubliées après 60 jours.

Communes : INSEE / Etalab. Coordonnées : [GeoNames](https://www.geonames.org), CC BY 4.0.
