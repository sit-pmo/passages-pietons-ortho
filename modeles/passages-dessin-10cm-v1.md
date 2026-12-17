# Fiche modèle : passages-dessin-10cm-v1 (dessin des passages)

| | |
|---|---|
| À utiliser pour | **Dessiner** les passages après le contrôle dans QGIS, quelle que soit l'ortho (10 cm, ou IGN agrandie à 10 cm). |
| Rôle | Dessiner chaque passage trouvé (masque, puis rectangle orienté) |
| Architecture | [YOLO11s-seg](https://docs.ultralytics.com/tasks/segment/), 1 classe `passage_pieton` |
| Fichier (version publiée) | `passages-dessin-10cm-v1.pt` (pas d'ONNX : sert à l'étape `Contours`) |
| Image attendue | 10 cm (ortho 10 cm, ou IGN 20 cm agrandie) |
| Licence | [AGPL-3.0](../LICENSE) |
| Date | 11/12/2026 |

## Entraînement

Cette partie sert à ceux qui veulent comprendre ou refaire l'entraînement. Pour utiliser le modèle, passer directement aux scores.

- Départ : `yolo11s-seg.pt`, 100 époques, images de 448 px [1].
- Jeu : polygones du jeu polonais [osm-yolo-crossings](https://github.com/Zaczero/osm-yolo-crossings)
  + rectangles corrigés à la main de La Brée, Saint-Pierre, Saint-Denis et Saint-Georges
  (691 polygones, 463 faux, 1 034 vignettes d'Oléron) [2].
- **Hypothèse non vérifiée** : les rectangles utilisés sont ceux de ces 4 communes dans
  `donnees/passages_dessines.gpkg` (champ `entraine_dans`). La commande exacte n'a pas été notée.

## Scores

Comment lire ces chiffres : la **précision** est la part des boîtes trouvées qui sont de vrais passages, le **rappel** la part des vrais passages trouvés, le **mAP** une note globale de 0 à 1 (voir le [Lexique](../README.md#lexique)). Les scores « sur le terrain » sont les plus parlants : ils comptent ce qu'une personne a vérifié à l'œil sur des communes que le modèle n'avait jamais vues.

Validation interne, époque 100 (meilleure « fitness » Ultralytics) [3] :
masques : précision 0,947, rappel 0,915, mAP50 0,965, mAP50-95 0,752.

Sur le terrain, part des dessins gardés tels quels au contrôle (rectangle retouché si recouvrement < 98 %) :

| Territoire | Gardés tels quels | Source |
|---|---|---|
| Sud d'Oléron (non vu) | 430 / 436 (99 %) | [2] |
| Bassin de Marennes, IGN agrandie (non vu) | 250 / 253 | [4] |

Pour comparaison, la version précédente (`oleron_seg2`) gardait 85 à 87 % des dessins [2].

## Limites

- Quand le modèle ne dessine rien, la chaîne garde la boîte de détection (`methode = boite`) : à reprendre à la main.
- Largeur médiane des rectangles différente selon les secteurs (3,84 m dans le sud contre 3,19 m à Saint-Pierre),
  non expliquée [2].

## Sources

1. [`args.yaml`](passages-dessin-10cm-v1/args.yaml).
2. Notes de projet du 11/12/2026 (bilan de contrôle du sud d'Oléron).
3. [`results.csv`](passages-dessin-10cm-v1/results.csv).
4. Contrôle du 17/12/2026 sur le bassin de Marennes.
