# Fiche modèle : passages-detection-ign20cm-v1 (détection, BD ORTHO IGN 20 cm)

| | |
|---|---|
| À utiliser pour | Trouver les passages sur la **BD ORTHO IGN 20 cm** téléchargée par `lancer_ortho_ign.ps1` (cas A du README). |
| Rôle | Trouver les passages piétons peints sur la [BD ORTHO](https://geoservices.ign.fr/bdortho) de l'IGN à 20 cm |
| Architecture | [YOLO11s](https://docs.ultralytics.com/models/yolo11/) détection, 1 classe `passage_pieton` |
| Fichiers (version publiée) | `passages-detection-ign20cm-v1.pt`, `passages-detection-ign20cm-v1.onnx` |
| Image attendue | ortho IGN 20 cm **agrandie à 10 cm** (cubique) par `lancer_ortho_ign.ps1` |
| Seuil conseillé | **0,35** ; 0,5 en commune rurale |
| Licence | [AGPL-3.0](../LICENSE) |
| Date | 16/12/2026 |

## Entraînement

Cette partie sert à ceux qui veulent comprendre ou refaire l'entraînement. Pour utiliser le modèle, passer directement aux scores.

- Départ : `yolo11s.pt`, 100 époques, images de 448 px, mêmes réglages que `passages-detection-10cm-v1` [1].
  Le modèle progressait encore à la dernière époque [2] : 200 époques gagneraient sans doute un peu.
- Jeu : jeu polonais [osm-yolo-crossings](https://github.com/Zaczero/osm-yolo-crossings)
  + **tous les contrôles d'Oléron** (5 lots, 1 329 `passage`, 490 `faux`, 107 `passage découpé` écartés) [3].
- Les vignettes sont découpées dans la **BD ORTHO IGN 2024** d'Oléron (agrandie à 10 cm), pas dans l'ortho 10 cm.
  Les deux orthos concordent : décalage médian de 0,1 m mesuré sur 30 contrôles [4].

## Scores

Comment lire ces chiffres : la **précision** est la part des boîtes trouvées qui sont de vrais passages, le **rappel** la part des vrais passages trouvés, le **mAP** une note globale de 0 à 1 (voir le [Lexique](../README.md#lexique)). Les scores « sur le terrain » sont les plus parlants : ils comptent ce qu'une personne a vérifié à l'œil sur des communes que le modèle n'avait jamais vues.

Validation interne, meilleure époque (100) [2] : précision 0,813, rappel 0,740, mAP50 0,806, mAP50-95 0,524.
Images plus floues : ces scores ne se comparent pas à ceux d'`passages-detection-10cm-v1`.

Sur le bassin de Marennes (aucune commune vue à l'entraînement), seuil 0,35, tout contrôlé à l'œil [5] :

| Commune | Justes / détections |
|---|---|
| Marennes-Hiers-Brouage | 123 / 136 (90 %) |
| Bourcefranc-le-Chapus | 68 / 73 (93 %) |
| Saint-Just-Luzac | 47 / 54 (87 %) |
| Nieulle-sur-Seudre | 20 / 27 (74 %) |
| Le Gua | 18 / 50 (36 %) |
| Saint-Sornin | 6 / 19 (32 %) |
| **Total** | **282 / 359 (79 %)** ; 226 / 245 (92 %) au-dessus de 0,5 ; 49 / 49 au-dessus de 0,75 |

Ces totaux comptent par fichier de commune (lot) ; le champ `commune` de `donnees/` est calculé par
position, d'où de petits écarts entre communes voisines.

## Limites

- Communes rurales : beaucoup de faux à faible confiance. Regarder de près tout ce qui est sous 0,5.
- 20 cm reste grossier : petits passages, passages usés ou à l'ombre souvent ratés.
- Dans QGIS avec Deepness : le modèle lit à 5 cm par pixel (métadonnée de l'ONNX), comme `passages-detection-10cm-v1`.
- Piste : un `passages-detection-ign20cm-v2` réentraîné avec les contrôles du bassin de Marennes (282 passages, 77 faux).

## Sources

1. [`args.yaml`](passages-detection-ign20cm-v1/args.yaml).
2. [`results.csv`](passages-detection-ign20cm-v1/results.csv), époque 100.
3. Lots d'Oléron de `donnees/etiquettes_detection.gpkg` (champ `entraine_dans` contient `passages-detection-ign20cm-v1`).
4. Mesure du 16/12/2026 par corrélation de phase entre l'ortho d'Oléron 2026 et l'IGN 2024 (script non conservé).
5. Lots `yolo_20261216_*` de `donnees/etiquettes_detection.gpkg` (contrôles des 16-17/12/2026).
