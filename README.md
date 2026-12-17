# Passages piétons sur orthophoto (YOLO)

Ce dépôt sert à **repérer automatiquement les passages piétons peints au sol** sur une photo aérienne
(une « orthophoto »), puis à **dessiner chaque passage** sous forme de rectangle dans un GeoPackage
qu'on ouvre dans [QGIS](https://qgis.org/).

Il a été mis au point en décembre 2026 sur les 14 communes de Marennes-Oléron (Charente-Maritime) :
8 communes d'Oléron sur une ortho à 10 cm, et 6 communes du bassin de Marennes sur la
[BD ORTHO de l'IGN](https://geoservices.ign.fr/bdortho) à 20 cm.

**Aucune connaissance en intelligence artificielle n'est nécessaire pour s'en servir.** Il faut savoir
utiliser QGIS et lancer une commande dans PowerShell. Les mots techniques sont expliqués dans le [Lexique](#lexique).

## Sommaire

1. [Comment ça marche](#1-comment-ça-marche)
2. [Ce que contient le dépôt](#2-ce-que-contient-le-dépôt)
3. [Matériel nécessaire](#3-matériel-nécessaire)
4. [Installer (une fois par poste)](#4-installer-une-fois-par-poste)
5. [Trouver les passages d'une commune](#5-trouver-les-passages-dune-commune)
6. [Contrôler dans QGIS](#6-contrôler-dans-qgis)
7. [Résultats obtenus et limites](#7-résultats-obtenus-et-limites)
8. [Aller plus loin : réentraîner](#8-aller-plus-loin--réentraîner)
9. [Licences et citation](#9-licences-et-citation)
10. [Lexique](#lexique)

## 1. Comment ça marche

1. **Découper.** La chaîne prend l'ortho le long des routes (dans une bande de quelques mètres autour de
   chaque tronçon de voirie) et la découpe en petits carrés d'image de 22,4 m de côté, les « vignettes ».
2. **Trouver.** Un premier modèle regarde chaque vignette et entoure d'une boîte chaque passage piéton
   qu'il croit voir, avec une note de confiance entre 0 et 1. Il a appris à reconnaître les passages à partir
   de milliers d'exemples dessinés à la main.
3. **Contrôler.** Une personne ouvre les boîtes dans QGIS et note pour chacune si c'est un vrai passage ou non.
   Au-dessus d'une confiance de 0,75, presque tout est juste : le contrôle va vite.
4. **Dessiner.** Un second modèle dessine le contour exact de chaque passage gardé. La chaîne en tire
   un rectangle par passage, avec sa largeur et sa longueur en mètres.

Le résultat est un GeoPackage en Lambert 93 (EPSG:2154), à intégrer dans votre SIG.
La chaîne compare aussi les détections aux passages déjà connus d'[OpenStreetMap](https://www.openstreetmap.org/).

## 2. Ce que contient le dépôt

- **Les scripts** de la chaîne, à la racine.
- **Les fiches des 3 modèles**, dans `modeles/`. Les modèles eux-mêmes (fichiers `.pt` et `.onnx`) ne sont **pas**
  dans le dépôt : ils sont joints à la [version publiée](../../releases), et `telecharger_modeles.ps1` les récupère (étape 4.6).
- **Les étiquettes** : toutes les boîtes et tous les rectangles contrôlés à la main, dans `donnees/`.
  Elles servent à réentraîner ou à évaluer un modèle.
- Les images ne sont pas fournies (plusieurs Go) : [docs/IMAGES.md](docs/IMAGES.md) explique comment les retrouver.

### Les modèles

| Modèle | Rôle | Ortho attendue | Fiche |
|---|---|---|---|
| `passages-detection-10cm-v1` | trouver les passages (boîtes) | 10 cm | [modeles/passages-detection-10cm-v1.md](modeles/passages-detection-10cm-v1.md) |
| `passages-detection-ign20cm-v1` | trouver les passages (boîtes) | IGN 20 cm agrandie à 10 cm | [modeles/passages-detection-ign20cm-v1.md](modeles/passages-detection-ign20cm-v1.md) |
| `passages-dessin-10cm-v1` | dessiner chaque passage (masque, puis rectangle) | 10 cm, ou IGN agrandie | [modeles/passages-dessin-10cm-v1.md](modeles/passages-dessin-10cm-v1.md) |

Les trois sont des [YOLO11s](https://docs.ultralytics.com/models/yolo11/) d'[Ultralytics](https://github.com/ultralytics/ultralytics),
pré-entraînés sur le jeu polonais [osm-yolo-crossings](https://github.com/Zaczero/osm-yolo-crossings).
Les `.onnx` s'utilisent aussi dans QGIS avec l'extension [Deepness](https://plugins.qgis.org/plugins/deepness/).

Correspondance avec les noms de travail, utilisés dans `docs/` et dans les `args.yaml` :
`passages-detection-10cm-v1` = `oleron_c`, `passages-detection-ign20cm-v1` = `ign20_c`, `passages-dessin-10cm-v1` = `oleron_seg4`.

### Les étiquettes

| Fichier | Couche | Contenu | Source |
|---|---|---|---|
| `donnees/etiquettes_detection.gpkg` | `detections` | 2 285 boîtes contrôlées : 1 611 `passage`, 567 `faux`, 107 `passage découpé` | [4] |
| `donnees/passages_dessines.gpkg` | `rectangles` | 1 440 passages, un rectangle corrigé à la main par passage | [4] |

Lambert 93 (EPSG:2154). Dictionnaire des champs : [donnees/LISEZMOI.md](donnees/LISEZMOI.md).
Les noms de couches suivent ceux de la chaîne : les fichiers se donnent tels quels à l'étape `Exporter`.

## 3. Matériel nécessaire

En résumé : un PC sous Windows avec une carte graphique NVIDIA récente. Ce qui a servi, mesuré sur un seul poste [11] : carte NVIDIA RTX 5060 Ti (16 Go de mémoire vidéo), processeur Intel Core i5-14500,
64 Go de mémoire vive, Windows 64 bits avec WSL (Ubuntu).
Aucune configuration plus petite n'a été essayée : les valeurs ci-dessous ne sont pas des minimums.

| | Détection et dessin | Entraînement |
|---|---|---|
| Carte graphique | NVIDIA avec CUDA conseillée. Sur processeur seul : non testé | NVIDIA avec CUDA. Testé avec 16 Go de mémoire vidéo ; moins : non testé (réduire alors le lot : option `--batch` de `yolo_passages.py`) |
| Réglages | images de 448 px | lot de 32 images de 448 px, précision mixte (AMP), vignettes gardées en mémoire vive (`cache=ram`) [5] |
| Durée mesurée | environ 2 min pour trouver les passages d'une commune [6] | 100 époques : 12,6 min (`passages-detection-10cm-v1`), 18,7 min (`passages-detection-ign20cm-v1`), 26,2 min (`passages-dessin-10cm-v1`) [7] |
| Disque | ortho IGN agrandie à 10 cm, le long de la voirie : 0,35 Go pour Marennes-Hiers-Brouage [8], 0,37 Go pour les 8 communes d'Oléron autour des contrôles [9] | jeux d'entraînement régénérés dans `sorties_yolo\` |

Les poids des modèles font 19 à 21 Mo (`.pt`) et 38 Mo (`.onnx`) [10].
Sans carte graphique, on peut réduire la zone avec `-Centre "x,y" -Rayon 150` pour un essai sur un quartier.

## 4. Installer (une fois par poste)

Le calcul tourne sous Linux, dans [WSL](https://learn.microsoft.com/fr-fr/windows/wsl/install) (Linux intégré à Windows).
On lance tout depuis PowerShell, sous Windows : les scripts `lancer_*.ps1` envoient le calcul dans WSL.
Ces étapes n'ont pas été rejouées sur un poste neuf : signalez-nous ce qui coince.

**4.1 Pilote NVIDIA.** Installer le dernier [pilote NVIDIA pour Windows](https://www.nvidia.com/fr-fr/drivers/).
Il suffit aussi pour WSL ([guide NVIDIA](https://docs.nvidia.com/cuda/wsl-user-guide/)).

**4.2 WSL et Ubuntu.** Dans PowerShell ouvert en administrateur, puis redémarrer le PC :

```powershell
wsl --install -d Ubuntu
```

Au premier lancement d'Ubuntu, choisir un nom d'utilisateur et un mot de passe Linux.

**4.3 Environnement Python.** Dans PowerShell (pas besoin d'être administrateur) :

```powershell
wsl -d Ubuntu -- bash -lc "sudo apt update && sudo apt install -y python3-venv python3-pip git"
wsl -d Ubuntu -- bash -lc "python3 -m venv ~/venv-passages && source ~/venv-passages/bin/activate && pip install geopandas rasterio"
```

**4.4 Télécharger le code.** Bouton vert « Code » puis « Download ZIP » sur cette page,
à décompresser par exemple dans `C:\passages`. Toutes les commandes suivantes se lancent depuis ce dossier :
dans PowerShell, taper `cd C:\passages`.

**4.5 Autoriser les scripts PowerShell.** Windows bloque les scripts téléchargés. Depuis le dossier du dépôt :

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
Get-ChildItem *.ps1 | Unblock-File
```

À refaire à chaque fois qu'un script est téléchargé à nouveau (nouvelle version du zip, par exemple).
Si le message « n'est pas signé numériquement » persiste, le poste a sans doute une règle imposée par son administrateur.
On peut alors lancer chaque script ainsi, sans changer les réglages :
`powershell -ExecutionPolicy Bypass -File .\telecharger_modeles.ps1` (même chose pour les autres `.ps1`, avec leurs options à la suite).

**4.6 Télécharger les modèles.** Les modèles (les fichiers qui « savent » reconnaître les passages) ne sont pas
dans le zip du code : ils sont trop lourds pour Git et sont joints à la [version publiée](../../releases).
Une commande les télécharge, vérifie qu'ils sont complets et les range dans `modeles\` :

```powershell
.\telecharger_modeles.ps1
```

Elle doit finir par « Les 5 modèles sont dans … ». En cas d'échec, la relancer : les fichiers déjà là ne sont pas retéléchargés.

**4.7 Installer les outils d'IA et vérifier la carte graphique.** Depuis le dossier du dépôt :

```powershell
.\lancer_yolo.ps1 -Etape Installer
wsl -d Ubuntu -- bash -lc "source ~/venv-passages/bin/activate && python -c 'import torch; print(torch.cuda.is_available())'"
```

La première commande installe [Ultralytics](https://docs.ultralytics.com/) (et PyTorch avec lui), ONNX et ONNX Runtime.
La seconde doit afficher `True` : la carte graphique est alors bien vue. Sinon, revoir l'étape 4.1.

## 5. Trouver les passages d'une commune

Toutes les commandes se lancent dans PowerShell, **depuis le dossier du dépôt** (`cd C:\passages`).
Les résultats sont écrits dans `sorties_yolo\`, à côté des scripts. Chaque fichier porte la date et l'heure du lancement.

Deux cas, selon l'image dont vous disposez.

### Cas A : avec l'ortho IGN 20 cm (le plus simple)

Rien à préparer : la chaîne télécharge elle-même la voirie de la [BD TOPO](https://geoservices.ign.fr/bdtopo)
et l'ortho de l'IGN sur les flux de la [Géoplateforme](https://data.geopf.fr/wms-r/wms).
Il suffit du **code INSEE** de la commune : 5 caractères, à ne pas confondre avec le code postal
(il figure par exemple sur la fiche Wikipédia de la commune).

#### En une commande (recommandé)

`lancer_territoire.ps1` fait tout d'affilée : voirie, ortho le long des routes, puis détection.

```powershell
# 0. Votre code INSEE (17219 = Marennes-Hiers-Brouage, à remplacer)
$insee = "17219"

# 1. Facultatif : compter ce qu'il faudrait télécharger, sans télécharger l'ortho (quelques secondes)
.\lancer_territoire.ps1 -Communes $insee -Estimer

# 2. Voirie, ortho et détection (environ 15 à 20 min pour une commune)
.\lancer_territoire.ps1 -Communes $insee

# 3. Contrôler dans QGIS (partie 6) le fichier sorties_territoire\communes_<code>\detections_<code>.gpkg

# 4. Dessiner les passages contrôlés
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_territoire\communes_${insee}\detections_${insee}.gpkg" -ModeleSeg "modeles\passages-dessin-10cm-v1.pt" -Ortho "sorties_ign\${insee}\ortho_${insee}_10cm.tif"
```

La première ligne range le code dans une variable `$insee` : changez seulement cette ligne. Gardez la même fenêtre
PowerShell du début à la fin (la variable est perdue si on la ferme ; il suffit alors de relancer la première ligne).

**Plusieurs communes, une intercommunalité ou un département** : même commande, avec un autre territoire.

```powershell
.\lancer_territoire.ps1 -Communes "17219,17058"   # plusieurs codes INSEE
.\lancer_territoire.ps1 -Epci 241700699           # code SIREN de l'intercommunalité (9 chiffres), ici la CC du Bassin de Marennes
.\lancer_territoire.ps1 -Departement 17           # tout un département
```

Les communes sont traitées une par une. La détection d'une commune n'est lancée que si son ortho est complète :
les blocs en échec sont redemandés automatiquement (3 lancements au plus), et une commune en échec n'arrête pas les autres.
En cas de coupure, relancer **la même commande** : les communes déjà faites sont sautées.

Résultats dans `sorties_territoire\<territoire>\` (par exemple `communes_17219` ou `epci_241700699`) :

- `detections_<code INSEE>.gpkg` : les détections d'une commune, **à contrôler puis à dessiner** (étapes 3 et 4,
  avec l'ortho `sorties_ign\<code INSEE>\ortho_<code INSEE>_10cm.tif`) ;
- `detections_<territoire>.gpkg` : toutes les détections du territoire dans un seul fichier, avec la colonne `code_insee`,
  pour avoir une vue d'ensemble. Un passage en limite de deux communes peut être trouvé deux fois (la voirie de chaque
  commune déborde de 50 m) : la boîte la moins sûre est retirée. Le dessin, lui, se fait commune par commune
  (il lit l'ortho d'une seule commune) ;
- `suivi_territoire.csv` : statut, nombre de détections et durées par commune ;
- `bilan_AAAAMMJJ_HHMMSS.txt` : le bilan affiché en fin de calcul (durées de la voirie, du téléchargement IGN,
  de la détection et totale ; détections ; place prise par les orthos).

Options : `-Modele`, `-Seuil` (0,35 par défaut), `-SansOsm`, et `-SupprimerOrtho` pour effacer l'ortho de chaque commune
après sa détection (place disque ; il faudra alors la retélécharger pour dessiner).

La voirie seule se récupère avec `lancer_voirie.ps1` (mêmes options de territoire ; `-Fusion` écrit en plus un fichier
unique). Elle est rangée dans `voirie\bdtopo\voirie_<code INSEE>.gpkg`. Par défaut : les routes revêtues en service de la
BD TOPO (natures « Route à 1 chaussée », « Route à 2 chaussées », « Rond-point », « Bretelle », « Type autoroutier »)
qui touchent la commune, à 50 m près. `-Natures tout` garde aussi chemins et sentiers.
Pour la Charente-Maritime entière (462 communes, 189 368 tronçons), la voirie a pris environ 31 min [12].

#### Étape par étape (pour comprendre ou reprendre une étape)

Les mêmes opérations, lancées une à une pour une commune. Les fichiers vont alors dans `sorties_ign\` et `sorties_yolo\`.

```powershell
# 0. Votre code INSEE (17219 = Marennes-Hiers-Brouage, à remplacer)
$insee = "17219"

# 1. Télécharger l'ortho le long des routes et l'agrandir à 10 cm (environ 15 min pour une commune ;
#    en cas de coupure, relancer la même commande : le travail fait est gardé)
.\lancer_ortho_ign.ps1 -Commune $insee

# 2. Trouver les passages (quelques minutes). Seulement quand l'étape 1 a fini par « GeoTIFF : … » sans « Incomplet » :
#    sorties_ign\ contient alors ortho_<code>_10cm.tif et voirie_<code>.gpkg
.\lancer_yolo.ps1 -Etape Detecter -Modele "modeles\passages-detection-ign20cm-v1.pt" -Ortho "sorties_ign\ortho_${insee}_10cm.tif" -Voirie "sorties_ign\voirie_${insee}.gpkg" -Seuil 0.35

# 3. Contrôler dans QGIS : voir la partie 6

# 4. Dessiner les passages contrôlés
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\detections\yolo_AAAAMMJJ_HHMMSS.gpkg" -ModeleSeg "modeles\passages-dessin-10cm-v1.pt" -Ortho "sorties_ign\ortho_${insee}_10cm.tif"
```

À l'étape 4, remplacer `yolo_AAAAMMJJ_HHMMSS.gpkg` par le nom du fichier produit à l'étape 2
(il est affiché à la fin de l'étape 2, ligne « Résultats : », et rangé dans `sorties_yolo\detections\`).

**Si des blocs sont « en échec » à l'étape 1.** L'ortho est téléchargée par blocs de 204,8 m de côté.
Le flux de l'IGN est parfois saturé : chaque bloc est alors redemandé jusqu'à 6 fois, en attendant de plus en plus longtemps
(2 s, puis 4 s, 8 s… soit au moins 2 min). S'il échoue encore, la console affiche `bloc i,j en échec (...) : à refaire`, et la fin du calcul
affiche `Incomplet : N blocs restent`. Dans ce cas :

1. Relancer **exactement la même commande** (`.\lancer_ortho_ign.ps1 -Commune $insee`). Seuls les blocs manquants
   sont redemandés : c'est rapide.
2. Recommencer jusqu'à ce que `Incomplet` n'apparaisse plus. Si les échecs persistent, réessayer plus tard, ou baisser le nombre de requêtes en parallèle : `-Fils 2`.
3. Ne passer à l'étape 2 qu'une fois l'ortho complète : un bloc manquant reste noir, et les passages qui s'y trouvent
   ne seront pas trouvés.

À ne pas confondre : les blocs **vides** (`N vides` dans le compteur) sont normaux. Ce sont des zones où l'IGN n'a pas
d'image (en mer, par exemple).

Options utiles de `lancer_ortho_ign.ps1` : `-Estimer` (compte ce qu'il faudrait télécharger, sans rien télécharger),
`-Voirie "ma_voirie.gpkg"` (votre propre voirie), `-Emprise "xmin,ymin,xmax,ymax"` (essai sur un quartier, en Lambert 93).
Détail : [docs/MODE_EMPLOI_ORTHO_IGN.md](docs/MODE_EMPLOI_ORTHO_IGN.md).

La couche IGN par défaut est la BD ORTHO 2024 (`ORTHOIMAGERY.ORTHOPHOTOS2024`), qui ne couvre que les départements
photographiés en 2024. Ailleurs, choisir une autre couche avec `-Couche`, par exemple `HR.ORTHOIMAGERY.ORTHOPHOTOS`
(dernière ortho disponible). Le modèle n'a été testé que sur la BD ORTHO 2024 de Charente-Maritime.

### Cas B : avec votre propre ortho à 10 cm

Il faut une ortho en GeoTIFF à 10 cm, en Lambert 93, et un export des tronçons de voirie de la commune en GeoPackage
(depuis QGIS : clic droit sur la couche, « Exporter », « Sauvegarder les entités sous… »).

```powershell
# 1. Trouver les passages
.\lancer_yolo.ps1 -Etape Detecter -Modele "modeles\passages-detection-10cm-v1.pt" -Ortho "mon_ortho_10cm.tif" -Voirie "ma_voirie.gpkg" -Seuil 0.35

# 2. Contrôler dans QGIS : voir la partie 6

# 3. Dessiner les passages contrôlés
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\detections\yolo_AAAAMMJJ_HHMMSS.gpkg" -ModeleSeg "modeles\passages-dessin-10cm-v1.pt" -Ortho "mon_ortho_10cm.tif"
```

Une ortho à une autre résolution (5 cm, 15 cm…) n'a pas été testée : il faut alors la rééchantillonner à 10 cm.

### Sans la chaîne : directement dans QGIS

Les fichiers `.onnx` des deux modèles de détection s'ouvrent dans l'extension QGIS
[Deepness](https://plugins.qgis.org/plugins/deepness/) ([documentation](https://qgis-plugin-deepness.readthedocs.io/)) :
on choisit le modèle, la couche d'ortho et la zone, et Deepness dessine les boîtes. Pas de WSL ni de ligne de commande.
En revanche, on n'a ni le dessin des passages ni la comparaison avec OSM.

## 6. Contrôler dans QGIS

L'étape « trouver » produit `sorties_yolo\detections\yolo_AAAAMMJJ_HHMMSS.gpkg`. Couche à ouvrir : `detections`
(une boîte par passage supposé, champ `confiance`). La couche `osm_crossing` montre les passages connus d'OSM, et le champ
`statut_osm` dit si la boîte en est proche (`confirme_osm`) ou non (`a_verifier`).

1. Ajouter un champ texte `controle` à la couche `detections`.
2. Pour chaque boîte, écrire `passage` (vrai passage), `faux` (autre chose : dos d'âne, ligne d'arrêt, marquage de parking…)
   ou `passage découpé` (vrai passage, mais la boîte n'en couvre qu'un morceau ou en couvre deux).
3. Astuce : trier par `confiance`. Au-dessus de 0,75, tout était juste dans nos tests.
4. Enregistrer, puis **fermer la couche** dans QGIS avant de lancer le dessin (le fichier serait verrouillé).

Le dessin produit `sorties_yolo\contours\contours_AAAAMMJJ_HHMMSS.gpkg`. **La couche à utiliser est `rectangles`** :
un rectangle par passage, avec `largeur_m` et `longueur_m`. Le champ `methode` dit comment il a été dessiné :
`yoloseg` (par le modèle, presque toujours bon) ou `boite` (le modèle n'a rien dessiné, on a gardé la boîte : à reprendre à la main).
Par défaut, seules les boîtes `passage` sont dessinées ; ajouter `-Garder "passage,passage découpé"` pour garder aussi les autres.

Une option : `lancer_zones_5m.ps1` trace ensuite les zones de 5 m en amont des passages, où le stationnement est interdit
(article L. 118-5-1 du [code de la voirie routière](https://www.legifrance.gouv.fr/codes/texte_lc/LEGITEXT000006070667), issu de la
[loi d'orientation des mobilités du 24 décembre 2019](https://www.vie-publique.fr/loi/20809-loi-du-24-decembre-2019-dorientation-des-mobilites-lom)).
Exemple : `.\lancer_zones_5m.ps1 -Passages "sorties_yolo\contours\contours_AAAAMMJJ_HHMMSS.gpkg"`.

## 7. Résultats obtenus et limites

### Résultats

Une « détection juste » est une boîte qui tombe bien sur un vrai passage, vérifiée à l'œil sur l'ortho.
Le seuil 0,35 veut dire qu'on garde les boîtes dont le modèle est sûr à au moins 35 % (voir [Lexique](#lexique)).

| Territoire | Ortho | Modèle | Détections justes (seuil 0,35) | Source |
|---|---|---|---|---|
| Sud d'Oléron (4 communes) | Oléron 14/09/2026, 10 cm | `passages-detection-10cm-v1` | 546 / 573 (95 %) | [1] |
| Saint-Pierre-d'Oléron | Oléron 14/09/2026, 10 cm | `passages-detection-10cm-v1` | 340 / 358 (95 %) | [2] |
| Bassin de Marennes (6 communes) | IGN 2024, 20 cm | `passages-detection-ign20cm-v1` | 282 / 359 (79 %) ; 226 / 245 (92 %) au-dessus de 0,5 | [3] |

Dessin avec `passages-dessin-10cm-v1` : 430 rectangles sur 436 gardés tels quels au contrôle dans le sud d'Oléron [1],
250 sur 253 sur le bassin de Marennes [3].

Les communes testées n'ont pas servi à l'entraînement du modèle utilisé. Le détail est dans les fiches.

### Limites

- Testé sur un seul territoire (littoral charentais), en été et sans neige. Les autres régions,
  saisons et peintures (passages colorés, résine) ne sont pas testés.
- Communes rurales : beaucoup de faux à faible confiance avec `passages-detection-ign20cm-v1` (Le Gua 18 / 50, Saint-Sornin 6 / 19) [3].
  Contrôler de près les détections sous 0,5.
- Le rappel n'est pas mesuré de façon complète : seuls les passages ratés repérés au contrôle ont été ajoutés
  (15 dans le sud d'Oléron, rappel d'environ 97 % au mieux) [1].
- Un passage sous un arbre ou une voiture n'est pas vu sur l'image.
- Les résultats ne remplacent pas un relevé terrain.

## 8. Aller plus loin : réentraîner

Réentraîner un modèle, c'est lui montrer de nouveaux exemples pour qu'il s'adapte à une autre ortho ou à un autre territoire.
Les étiquettes de `donnees/` servent de point de départ : ajoutez-y vos propres contrôles (la couche `detections`
contrôlée de la partie 6 est directement réutilisable). Il faut l'image sous les étiquettes ([docs/IMAGES.md](docs/IMAGES.md))
et une carte graphique. Le pas à pas est dans [docs/MODE_EMPLOI_YOLO.md](docs/MODE_EMPLOI_YOLO.md) et dans [donnees/LISEZMOI.md](donnees/LISEZMOI.md).

Règle à retenir : une commune qui a servi à l'entraînement ne peut plus servir à mesurer la qualité du modèle.

Les scripts, pour qui veut regarder sous le capot :

| Fichier | Rôle |
|---|---|
| `yolo_passages.py` | chaîne YOLO : préparer, exporter, entraîner, détecter, comparer, dessiner |
| `detect_passages_langsam.py` | fonctions communes (zone, vignettes, OSM), importées par `yolo_passages.py` |
| `ortho_ign.py` | ortho IGN 20 cm en flux vers un GeoTIFF à 10 cm |
| `zones_amont_5m.py` | zones de 5 m en amont des passages |
| `lancer_*.ps1` | lanceurs PowerShell (calcul dans WSL) |
| `telecharger_modeles.ps1` | télécharge et vérifie les modèles de la version publiée |

Les scripts doivent rester ensemble à la racine : les lanceurs créent `sorties_yolo\` à côté d'eux.

## 9. Licences et citation

### Licences

- **Code et modèles** : [GNU AGPL-3.0](LICENSE). Les modèles dérivent du jeu
  [osm-yolo-crossings](https://github.com/Zaczero/osm-yolo-crossings) et des poids
  [Ultralytics](https://github.com/ultralytics/ultralytics/blob/main/LICENSE), tous deux sous AGPL-3.0.
- **Étiquettes** (`donnees/`) : [Licence Ouverte 2.0](LICENCE_DONNEES.md)
  ([Etalab](https://www.etalab.gouv.fr/licence-ouverte-open-licence/)).
  Mention : « Pôle Marennes Oléron (SIT), étiquettes passages piétons, décembre 2026 ».
- Images de référence : BD ORTHO © IGN 2024, [Licence Ouverte 2.0](https://www.etalab.gouv.fr/licence-ouverte-open-licence/) ;
  ortho d'Oléron du 14/09/2026 (10 cm), propriété de la Communauté de communes de l'île d'Oléron, prises de vue L'Europe Vue du Ciel, [Licence Ouverte 2.0](https://carto.marennes-oleron.com/geonetwork/srv/fre/catalog.search#/metadata/a3408fa7-c7d3-11f1-ad3b-47999d2f0eef).
- Aucune donnée [OpenStreetMap](https://www.openstreetmap.org/copyright) (ODbL) n'est publiée ici :
  la chaîne la télécharge à la volée pour comparer.

### Citer

Pôle Marennes Oléron, service SIT. *Passages piétons sur orthophoto (YOLO)*, décembre 2026.
Voir [CITATION.cff](CITATION.cff).

## Lexique

| Mot | Sens |
|---|---|
| Orthophoto (ortho) | Photo aérienne redressée pour se superposer exactement à une carte. |
| Résolution (10 cm, 20 cm) | Taille au sol d'un pixel. À 10 cm, une bande de passage piéton (50 cm) fait 5 pixels de large. |
| Vision par ordinateur | Programmes qui analysent des images. |
| Modèle | Programme qui a appris une tâche à partir d'exemples. Ici, un fichier `.pt` ou `.onnx` d'environ 20 à 40 Mo. |
| [YOLO](https://docs.ultralytics.com/models/yolo11/) | Famille de modèles rapides qui trouvent des objets dans une image. Nous utilisons YOLO11s (« s » = petite taille). |
| Détection | Trouver un objet et l'entourer d'une boîte (rectangle droit). |
| Segmentation | Dessiner le contour exact de l'objet, pixel par pixel. Ici, le modèle « dessin ». |
| Vignette | Petit carré d'image donné au modèle (ici 224 × 224 pixels, agrandi à 448). |
| Confiance | Note de 0 à 1 que le modèle donne à chaque boîte : sa certitude d'avoir vu un passage. |
| Seuil | Confiance minimale pour garder une boîte. Plus bas : on rate moins de passages mais on a plus de faux. |
| Faux positif (`faux`) | Boîte posée sur autre chose qu'un passage. |
| Étiquette | Exemple contrôlé à la main (boîte ou rectangle) qui sert à entraîner ou à évaluer un modèle. |
| Entraînement | Phase où le modèle apprend à partir des étiquettes. Se fait une fois ; ensuite, on ne fait que l'utiliser. |
| Époque | Un passage complet sur tous les exemples pendant l'entraînement. Nos modèles en ont fait 100. |
| Précision | Part des boîtes trouvées qui sont de vrais passages. 0,9 = 9 boîtes sur 10 sont justes. |
| Rappel | Part des vrais passages que le modèle a trouvés. 0,9 = 1 passage sur 10 est raté. |
| mAP50, mAP50-95 | Notes globales de 0 à 1 qui combinent précision et rappel à tous les seuils. Le mAP50-95 exige en plus des boîtes très bien placées. Plus c'est haut, mieux c'est. |
| Validation interne | Scores calculés pendant l'entraînement, sur des exemples mis de côté. Utile pour comparer des modèles entre eux ; les scores « sur le terrain » des fiches sont plus parlants. |
| GPU, CUDA | La carte graphique et la technologie NVIDIA qui lui fait faire les calculs. Beaucoup plus rapide que le processeur pour ces modèles. |
| WSL | Linux intégré à Windows, où tourne le calcul. |
| `.pt` / `.onnx` | Deux formats du même modèle : `.pt` pour la chaîne (PyTorch), `.onnx` pour QGIS avec Deepness. |

## Sources

1. Contrôle visuel du sud d'Oléron (Dolus, Le Château, Saint-Trojan, Le Grand-Village), 11/12/2026 :
   lot `yolo_20261211_134938` de `donnees/etiquettes_detection.gpkg` et rectangles du même secteur.
2. Contrôle visuel de Saint-Pierre-d'Oléron, 10/12/2026 (bilan de l'étape `Bilan`, notes de projet).
3. Contrôles visuels du bassin de Marennes, 16-17/12/2026 : lots `yolo_20261216_*` de
   `donnees/etiquettes_detection.gpkg` ; dessin : rectangles du bassin dans `donnees/passages_dessines.gpkg`.
4. Comptage des fichiers de `donnees/` (script de préparation du 17/12/2026).
5. [`args.yaml`](modeles/passages-detection-10cm-v1/args.yaml) de chaque entraînement (`batch`, `imgsz`, `amp`, `cache`) et appel d'entraînement dans `yolo_passages.py`.
6. Mesure du service, notée dans son mode d'emploi interne (décembre 2026).
7. Colonne `time` de la dernière ligne de `results.csv` de chaque modèle.
8. [docs/MODE_EMPLOI_ORTHO_IGN.md](docs/MODE_EMPLOI_ORTHO_IGN.md) (essai du 14/12/2026).
9. Taille du fichier `ortho_oleron_ign2024_10cm.tif` produit le 16/12/2026 (373 Mo).
10. Taille des fichiers de poids des 3 modèles (17/12/2026).
11. Fiche système du poste de calcul du service (17/12/2026).
12. Essai de `voirie_bdtopo.py` sur le département 17, 17/12/2026 (flux WFS de la Géoplateforme, couche [`BDTOPO_V3:troncon_de_route`](https://data.geopf.fr/wfs/ows?SERVICE=WFS&REQUEST=DescribeFeatureType&TYPENAMES=BDTOPO_V3:troncon_de_route)).
