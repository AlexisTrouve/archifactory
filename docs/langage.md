# Le langage de l'usine — référence (format `archifactory/0`)

Ce document fixe le sens de chaque notion visuelle et le champ du schéma
(`archifactory/schema/archifactory.schema.json`) qui la porte. Il fait foi pour le rendu (phase 1) et pour les
adaptateurs (phase 2). Origine : planches 6 (usine), 7 (zoom sémantique) et 8 (zoom continu bloc → UML)
du 20/12/2026.

## 1. Trois couches, trois propriétaires

| Couche | Qui l'écrit | Survit à une ré-extraction ? | Clé |
|---|---|---|---|
| **Extrait** | un adaptateur, jamais la main | non : remplacé en bloc | `extracted` |
| **Conçu** | l'humain ou l'agent | oui, intact (même ce qui ne résout plus) | `designed` |
| **Chaînes** | un script les propose, un agent les choisit, l'humain les valide | oui ; seul le statut des ancres est recalculé | `chains` |

Les règles qu'un schéma JSON ne sait pas exprimer — ids uniques dans tout le document, intégrité des
références, sens des trains, fraîcheur des ancres — sont vérifiées par `archifactory/validate.py`.
Une référence conçue qui ne résout plus donne un **avertissement**, pas une erreur : le code peut être
en plein refactor, et le travail de conception ne se jette pas.

## 2. Identifiants stables

Un id se construit à partir d'un **nom qualifié**, jamais d'un index (`archifactory/ids.py`, seul
constructeur permis) :

| Élément | Forme | Exemple |
|---|---|---|
| bloc | `module:<nom>` | `module:OvenModule` |
| classe | `class:<nom qualifié>` | `class:bakery::Oven` |
| fonction libre | `function:<nom qualifié>` | `function:bakery::recipe::loafCount` |
| membre | `member:<classe qualifiée>::<nom>` | `member:bakery::Oven::heat` |
| cargaison | `<topic\|view\|packet\|call\|include>:<nom dans le code>` | `topic:clock:tick`, `include:src/util/Math.h` |
| gare | `port:<bloc>/<in\|out>/<cargaison>` | `port:OvenModule/in/topic:clock:tick` |
| train | `flow:<cargaison>/<bloc source>-><bloc cible>` | `flow:view:mill.flour/MillModule->OvenModule` |
| lien UML | `rel:<sorte>/<de>-><vers>/<libellé>` | `rel:own/class:bakery::OvenModule->class:bakery::Oven/m_oven` |

Les **surcharges** d'une méthode partagent un seul id (le nom, pas la signature) : changer un paramètre
ne doit pas casser une ancre. Un id ne change que si le code renomme la chose — et alors la référence
**doit** casser, et se voir cassée.

## 3. Les notions visuelles et leurs champs

| Notion | Ce qu'elle dit | Champ(s) |
|---|---|---|
| **Bloc** | un module = une boîte noire carrée, ouverte quand on la travaille | `extracted.units[]` de `kind: "module"` ; taille du code : `metrics` ; une phrase : `doc` |
| **Intérieur du bloc** (UML) | les classes du bloc, leurs liens | `units[]` `kind: "class"/"function"`, `parent` = le bloc ; `attachment` = `declared` (le code le dit) ou `deduced` (déduit par possession, dessiné comme tel) ; liens : `extracted.relations[]` (`own`, `agg`, `assoc`, `inh`, `uses`, `call`) |
| **Membre** | méthode ou champ d'une classe | `units[]` `kind: "member"`, `memberKind`, `signature`, `overloads` |
| **Code** | le dernier palier | `origin` (`file`, `line`, `endLine`) de chaque élément ; le texte est lu dans le dépôt au commit `source.commit`, jamais copié dans le modèle |
| **Gare** | une entrée ou une sortie sur le bord d'un bloc | `extracted.ports[]` : `kind` (topic / vue / paquet / appel direct / inclusion), `direction` (`in` = écouté, lu, reçu, appelé, inclus ; `out` = publié, fourni, posté, appelant, incluant), `sites[]` = chaque ligne de code qui la fait, raccordée au membre qui la porte (c'est ce qui relie la gare à l'UML quand le bloc s'ouvre) |
| **Butoir** | la voie continue hors de la carte | `ports[].outsidePeers` (blocs hors tranche ou code non attribué) |
| **Cargaison** | ce qui roule : message, vue, paquet, appel, en-tête inclus | `extracted.carriers[]` (`constant`, `origin` de la définition) |
| **Train** | une cargaison d'une gare `out` vers une gare `in` d'un autre bloc | `extracted.flows[]` (`from`, `to`, `evidence`) |
| **Voie** | le tracé orthogonal (0°, 90°, 180°, 270°) qui porte les trains | **calculée** par le rendu à partir des trains et de la disposition ; non stockée |
| **Épaisseur** | nombre de trains qui empruntent un tronçon | **calculée** : comptage des `flows` routés sur le tronçon |
| **Couleur de voie** | topic orange, vue bleue (réservoir lu en place, pas un convoi), paquet violet, appel direct rouge, inclusion verte (§11) | `flows[].kind` |
| **Quartier** | regroupement de blocs, premier palier du zoom | `designed.districts[]` : `members`, `status` (`proposed` / `validated`), `author` ; un bloc appartient à un quartier au plus ; un bloc sans quartier reste seul ; un quartier peut être vide (nommé avant d'être rempli, ou vidé : son nom reste une décision) |
| **Disposition** | la géographie que l'humain mémorise | `designed.layout.placements[]` (cellules entières ; un bloc sur la carte ; une classe dans son bloc : un ORDRE, ou une position libre avec `free: true`) et `layout.portSides[]` (côté N/E/S/W et rang d'une gare) |
| **Décision** | une règle d'architecture posée sur des éléments | `designed.decisions[]` (`status`, `about`, `kind` : `note` / `rename` / `move` / `cut`, `to`, `gone`) — §9 |
| **Chaîne** (responsabilité) | une ligne de production qu'on surligne de bloc en bloc | `chains[]` : `steps[]` **ordonnées par leur position**, `status` (`proposed` / `validated`), `provenance` (`proposedBy`, `chosenBy`, `validatedBy: human`) |
| **Étape** | un poste de la chaîne | `steps[].anchors[]` (au moins une) : `element` = id stable extrait, `code` = `file:line` + `symbol` attendu sur la ligne, `status` `ok`/`broken` + `reason` (`element-gone` / `code-gone`), `checkedAt` = commit de la vérification |
| **Paliers de zoom** | quartiers → blocs → UML d'un bloc → membres → code | **non stockés** : ils se lisent dans l'arbre `parent` (quartier ⊃ module ⊃ classe ⊃ membre ⊃ `origin`) |
| **Règle des 15** | jamais plus de ~15 éléments lisibles ; au-delà, « … N autres » | **calculée** à l'affichage ; seule exception stockée : `designed.layout.pins` (ce que l'humain veut toujours lisible) |
| **Voies agrégées** | les trains de deux quartiers fusionnent, puis se séparent au zoom | **calculée** : regroupement des `flows` par quartier ou bloc visible |
| **Textes instantanés** | les libellés apparaissent ou disparaissent à des seuils, la géométrie reste continue | **calculés** : seuils du rendu ; les textes sont `name`, `doc`, `summary`, `title` |

## 4. Pourquoi le zoom n'est pas dans le modèle, et les trois exceptions

Tout ce que le rendu peut recalculer de façon déterministe (paliers, seuils, agrégations, tracés,
épaisseurs, couleurs) reste hors du modèle : le stocker, c'est se condamner à le désynchroniser.
Sont stockés seulement ce que le rendu **ne peut pas** recalculer :

1. **La disposition** (`layout`) : un placement recalculé redistribuerait la carte à chaque extraction
   et détruirait la mémoire spatiale de l'humain (planche 6 : « bloc déplacé, voies recalculées » —
   la position est la donnée, la voie est le calcul).
2. **Les épingles** (`layout.pins`) : un choix humain contre la règle des 15.
3. **Les faits qui exigent le code source** : `metrics`, `doc`, `origin.endLine`. Un rendu peut tourner
   sans le dépôt (modèle partagé) ; il ne verra alors que l'emplacement du code, pas son texte.

## 5. Ancres et ré-extraction

Une ancre lie une étape au code **deux fois** : par l'id stable d'un élément (il survit aux lignes qui
bougent) et par `file:line` + `symbol` (ce qui se revérifie). À chaque extraction
(`archifactory/reextract.py`) :

- l'élément n'est plus extrait → `broken`, `element-gone` ;
- avec le dépôt au bon commit (`--source-root`) : le symbole est recherché dans le fichier, la ligne
  suit l'occurrence la plus proche ; fichier ou symbole absent → `broken`, `code-gone` ;
- une ancre cassée dont l'élément revient redevient `ok` ;
- le **statut de la chaîne ne change jamais tout seul** : valider est un acte humain. Une chaîne
  validée avec une ancre cassée s'affiche validée **et** cassée.

## 6. Ce que le premier code réel a montré (gardé dans le langage)

- Une **vue** n'est pas un train mais un réservoir lu en place : même règle d'épaisseur, autre couleur.
- La **matière** ne roule pas toujours sur les voies (un objet trouvé sur place, dans le bloc) : une étape
  peut n'avoir que des ancres internes à un bloc.
- Une chaîne peut **boucler** (A → B → A, deux blocs qui se renvoient l'état) : l'ordre des étapes est un ordre de lecture,
  pas un graphe acyclique.
- Un adaptateur peut ne **pas voir** une sorte de cargaison (grove-map/3 n'extrait pas les paquets) :
  l'ancre posée dessus reste cassée tant que l'adaptateur ne l'extrait pas. C'est voulu : l'ancre dit
  ce que l'extraction ne confirme pas. (Phase 2 : l'adaptateur GroveEngine voit désormais les paquets, §8 ;
  l'ancre de paquet de l'exemple privé est redevenue `ok` d'elle-même.)

## 7. Comment le visualiseur lit le modèle (phase 1, sans changement de schéma)

Le visualiseur (`archifactory/viewer/`) ne stocke rien : ces conventions disent comment il **lit** les
champs existants. Les changer change le dessin, jamais le format.

- **Unités de carte** : une case de `layout.placements` (modules) vaut 4 unités du monde ; les quartiers
  sont la boîte englobante de leurs blocs, arrondie à la grille de 16. Les voies se routent sur une grille
  par conteneur : 16 entre quartiers, 4 dans un quartier, 1 dans un bloc (planche 7).
- **Un placement de classe donne un ORDRE, pas des coordonnées** : les classes placées sont lues par ligne
  (`y`) puis colonne (`x`) et rangées dans la grille du bloc ; les autres suivent, triées par importance.
  Une classe placée avec `free: true` (phase 3, §9) est posée à sa position, en unités du monde depuis le coin du bloc.
- **Collision** : un placement qui chevauche un autre bloc ou sort de son quartier est poussé (le plus
  petit déplacement à droite ou en bas) ; l'export (`designed`) réécrit alors toutes les positions de
  modules telles qu'elles sont dessinées.
- **Une gare regroupe (bloc, partenaire, côté)** : tous les ports d'un bloc qui parlent au même bloc par le
  même côté forment une gare, sur le côté stocké (`portSides`) sinon sur le côté qui fait face au partenaire.
  Un bloc à 158 ports reste lisible.
- **Un butoir regroupe les ports sans pair sur la carte** (`outsidePeers`) : une gare par bloc, hors carte.
- **Budget de 15** : il compte les cartes, les titres et les vues de code lisibles ; les étiquettes de gare
  ont leur propre plafond (12). Un bloc ouvert montre ses 6 classes les plus importantes et au plus
  3 regroupements alphabétiques « … N autres » ; une classe, au plus 10 membres (6 + regroupements) ;
  `layout.pins` passe devant.
- **Textes instantanés** : un texte est dessiné à l'opacité 0 ou 1, jamais entre ; les seuils ont une
  hystérésis pour qu'un texte ne clignote pas au cran où il bascule (planche 8).
- **Code** : le texte n'est jamais dans le modèle ; le build le lit dans le dépôt à `source.commit`
  (`git cat-file`) et l'embarque à côté du modèle. Sans dépôt, sans ce commit ou sans ce fichier, le
  palier code affiche la raison.
- **Ancre cassée** : une étape dont l'élément est introuvable sur la carte est rouge dans la liste et
  signalée sous la carte ; son badge se pose, s'il existe, sur l'unité qui contient le fichier de l'ancre.

## 8. Ce que l'adaptateur GroveEngine extrait (phase 2, sans changement de schéma)

`python -m adapters.groveengine RACINE [--grove-map CARTE] -o MODELE` fusionne la carte grove-map/3 et un
scan tree-sitter des sources **au commit de la carte** (lu par git : les lignes des deux moitiés concordent).

- **Qui possède une classe** (`attachment`) : `declared` si son fichier est dans le dossier du module, sinon
  `deduced` par une cascade de règles, la plus forte d'abord, chacune n'acceptant qu'**un** bloc candidat :
  composition, classe imbriquée (bloc de la classe englobante), en-tête inclus par un seul bloc, en-tête qui
  nomme des cargaisons produites surtout par un bloc, association / usage par un seul bloc ; les modules de
  test (`benches/`, `tests/`) ne viennent qu'en dernier : un banc qui compose une structure ne la vole pas au
  jeu. Deux candidats au même rang : la classe reste hors de tout bloc (la dessiner dedans serait mentir).
- **Une ligne de code appartient** au module de son fichier, sinon au bloc de la fonction qui la contient
  (méthode → bloc de sa classe ; fonction libre → bloc de son fichier, sinon le seul bloc qui l'appelle).
  C'est ce qui donne un bloc aux gares écrites dans les fichiers partagés (dans `tests/fixtures/harbor`, `CraneDesk.h` lit `dock.berths`).
- **Paquet** : `outbox<T>(nom)` = gare `out`, `inbox<T>(nom)` = gare `in` ; le nom est la valeur de la
  constante (`cargo_topics::kLotsPacket` → `cargo.lots`), alias de namespace compris.
- **Appel direct** (`call`, voie **rouge**) : une violation de la règle GroveEngine « pas d'appel direct
  entre modules ». Est compté un appel dont le récepteur passe par un **pointeur ou une référence** vers un
  objet d'un autre bloc (`Dock* m_direct; m_direct->moor()`), ou un appel statique / une fonction libre d'un
  autre bloc. Ne sont pas comptés : un objet tenu par valeur (il appartient à l'appelant, quelle que soit la
  classe), la lecture `const` d'une charge de vue ou de paquet (c'est le contrat de la vue), les appels depuis
  un module de test. Cargaison : `call:<méthode qualifiée appelée>` ; gare `out` sur chaque site d'appel, gare
  `in` sur la définition appelée.
- **Fonction libre** : unité `function:<nom qualifié>` dans son bloc ; les fonctions à liaison interne
  (namespace anonyme, `static`) ne sont pas des unités.
- **Quartiers proposés** (`status: proposed`, `author: script`) pour les blocs qu'aucun quartier ne tient :
  d'abord par dossier (parent du dossier du module ; un banc d'essai ne partage jamais un quartier avec le
  jeu), puis par densité des trains (agglomération par modularité, 12 blocs au plus). Les quartiers existants
  ne sont jamais touchés ; une ré-extraction ne propose que pour les blocs restés seuls.
- **Limites connues** : pas de compilateur — `auto`, templates, surcharges et dispatch virtuel ne sont pas
  suivis (le type statique sert) ; un nom ambigu n'est pas résolu (une arête manquée plutôt qu'une fausse
  violation) ; la propriété déduite peut se tromper de bloc pour une classe partagée par valeur.

## 9. L'édition et son journal (phase 3)

Ce que l'humain (ou un agent) fait sur la carte est **persisté** dans un journal à côté du modèle :
`<modèle>.journal.jsonl` (schéma d'une ligne : `archifactory/schema/archifactory-journal.schema.json`, code :
`archifactory/journal.py` et `archifactory/ops.py`).

- **Une ligne par opération**, jamais réécrite : `{"seq", "at" (UTC), "author" (human / agent / script), "op", "args"}`.
  La ligne 0 (`base`) est l'instantané de `designed` + `chains` au moment où le journal naît.
- **`designed` et `chains` = le rejeu** des lignes en vigueur sur la base. Le fichier modèle n'en garde qu'une
  copie matérialisée (réécrite par le serveur, `reextract` et l'adaptateur) ; le journal fait foi.
- **Annuler / Rétablir sont des lignes** : `undo {target: seq}` annule une ligne ; rétablir = annuler cette
  annulation. Une annulation qui empêcherait une ligne postérieure de s'appliquer est refusée ; une ligne qui ne
  s'applique plus au rejeu est sautée et **listée** (conflit), jamais effacée.
- **Une opération porte tout ce que son rejeu exige** : ids générés, statuts, et pour une étape de chaîne l'ancre
  prise de l'élément (`fichier:ligne` + symbole). Le rejeu ne lit jamais la couche extraite : il marche donc après
  une ré-extraction qui a fait disparaître l'élément.
- **Opérations** : `layout.place` (bloc déplacé ; classe placée librement, `free: true`) ; `district.create` /
  `rename` / `delete` / `assign` / `unassign` / `validate` ; `decision.add` / `status` / `remove` ;
  `chain.create` / `rename` / `remove`, `chain.step.add` / `remove` / `move` / `accept`, `chain.validate`.
  Valider (un quartier, une chaîne) est un acte **humain** : refusé à tout autre auteur.
- **Décisions** sur l'architecture voulue : `rename` (la responsabilité portée par `about` s'appelle `to`),
  `move` (la classe de `about` va dans le bloc `to`), `cut` (le flux, l'appel direct, la gare ou la cargaison de
  `about` doit disparaître), `note` (texte libre). Une décision **ne touche ni le code ni la couche extraite** :
  elle est dessinée sur la carte (marque violette distincte) et listée dans le panneau « Décisions », exportable.
  Une humaine est `accepted`, celle d'un agent ou d'un script `proposed`.
- **Ré-extraction** : la couche extraite est remplacée sous le rejeu. Une étape dont l'élément a disparu a son
  ancre `broken` / `element-gone` (§5) ; une décision dont un élément a disparu porte `gone` (la liste des
  références qui ne résolvent plus) — **marquée, jamais perdue** ; le retour de l'élément efface la marque.
  Les quartiers que l'adaptateur propose pour les blocs laissés seuls entrent au journal (`author: script`).
- **Serveur local** : `python -m archifactory.viewer serve MODELE` sert le visualiseur sur 127.0.0.1 et reçoit
  ses opérations ; il refuse toute requête dont l'hôte n'est pas local ou dont le corps n'est pas du JSON.

## 10. Les chaînes à trois mains : script, agent, humain (phases 4 et 5)

Un script ne sait pas ce que veut dire « livrer le pain chaud » ; il sait ce que le code relie à un point de départ.

- **Candidats** (`archifactory/chains_explore.py`) : depuis un ou plusieurs éléments extraits, parcours du graphe
  extrait. Liens et coûts : `flow` (gare out → train → gare in), `carried` (cargaison ↔ train), `station` (gare out →
  cargaison → gare in), `site` (membre qui écrit → gare out ; gare in → membre qui lit), `call` (relation d'appel) et
  `member` (membre ↔ sa classe) coûtent 1 ; `own`, `agg`, `uses`, `assoc`, `inh` et `block` (classe, fonction ou gare ↔
  son bloc) coûtent 2. Les cinq premiers sont **orientés** (le sens des données) : `downstream` ne les suit qu'en
  avant, `upstream` qu'en arrière ; les liens de structure se suivent toujours dans les deux sens. Dijkstra depuis
  tous les départs ; classement distance → type de lien (ordre ci-dessus) → id ; chaque candidat porte son ancre
  (`fichier:ligne` + symbole, la même qu'une étape prendrait), le départ le plus proche, l'élément d'où on l'atteint,
  le chemin et un sens (`aval` / `amont` / `mixte` / `structure`). **Bornes explicites** : distance ≤ 8, résultats ≤ 200,
  voisins développés par élément (`fanout`) ≤ 200 ; toute coupe est comptée dans la réponse. Déterministe : l'ordre des
  listes extraites ne change rien.
- **L'agent propose, il ne décide jamais** (`archifactory/ops.py`) : ses chaînes, décisions et quartiers sont
  `proposed` (un statut demandé autre est refusé) ; il ne change pas le statut d'une décision ; chaque étape qu'il ajoute
  porte `proposedBy` jusqu'à ce qu'un humain l'accepte (`chain.step.accept`) ou valide la chaîne ; il ne retire que ses
  propres étapes ; toute modification qu'il fait d'une chaîne validée la renvoie à `proposed` (l'humain avait validé une
  autre chaîne). Une étape peut porter plusieurs ancres (`elements`, 1 à 8).
- **Serveur MCP** (`python -m archifactory.mcp MODELE [--source-root DEPOT]`, stdio, SDK `mcp`) : lectures par zone,
  paginées et plafonnées (50 éléments par page, 24 000 caractères par réponse, rognée en le disant), candidats, et les
  propositions journalisées `author: agent`. Aucun outil ne valide, n'accepte ni ne rejette ; un argument non déclaré
  (un `status`) est refusé.
- **Deux écrivains, un journal** : le serveur du visualiseur (humain) et le serveur MCP (agent) écrivent le même
  `<modèle>.journal.jsonl`. Chaque écriture prend un verrou OS (`<journal>.lock`) et relit d'abord ce que l'autre a écrit :
  un `seq` n'est jamais réutilisé. La page interroge `api/poll?lines=N` chaque seconde (le journal ne fait que croître :
  son nombre de lignes est une version) et se reconstruit quand il a bougé — jamais sous un geste en cours.
- **Revue** : le panneau « Propositions » liste ce qu'un auteur non humain a proposé (chaînes et leurs étapes en
  attente, décisions, quartiers) ; Accepter = `chain.validate` / `chain.step.accept` / `decision.status accepted` /
  `district.validate` ; Rejeter = `chain.remove` / `chain.step.remove` / `decision.status rejected` / `district.delete`.
  Chaque clic est une ligne humaine du journal, annulable par Ctrl+Z.

## 11. L'adaptateur C++ générique (sans GroveEngine) et la cargaison `include`

`python -m adapters.cpp RACINE [--depth N] [--exclude MOTIF]… [--no-includes] -o MODELE` extrait **n'importe quel**
projet C++ : pas de grove-map, pas de topics, vues ni paquets. Le scanner est celui de l'adaptateur GroveEngine
(`adapters/common/cpp_scan.py`), qui lit aussi les définitions de classes (champs, méthodes, bases) et les `#include`.

- **Bloc = un dossier.** Les en-têtes d'un arbre `include/` rejoignent le dossier miroir sous `src/` (ou `source/`,
  `lib/`) quand il contient du code (`include/SFML/Graphics` → `src/SFML/Graphics`) ; sans miroir, le dossier
  d'en-têtes reste un bloc (l'API publique). `--depth N` replie les dossiers sur leurs N premiers composants. Id :
  le chemin, `/` remplacé par `.` (`module:src.core`) ; nom affiché : le chemin moins le préfixe commun à tous les
  blocs. Les cibles CMake ont été écartées : leurs sources sont presque toujours calculées (variables, globs,
  `if` par plateforme), un dossier ne ment jamais. Exclus par défaut : `tests/`, `test/`, `*_test.cc|cpp`,
  `*_unittest.*`, `third_party/`, `extlibs/`, `deps/`, les arbres de build.
- **Classes** : rattachement `declared` (le dossier de leur fichier le dit) ; stéréotype `interface` quand une
  méthode est virtuelle pure. Un même nom qualifié défini dans deux blocs (une implémentation par plateforme)
  garde la première par chemin, et c'est compté. **Membres** : champs (type déclaré) et méthodes (origine = la
  définition quand elle est trouvée). **Liens UML** : valeur ou `unique_ptr` → `own`, `shared_ptr` / conteneur →
  `agg`, pointeur / référence → `assoc`, base → `inh`, paramètre ou retour d'une méthode → `uses`.
- **Gare `call`** (voie rouge) : une fonction d'un bloc A appelle une méthode ou une fonction libre **déclarée**
  dans un bloc B ≠ A. Ici ce n'est pas une violation : c'est une dépendance. Le code d'une fonction appartient au
  bloc de son **fichier** ; l'appelé, au bloc qui le déclare. Gare `out` à chaque site d'appel, `in` sur l'appelé.
- **Gare `include`** (voie verte, nouvelle cargaison) : un fichier du bloc A inclut un en-tête du bloc B ≠ A.
  Cargaison `include:<chemin de l'en-tête>` ; gare `out` sur chaque ligne `#include` (rattachée au bloc), gare `in`
  sur la ligne 1 de l'en-tête (rattachée à la première classe qu'il déclare). Pourquoi un type de plus : en C++,
  une bonne part du couplage passe par les en-têtes sans aucun appel (types, gabarits, `inline`) ; le ranger dans
  `call` mentirait sur sa nature. Résolution : relatif au fichier incluant, puis suffixe de chemin unique ; les
  en-têtes système ou ambigus ne résolvent rien (comptés).
- **Quartiers proposés** : par dossier parent du bloc, puis densité des trains (§8).
- **Commit** : à la racine d'un dépôt git, les fichiers sont lus à `HEAD` par git et `source.commit` = `HEAD` ;
  sinon l'arbre est lu sur disque et le « commit » est une empreinte du contenu (SHA-1).
- **Limites connues** : celles du résolveur (§8 : pas de compilateur, `auto`, gabarits, dispatch virtuel), plus :
  pas de macros (une classe déclarée par macro est invisible), pas d'Objective-C++ (`.mm`), les énumérations ne
  sont pas des unités, et deux implémentations d'une même classe par plateforme n'en font qu'une sur la carte.
