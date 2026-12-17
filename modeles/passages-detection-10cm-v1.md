# Fiche modèle : passages-detection-10cm-v1 (détection, ortho 10 cm)

| | |
|---|---|
| À utiliser pour | Trouver les passages sur **votre propre ortho à 10 cm** (cas B du README). |
| Rôle | Trouver les passages piétons peints (une boîte par passage) |
| Architecture | [YOLO11s](https://docs.ultralytics.com/models/yolo11/) détection, 1 classe `passage_pieton` |
| Fichiers (version publiée) | `passages-detection-10cm-v1.pt` (chaîne YOLO), `passages-detection-10cm-v1.onnx` (QGIS, [Deepness](https://plugins.qgis.org/plugins/deepness/)) |
| Image attendue | ortho RVB à **10 cm**, Lambert 93 |
| Seuil conseillé | **0,35** |
| Licence | [AGPL-3.0](../LICENSE) |
| Date | 10/12/2026 |

## Entraînement

Cette partie sert à ceux qui veulent comprendre ou refaire l'entraînement. Pour utiliser le modèle, passer directement aux scores.

- Départ : `yolo11s.pt` (modèle généraliste d'Ultralytics, déjà entraîné sur des photos courantes), pas d'affinage d'un modèle précédent [1].
- 100 époques, images de 448 px, lot de 32, graine 42, rotations jusqu'à 180°, retournements [1].
  Les vignettes sont de 224 px à 10 cm, agrandies 2 fois (soit 5 cm par pixel vu par le modèle).
- Jeu :
  - jeu [osm-yolo-crossings](https://github.com/Zaczero/osm-yolo-crossings) (AGPL-3.0) :
    1 142 vignettes aériennes d'environ 11 cm, 1 363 passages [2] ;
  - contrôles de Saint-Denis-d'Oléron et de Saint-Georges-d'Oléron sur l'ortho d'Oléron 2026 :
    lots `yolo_20261209_180518` et `comparaison_20261210_114125` de
    [`donnees/etiquettes_detection.gpkg`](../donnees/) [3].
  - `passage` = exemple positif ; `faux` = vignette « pas un passage » (dos d'âne, marquages) ;
    `passage découpé` = vignettes écartées.
- Matériel : une carte NVIDIA RTX 5060 Ti.

## Scores

Comment lire ces chiffres : la **précision** est la part des boîtes trouvées qui sont de vrais passages, le **rappel** la part des vrais passages trouvés, le **mAP** une note globale de 0 à 1 (voir le [Lexique](../README.md#lexique)). Les scores « sur le terrain » sont les plus parlants : ils comptent ce qu'une personne a vérifié à l'œil sur des communes que le modèle n'avait jamais vues.

Validation interne, meilleure époque (98 sur 100), jeu mêlé osm-yolo-crossings et Oléron [4] :
précision 0,905, rappel 0,872, mAP50 0,935, mAP50-95 0,718.

Sur des communes **non vues** à l'entraînement, toutes les détections contrôlées à l'œil :

| Commune | Seuil | Justes / détections | Source |
|---|---|---|---|
| La Brée-les-Bains | 0,25 | 107 / 114 (94 %) | [5] |
| Saint-Pierre-d'Oléron | 0,35 | 340 / 358 (95 %) | [5] |
| Sud d'Oléron (Dolus, Le Château, Saint-Trojan, Le Grand-Village) | 0,35 | 546 / 573 (95 %) ; 384 / 384 au-dessus de 0,75 | [6] |

Rappel : dans le sud, 15 passages ratés ont été ajoutés à la main, soit un rappel d'environ 97 % au mieux [6].

## Limites

- Sur l'ortho IGN 20 cm agrandie, beaucoup de faux : 305 détections sur Marennes contre 136 avec `passages-detection-ign20cm-v1`,
  pour le même nombre de passages OSM retrouvés (64 contre 65 sur 84) [7]. Utiliser `passages-detection-ign20cm-v1` pour l'IGN.
- Faux fréquents : dos d'âne, marquages de parking, bandes d'arrêt.
- Testé sur un seul territoire et une seule date d'ortho.

## Sources

1. [`args.yaml`](passages-detection-10cm-v1/args.yaml) de l'entraînement.
2. Comptage du dépôt osm-yolo-crossings, partie `dataset/YOLO` (étape `OsmYolo` de la chaîne).
3. Commande d'export notée dans [docs/MODE_EMPLOI_YOLO.md](../docs/MODE_EMPLOI_YOLO.md) (modèle C).
4. [`results.csv`](passages-detection-10cm-v1/results.csv), époque 98 (meilleure « fitness » Ultralytics).
5. Notes de projet du 10-11/12/2026 (bilans de contrôle de La Brée et de Saint-Pierre).
6. Lot `yolo_20261211_134938` de `donnees/etiquettes_detection.gpkg` (contrôle du 11/12/2026).
7. Contrôle de Marennes-Hiers-Brouage, 16/12/2026, lot `yolo_20261216_101447_17219`.
