> Document de travail du service, gardé tel quel. Les modèles y portent leurs noms de travail : `oleron_c` = `passages-detection-10cm-v1`, `ign20_c` = `passages-detection-ign20cm-v1`, `oleron_seg4` = `passages-dessin-10cm-v1`. Les fichiers `etiquettes\...gpkg` cités ici correspondent au champ `lot` de `donnees/etiquettes_detection.gpkg`. Les rectangles de `resultats_oleron\passages\` sont dans `donnees/passages_dessines.gpkg`.

# Passages piétons : chaîne YOLO (mode d'emploi)

Tout se lance depuis PowerShell, dans le dossier du projet, avec `lancer_yolo.ps1`.
Le calcul tourne dans WSL (GPU). Rien n'est écrit en base.

Fichiers nécessaires dans le dossier : `yolo_passages.py`, `detect_passages_langsam.py`
(fonctions communes) et `lancer_yolo.ps1`, plus un export de voirie de la commune.

Pour l'usage courant (nouvelle commune avec les modèles fournis), suivre `README.md`.
Ce document détaille toutes les étapes, y compris celles qui ont servi à fabriquer les modèles
(les noms `osm_yolo_seul`, `oleron_v1`, `oleron_seg`… sont des exemples d'entraînement).
Modèles retenus : `modeles\oleron_c` (détection) et `modeles\oleron_seg4` (dessin).
Détections contrôlées : dans `etiquettes\` ; rectangles corrigés : dans `resultats_oleron\passages\`.

## Étape 0 : installer (une fois)

```powershell
.\lancer_yolo.ps1 -Etape Installer
```

## Étape 1 : premier modèle avec le jeu osm-yolo-crossings seul (sans rien annoter)

Le jeu osm-yolo-crossings (dépôt `zaczero/osm-yolo-crossings`, licence AGPL-3.0) contient 1 142 vignettes
aériennes (~11 cm/px) et 1 363 passages dessinés. On s'en sert pour un premier modèle.

```powershell
.\lancer_yolo.ps1 -Etape OsmYolo
.\lancer_yolo.ps1 -Etape Exporter
.\lancer_yolo.ps1 -Etape Entrainer -Nom osm_yolo_seul
.\lancer_yolo.ps1 -Etape Detecter -Modele "sorties_yolo\entrainements\osm_yolo_seul\weights\best.pt" -Centre "359458.3,6559069.6"
.\lancer_yolo.ps1 -Etape Detecter -Modele "sorties_yolo\entrainements\osm_yolo_seul\weights\best.pt"
```

Résultat : `sorties_yolo\detections\yolo_AAAAMMJJ_HHMMSS.gpkg` (couche `detections`, champ `confiance`).
Si ce modèle trouve déjà la plupart des passages de Saint-Denis, l'annotation peut rester légère.

## Étape 2 : annoter des passages d'Oléron dans QGIS

```powershell
.\lancer_yolo.ps1 -Etape Preparer
```

Cela crée `annotation.gpkg`, à ouvrir dans QGIS sur l'ortho 2026 :

- `osm_points` : les passages OSM, pour se repérer.
- `zones` : carrés de 44,8 m autour des points OSM, triés au hasard (champ `ordre`).
  Les zones `jeu = test` touchent Saint-Denis : ne pas les valider, elles servent au test final.
- `passages` : un carré de 6 m par point OSM, à corriger.

Pour chaque zone, dans l'ordre (`ordre` = 1, 2, 3…) :

1. Zoomer sur la zone.
2. Dans `passages`, recaler chaque carré sur la peinture (outil Modifier les sommets,
   ou supprimer et redessiner un rectangle avec l'outil Rectangle).
   Le rectangle doit couvrir toutes les bandes blanches, sans plus.
3. Supprimer les carrés sans peinture visible. Dessiner les passages qui manquent.
4. **Tous les passages visibles dans la zone doivent être dessinés**, même en bord de zone :
   tout ce qui n'est pas dessiné est appris comme « pas un passage ».
5. Mettre `valide = 1` sur la zone.

Objectif : 100 à 150 passages validés. Ajouter aussi quelques zones à la main sur des pièges
(parkings, marquages au sol, routes sans passage), avec `valide = 1` et `jeu = entrainement`.

## Étape 3 : affiner le modèle sur Oléron

```powershell
.\lancer_yolo.ps1 -Etape Exporter
.\lancer_yolo.ps1 -Etape Entrainer -Nom oleron_v1 -Depart "sorties_yolo\entrainements\osm_yolo_seul\weights\best.pt"
.\lancer_yolo.ps1 -Etape Detecter -Modele "sorties_yolo\entrainements\oleron_v1\weights\best.pt"
```

## Variante : affiner avec des détections contrôlées

Une couche `detections` contrôlée dans QGIS (champ `controle` = `passage`, `faux` ou `passage découpé`)
peut servir directement de jeu d'Oléron : chaque `passage` donne une étiquette, chaque `faux` une vignette
« pas un passage » (dos d'âne, marquages), les `passage découpé` sont écartés.

```powershell
.\lancer_yolo.ps1 -Etape Exporter -Controles "etiquettes\yolo_20261209_180518.gpkg"
.\lancer_yolo.ps1 -Etape Entrainer -Nom oleron_stdenis -Depart "sorties_yolo\entrainements\osm_yolo_seul\weights\best.pt"
```

Plusieurs fichiers contrôlés peuvent être donnés ensemble, séparés par des virgules. Une couche de
comparaison contrôlée (étape Comparer) convient aussi. Exemple, modèle C repartant de zéro avec le jeu
osm-yolo-crossings + Saint-Denis + Saint-Georges :

```powershell
.\lancer_yolo.ps1 -Etape Exporter -Controles "etiquettes\yolo_20261209_180518.gpkg,etiquettes\comparaison_20261210_114125.gpkg"
.\lancer_yolo.ps1 -Etape Entrainer -Nom oleron_c
```

Attention : la commune qui a servi à l'entraînement ne peut plus servir de test. Tester sur une autre commune.

## Comparer deux modèles sur une commune de test

```powershell
.\lancer_yolo.ps1 -Etape Comparer -DetectionsA "sorties_yolo\detections\yolo_<modèle A>.gpkg" -DetectionsB "sorties_yolo\detections\yolo_<modèle B>.gpkg"
```

Crée `sorties_yolo\comparaisons\comparaison_....gpkg` : une entité par objet (les boîtes des deux
modèles qui se recouvrent sont fusionnées), avec `conf_a`, `conf_b` (vide si le modèle ne l'a pas vu),
`vu_par` et un champ `controle` vide. Contrôler une seule fois dans QGIS (`passage`, `faux`,
`passage découpé`, `doute`), enregistrer, puis :

```powershell
.\lancer_yolo.ps1 -Etape Bilan -Comparaison "sorties_yolo\comparaisons\comparaison_....gpkg"
```

Le bilan donne, pour chaque modèle et chaque seuil, la précision et le rappel relatif
(part des vrais passages trouvés par l'un ou l'autre modèle).

## Contours des passages (après contrôle)

Une fois les détections contrôlées dans QGIS (champ `controle` = `passage`, `faux` ou `doute`) :

```powershell
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\detections\yolo_AAAAMMJJ_HHMMSS.gpkg"
```

Résultat : `sorties_yolo\contours\contours_AAAAMMJJ_HHMMSS.gpkg`, deux couches :

- `contours` : pourtour dessiné par SAM (Segment Anything, Meta) à partir de chaque boîte,
  bandes soudées en un seul polygone. Champ `methode` : `sam`, ou `boite` si SAM a échoué
  (on garde alors la boîte).
- `rectangles` : rectangle orienté minimal de chaque contour, avec `largeur_m` et `longueur_m`.
  C'est souvent la forme la plus propre pour un passage.

Options : `-Garder "passage,doute"` pour inclure les doutes, `-Tout` pour ignorer le contrôle.

Fusion : les contours à moins de 1 m l'un de l'autre (boîtes en double, morceaux « passage découpé »)
sont regroupés en un seul polygone, et le rectangle orienté est recalculé (champs `nb_morceaux`, `nums`).
C'est fait automatiquement en fin d'étape Contours. Pour un fichier déjà produit, sans relancer SAM :

```powershell
.\lancer_yolo.ps1 -Etape Fusionner -FichierContours "sorties_yolo\contours\contours_AAAAMMJJ_HHMMSS.gpkg"
```

Bandes : SAM et la boîte prennent aussi l'enrobé autour des bandes, ce qui donne des rectangles
trop grands. Chaque contour est donc remplacé par le rectangle des bandes blanches qu'il touche
(barres parallèles, de même longueur, alignées, au moins 1,3 fois plus claires que l'enrobé voisin ;
les bandes du bord sont ajoutées en suivant le pas régulier). Champ `peinture` : `oui`, ou `non` si les
bandes n'ont pas été trouvées (contour d'origine gardé). Champ `a_verifier = oui` : bandes non trouvées,
ou contour SAM qui déborde nettement du rectangle (souvent une bande du bord à l'ombre ou usée).
Champ `remplissage` des rectangles : part du rectangle couverte par le contour (bas = rectangle douteux).
C'est fait automatiquement dans l'étape Contours (`--sans-peinture` pour ne pas le faire).
Pour un fichier déjà produit, sans relancer SAM (résultat : `<nom>_peinture.gpkg`) :

```powershell
.\lancer_yolo.ps1 -Etape Resserrer -FichierContours "sorties_yolo\contours\contours_AAAAMMJJ_HHMMSS_fusion.gpkg"
```

## Utiliser le modèle dans QGIS (Deepness)

Chaque entraînement écrit aussi `weights\passages_pietons_deepness.onnx`, avec les métadonnées
de Deepness (détecteur YOLO_Ultralytics, 5 cm/px, tuiles de 448 px, seuil 0,3).
Il s'utilise comme les modèles pampa de BIRDIA.

## Contrôle du résultat

Saint-Denis n'a pas servi à l'entraînement : c'est la commune de test.
Comparer `detections` aux passages réels (OSM + contrôle visuel), en notant pour un échantillon
les vrais passages trouvés, les passages ratés et les fausses détections, par classe de confiance.

## Segmentation (YOLO-seg) : dessiner le passage entier

But : un modèle qui dessine directement le passage, bandes à l'ombre ou usées comprises,
à la place de SAM. Il apprend sur les polygones du jeu osm-yolo-crossings et sur les rectangles d'Oléron
corrigés à la main. Les jeux de segmentation sont à part (`jeu_osm_yolo_seg`, `jeu_seg`).

1. Jeu osm-yolo-crossings en polygones (une fois) :

```powershell
.\lancer_yolo.ps1 -Etape OsmYolo -Seg
```

2. Étiquettes d'Oléron : ouvrir dans QGIS un fichier `..._peinture.gpkg` (étape Resserrer), couche
   `rectangles`. Pour chaque `a_verifier = oui` : corriger le rectangle pour qu'il couvre toutes les
   bandes (ombre comprise), puis mettre `a_verifier = non`. Ceux laissés à `oui` sont écartés de
   l'apprentissage, et leurs vignettes aussi.

3. Export et entraînement :

```powershell
.\lancer_yolo.ps1 -Etape Exporter -Seg -Controles "etiquettes\comparaison_20261210_132820.gpkg" -Polygones "resultats_oleron\passages\contours_20261210_163932_fusion_peinture.gpkg"
.\lancer_yolo.ps1 -Etape Entrainer -Seg -Nom oleron_seg
```

`-Controles` sert aux faux (exemples négatifs) et à écarter les passages sans polygone.
Pas d'export Deepness pour ce modèle : il sert à l'étape Contours.

4. Contours avec le modèle (au lieu de SAM) :

```powershell
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\comparaisons\comparaison_AAAAMMJJ_HHMMSS.gpkg" -ModeleSeg "modeles\oleron_seg4\weights\best.pt"
```

Champ `methode = yoloseg`. Tester sur une commune qui n'a pas servi aux étiquettes.
Testé ici sur données factices seulement (10/12/2026).
