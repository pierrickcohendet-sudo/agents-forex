# Design du site (lot V7)

Référence : `maquette_v7.html` (spécification : tokens, classes, structure) et ses captures dans `reference/`
(6 onglets × clair/sombre × 1280/390 px). Tokens : `docs/site/tokens.css` ; composants : `docs/site/v7.css`.

## Règles

- **Chiffres** en police normale (Instrument Sans) avec `font-variant-numeric: tabular-nums`, **jamais en monospace**.
  Le monospace (JetBrains Mono) est réservé aux codes techniques.
- **Un chiffre clé en gros, le contexte en petit.** Une carte plutôt qu'un tableau quand il y a moins de 4 colonnes.
- **Une seule couleur d'accent** (`--accent`). Vert (`--up`) et rouge (`--down`) réservés à hausse et baisse ;
  orange (`--warn`) réservé à « proche du seuil ».
- **Chaque graphique a sa source et sa date. Chaque « n/d » a sa raison au survol** (`nd(raison)` dans
  `v7_commun.js`), jamais la raison complète dans la cellule.
- **Transitions de 200 à 400 ms** (`--ease`), désactivées avec `prefers-reduced-motion`.
- Le JavaScript **affiche** seulement : scores, états, directions, couleurs de sens, rangs et force des devises
  viennent des JSON produits en Python. Seul le calculateur de taille de position calcule dans le navigateur (outil).
- Vue complète / essentielle : les blocs `.full` n'apparaissent qu'en vue complète. Une fonctionnalité absente de la
  maquette va en vue complète (bloc « version détaillée ») ou dans le menu « Plus », jamais supprimée.
- Graphiques : Lightweight Charts 4.2.0 en local (`docs/site/vendor/`, Apache 2.0, logo TradingView visible),
  initialisés à l'ouverture de leur onglet puis `fitContent()` ; micro-graphiques en SVG maison (`spark`).
- Aucun débordement horizontal à 390 px : les tableaux larges défilent dans leur cadre `.scroll`.

## Vérification obligatoire

**Toute modification visuelle est comparée aux captures de `docs/design/reference/`** avant de rendre un rapport :

```bash
node outils/captures.mjs "http://localhost:4173/" captures/<lot>
```

Le script capture les 6 onglets en clair et en sombre, à 1280 et 390 px, page entière, et signale tout débordement
horizontal. Comparer côte à côte avec `docs/design/reference/` et lister les écarts restants.

## Lot V8

- Références supplémentaires : `maquette_v8.html` et `reference/v8/` (Briefing, Paires, Journal ; clair et sombre, 1280 et 390 px).
  Composants : `docs/site/v8.css`. Capturer les 8 onglets :
  `node outils/captures.mjs "http://localhost:4173/" captures/<lot> briefing,synthese,tableau,paire,devises,agenda,engrenages,journal`.
- Seules exceptions au « tout en Python » : l'heure (comptes à rebours, ligne « maintenant », temps relatifs) et les
  statistiques du Journal, calculées sur l'appareil à partir des trades privés (`journal_stats.js`, fonctions pures testées).
- Point de fraîcheur sur les blocs de données : règle calculée en Python (`fraicheur.json`), infobulle « mis à jour le … ».
- Mouvement : chiffres qui défilent (300 ms, une seule fois par valeur), courbes qui se dessinent, panneau qui glisse ;
  tout est coupé avec `prefers-reduced-motion`.

### V8.1

- Fraîcheur : chaque série jugée sur sa dernière observation et sa fréquence normale ; le point prend la couleur de la série la plus en retard, l'infobulle la nomme.
- Journal sans trade : état d'accueil centré (`.j-accueil`), « Ton premier trade apparaîtra ici », boutons « + Nouvelle entrée » et « Voir avec des exemples » ; les blocs de statistiques sont masqués (`#jStats`).

### V8.2 — page Paire enrichie

- Sélecteur : menu en 3 groupes (Mes paires, Majeures, Croisées), cours et variation du jour calculés en Python.
- Graphique : calques dans l'ordre Veille, Semaine précédente, Session Asie, Supports et résistances, Lignes de tendance,
  Zones FVG, BOS et CHoCH, Publications, Moyennes mobiles, RSI ; choix mémorisés (`fxdesk-calques`).
- Panneau RSI 14 de 120 px (100 px à 390 px) synchronisé (défilement, curseur), lignes 70/50/30, zones teintées.
- Zones S/R : bandes de deux lignes, opacité et épaisseur selon la force ; étiquettes limitées à R1, R2, S1, S2.
- Lignes de tendance : pleines si valides, pointillées et estompées si cassées depuis moins de 5 bougies.
- Carte « Écart de taux » : deux graphiques empilés et synchronisés (paire, écart en pb), jamais deux axes sur un graphique.
- Données : `paires.json` léger + `paires/XXX-YYY.json` chargé à l'ouverture de la paire (`paire_graphique.js` dessine).

### Correctif du 11/11 — versions, adresses, erreurs

- Service worker : une version = un jeu complet de fichiers pré-chargé à l'installation (`FICHIERS`, écrit par
  `core/version_site.py`). Pas d'activation en pleine session : bandeau « Nouvelle version disponible : Recharger »,
  activation automatique seulement juste après un chargement. Jamais d'ancien et de nouveau code mélangés.
- Toute adresse de détail ouvre quelque chose : `#devises/EUR` (carte mise en avant, fiche détaillée ouverte),
  `#paire/USD-JPY`, `#engrenages/g=3`, `#engrenages/hebdo|mensuel|quotidien|outils`. Un écran expose `section.allerA(param)`.
- Erreur d'affichage : message exact, bouton « Recharger », le reste du site reste utilisable (écran reconstruit à la visite suivante).
- Un graphique retiré sort du registre (`retirerGraphique`) et ses abonnements de synchronisation sont coupés.
- Vérification : `node outils/verifier_adresses.mjs <url> [--mobile]` (onglets, 9 devises, 36 paires, 8 engrenages ; en local et en ligne).

## Lot V9 — la Synthèse en rapport quotidien (livraison 1)

- Référence : `maquette_v9_synthese.html` et ses captures `reference/v9/` (clair et sombre, 1280 et 390 px). Composants :
  `docs/site/v9.css` (règles de la maquette préfixées par `.v9`, générées depuis la maquette), écran `synthese_v9.js`.
- Données : `synthese.json` (13 sections, `core/synthese_v9.py`). En semaine, la Synthèse affiche la V9 ; le week-end, ou si
  `synthese.json` a plus de 4 jours, la version précédente reste. Le rapport détaillé V8 reste dans « Rapport détaillé ».
- Sommaire collant avec barre de progression ; sur téléphone (< 1100 px), barre horizontale qui défile et suit la lecture.
- Bouton « Sources » (ancien « Origine des données ») : chiffres soulignés, source et date au survol ; choix mémorisé.
- Chaque section indique sa rédaction : point vert « texte du modèle » (nombres vérifiés en Python) ou point orange
  « rédaction automatique » (texte Python). Une section en erreur affiche sa raison, les autres restent.
- Graphiques : Brent 6 mois (prix EIA en trait plein, estimation par l'ETF BNO en orange), bougies quotidiennes de la paire
  n° 1 avec zones et lignes du V8.2, écart de taux en dessous ; micro-graphiques SVG pour les marchés et les paires.
- Captures : `node outils/captures.mjs "http://localhost:4173/" captures/<lot> synthese`, comparées à `reference/v9/`.

### V9, livraison 2

- Section 1 : jauge de la Fed alimentée par une probabilité citée dans une actualité (citation et lien au survol, repère
  d'une semaine plus tôt), bloc « À la une » (5 à 8 titres d'origine, classés par thème en Python, source et heure).
- Section 3 : discours avec le statut FOMC 2026 (votants en gras, table sourcée `core/fomc_2026.py`).
- Section 4 : cartes enrichies du communiqué officiel (vote, minorité citée, projection citée, vocabulaire comparé au
  communiqué précédent, lien) ; une banque refusée (403) affiche « n/d » avec la raison, jamais de contournement.
- Section 6 : ETF EWJ, EWT, FXI ; titres « Actions, IA et Asie ».
- Archives : chaque Synthèse publiée dans `data/synthese/AAAA-MM-JJ.json`, lisible à `#archives/synthese=AAAA-MM-JJ`.
- Fiche devise : sur téléphone, une ligne d'indicateur = un bloc (nom, puis valeur, prévision, précédent, date ; cellules
  vides masquées) ; codes du modèle traduits ; décimales françaises fixes.

## Lot V9.4 — la Synthèse calquée sur les rapports modèles (09/11 et 13/11)

- Structure : tronc fixe (synthèse exécutive, vue d'ensemble des marchés), puis 2 à 5 sections pays choisies chaque jour par
  un score d'actualité calculé en Python (`core/synthese_v94.py`), une section commune pour les autres devises, puis énergie,
  actions et sentiment, calendrier, classement, paires, scénarios, méthode d'exécution, conclusion et sources. Le sommaire
  suit le nombre réel de sections ; l'écran choisit son rendu par type de section (`RENDUS94` dans `synthese_v9.js`).
- Composants ajoutés : tuiles avec qualificatif calculé (« plus haut d'un mois », « 3e semaine de baisse ») ; carte de section
  pays (faits, « Pourquoi », chaîne, risque de retournement, encadré « Mon biais ») ; listes « Ce que je veux voir » et
  confirmations cochées en Python (✓ remplie, ○ non remplie, « à vérifier » pour la structure du graphique) ; tableaux
  « Aujourd'hui » et « Semaine prochaine » ; tableau des 5 indicateurs à suivre dans la conclusion.
- Vocabulaire : jamais « entrée », « stop », « objectif », « LONG » ni « SHORT » dans le texte (contrôle Python) ; « long »
  reste permis en français (« à long terme »).
- Le Brent affiché est le prix spot de l'EIA, daté ; les fonds cotés (BNO, USO) n'apparaissent qu'en variation, jamais comme
  un prix au baril.

## Lot V10 — noms des moteurs et Journal V4 (calendrier façon Notion)

- **Noms des 8 moteurs** : définis une seule fois dans `core/noms_moteurs.py` ; le site les lit dans `docs/site/moteurs.js`
  (module **généré**, ne pas modifier à la main) et `docs/data/moteurs.json`. Le mot « engrenage » et les numéros restent
  **seulement** dans l'onglet « 8 engrenages ». Ailleurs : « 4 moteurs pour, 0 contre », nom du moteur avec son explication
  en infobulle (`.moteur-nom`, soulignement pointillé). Filet de sécurité Python avant chaque publication (récapitulatif
  « Noms des moteurs »).
- **Journal V4** (`ecran_journal.js`, styles `v10.css`) : calendrier du mois au premier plan (`.j4-case` : vert = gain net,
  rouge = perte nette, contour d'accent = jour choisi, pastille d'accent = aujourd'hui), bilan du mois au-dessus,
  statistiques plus bas. À 390 px : pastille de couleur par jour, puis la liste du jour choisi (`#jJour`).
- Panneau `.drawer.j4-panneau` (640 px sur PC, plein écran sur téléphone) : jour → saisie rapide → entrée à 3 onglets
  (« Mon analyse », « Lecture du site », « Le trade »). Échap ferme ; brouillon de saisie gardé sur l'appareil.
- Éditeur par blocs (`journal_editeur.js`, classes `.ed-*`) ; sérialisation, durée, orientation, migration V2/V3 → V4 :
  fonctions pures de `journal_v4.js`, testées par `tests/journal_v4.test.mjs`.
- « Lecture du site » (`journal_lecture.js`) : archive Python `docs/data/contexte/AAAA-MM-JJ.json` (sections stockées une
  fois dans `blocs`, instantanés = empreintes) ; le navigateur choisit l'instantané le plus proche **avant** l'entrée et
  l'oriente selon le sens du trade, rien d'autre.
- Attention : un élément avec `hidden` et une règle `display` doit avoir sa règle `[hidden]{display:none}` (cas du menu « / »).
- Parcours rejouable : `node outils/parcours_journal.mjs "http://localhost:4173/" captures/<lot>` (crée puis supprime le trade
  de test, à 1280 et 390 px).

## Lot V11 — Journal selon `maquette_v11_journal.html`

- Accueil = option B (6 indicateurs, calendrier par semaines : 5 jours ouvrés, week-end en petit, total de la semaine ;
  courbe ; panneau du jour). Page d'un trade = option A (couverture = première photo, propriétés, sous-onglets « Mon
  analyse », « Photos N », « Lecture du site »). Vue « Liste » (A) sur PC ; fil (C) par défaut sur téléphone, bouton
  flottant « + Nouveau trade ». Styles `v11.css`, tout préfixé `.j5` (écran, tiroir `.j5-drw`, saisie `.j5-modal`,
  visionneuse `.j5-lb`).
- Notes `version: 5` : `photos` (ordre, légende, unité M5 à W1), `setup`, `couverture` ; migration V2/V3/V4 → V5 dans
  `journal_v5.js` (images de l'analyse V10 reprises dans Photos sans doublon). Une entrée sans résultat affiche
  « résultat à compléter » et ouvre la saisie.
- Textes générés par le site : jamais « entrée » (« À l'ouverture du trade… »). Parcours rejouable :
  `node outils/parcours_journal.mjs "http://localhost:4173/" captures/<lot>`.

## Lot V12 — onglet « 8 engrenages » selon `maquette_v12_engrenages.html`

- En haut la matrice 9 devises × 8 moteurs (option C) et son panneau (pourquoi, comment, réaction possible du pays,
  actualités et agenda, prochain rendez-vous) ; dessous les dossiers (option A) avec 3 sous-onglets. L'écran V7 complet
  (cockpit, thermomètres, fil des 15 séances, tableaux, simulateur, 4 outils) est dans le bloc « Outils et historique »
  (`engrenages_v7.js`). Option B (carte des transmissions) non faite.
- Données : `docs/data/moteurs_dossiers.json` (`core/dossiers_moteurs.py`, introductions par `agents/agent_moteurs.py`).
  Styles `v12.css` préfixés `.m12` ; les règles globales `.mx` de v7.css y sont neutralisées.
- Adresses : `#engrenages/g=2`, `#engrenages/g=2/devises` (app.js garde désormais tout le chemin après l'onglet),
  `#engrenages/USD-2`.

## Lot V13 — documentaire hebdomadaire selon `maquette_v13_engrenages_documentaire.html`

- L'onglet « 8 engrenages » s'ouvre sur le documentaire de la semaine (`documentaire.js`) ; la vue V12 est sous le bouton
  « Vue tableau » (`engrenages_tableau.js`). L'adresse décide de la vue (aucune préférence mémorisée) : `#engrenages`,
  `#engrenages/c3` (chapitre), `#engrenages/tableau`, `#engrenages/s=2026-S47` (semaine archivée, sélecteur « Semaine du »
  affiché dès qu'il y a plus d'une semaine) ; les adresses V12 (`g=2`, `USD-2`, `hebdo`…) ouvrent la vue tableau.
- Mise en page : sommaire collant à gauche avec barre de progression (rangée qui défile en haut sous 1100 px), colonne
  d'article d'environ 72 caractères, titres, lettrine et exergue en Newsreader, texte Instrument Sans 17 px / 1,7.
  Styles `v13.css`, tout préfixé `.dz` (les règles globales `.tl` de v8.css y sont neutralisées).
- Graphiques Lightweight Charts dessinés à l'approche (IntersectionObserver), sans logo (`attributionLogo: false`,
  mention « TradingView Lightweight Charts » en légende), redessinés au changement de thème.
- Position de lecture gardée par semaine (`fxdesk-doc-position-<semaine>`), bouton « Reprendre là où j'en étais ».
- `html` et `body` : `overflow-x: clip` (et non `hidden`, qui désactive tout `position: sticky`). L'en-tête du site
  n'est plus collant (114 px sur PC, 228 px sur téléphone) : ce sont les sommaires (documentaire, Synthèse) qui restent
  visibles en haut de l'écran.

## Lot V14 — Agenda façon ForexFactory selon `maquette_v14_agenda.html`

- Écran `ecran_agenda.js` (styles `v14.css`, tout préfixé `.ag14`) : en-tête avec légende de l'impact (barres rouge,
  orange, grise ; bleu pour férié et événement) et des couleurs (vert / rouge : réel bon / mauvais pour la devise, champ
  `ecart.favorable` calculé en Python) ; barre de filtres collante sur PC, non collante sous 700 px (périodes, publications
  passées, impact, devises ; double-clic : une devise seule ; filtres mémorisés en `localStorage`, clé
  `fxdesk-agenda-filtres`, entre `try` et `catch`) ; bandeau « Prochaine publication » rafraîchi chaque minute ; tableau
  par jour (en-tête de jour collant sous la barre), ligne « maintenant », « en attente » pour un réel attendu ; clic sur
  une ligne : panneau Historique / Ce que ça change / Sources et liens ; cartes sous 700 px.
- Écart volontaire à la maquette : heures et chiffres en Instrument Sans à chiffres tabulaires (la maquette utilise
  JetBrains Mono, interdit pour un chiffre par la règle ci-dessus).
- Globe des banques centrales, prochaines réunions, grands rendez-vous et « Agenda détaillé » : vue complète, sous le
  tableau.
- Adresses : `#agenda` (semaine en cours), `#agenda/hier|jour|dem|sem|suiv`, `#agenda/USD` (filtre de l'adresse, non
  mémorisé), `#agenda/e=<ff_id>` (panneau d'une publication), `#agenda/jour=AAAA-MM-JJ` (ancienne adresse).

## Lot V15 — textes du documentaire écrits par une IA

- Récit d'un chapitre : texte d'IA seulement (Gemini, sinon Groq), avec « À surveiller » en encadré et la mention de
  l'auteur et de l'heure ; un récit d'un jour précédent porte « Récit écrit le JJ/MM, mis à jour au prochain passage du
  modèle ». Sans texte d'IA : encadré « Les faits de la semaine » (5 à 8 puces, bord pointillé), jamais de faux récit.
- « Comprendre ce moteur » : « En une phrase » (Newsreader) et « Comment ça marche » visibles ; « Ce qu'on regarde »,
  « Un exemple », « Ce que ça fait aux devises » et « Le piège » dans un détail repliable.
- Cartes des devises : « Pourquoi » en phrase ; la règle brute dans un détail repliable « Règle de calcul ».
- Glossaire repliable en bas de l'onglet ; les mots du glossaire sont soulignés en pointillé (classe `.gl`, focalisable),
  bulle au survol ou au toucher. Jamais le mot « percentile » à l'écran.

## Lot V16 — onglet « Leçons » selon `maquette_v16_lecons.html`

- Le contenu appartient à l'utilisateur : `docs/lecons/<id>.md` (front matter YAML + Markdown), modifiables sur GitHub ;
  index `docs/lecons/index.json` régénéré à chaque run (`core/lecons.py`) ; service worker en « réseau d'abord » pour
  `lecons/*.md`. Jamais réécrit par un modèle. Source d'origine du carnet : `docs/design/sources/lecons_carnet.md`.
- Écran `ecran_lecons.js` (`lecons.js` : fonctions pures et stockage IndexedDB « fxdesk-lecons »), styles `v16.css`
  préfixés `.lc16`. À gauche : recherche (titres, résumés, texte, notes), progression, liste par catégorie (pastille verte
  lue, orange à revoir), « + Nouvelle leçon » ; sous 980 px, menu déroulant collant et « + Leçon ».
- Édition : l'éditeur par blocs du Journal (`journal_editeur.js`, options `extra`, `serialiser`, `sansModele`) avec les
  blocs « tableau », « cadre d'image » et « tableau des banques ». Modifications au-dessus de la version de base ;
  « Revenir à la version d'origine » ; « La version de base a changé » avec « Voir les différences » et « Garder la mienne ».
- Encadré « Sur le site aujourd'hui » : `docs/data/lecons_widgets.json` (`core/lecons_widgets.py`), chiffres datés et
  sourcés en police normale (écart à la maquette, qui les met en monospace).
- Liens « 📘 Leçon » (classe `.lien-lecon`) : écart de taux et RSI sur la page Paire, VIX, courbe 2-10, 2 ans US et taux
  réel dans le documentaire. Export des leçons dans l'export global du Journal.

## Lot V17 — sources officielles gratuites et liens Trading Economics

- Lien « Voir sur Trading Economics ↗ » (classe `.lien-te`, `lienTE()` dans `v7_commun.js`) : panneau « Sources et
  liens » de l'agenda (même style que « Ouvrir sur ForexFactory ↗ »), indicateurs du documentaire (ligne sous la source),
  écart de taux de la page Paire (rendements des deux pays, maturité affichée), encadrés et tableau des banques des leçons.
  Gris discret, accent au survol. L'adresse est construite en Python (`core/liens_te.py`) ; aucune page voisine mais
  différente (ADP, Tokyo, BRC, Ivey, jauge MI…) : pas de lien plutôt qu'un lien trompeur. Le site ne lit jamais leur site.
- Page Santé : conditions d'utilisation et robots.txt de chaque source sous son statut légal.

### V17.1 — leçons en ligne
- `docs/.nojekyll` : GitHub Pages ne passe plus `docs/` dans Jekyll (les `.md` à front matter étaient convertis en
  `.html` et le `.md` n'était plus publié : 404 en ligne, invisible avec un serveur local).
- Base illisible : bandeau `.lc-err` « Leçon illisible (raison) : la version de base n'est pas disponible ; tes
  modifications sur cet appareil restent intactes » avec « Réessayer » ; « Modifier » désactivé s'il n'y a pas de version
  modifiée, « Revenir à la version d'origine » masqué, jamais « La version de base a changé ».
- `node outils/verifier_adresses.mjs --en-ligne` : passe HTTP sur les fichiers publiés, puis les adresses ; à lancer
  après chaque push qui ajoute un type de fichier.

## Lot V18 — fiabilité, sans changement visuel

- Aucun nouveau bloc. Seules les valeurs changent : registre `docs/data/chiffres.json` (`core/registre_chiffres.py`),
  harmonisation des valeurs courantes de chaque fichier publié avant chaque publication (structure inchangée).
- Pied de page masqué (`body:not(.ecran-pret)`) jusqu'au premier écran construit : il s'affichait en haut puis descendait
  (CLS 0,21 -> 0,004). L'écran s'affiche avant la lecture de `site.json` (pied de page rempli ensuite).
- Graphiques dessinés à l'approche de l'écran : seulement dans le documentaire (déjà le cas). Essayé sur la Synthèse et
  les Devises puis retiré : une capture pleine page ou une impression les montrait vides.
- Retirés (jamais chargés) : `docs/site/accueil.js` (l'adresse #accueil ouvre le Briefing depuis le lot V8) et
  `docs/site/synthese.js` (remplacé par `synthese_v9.js`).
- Outils : `outils/mesure_perf.mjs` (méthode Lighthouse mobile reproduite), `outils/comparer_captures.mjs` (pixels).

## Lot V18b — « Ce qui est dans les prix » et « Pertinence », dans le design actuel

- Référence : `docs/design/v18b/` (8 captures et `v18b_patch_data.json` ; `v18b_patch.js` n'a pas été fourni).
- Briefing, entre « Ta journée » et « Jour de décision » : `sec-head` puis `card` > `dec-l` > table `dtab px-tab` (styles
  `v8.css`). Données : `briefing.json` > `dans_les_prix` (Python, `core/briefing.dans_les_prix`) ; 2 ans et taux
  directeur du registre (`taux.*2A`, `dir.*` de `chiffres.json`), recalculés à l'harmonisation. Pastilles `chip warn`
  (hausse), `chip acc` (baisse), `chip` (statu quo). Barre centrée sur 0 (±150 pb), orange au-dessus, bleu en dessous.
  Sous 700 px : la table défile dans sa carte, colonne « Anticipations 2 ans » masquée, noms repliés.
- Agenda : colonne « Pertinence » (8e, barre de 46 px et note ; rouge ≥ 80, orange 55-79, gris), vide pour les faibles ;
  la colonne des liens devient la 9e (`nth-child(9)` de `v14.css`). Téléphone : « Pertinence ▬ N » sous le nom. Panneau
  « Ce que ça change » : « Pertinence N sur 100 : … » puis « Scénarios · réaction médiane, séance suivante » (deux lignes),
  qui remplacent « Réaction passée : … ». Score et scénarios calculés en Python (`core/agenda.pertinence`, `scenarios`).

## Lot V19 — Agenda : sources honnêtes (aucun changement de style)

- Réel passé absent : « non lu » (classe `muted`, raison au survol, `raison_reel` calculée en Python), à la place de
  « en attente ».
- Date venue seulement de la page « mois » ForexFactory, fermée (403) depuis le 03/12 : étiquette `ag-tag`
  « date à confirmer » (raison au survol), sans pertinence.
- Bandeau `#agPrev` : texte produit en Python (`agenda.previsions.texte`) : « Prévisions de la semaine lues dans le
  flux public ForexFactory le JJ/MM à HH:MM, réels lus aux sources officielles ».
