> Document de travail du service (décembre 2026), gardé tel quel. Les modèles y portent leurs noms de travail : `oleron_c` = `passages-detection-10cm-v1`, `ign20_c` = `passages-detection-ign20cm-v1`, `oleron_seg4` = `passages-dessin-10cm-v1`.

# Passages piétons sur l'ortho IGN 20 cm (mode d'emploi v5)

But : lancer la détection YOLO (modèles d'Oléron) sur le bassin de Marennes, avec la BD ORTHO
20 cm de l'IGN lue sur le flux de la Géoplateforme. Marennes-Hiers-Brouage d'abord.

## Principe

On présente l'ortho 20 cm comme du 10 cm (agrandie 2 fois), puis on détecte avec le modèle **`ign20_c`**,
entraîné sur les contrôles d'Oléron découpés dans l'ortho IGN 2024 (voir `modeles\LISEZMOI.md`).
Le dessin des rectangles se fait avec `oleron_seg4`, sans changement.

1. `ortho_ign.py` demande au flux WMS de l'IGN les blocs de 204,8 m qui touchent la voirie
   (tampon de 40 m autour des axes), à 20 cm.
2. Chaque bloc est agrandi 2 fois (cubique) et écrit dans un GeoTIFF à 10 cm. Le fichier est « creux » :
   hors voirie, rien n'est stocké (noir).
3. Ce GeoTIFF se donne à `lancer_yolo.ps1` (option `-Ortho`), comme l'ortho d'Oléron.
   **Aucun changement dans `yolo_passages.py`** : la version déjà sur le poste sert telle quelle.

## Fichiers

À copier dans le dossier du projet, à côté de `lancer_yolo.ps1` et `yolo_passages.py` :

- `ortho_ign.py` : téléchargement et passage à 10 cm.
- `lancer_ortho_ign.ps1` : lanceur PowerShell (calcul dans WSL, même environnement `~/venv-passages`).

Résultats dans `sorties_ign\` : `ortho_17219_10cm.tif` (+ `.suivi.json` pour la reprise)
et `voirie_17219.gpkg` (la voirie utilisée, à donner à l'étape Detecter).

## Étape 1 : préparer l'ortho de Marennes

```powershell
# Compter les requêtes et la taille, sans rien télécharger (quelques secondes)
.\lancer_ortho_ign.ps1 -Estimer

# Avec la voirie préparée dans QGIS (recommandé)
.\lancer_ortho_ign.ps1 -Voirie "voirie_marennes.gpkg"

# Sans voirie préparée : BD TOPO lue sur le flux WFS de l'IGN, routes revêtues seulement
.\lancer_ortho_ign.ps1

# Avec la BD TOPO locale (sous-dossier) : elle est découpée sur la commune
.\lancer_ortho_ign.ps1 -Voirie "bdtopo\TRONCON_DE_ROUTE.shp" -Natures "Route à 1 chaussée,Route à 2 chaussées,Rond-point"
```

Coupure (réseau, Ctrl+C) : relancer **la même commande**. Les blocs déjà faits ne sont pas redemandés.
Les blocs en échec sont signalés et refaits au lancement suivant.

Options utiles : `-Commune 17058` (autre commune, code INSEE), `-Tampon 40` (m),
`-Compression deflate` (sans perte, ~5 fois plus gros), `-Emprise "xmin,ymin,xmax,ymax"` (test sur un quartier).

## Étape 2 : détecter

La commande exacte s'affiche en fin d'étape 1. Pour Marennes :

```powershell
.\lancer_yolo.ps1 -Etape Detecter -Modele "modeles\ign20_c\weights\best.pt" -Seuil 0.35 -Ortho "sorties_ign\ortho_17219_10cm.tif" -Voirie "sorties_ign\voirie_17219.gpkg"
```

Conseil : faire d'abord un essai sur un carré (`-Centre "x,y" -Rayon 150`) en centre-ville, et
regarder les détections dans QGIS avant de lancer toute la commune.

## Étape 3 : contours (après contrôle dans QGIS)

```powershell
.\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\detections\yolo_AAAAMMJJ_HHMMSS.gpkg" -ModeleSeg "modeles\oleron_seg4\weights\best.pt" -Ortho "sorties_ign\ortho_17219_10cm.tif"
```

## Résultats sur la CCBM (16-17/12/2026)

- Avec `oleron_c` (modèle d'Oléron) sur Marennes : 305 détections, beaucoup de faux positifs.
- Avec `ign20_c` : 136 détections sur Marennes, 123 justes (90 %), même rappel OSM (65 passages OSM sur 84 contre 64).
- Sur les 6 communes : 282 justes sur 359 (79 %) ; 92 % au-dessus de 0,5 ; communes rurales plus faibles (Le Gua 36 %, Saint-Sornin 32 %).
- Dessin `oleron_seg4` : 250 rectangles sur 253 gardés tels quels. Résultats dans `resultats_ccbm\passages\`.

## Ce qui est vérifié, ce qui ne l'est pas (14/12/2026)

Vérifié ici (cloud, sans GPU) :

- Flux WMS `https://data.geopf.fr/wms-r/wms`, couche `ORTHOIMAGERY.ORTHOPHOTOS2024`, en EPSG:2154 :
  répond sur Marennes, image en couleurs naturelles. Même image que la couche « dernière ortho »
  `HR.ORTHOIMAGERY.ORTHOPHOTOS` (fichiers identiques sur l'échantillon testé).
- GeoTIFF produit : 10 cm, EPSG:2154, aperçus ; lu par `lister_tuiles` / `lire_tuile` de la chaîne
  (1 915 tuiles de 224 px sur un carré de 900 m, aucune vide).
- Commune entière de Marennes-Hiers-Brouage, voirie BD TOPO du flux (1 468 tronçons, 159,3 km d'axes,
  tampon 40 m = 9,7 km²) : 672 requêtes, 0 échec, **14,7 min, fichier de 0,35 Go** (JPEG qualité 92).
  La détection (tampon 8 m, recouvrement 25 %) aura 21 503 tuiles de 224 px ; 2 000 tirées au hasard : aucune vide.
  Durée mesurée depuis le cloud : sur le poste, elle dépendra du réseau.
- Reprise après Ctrl+C : résultat identique à un lancement d'un seul tenant.
- Lanceur PowerShell : syntaxe vérifiée (PowerShell 7), arguments testés avec un faux `wsl`.
  **Pas testé sous Windows PowerShell 5.1 ni dans le vrai WSL.**

Pas vérifié :

- **La qualité de détection sur du 20 cm agrandi.** Les passages restent visibles, mais l'image est
  plus floue que l'ortho d'Oléron. Les petits passages ou à moitié à l'ombre risquent d'être ratés.
- Le flux IGN rééchantillonne peut-être à la volée (on demande pile 20 cm en Lambert 93 pour l'éviter,
  sans pouvoir le confirmer).

## Sources

1. Flux WMS-Raster Géoplateforme, GetCapabilities : https://data.geopf.fr/wms-r/wms?SERVICE=WMS&REQUEST=GetCapabilities (taille max 5010 px).
2. Fiche de l'API WMS-Raster (limite 40 requêtes/s par adresse IP) : https://www.data.gouv.fr/dataservices/api-geoplateforme-diffusion-dimages-wms-raster/
3. Dates de prise de vue IGN (Charente-Maritime : 2024, 20 cm) : https://data.geopf.fr/annexes/ressources/fiches/photographies-aeriennes-RVB/geoportail_dates_des_prises_de_vues_aeriennes-RVB.pdf
4. BD TOPO par flux WFS (`BDTOPO_V3:troncon_de_route`, `BDTOPO_V3:commune`) : https://data.geopf.fr/wfs/ows
5. Licence des données IGN : Licence Ouverte Etalab 2.0 (mention « IGN, BD ORTHO 2024 »).
