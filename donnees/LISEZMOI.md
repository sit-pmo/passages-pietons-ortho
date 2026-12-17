# Étiquettes des passages piétons

Une étiquette est un exemple vérifié à la main : « ici, il y a un passage » ou « ici, ce n'est pas un passage ».
Ces fichiers servent à **réentraîner** un modèle (lui apprendre sur de nouveaux exemples) ou à **mesurer** sa qualité.
Pour simplement trouver les passages d'une commune, vous n'en avez pas besoin : voir le [README](../README.md).

Deux GeoPackage en Lambert 93 (EPSG:2154), sous [Licence Ouverte 2.0](../LICENCE_DONNEES.md).
Mention : « Pôle Marennes Oléron (SIT), étiquettes passages piétons, décembre 2026 ».

Toutes les géométries ont été regardées à l'œil sur l'ortho par un agent du service.
Aucune donnée personnelle. Aucune donnée OpenStreetMap (les couches et champs issus d'OSM ont été retirés).

## etiquettes_detection.gpkg, couche `detections`

Boîtes trouvées par les modèles, puis classées à la main. 2 285 boîtes [1].

| Champ | Contenu |
|---|---|
| `id` | numéro |
| `code_insee`, `commune` | commune qui contient le centre de la boîte ([BD TOPO](https://geoservices.ign.fr/bdtopo), 2026) |
| `controle` | `passage` (1 611), `faux` (567) ou `passage découpé` (107 : vrai passage mal cadré, à écarter) |
| `confiance` | confiance du modèle (0 à 1). Pour les lots `comparaison_*` : la plus forte des deux |
| `ortho_controle` | ortho sur laquelle le contrôle a été fait |
| `modele_detection` | modèle qui a produit la boîte (les premiers lots viennent de modèles d'essai) |
| `entraine_dans` | modèles entraînés avec cette boîte (`aucun` = jamais vue : boîte de test) |
| `lot` | fichier de contrôle d'origine (un lot = une commune ou un secteur, un jour) |

Répartition [1] :

| Ortho | passage | faux | passage découpé |
|---|---|---|---|
| Oléron 2026, 10 cm (8 communes) | 1 329 | 490 | 107 |
| BD ORTHO IGN 2024, 20 cm (6 communes du bassin de Marennes) | 282 | 77 | 0 |

## passages_dessines.gpkg, couche `rectangles`

Un rectangle par passage, calé à la main sur les bandes peintes. 1 440 passages [1].

| Champ | Contenu |
|---|---|
| `id` | numéro |
| `code_insee`, `commune` | commune du centre du rectangle |
| `methode_dessin` | dessin d'origine avant correction : `yoloseg` (1 277), `sam` (77), `boite` (54), `bandes` (9), `ajout manuel` (23 passages ratés par la détection) |
| `largeur_m`, `longueur_m` | côtés du rectangle orienté minimal, recalculés sur la géométrie finale (médianes 3,41 m et 5,85 m) |
| `ortho_controle` | ortho de référence |
| `entraine_dans` | `passages-dessin-10cm-v1 (hypothèse)` pour les 4 communes qui ont servi au dessin, sinon `aucun` |

## Réutiliser pour entraîner

Les noms de couches et de champs suivent la chaîne : les fichiers se donnent tels quels à l'étape `Exporter`.

```powershell
# Détection : boîtes contrôlées (filtrer avant dans QGIS pour garder une commune de test hors du jeu)
.\lancer_yolo.ps1 -Etape Exporter -Ortho "mon_ortho_10cm.tif" -Controles "donnees\etiquettes_detection.gpkg"
# Dessin : rectangles + faux
.\lancer_yolo.ps1 -Etape Exporter -Seg -Ortho "mon_ortho_10cm.tif" -Controles "donnees\etiquettes_detection.gpkg" -Polygones "donnees\passages_dessines.gpkg"
```

Il faut l'image sous les étiquettes : voir [docs/IMAGES.md](../docs/IMAGES.md).
Une boîte contrôlée sur une ortho reste valable sur l'autre si les deux concordent (vérifié pour Oléron 2026 et IGN 2024).

## Sources

1. Comptage des deux fichiers après préparation (17/12/2026). Préparation : fusion des 11 fichiers de contrôle
   et des 6 fichiers de rectangles corrigés du service, retrait des `faux` dans les rectangles, des couches OSM,
   des couches techniques et des chemins de fichiers.
