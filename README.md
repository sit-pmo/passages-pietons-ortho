# Passages piétons sur orthophoto (YOLO)

Détection et dessin des passages piétons peints, à partir d'une orthophoto aérienne.
Chaîne mise au point en décembre 2026 sur les 14 communes de Marennes-Oléron (Charente-Maritime) :
8 communes d'Oléron sur une ortho à 10 cm, 6 communes du bassin de Marennes sur la
[BD ORTHO de l'IGN](https://geoservices.ign.fr/bdortho) à 20 cm.

Ce dépôt contient :

- les **scripts** de la chaîne (détection, dessin, entraînement, zones de stationnement 5 m) ;
- les **étiquettes** contrôlées à la main (boîtes et rectangles), dans `donnees/` ;
- les **fiches des 3 modèles**, dans `modeles/`. Les poids (`.pt`, `.onnx`) sont joints à la
  [version publiée](../../releases), pas au dépôt.

Les images ne sont pas fournies : voir [docs/IMAGES.md](docs/IMAGES.md) pour les reconstituer.

## Résultats en bref

| Territoire | Ortho | Modèle | Détections justes (seuil 0,35) | Source |
|---|---|---|---|---|
| Sud d'Oléron (4 communes) | Oléron 14/09/2026, 10 cm | `passages-detection-10cm-v1` | 546 / 573 (95 %) | [1] |
| Saint-Pierre-d'Oléron | Oléron 14/09/2026, 10 cm | `passages-detection-10cm-v1` | 340 / 358 (95 %) | [2] |
| Bassin de Marennes (6 communes) | IGN 2024, 20 cm | `passages-detection-ign20cm-v1` | 282 / 359 (79 %) ; 226 / 245 (92 %) au-dessus de 0,5 | [3] |

Dessin avec `passages-dessin-10cm-v1` : 430 rectangles sur 436 gardés tels quels au contrôle dans le sud d'Oléron [1],
250 sur 253 sur le bassin de Marennes [3].

Les communes testées n'ont pas servi à l'entraînement du modèle utilisé. Le détail est dans les fiches.

## Les modèles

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

## Les données

| Fichier | Couche | Contenu | Source |
|---|---|---|---|
| `donnees/etiquettes_detection.gpkg` | `detections` | 2 285 boîtes contrôlées : 1 611 `passage`, 567 `faux`, 107 `passage découpé` | [4] |
| `donnees/passages_dessines.gpkg` | `rectangles` | 1 440 passages, un rectangle corrigé à la main par passage | [4] |

Lambert 93 (EPSG:2154). Dictionnaire des champs : [donnees/LISEZMOI.md](donnees/LISEZMOI.md).
Les noms de couches suivent ceux de la chaîne : les fichiers se donnent tels quels à l'étape `Exporter`.

## Prérequis matériel

Ce qui a servi, mesuré sur un seul poste [11] : carte NVIDIA RTX 5060 Ti (16 Go de mémoire vidéo), processeur Intel Core i5-14500,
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

## Installer et lancer

Postes Windows : tout se lance dans PowerShell, le calcul tourne dans
[WSL](https://learn.microsoft.com/fr-fr/windows/wsl/) (Ubuntu) avec un GPU NVIDIA.
Prérequis dans WSL : un environnement Python `~/venv-passages` avec
[GeoPandas](https://geopandas.org/) et [rasterio](https://rasterio.readthedocs.io/).

### Avec votre propre ortho à 10 cm

```powershell
# Une fois : ajoute ultralytics, onnx et onnxruntime
.\lancer_yolo.ps1 -Etape Installer

# 1. Trouver les passages le long de la voirie (export GeoPackage des tronçons)
.\lancer_yolo.ps1 -Etape Detecter -Modele "modeles\passages-detection-10cm-v1.pt" -Ortho "mon_ortho_10cm.tif" -Voirie "voirie.gpkg" -Seuil 0.35

# 2. Contrôler dans QGIS : champ texte "controle" = passage / faux / passage découpé

# 3. Dessiner les passages contrôlés
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\detections\yolo_....gpkg" -ModeleSeg "modeles\passages-dessin-10cm-v1.pt" -Ortho "mon_ortho_10cm.tif"
```

### Avec l'ortho IGN 20 cm (flux de l'IGN)

Après l'étape `Installer` ci-dessus. Pas besoin d'ortho ni de voirie : `lancer_ortho_ign.ps1` lit la voirie de la [BD TOPO](https://geoservices.ign.fr/bdtopo)
et la [BD ORTHO](https://geoservices.ign.fr/bdortho) sur les flux de la [Géoplateforme](https://data.geopf.fr/wms-r/wms),
le long des routes, puis agrandit l'image à 10 cm. Exemple avec Marennes-Hiers-Brouage (code INSEE 17219) :

```powershell
# 0. Ortho IGN agrandie à 10 cm + voirie de la commune (relancer la même commande si coupure)
.\lancer_ortho_ign.ps1 -Commune 17219

# 1. Trouver les passages : modèle IGN, et les deux fichiers produits à l'étape 0
.\lancer_yolo.ps1 -Etape Detecter -Modele "modeles\passages-detection-ign20cm-v1.pt" -Ortho "sorties_ign\ortho_17219_10cm.tif" -Voirie "sorties_ign\voirie_17219.gpkg" -Seuil 0.35

# 2. Contrôler dans QGIS (champ controle), comme plus haut

# 3. Dessiner : même modèle de dessin, sur l'ortho IGN agrandie
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\detections\yolo_....gpkg" -ModeleSeg "modeles\passages-dessin-10cm-v1.pt" -Ortho "sorties_ign\ortho_17219_10cm.tif"
```

Options utiles : `-Estimer` (compte les requêtes sans rien télécharger), `-Voirie "ma_voirie.gpkg"` (votre propre voirie),
`-Emprise "xmin,ymin,xmax,ymax"` (essai sur un quartier, en Lambert 93). Détail : [docs/MODE_EMPLOI_ORTHO_IGN.md](docs/MODE_EMPLOI_ORTHO_IGN.md).
En commune rurale, regarder de près les détections sous 0,5 (voir la fiche du modèle).
La couche par défaut est la BD ORTHO 2024 (`ORTHOIMAGERY.ORTHOPHOTOS2024`), qui ne couvre que les départements
photographiés en 2024. Ailleurs, choisir une autre couche avec `-Couche`, par exemple `HR.ORTHOIMAGERY.ORTHOPHOTOS`
(dernière ortho disponible). Le modèle n'a été testé que sur la BD ORTHO 2024 de Charente-Maritime.

Zones de stationnement interdit 5 m en amont des passages
(article L. 118-5-1 du [code de la voirie routière](https://www.legifrance.gouv.fr/codes/texte_lc/LEGITEXT000006070667), issu de la [loi d'orientation des mobilités du 24 décembre 2019](https://www.vie-publique.fr/loi/20809-loi-du-24-decembre-2019-dorientation-des-mobilites-lom)) :
`lancer_zones_5m.ps1`.

Détail de chaque étape, y compris le réentraînement : [docs/MODE_EMPLOI_YOLO.md](docs/MODE_EMPLOI_YOLO.md).

| Fichier | Rôle |
|---|---|
| `yolo_passages.py` | chaîne YOLO : préparer, exporter, entraîner, détecter, comparer, dessiner |
| `detect_passages_langsam.py` | fonctions communes (zone, tuiles, OSM), importées par `yolo_passages.py` |
| `ortho_ign.py` | ortho IGN 20 cm en flux vers un GeoTIFF à 10 cm |
| `zones_amont_5m.py` | zones de 5 m en amont des passages |
| `lancer_*.ps1` | lanceurs PowerShell (WSL) |

Les scripts restent à la racine : les lanceurs créent `sorties_yolo\` à côté d'eux.

## Limites

- Testé sur un seul territoire (littoral charentais), en été et sans neige. Les autres régions,
  saisons et peintures (passages colorés, résine) ne sont pas testés.
- Communes rurales : beaucoup de faux à faible confiance avec `passages-detection-ign20cm-v1` (Le Gua 18 / 50, Saint-Sornin 6 / 19) [3].
  Contrôler de près les détections sous 0,5.
- Le rappel n'est pas mesuré de façon complète : seuls les passages ratés repérés au contrôle ont été ajoutés
  (15 dans le sud d'Oléron, rappel d'environ 97 % au mieux) [1].
- Un passage sous un arbre ou une voiture n'est pas vu sur l'image.
- Les résultats ne remplacent pas un relevé terrain.

## Licences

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

## Citer

Pôle Marennes Oléron, service SIT. *Passages piétons sur orthophoto (YOLO)*, décembre 2026.
Voir [CITATION.cff](CITATION.cff).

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
