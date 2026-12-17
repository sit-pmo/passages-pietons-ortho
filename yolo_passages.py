# -*- coding: utf-8 -*-
"""
Chaîne YOLO pour détecter les passages piétons sur l'ortho (10 cm, EPSG:2154).

Étapes (une sous-commande chacune) :

  osm-yolo   Convertit le jeu osm-yolo-crossings (1 142 vignettes aériennes de 224 px,
             environ 11 cm/px, 1 363 passages en polygones CVAT) au format YOLO.
             Dépôt : https://github.com/zaczero/osm-yolo-crossings (licence AGPL-3.0).
             Ancien nom de la sous-commande, toujours accepté : pologne.

  preparer   Pré-annotation : récupère les passages OSM (highway=crossing) sur l'emprise de l'ortho
             et crée annotation.gpkg à corriger dans QGIS :
               - passages : un carré de 6 m par point OSM, à recaler sur la peinture,
                            à supprimer s'il n'y a pas de peinture, à ajouter s'il en manque ;
               - zones    : carrés de 44,8 m autour des points OSM. Dans une zone validée
                            (valide = 1), TOUS les passages doivent être dessinés.
                            jeu = 'test' pour les zones de la commune de test (exclues de l'entraînement).
               - osm_points : les points OSM, pour se repérer.

  exporter   Découpe les vignettes (224 px = 22,4 m) dans les zones validées, écrit les étiquettes
             YOLO, ajoute le jeu osm-yolo-crossings (option) et écrit data.yaml.

  entrainer  Entraîne un YOLO11 (ultralytics) sur le GPU, puis exporte en ONNX avec les
             métadonnées de Deepness (QGIS).

  detecter   Applique le modèle sur la voirie (tampon), fusionne les doublons et compare à OSM.

  comparer   Fusionne les détections de deux modèles en une couche à contrôler une seule fois.
  bilan      Précision et rappel relatif de chaque modèle par seuil, après ce contrôle.

  contours   Dessine le pourtour de chaque passage avec SAM (Segment Anything) ou un modèle YOLO-seg, guidé par les boîtes
             contrôlées, le réduit à la peinture blanche et en tire le rectangle orienté.
             Repli sur la boîte si SAM échoue.
  resserrer  Réduit après coup les contours d'un fichier existant à la peinture blanche (sans SAM).
  extraits   Diagnostic : petits extraits de l'ortho (GeoTIFF) autour de chaque contour.

Choix d'échelle : les vignettes font 224 px à 10 cm et le modèle travaille en 448 px
(image agrandie 2 fois, soit 5 cm/px). Le jeu osm-yolo-crossings (224 px, ~11 cm/px) est agrandi de
la même façon : les passages ont donc la même taille apparente dans les deux jeux.

Aucune écriture en base. Les fonctions de zone, tuiles et OSM viennent de detect_passages_langsam.py.
"""

import argparse
import json
import random
import shutil
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio import features
from rasterio.windows import Window
from shapely import affinity
from shapely.geometry import box, shape
from shapely.ops import unary_union

from detect_passages_langsam import (CRS_L93, charger_osm, comparer_osm, lire_tuile,
                                     lister_tuiles, preparer_zone)

# Taille des vignettes à 10 cm et taille d'entrée du modèle (x2 = 5 cm/px)
TAILLE_VIGNETTE = 224
TAILLE_MODELE = 448
GRAINE = 42  # graine du hasard : même découpage entraînement / validation à chaque lancement


# ---------------------------------------------------------------------------
# Outils communs
# ---------------------------------------------------------------------------
def ecrire_etiquettes(fichier, boites, largeur, hauteur):
    """Écrit un fichier d'étiquettes YOLO : 'classe cx cy w h' normalisés entre 0 et 1.

    Un fichier vide = image sans passage (exemple négatif, utile contre les faux positifs).
    """
    lignes = []
    for x0, y0, x1, y1 in boites:
        cx, cy = (x0 + x1) / 2 / largeur, (y0 + y1) / 2 / hauteur
        w, h = (x1 - x0) / largeur, (y1 - y0) / hauteur
        if w > 0 and h > 0:
            lignes.append(f"0 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}")
    fichier.write_text("\n".join(lignes) + ("\n" if lignes else ""), encoding="utf-8")


def ecrire_etiquettes_seg(fichier, polygones, largeur, hauteur):
    """Écrit un fichier d'étiquettes YOLO-seg : 'classe x1 y1 x2 y2 ...' (sommets normalisés 0-1).

    polygones : listes de sommets (x, y) en pixels. Un fichier vide = image sans passage.
    """
    lignes = []
    for pts in polygones:
        pts = np.asarray(pts, dtype=float)
        if len(pts) < 3:
            continue
        pts[:, 0] = (pts[:, 0] / largeur).clip(0, 1)
        pts[:, 1] = (pts[:, 1] / hauteur).clip(0, 1)
        lignes.append("0 " + " ".join(f"{x:.6f} {y:.6f}" for x, y in pts))
    fichier.write_text("\n".join(lignes) + ("\n" if lignes else ""), encoding="utf-8")


def pd_concat_geoms(*gdfs):
    """Renvoie la liste des géométries de plusieurs GeoDataFrame, à la suite."""
    return [g for gdf in gdfs for g in gdf.geometry]


def preparer_dossiers(racine):
    """Crée images/train, images/val, labels/train, labels/val (format attendu par ultralytics)."""
    for sous in ("images/train", "images/val", "labels/train", "labels/val"):
        (racine / sous).mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 1. Jeu osm-yolo-crossings
# ---------------------------------------------------------------------------
def cmd_osm_yolo(args):
    """Convertit les annotations CVAT (polygones) du dépôt osm-yolo-crossings en YOLO."""
    depot = Path(args.depot)
    sortie = Path(args.sortie)
    preparer_dossiers(sortie)
    fichiers_xml = sorted((depot / "dataset" / "YOLO").glob("*/annotations.xml"))
    if not fichiers_xml:
        raise SystemExit(f"Aucun annotations.xml dans {depot / 'dataset' / 'YOLO'} : vérifier le chemin du dépôt.")

    rng = random.Random(GRAINE)
    nb_img, nb_pass, nb_neg = 0, 0, 0
    for xml in fichiers_xml:
        lot = xml.parent.name  # CVAT, CVAT_2
        for img in ET.parse(xml).getroot().iter("image"):
            src = xml.parent / img.get("name")
            if not src.exists():
                continue
            w, h = float(img.get("width")), float(img.get("height"))
            boites, polys = [], []
            # Chaque passage est un polygone (souvent un quadrilatère penché) : en détection on garde
            # sa boîte englobante, en segmentation (--seg) le polygone lui-même.
            for poly in img.iter("polygon"):
                if poly.get("label") != "crossing":
                    continue
                pts = np.array([[float(v) for v in p.split(",")] for p in poly.get("points").split(";")])
                polys.append(pts)
                x0, y0 = pts.min(axis=0).clip(0, [w, h])
                x1, y1 = pts.max(axis=0).clip(0, [w, h])
                boites.append((x0, y0, x1, y1))
            jeu = "val" if rng.random() < args.part_validation else "train"
            nom = f"pl_{lot}_{nb_img:05d}"
            shutil.copy(src, sortie / "images" / jeu / f"{nom}.png")
            if args.seg:
                ecrire_etiquettes_seg(sortie / "labels" / jeu / f"{nom}.txt", polys, w, h)
            else:
                ecrire_etiquettes(sortie / "labels" / jeu / f"{nom}.txt", boites, w, h)
            nb_img += 1
            nb_pass += len(boites)
            nb_neg += 0 if boites else 1
    print(f"Jeu osm-yolo-crossings : {nb_img} vignettes, {nb_pass} passages, {nb_neg} vignettes sans passage")
    print(f"Écrit dans {sortie}")


# ---------------------------------------------------------------------------
# 2. Pré-annotation depuis OSM
# ---------------------------------------------------------------------------
def cmd_preparer(args):
    """Crée annotation.gpkg (passages, zones, osm_points) à corriger dans QGIS."""
    sortie = Path(args.sortie)
    if sortie.exists():
        raise SystemExit(f"{sortie} existe déjà : on ne l'écrase pas (il contient peut-être vos corrections).")

    with rasterio.open(args.ortho) as src:
        emprise = box(*src.bounds)
    # Récupération OSM sur toute l'emprise de l'ortho (fonction du script LangSAM)
    osm = charger_osm(emprise, args)
    # Les passages « unmarked » / « no » n'ont pas de peinture : invisibles sur l'ortho.
    osm = osm[osm.peint == "oui/inconnu"].copy()
    print(f"Points OSM avec peinture possible : {len(osm)}")

    # Zone de test : tout ce qui touche l'enveloppe de la voirie de la commune de test
    zone_test = None
    if args.voirie_test:
        v = gpd.read_file(args.voirie_test).to_crs(CRS_L93)
        zone_test = v.union_all().convex_hull.buffer(50)

    demi_p, demi_z = args.cote_passage / 2, args.cote_zone / 2
    passages = gpd.GeoDataFrame(
        geometry=[box(p.x - demi_p, p.y - demi_p, p.x + demi_p, p.y + demi_p) for p in osm.geometry],
        crs=CRS_L93)
    passages["source"] = "osm"
    passages["osm_id"] = osm["osm_id"].values if "osm_id" in osm.columns else None
    zones = gpd.GeoDataFrame(
        geometry=[box(p.x - demi_z, p.y - demi_z, p.x + demi_z, p.y + demi_z) for p in osm.geometry],
        crs=CRS_L93)
    zones["valide"] = 0
    zones["jeu"] = "entrainement"
    if zone_test is not None:
        zones.loc[zones.intersects(zone_test), "jeu"] = "test"
    # Ordre aléatoire : on valide les zones dans l'ordre, ce qui répartit l'annotation sur toute l'île
    zones = zones.sample(frac=1, random_state=GRAINE).reset_index(drop=True)
    zones["ordre"] = range(1, len(zones) + 1)

    passages.to_file(sortie, layer="passages", driver="GPKG")
    zones.to_file(sortie, layer="zones", driver="GPKG")
    osm.to_file(sortie, layer="osm_points", driver="GPKG")
    print(f"Zones : {len(zones)} dont {(zones.jeu == 'test').sum()} en test (commune de test)")
    print(f"Écrit : {sortie}")


# ---------------------------------------------------------------------------
# 3. Export du jeu d'entraînement
# ---------------------------------------------------------------------------
def cmd_exporter(args):
    """Découpe les vignettes des zones validées et écrit le jeu YOLO (avec le jeu osm-yolo-crossings en option)."""
    sortie = Path(args.sortie)
    if sortie.exists():
        shutil.rmtree(sortie)  # dossier régénéré à chaque export (ne rien y ranger à la main)
    preparer_dossiers(sortie)

    if args.annotation and Path(args.annotation).exists():
        zones = gpd.read_file(args.annotation, layer="zones").to_crs(CRS_L93)
        passages = gpd.read_file(args.annotation, layer="passages").to_crs(CRS_L93)
        zones = zones[(zones.valide == 1) & (zones.jeu != "test")].reset_index(drop=True)
    else:
        # Pas encore d'annotation d'Oléron : jeu osm-yolo-crossings seul
        zones = gpd.GeoDataFrame({"valide": []}, geometry=[], crs=CRS_L93)
        passages = gpd.GeoDataFrame(geometry=[], crs=CRS_L93)
    # Détections contrôlées dans QGIS (champ controle) : elles deviennent aussi des exemples.
    #  - 'passage'         : passage vrai, sa boîte sert d'étiquette ;
    #  - 'faux'            : piège (dos d'âne, marquage...), vignette apprise comme « pas un passage » ;
    #  - 'passage découpé' : vrai passage mal cadré : sa boîte n'est pas une bonne étiquette,
    #                        donc on écarte les vignettes qui le touchent (ni positif ni négatif).
    exclusions = None
    polygones = None
    if args.seg:
        # Segmentation : les étiquettes d'Oléron sont des polygones (rectangles calés sur les bandes,
        # corrigés dans QGIS). On garde ceux dont a_verifier n'est pas 'oui'.
        if not args.polygones:
            print("ATTENTION : --seg sans --polygones : pas d'exemple positif d'Oléron (jeu osm-yolo-crossings + faux seulement).")
            polygones = gpd.GeoDataFrame(geometry=[], crs=CRS_L93)
        else:
            morceaux = []
            for f in args.polygones:
                r = gpd.read_file(f, layer="rectangles").to_crs(CRS_L93)
                if "a_verifier" in r.columns:
                    a_voir = r["a_verifier"].fillna("") == "oui"
                    print(f"  {Path(f).name} : {int((~a_voir).sum())} polygones gardés, {int(a_voir.sum())} à vérifier écartés")
                    r = r[~a_voir]
                morceaux.append(r[["geometry"]])
            polygones = gpd.GeoDataFrame(pd.concat(morceaux, ignore_index=True), geometry="geometry", crs=CRS_L93)
    if args.controles:
        # Un ou plusieurs fichiers contrôlés (ex. Saint-Denis + comparaison de Saint-Georges),
        # tous avec une couche « detections » et un champ « controle ».
        morceaux = []
        for f in args.controles:
            d = gpd.read_file(f, layer="detections").to_crs(CRS_L93)
            d["controle"] = d["controle"].fillna("")
            print(f"  {Path(f).name} : {(d.controle.isin(['passage', 'faux', 'passage découpé'])).sum()} contrôles")
            morceaux.append(d[["controle", "geometry"]])
        det = gpd.GeoDataFrame(pd.concat(morceaux, ignore_index=True), geometry="geometry", crs=CRS_L93)
        vrais = det[det.controle == "passage"]
        faux = det[det.controle == "faux"]
        decoupes = det[det.controle == "passage découpé"]
        print(f"Contrôles : {len(vrais)} passages, {len(faux)} faux, {len(decoupes)} découpés (écartés)")
        demi = TAILLE_VIGNETTE * 0.1 / 2  # demi-côté d'une vignette en mètres (224 px à 10 cm)
        centres = [g.centroid for g in pd_concat_geoms(vrais, faux)]
        z_ctrl = gpd.GeoDataFrame(geometry=[box(c.x - demi, c.y - demi, c.x + demi, c.y + demi) for c in centres],
                                  crs=CRS_L93)
        zones = gpd.GeoDataFrame(geometry=list(zones.geometry) + list(z_ctrl.geometry), crs=CRS_L93)
        passages = gpd.GeoDataFrame(geometry=list(passages.geometry) + list(vrais.geometry), crs=CRS_L93)
        if not decoupes.empty:
            exclusions = decoupes.union_all()
        if polygones is not None:
            # Segmentation : une boîte 'passage' sans polygone n'a pas d'étiquette juste ->
            # on écarte ses vignettes (sinon le passage serait appris comme « rien ») ;
            # les vignettes sont centrées sur les polygones et sur les faux.
            sans_poly = [g for g in vrais.geometry if polygones.empty or not polygones.intersects(g).any()]
            if sans_poly:
                exclusions = unary_union(sans_poly + ([exclusions] if exclusions is not None else []))
            print(f"Segmentation : {len(polygones)} polygones, {len(sans_poly)} passages sans polygone (écartés)")
            centres = [g.centroid for g in list(polygones.geometry) + list(faux.geometry)]
            z_ctrl = gpd.GeoDataFrame(geometry=[box(c.x - demi, c.y - demi, c.x + demi, c.y + demi) for c in centres],
                                      crs=CRS_L93)
            zones = gpd.GeoDataFrame(geometry=list(z_ctrl.geometry), crs=CRS_L93)
            passages = polygones
    if zones.empty:
        print("Aucune zone validée (valide = 1, jeu différent de test) : seul le jeu osm-yolo-crossings sera exporté.")

    rng = random.Random(GRAINE)
    pas = int(TAILLE_VIGNETTE * (1 - args.recouvrement))
    nb = {"train": 0, "val": 0}
    nb_pass, nb_neg = 0, 0

    with rasterio.open(args.ortho) as src:
        for iz, zone in zones.iterrows():
            # Découpage par zone (et non par vignette) : deux vignettes voisines ne se retrouvent
            # pas l'une en entraînement et l'autre en validation.
            jeu = "val" if rng.random() < args.part_validation else "train"
            fen_z = rasterio.windows.from_bounds(*zone.geometry.bounds, transform=src.transform)
            col0, lig0 = int(fen_z.col_off), int(fen_z.row_off)
            col1, lig1 = int(fen_z.col_off + fen_z.width), int(fen_z.row_off + fen_z.height)
            for lig in range(lig0, max(lig0 + 1, lig1 - TAILLE_VIGNETTE + 1), pas):
                for col in range(col0, max(col0 + 1, col1 - TAILLE_VIGNETTE + 1), pas):
                    fen = Window(col, lig, TAILLE_VIGNETTE, TAILLE_VIGNETTE)
                    image = lire_tuile(src, fen)
                    if image is None:
                        continue
                    tr = src.window_transform(fen)
                    rect = box(*rasterio.windows.bounds(fen, src.transform))
                    if exclusions is not None and rect.intersects(exclusions):
                        continue  # vignette qui touche un passage mal cadré : ni positif ni négatif
                    boites, polys = [], []
                    for geom in passages[passages.intersects(rect)].geometry:
                        visible = geom.intersection(rect)
                        # On garde un passage s'il est visible au moins à moitié dans la vignette
                        if geom.area == 0 or visible.area / geom.area < 0.5:
                            continue
                        xmin, ymin, xmax, ymax = visible.bounds
                        c0, l0 = ~tr * (xmin, ymax)  # coin haut gauche en pixels
                        c1, l1 = ~tr * (xmax, ymin)  # coin bas droite
                        boites.append((c0, l0, c1, l1))
                        if visible.geom_type == "Polygon":
                            polys.append([~tr * (x, y) for x, y in list(visible.exterior.coords)[:-1]])
                    nom = f"ol_z{iz:04d}_{lig}_{col}"
                    image.save(sortie / "images" / jeu / f"{nom}.png")
                    if args.seg:
                        ecrire_etiquettes_seg(sortie / "labels" / jeu / f"{nom}.txt", polys,
                                              TAILLE_VIGNETTE, TAILLE_VIGNETTE)
                    else:
                        ecrire_etiquettes(sortie / "labels" / jeu / f"{nom}.txt", boites,
                                          TAILLE_VIGNETTE, TAILLE_VIGNETTE)
                    nb[jeu] += 1
                    nb_pass += len(boites)
                    nb_neg += 0 if boites else 1

    print(f"Oléron : {len(zones)} zones validées, {nb['train']} vignettes train, {nb['val']} val, "
          f"{nb_pass} passages, {nb_neg} vignettes sans passage")

    # Ajout du jeu osm-yolo-crossings (déjà converti par la sous-commande osm-yolo)
    if args.osm_yolo:
        pl = Path(args.osm_yolo)
        n_pl = 0
        for jeu in ("train", "val"):
            for img in (pl / "images" / jeu).glob("*.png"):
                shutil.copy(img, sortie / "images" / jeu / img.name)
                shutil.copy(pl / "labels" / jeu / f"{img.stem}.txt", sortie / "labels" / jeu / f"{img.stem}.txt")
                n_pl += 1
        print(f"Jeu osm-yolo-crossings ajouté : {n_pl} vignettes")

    (sortie / "data.yaml").write_text(
        f"path: {sortie.resolve()}\ntrain: images/train\nval: images/val\nnames:\n  0: passage_pieton\n",
        encoding="utf-8")
    print(f"Jeu prêt : {sortie / 'data.yaml'}")


# ---------------------------------------------------------------------------
# 4. Entraînement et export ONNX pour Deepness
# ---------------------------------------------------------------------------
def ajouter_metadonnees_deepness(fichier_onnx, conf, iou):
    """Ajoute au modèle ONNX les métadonnées lues par le plugin QGIS Deepness.

    Clés documentées par Deepness (model_base.py) : valeurs encodées en JSON.
    resolution en cm/px : 5 (vignettes à 10 cm agrandies 2 fois).
    """
    import onnx
    modele = onnx.load(fichier_onnx)
    meta = {
        "model_type": json.dumps("Detector"),
        "class_names": json.dumps({"0": "passage_pieton"}),
        "resolution": json.dumps(5),
        "tile_size": json.dumps(TAILLE_MODELE),
        "tiles_overlap": json.dumps(20),
        "det_conf": json.dumps(conf),
        "det_iou_thresh": json.dumps(iou),
        "det_type": json.dumps("YOLO_Ultralytics"),
    }
    # On remplace les clés existantes du même nom (ultralytics écrit déjà 'names', etc.)
    garder = [p for p in modele.metadata_props if p.key not in meta]
    del modele.metadata_props[:]
    modele.metadata_props.extend(garder)
    for k, v in meta.items():
        p = modele.metadata_props.add()
        p.key, p.value = k, v
    onnx.save(modele, fichier_onnx)


def cmd_entrainer(args):
    """Entraîne YOLO11 puis exporte best.pt en ONNX prêt pour Deepness."""
    from ultralytics import YOLO

    modele = YOLO(args.modele)  # 'yolo11s.pt' (téléchargé au 1er lancement) ou un best.pt à affiner
    resultats = modele.train(
        data=args.donnees,
        imgsz=TAILLE_MODELE,
        epochs=args.epochs,
        batch=args.batch,
        patience=args.patience,  # arrêt si plus de progrès pendant N époques
        device=0 if args.gpu else "cpu",
        project=str(Path(args.sortie).resolve()),
        name=args.nom,
        exist_ok=False,
        seed=GRAINE,
        # Vue verticale : l'orientation ne veut rien dire -> rotations et retournements
        degrees=180, flipud=0.5, fliplr=0.5,
        scale=0.3,          # variations d'échelle modérées (les deux jeux sont à la même échelle)
        mosaic=1.0,
        cache="ram",        # jeu petit : images gardées en mémoire (lecture plus rapide depuis /mnt/c)
        workers=4,
    )
    dossier = Path(resultats.save_dir)
    best = dossier / "weights" / "best.pt"
    print(f"Meilleur modèle : {best}")

    if "-seg" in Path(args.modele).name or getattr(modele, "task", "") == "segment":
        # Modèle de segmentation : utilisé par l'étape contours (--modele-seg), pas par Deepness
        print("Modèle de segmentation : pas d'export Deepness (utiliser best.pt avec -Etape Contours -ModeleSeg).")
        return
    # Export ONNX (taille fixe 448, comme les tuiles de Deepness) + métadonnées
    onnx_path = Path(YOLO(str(best)).export(format="onnx", imgsz=TAILLE_MODELE, dynamic=False, simplify=True))
    final = dossier / "weights" / "passages_pietons_deepness.onnx"
    shutil.move(str(onnx_path), final)
    ajouter_metadonnees_deepness(str(final), conf=args.seuil_deepness, iou=0.5)
    print(f"Modèle Deepness : {final}")


# ---------------------------------------------------------------------------
# 5. Détection sur la voirie
# ---------------------------------------------------------------------------
def cmd_detecter(args):
    """Applique le modèle sur les tuiles qui touchent la voirie et écrit un GeoPackage horodaté."""
    import torch
    from torchvision.ops import nms
    from ultralytics import YOLO

    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    horodatage = time.strftime("%Y%m%d_%H%M%S")
    gpkg = sortie / f"yolo_{horodatage}.gpkg"
    debut = time.time()

    zone = preparer_zone(args)
    modele = YOLO(args.modele)
    lignes, emprises = [], []

    with rasterio.open(args.ortho) as src:
        tuiles = lister_tuiles(src, zone, TAILLE_VIGNETTE, args.recouvrement)
        print(f"Tuiles : {len(tuiles)} ({TAILLE_VIGNETTE} px, agrandies à {TAILLE_MODELE} px)")
        # Traitement par paquets pour occuper le GPU
        for i in range(0, len(tuiles), args.paquet):
            lot = tuiles[i:i + args.paquet]
            images, infos = [], []
            for fen, rect in lot:
                img = lire_tuile(src, fen)
                emprises.append({"geometry": rect, "vide": img is None})
                if img is not None:
                    images.append(img)
                    infos.append(src.window_transform(fen))
            if not images:
                continue
            res = modele.predict(images, imgsz=TAILLE_MODELE, conf=args.seuil, verbose=False,
                                 device=0 if torch.cuda.is_available() else "cpu")
            for r, tr in zip(res, infos):
                # Boîtes en pixels de l'image d'origine (224 px) : ultralytics remet à l'échelle
                for (x0, y0, x1, y1), c in zip(r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy()):
                    X0, Y0 = tr * (float(x0), float(y0))
                    X1, Y1 = tr * (float(x1), float(y1))
                    lignes.append({"geometry": box(min(X0, X1), min(Y0, Y1), max(X0, X1), max(Y0, Y1)),
                                   "confiance": round(float(c), 3)})
            fait = min(i + args.paquet, len(tuiles))
            if (i // args.paquet) % 20 == 0 or fait == len(tuiles):
                print(f"  {fait}/{len(tuiles)} tuiles, {len(lignes)} boîtes")

    det = gpd.GeoDataFrame(lignes, geometry="geometry", crs=CRS_L93) if lignes else \
        gpd.GeoDataFrame({"confiance": []}, geometry=[], crs=CRS_L93)
    if not det.empty:
        # Doublons entre tuiles qui se recouvrent : suppression des boîtes qui chevauchent
        # une boîte plus sûre (NMS en coordonnées Lambert 93)
        b = torch.tensor(np.array([g.bounds for g in det.geometry]), dtype=torch.float64)
        garde = nms(b, torch.tensor(det.confiance.values, dtype=torch.float64), iou_threshold=0.3).numpy()
        det = det.iloc[garde].reset_index(drop=True)
        det = det[det.geometry.centroid.within(zone)].reset_index(drop=True)
        det["surface_m2"] = det.area.round(1)

    osm = None
    if not args.sans_osm:
        try:
            osm = charger_osm(zone, args)
            det, osm = comparer_osm(det, osm, args.distance_osm)
        except Exception as e:
            print(f"OSM non chargé ({e}).")

    if not det.empty:
        det.to_file(gpkg, layer="detections", driver="GPKG")
    gpd.GeoDataFrame(emprises, geometry="geometry", crs=CRS_L93).to_file(gpkg, layer="tuiles", driver="GPKG")
    if osm is not None and not osm.empty:
        osm.to_file(gpkg, layer="osm_crossing", driver="GPKG")

    print("\n=== Bilan ===")
    print(f"detections            {len(det)}  (confiance >= {args.seuil}, après suppression des doublons)")
    if osm is not None and not det.empty:
        peints = osm[osm.peint == "oui/inconnu"]
        print(f"osm_peints            {len(peints)}  (Overpass, hors unmarked/no)")
        print(f"osm_peints_detectes   {int((peints.detecte == 'oui').sum())}  (détection à moins de {args.distance_osm} m)")
    print(f"duree_min             {(time.time() - debut) / 60:.1f}")
    print(f"\nRésultats : {gpkg}")


# ---------------------------------------------------------------------------
# 6. Contours des passages (SAM guidé par les boîtes YOLO)
# ---------------------------------------------------------------------------
URL_SAM = {  # poids officiels de Segment Anything (Meta, licence Apache-2.0)
    "vit_h": "https://dl.fbaipublicfiles.com/segment_anything/sam_vit_h_4b8939.pth",
    "vit_l": "https://dl.fbaipublicfiles.com/segment_anything/sam_vit_l_0b3195.pth",
    "vit_b": "https://dl.fbaipublicfiles.com/segment_anything/sam_vit_b_01ec64.pth",
}


def charger_sam(nom):
    """Charge SAM (segment_anything). Les poids sont téléchargés une fois puis gardés en cache."""
    import torch
    from segment_anything import SamPredictor, sam_model_registry

    sam = sam_model_registry[nom]()
    sam.load_state_dict(torch.hub.load_state_dict_from_url(URL_SAM[nom], map_location="cpu"))
    sam.to("cuda" if torch.cuda.is_available() else "cpu")
    return SamPredictor(sam)


def masque_vers_polygone(masque, transform):
    """Vectorise un masque binaire (tableau 0/1) en un seul (multi)polygone Lambert 93."""
    from rasterio import features
    from shapely.geometry import shape
    from shapely.ops import unary_union
    morceaux = [shape(g) for g, v in features.shapes(masque.astype(np.uint8), mask=masque > 0,
                                                       transform=transform) if v]
    return unary_union(morceaux) if morceaux else None


def rectangle_oriente(geom):
    """Rectangle orienté minimal d'une géométrie, avec sa largeur et sa longueur en mètres."""
    rect = geom.minimum_rotated_rectangle
    xs, ys = rect.exterior.coords.xy
    cotes = sorted([float(np.hypot(xs[k + 1] - xs[k], ys[k + 1] - ys[k])) for k in range(2)])
    return rect, round(cotes[0], 2), round(cotes[1], 2)


def fond_local(clarte, taille_px, centile=20):
    """Niveau de l'enrobé autour de chaque pixel : centile bas sur une fenêtre carrée.

    La fenêtre (1,5 m par défaut) couvre toujours une bande ET un intervalle d'enrobé :
    le 20e centile donne donc la clarté de l'enrobé, au soleil comme à l'ombre.
    """
    from numpy.lib.stride_tricks import sliding_window_view
    k = max(3, int(taille_px) | 1)                    # taille impaire, au moins 3 pixels
    bord = np.pad(clarte.astype(np.float32), k // 2, mode="reflect")
    return np.percentile(sliding_window_view(bord, (k, k)), centile, axis=(-2, -1))


# ---------------------------------------------------------------------------
# Détection des bandes blanches d'un passage (réglée sur La Brée, 10/12/2026)
# ---------------------------------------------------------------------------
# Principe : on cherche les bandes (barres blanches de 0,25-0,9 m de large, au moins 1 m de long,
# 2 fois plus longues que larges), au moins 1,3 fois plus claires que l'enrobé voisin.
# On garde celles qui touchent le contour SAM / la boîte, puis leurs voisines de même direction,
# de même longueur et alignées. Les bandes des bords, souvent ratées (usées, collées au trottoir),
# sont ajoutées en suivant le pas régulier du passage, si elles sont nettement plus claires que
# l'intervalle (écart >= 60), blanches (pas beiges) et pas uniformes comme un trottoir.
# Le rectangle final est aligné sur les bandes.
PARAMS_BANDES = dict(ratio=1.3, ecart=35, fenetre=1.5, larg_min=0.25, larg_max=0.9, long_min=1.0, allong=2.0, rempl=0.55, tol_angle=12, lien=1.2, marge=2.0, tol_long=0.4, ext_max=3, ratio_ext=1.15, ecart_ext=60, sat_max=0.08, std_min=15, ouv=0.05)
def axes(p):
    r=p.minimum_rotated_rectangle; x,y=r.exterior.coords.xy
    c=[(np.hypot(x[k+1]-x[k],y[k+1]-y[k]), np.degrees(np.arctan2(y[k+1]-y[k],x[k+1]-x[k]))%180) for k in range(2)]
    c.sort(); return c[0][0], c[1][0], c[1][1]   # largeur, longueur, angle de l'axe long
def bandes(a, tr, geom, P=None):
    P = P or PARAMS_BANDES
    zone=geom.buffer(P["marge"])
    dedans=features.geometry_mask([zone],a.shape[1:],tr,invert=True)
    cl=a.min(0).astype(np.float32); fond=fond_local(cl,P["fenetre"]/abs(tr.a))
    m=dedans&(cl>=P["ratio"]*fond)&(cl-fond>=np.minimum(P["ecart"],0.5*fond))
    polys=[shape(g) for g,v in features.shapes(m.astype(np.uint8),mask=m,transform=tr) if v]
    barres=[]
    for p in polys:
        p=p.buffer(-P["ouv"]).buffer(P["ouv"])
        for q in (p.geoms if p.geom_type=="MultiPolygon" else [p]):
            if q.area<0.2: continue
            w,l,ang=axes(q)
            if P["larg_min"]<=w<=P["larg_max"] and l>=P["long_min"] and l/w>=P["allong"] and q.area/(w*l)>=P["rempl"]:
                barres.append((q,ang))
    if len(barres)<2: return None, m, []
    # graines : bandes qui touchent le contour SAM / la boîte
    graines=[b for b in barres if b[0].intersects(geom)]
    if not graines: return None, m, []
    angs=np.array([b[1] for b in graines]); poids=np.array([b[0].area for b in graines])
    ang0=np.degrees(np.angle((poids*np.exp(2j*np.radians(angs))).sum())/2)%180
    d=lambda x:min(abs(x-ang0)%180,180-abs(x-ang0)%180)
    barres=[b for b in barres if d(b[1])<=P["tol_angle"]]
    # repère lié aux bandes : u le long des bandes, v en travers
    ux,uy=np.cos(np.radians(ang0)),np.sin(np.radians(ang0))
    def uv(p):
        c=p.centroid; return c.x*ux+c.y*uy, -c.x*uy+c.y*ux
    L=np.median([axes(b[0])[1] for b in graines if d(b[1])<=P["tol_angle"]] or [0])
    if L==0: return None, m, []
    u0=np.median([uv(b[0])[0] for b in graines if d(b[1])<=P["tol_angle"]])
    # bandes de même longueur et alignées (même début / même fin), comme sur un vrai passage
    barres=[b for b in barres if abs(axes(b[0])[1]-L)<=P["tol_long"]*L and abs(uv(b[0])[0]-u0)<=0.35*L]
    # croissance depuis les graines : on ajoute les bandes voisines (< lien) de proche en proche
    garde=[b for b in barres if b[0].intersects(geom)]
    if not garde: return None, m, []
    reste=[b for b in barres if not b[0].intersects(geom)]
    ajout=True
    while ajout:
        ajout=False
        for b in list(reste):
            if any(b[0].distance(g[0])<=P["lien"] for g in garde):
                garde.append(b); reste.remove(b); ajout=True
    barres=garde
    if len(barres)<2: return None, m, []
    un=unary_union([b[0] for b in barres]); c0=un.centroid
    # Repère tourné : x le long des bandes, y en travers (bandes = suite régulière en y)
    rot=[affinity.rotate(b[0],-ang0,origin=c0) for b in barres]
    u1,_,u2,_=unary_union(rot).bounds
    ys=sorted(r.centroid.y for r in rot)
    w=float(np.median([axes(b[0])[0] for b in barres]))
    pas=float(np.median(np.diff(ys)))
    if not (w*1.3 <= pas <= 3*w):          # pas incohérent : on ne prolonge pas
        pas=None
    ajoutees=[]
    if pas:
        def moyenne(r):
            g=affinity.rotate(r,ang0,origin=c0)
            mk=features.geometry_mask([g],cl.shape,tr,invert=True)
            # bande candidate entièrement dans l'extrait, sinon on s'arrête
            if mk.sum() < 0.9*g.area/abs(tr.a*tr.e): return None
            return float(cl[mk].mean())
        # Bandes des bords souvent ratées (usées, collées au trottoir) : on teste le pas suivant
        for sens in (-1, 1):
            y=ys[0] if sens<0 else ys[-1]
            for _ in range(P["ext_max"]):
                yc=y+sens*pas
                bande=box(u1,yc-w/2,u2,yc+w/2)
                inter=box(u1,yc-sens*pas/2-(pas-w)*0.3,u2,yc-sens*pas/2+(pas-w)*0.3)
                mb,mi=moyenne(bande),moyenne(inter)
                if mb is None or mi is None or mb < P["ratio_ext"]*mi or mb-mi < P["ecart_ext"]:
                    break
                g=affinity.rotate(bande,ang0,origin=c0); mk=features.geometry_mask([g],cl.shape,tr,invert=True)
                rgb=a[:,mk].astype(float)
                sat=float(((rgb.max(0)-rgb.min(0))/np.maximum(rgb.max(0),1)).mean())
                # peinture = blanc neutre (pas beige ni coloré) ; trottoir = teinte uniforme (écart-type faible)
                if sat > P["sat_max"] or cl[mk].std() < P["std_min"]:
                    break
                ajoutees.append(affinity.rotate(bande,ang0,origin=c0)); y=yc
    tout=unary_union([b[0] for b in barres]+ajoutees)
    rt=affinity.rotate(tout,-ang0,origin=c0); rect=affinity.rotate(box(*rt.bounds),ang0,origin=c0)
    return rect, m, [b[0] for b in barres]+ajoutees


def resserrer_sur_peinture(geom, src, args):
    """Remplace un contour (SAM ou boîte) par le rectangle des bandes blanches qu'il touche.

    Renvoie None si moins de 2 bandes sont trouvées (ombre forte, peinture effacée) :
    on garde alors le contour d'origine (champ peinture = 'non', à regarder).
    """
    zone = geom.buffer(PARAMS_BANDES["marge"] + 0.5)
    fen = rasterio.windows.from_bounds(*zone.bounds, transform=src.transform).round_offsets().round_lengths()
    a = src.read([1, 2, 3], window=fen, boundless=False)
    if a.size == 0 or not a.any():
        return None
    rect, _, _ = bandes(a, src.window_transform(fen), geom)
    return rect


def ajouter_peinture(c, src, args):
    """Applique resserrer_sur_peinture à chaque contour d'un GeoDataFrame.

    La géométrie devient la peinture quand elle est trouvée ; la colonne peinture vaut
    'oui' ou 'non' (non = contour d'origine gardé, à regarder).
    """
    geoms, drapeaux, verif = [], [], []
    for g in c.geometry:
        p = resserrer_sur_peinture(g, src, args)
        geoms.append(p if p is not None else g)
        drapeaux.append("oui" if p is not None else "non")
        # À vérifier : bandes non trouvées, ou contour SAM qui déborde nettement du rectangle
        # (plus de 40 % de sa surface à plus de 0,5 m) : souvent une bande du bord à l'ombre ou usée
        if p is None:
            verif.append("oui")
        else:
            debord = g.difference(p.buffer(0.5)).area / max(g.area, 1e-6)
            verif.append("oui" if debord > 0.4 else "non")
    c = c.copy()
    c["peinture"] = drapeaux
    c["a_verifier"] = verif
    c = c.set_geometry(gpd.GeoSeries(geoms, index=c.index, crs=c.crs))  # même index : sinon géométries perdues
    if "surface_m2" in c.columns:
        c["surface_m2"] = c.geometry.area.round(1)
    return c


def rectangles_de(c):
    """Rectangle orienté de chaque contour, avec largeur, longueur et remplissage (contour / rectangle)."""
    lignes = []
    for _, l in c.iterrows():
        rect, larg, long_ = rectangle_oriente(l.geometry)
        attr = {k: l[k] for k in c.columns if k not in ("geometry", "score_sam", "surface_m2")}
        lignes.append({**attr, "largeur_m": larg, "longueur_m": long_,
                       "remplissage": round(l.geometry.area / max(rect.area, 1e-6), 2), "geometry": rect})
    return gpd.GeoDataFrame(lignes, geometry="geometry", crs=c.crs)


def cmd_extraits(args):
    """Diagnostic : découpe un petit extrait de l'ortho autour de chaque contour (GeoTIFF RVB).

    Sert à régler la détection de la peinture sur les vrais pixels, sans copier toute l'ortho.
    Un fichier par passage : <sortie>/<num>.tif (contour + --marge mètres), quelques dizaines de Ko.
    """
    c = gpd.read_file(args.contours, layer="contours")
    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    n = 0
    with rasterio.open(args.ortho) as src:
        for _, l in c.iterrows():
            fen = rasterio.windows.from_bounds(*l.geometry.buffer(args.marge).bounds,
                                               transform=src.transform).round_offsets().round_lengths()
            rvb = src.read([1, 2, 3], window=fen, boundless=False)
            if rvb.size == 0:
                continue
            profil = {"driver": "GTiff", "width": rvb.shape[2], "height": rvb.shape[1], "count": 3,
                      "dtype": "uint8", "crs": src.crs, "transform": src.window_transform(fen)}
            with rasterio.open(sortie / f"{int(l['num'])}.tif", "w", **profil) as d:
                d.write(rvb.astype(np.uint8))
            n += 1
    print(f"{n} extraits écrits dans {sortie}")


def cmd_resserrer(args):
    """Resserre après coup les contours d'un fichier contours_....gpkg sur la peinture (sans SAM)."""
    c = gpd.read_file(args.contours, layer="contours")
    with rasterio.open(args.ortho) as src:
        c = ajouter_peinture(c, src, args)
    r = rectangles_de(c)
    sortie = Path(args.contours).with_name(Path(args.contours).stem + "_peinture.gpkg")
    c.to_file(sortie, layer="contours", driver="GPKG")
    r.to_file(sortie, layer="rectangles", driver="GPKG")
    print(f"Contours resserrés sur la peinture : {int((c.peinture == 'oui').sum())}/{len(c)}")
    print(f"À vérifier dans QGIS (champ a_verifier) : {int((c.a_verifier == 'oui').sum())}")
    print(f"Rectangles : largeur médiane {r.largeur_m.median():.2f} m, longueur médiane {r.longueur_m.median():.2f} m")
    print(f"Résultats : {sortie}")


def fusionner_contours(c, distance, recouvrement_min=0.0):
    """Regroupe les contours d'un même passage (boîtes en double, morceaux « découpés »).

    Deux contours à moins de `distance` mètres l'un de l'autre sont considérés comme le même
    passage : on fait l'union de leurs contours, puis on recalcule le rectangle orienté.
    Attributs gardés : ceux du morceau le plus sûr (plus grande confiance), plus nb_morceaux
    et nums (numéros des détections d'origine).
    Renvoie (contours fusionnés, rectangles).
    """
    c = c.reset_index(drop=True).copy()
    # Confiance de référence : max des colonnes de confiance présentes
    cols_conf = [k for k in ("conf_a", "conf_b", "confiance") if k in c.columns]
    c["_conf"] = c[cols_conf].max(axis=1, skipna=True).fillna(0) if cols_conf else 0.0
    if recouvrement_min > 0:
        # Mode recouvrement (contours YOLO-seg, qui dessinent déjà le passage entier) : deux contours
        # sont le même passage seulement s'ils se recouvrent (part de la plus petite surface >= seuil).
        # Deux passages voisins qui se touchent (carrefour) restent donc séparés.
        parent = list(range(len(c)))
        def racine(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        geoms = c.geometry.values
        idx_a, idx_b = c.sindex.query(c.geometry, predicate="intersects")
        for i, j in zip(idx_a, idx_b):
            if i < j:
                inter = geoms[i].intersection(geoms[j]).area
                if inter / max(min(geoms[i].area, geoms[j].area), 1e-6) >= recouvrement_min:
                    parent[racine(i)] = racine(j)
        c["_groupe"] = [racine(i) for i in range(len(c))]
    else:
        # Groupes : composantes connexes des tampons qui se touchent
        union = unary_union(c.geometry.buffer(distance / 2).values)
        parties = list(union.geoms) if union.geom_type == "MultiPolygon" else [union]
        arbre = gpd.GeoSeries(parties, crs=c.crs).sindex
        # Chaque contour rejoint la partie qui contient son point intérieur
        c["_groupe"] = [int(arbre.query(pt, predicate="within")[0]) for pt in c.geometry.representative_point()]
    lignes_c, lignes_r = [], []
    for _, g in c.groupby("_groupe"):
        ref = g.loc[g["_conf"].idxmax()]
        geom = unary_union(g.geometry.values)
        # Les morceaux voisins non jointifs sont soudés par une fermeture de la même distance
        if geom.geom_type == "MultiPolygon":
            geom = geom.buffer(distance / 2).buffer(-distance / 2)
            if geom.geom_type == "MultiPolygon":
                geom = max(geom.geoms, key=lambda x: x.area)
        attr = {k: ref[k] for k in c.columns if k not in ("geometry", "_conf", "_groupe")}
        attr["nb_morceaux"] = len(g)
        # Un morceau « passage » dans le groupe suffit : le passage fusionné est un passage
        if "controle" in g.columns and (g["controle"] == "passage").any():
            attr["controle"] = "passage"
        if "a_verifier" in g.columns and (g["a_verifier"] == "oui").any():
            attr["a_verifier"] = "oui"
        if "num" in g.columns:
            attr["nums"] = ",".join(str(v) for v in g["num"].tolist())
        if "surface_m2" in attr:
            attr["surface_m2"] = round(geom.area, 1)
        lignes_c.append({**attr, "geometry": geom})
        rect, larg, long_ = rectangle_oriente(geom)
        attr_r = {k: v for k, v in attr.items() if k not in ("score_sam", "surface_m2")}
        lignes_r.append({**attr_r, "largeur_m": larg, "longueur_m": long_,
                         "remplissage": round(geom.area / max(rect.area, 1e-6), 2), "geometry": rect})
    return (gpd.GeoDataFrame(lignes_c, geometry="geometry", crs=c.crs),
            gpd.GeoDataFrame(lignes_r, geometry="geometry", crs=c.crs))


def cmd_fusionner(args):
    """Fusionne après coup les contours d'un fichier de l'étape contours (sans relancer SAM)."""
    c = gpd.read_file(args.contours, layer="contours")
    cf, rf = fusionner_contours(c, args.distance)
    sortie = Path(args.contours).with_name(Path(args.contours).stem + "_fusion.gpkg")
    cf.to_file(sortie, layer="contours", driver="GPKG")
    rf.to_file(sortie, layer="rectangles", driver="GPKG")
    print(f"Contours : {len(c)} -> {len(cf)} passages ({int((cf.nb_morceaux > 1).sum())} fusionnés)")
    print(f"Résultats : {sortie}")


def contour_yoloseg(modele, img, tr, boite, conf):
    """Contour d'un passage avec le modèle YOLO-seg, dans l'extrait autour de la boîte.

    L'extrait (10 cm) est agrandi 2 fois (5 cm/px), comme à l'entraînement. On garde le masque
    qui recouvre le mieux la boîte YOLO. Renvoie (polygone Lambert 93, confiance) ou (None, None).
    """
    from PIL import Image
    from shapely.geometry import Polygon
    grand = np.array(Image.fromarray(img).resize((img.shape[1] * 2, img.shape[0] * 2), Image.BILINEAR))
    taille = int(np.ceil(max(grand.shape[:2]) / 32) * 32)          # multiple de 32 exigé par YOLO
    res = modele.predict(grand, imgsz=taille, conf=conf, verbose=False)[0]
    if res.masks is None:
        return None, None
    meilleur, iou_max, conf_max = None, 0.0, None
    for pts, c in zip(res.masks.xy, res.boxes.conf.tolist()):
        if len(pts) < 3:
            continue
        # Sommets : pixels de l'image agrandie -> pixels de l'extrait -> Lambert 93
        poly = Polygon([tr * (x / 2, y / 2) for x, y in pts]).buffer(0)
        iou = poly.intersection(boite).area / max(poly.union(boite).area, 1e-6)
        if iou > iou_max:
            meilleur, iou_max, conf_max = poly, iou, float(c)
    return (meilleur, conf_max) if iou_max > 0.1 else (None, None)


def cmd_contours(args):
    """Dessine le pourtour de chaque passage à partir des boîtes YOLO contrôlées.

    Pour chaque boîte :
      1. on lit l'ortho autour de la boîte (marge --marge mètres) ;
      2. SAM découpe l'objet désigné par la boîte (3 propositions, on garde la plus cohérente) ;
      3. les bandes séparées sont soudées (fermeture : tampon + puis tampon -) ;
      4. on calcule aussi le rectangle orienté minimal, souvent la forme la plus propre pour un passage ;
      5. si SAM donne un résultat incohérent (trop petit, trop grand), on garde la boîte (methode = 'boite') ;
      6. le contour (SAM ou boîte) est réduit à la peinture blanche qu'il contient (--sans-peinture pour
         ne pas le faire), puis les morceaux d'un même passage sont fusionnés.
    """
    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    horodatage = time.strftime("%Y%m%d_%H%M%S")
    gpkg = sortie / f"contours_{horodatage}.gpkg"

    det = gpd.read_file(args.detections, layer="detections").to_crs(CRS_L93)
    print(f"Détections lues : {len(det)}")
    # Filtre sur le contrôle visuel (champ et valeurs paramétrables)
    if not args.tout:
        if args.champ in det.columns and det[args.champ].notna().any():
            valeurs = [v.strip() for v in args.valeurs.split(",")]
            det = det[det[args.champ].isin(valeurs)]
            print(f"Filtre {args.champ} dans {valeurs} : {len(det)} détections gardées")
        else:
            print(f"ATTENTION : champ '{args.champ}' absent ou vide, toutes les détections sont traitées "
                  f"(utiliser --tout pour faire taire ce message).")
    det = det.reset_index(drop=True)
    if det.empty:
        raise SystemExit("Aucune détection à traiter.")

    if args.modele_seg:
        from ultralytics import YOLO
        modele_seg = YOLO(args.modele_seg)   # best.pt d'un entraînement YOLO-seg
        print(f"Contours avec le modèle de segmentation {args.modele_seg} (pas de SAM)")
    else:
        modele_seg = None
        predicteur = charger_sam(args.modele_sam)
    contours = []
    t0 = time.time()
    with rasterio.open(args.ortho) as src:
        for i, ligne in det.iterrows():
            boite = ligne.geometry
            # Fenêtre de lecture : boîte + marge, pour que SAM voie le contexte (chaussée autour)
            fen = rasterio.windows.from_bounds(*boite.buffer(args.marge).bounds,
                                               transform=src.transform).round_offsets().round_lengths()
            image = lire_tuile(src, fen)
            attributs = {k: ligne[k] for k in det.columns if k != "geometry"}
            geom, methode, score = boite, "boite", None
            if image is not None:
                tr = src.window_transform(fen)
                img = np.array(image)
                # Boîte YOLO en pixels de l'extrait
                xmin, ymin, xmax, ymax = boite.bounds
                c0, l0 = ~tr * (xmin, ymax)
                c1, l1 = ~tr * (xmax, ymin)
                if modele_seg is not None:
                    # YOLO-seg : le modèle dessine le passage entier (bandes à l'ombre comprises)
                    poly, score = contour_yoloseg(modele_seg, img, tr, boite, args.conf_seg)
                    if poly is None:
                        # Rien au seuil normal : on retente plus bas (passage pâle ou à l'ombre)
                        poly, score = contour_yoloseg(modele_seg, img, tr, boite, 0.05)
                    if poly is not None and not poly.is_empty:
                        geom, methode = poly.simplify(args.simplification), "yoloseg"
                    masques, scores = [], []
                else:
                    predicteur.set_image(img)
                    masques, scores, _ = predicteur.predict(box=np.array([c0, l0, c1, l1]), multimask_output=True)
                # On garde la proposition qui recouvre le mieux la boîte sans trop en sortir
                meilleur, note_max = None, -1.0
                if modele_seg is not None:
                    score_seg = score
                for m, sc in zip(masques, scores):
                    poly = masque_vers_polygone(m, tr)
                    if poly is None:
                        continue
                    # Soudure des bandes : fermeture morphologique en mètres
                    poly = poly.buffer(args.fermeture).buffer(-args.fermeture)
                    dedans = poly.intersection(boite.buffer(args.marge_boite))
                    # Part du masque qui sort de la boîte : au-delà de 30 %, SAM a pris la chaussée
                    debord = 1 - dedans.area / max(poly.area, 1e-6)
                    if debord > 0.3:
                        continue
                    # Recouvrement masque / boîte (IoU), plus un petit bonus pour la confiance de SAM
                    iou = poly.intersection(boite).area / max(poly.union(boite).area, 1e-6)
                    note = iou + 0.1 * float(sc)
                    if note > note_max:
                        meilleur, note_max, score = dedans, note, float(sc)
                # Contrôle de cohérence, sinon repli sur la boîte
                if modele_seg is not None:
                    score = score_seg
                elif meilleur is not None and not meilleur.is_empty:
                    ratio = meilleur.area / boite.area
                    if args.ratio_min <= ratio <= args.ratio_max:
                        geom, methode = meilleur.buffer(0).simplify(args.simplification), "sam"
            # Un seul polygone par passage : on garde le plus grand morceau
            if geom.geom_type == "MultiPolygon":
                geom = max(geom.geoms, key=lambda g: g.area)
            contours.append({**attributs, "methode": methode, "score_sam": score,
                             "surface_m2": round(geom.area, 1), "geometry": geom})
            if (i + 1) % 25 == 0 or i + 1 == len(det):
                print(f"  {i + 1}/{len(det)} passages, {(time.time() - t0) / (i + 1):.2f} s/passage")
        c = gpd.GeoDataFrame(contours, geometry="geometry", crs=CRS_L93)
        if args.peinture and modele_seg is not None:
            # YOLO-seg n'a rien trouvé (repli sur la boîte) : on tente le calage sur les bandes
            repli = c.methode == "boite"
            if repli.any():
                cr = ajouter_peinture(c[repli], src, args)
                cr.loc[cr.peinture == "oui", "methode"] = "bandes"
                c = gpd.GeoDataFrame(pd.concat([c[~repli], cr]), geometry="geometry", crs=CRS_L93)
                c["a_verifier"] = c["a_verifier"].fillna("non")
                print(f"Replis sur la boîte : {int(repli.sum())}, dont {int((cr.peinture == 'oui').sum())} calés sur les bandes")
        elif args.peinture:
            # Contour réduit à la peinture blanche : rectangles collés aux bandes (voir resserrer_sur_peinture)
            c = ajouter_peinture(c, src, args)
            print(f"Resserrés sur la peinture : {int((c.peinture == 'oui').sum())}/{len(c)}")

    # Rectangles recalculés sur les contours (resserrés ou non)
    r = rectangles_de(c)
    n_avant = len(c)
    if args.fusion > 0:
        # Un passage = un polygone : on regroupe les boîtes en double et les morceaux découpés
        # Avec YOLO-seg, chaque masque couvre déjà le passage entier : on ne fusionne que les doublons
        # (masques qui se recouvrent à au moins 50 %), pas les passages voisins d'un carrefour.
        c.to_file(gpkg, layer="contours_bruts", driver="GPKG")   # avant fusion, pour contrôle
        c, r = fusionner_contours(c, args.fusion, recouvrement_min=0.5 if modele_seg is not None else 0.0)
        print(f"Fusion à {args.fusion} m : {n_avant} contours -> {len(c)} passages")
    c.to_file(gpkg, layer="contours", driver="GPKG")
    r.to_file(gpkg, layer="rectangles", driver="GPKG")
    n_sam = int(c.methode.isin(["sam", "yoloseg", "bandes"]).sum())
    print("\n=== Bilan ===")
    print(f"détections traitées   {n_avant}")
    print(f"passages (après fusion) {len(c)}")
    print(f"contour {'YOLO-seg' if args.modele_seg else 'SAM'}      {n_sam}")
    print(f"repli sur la boîte    {len(c) - n_sam}  (masque SAM incohérent ou ortho vide)")
    print(f"\nRésultats : {gpkg}  (couches contours et rectangles)")


# ---------------------------------------------------------------------------
# 7. Comparaison de deux modèles sur une même commune
# ---------------------------------------------------------------------------
def cmd_comparer(args):
    """Fusionne les détections de deux modèles en une seule couche à contrôler une fois.

    Deux boîtes (une par modèle) qui se recouvrent (IoU >= --iou) sont le même objet :
    une seule entité, avec la confiance de chaque modèle (vide si le modèle ne l'a pas vu).
    """
    a = gpd.read_file(args.a, layer="detections").to_crs(CRS_L93)
    b = gpd.read_file(args.b, layer="detections").to_crs(CRS_L93)
    print(f"Modèle A ({args.nom_a}) : {len(a)} détections ; modèle B ({args.nom_b}) : {len(b)}")

    lignes, pris_b = [], set()
    for _, da in a.iterrows():
        # Meilleure boîte de B qui recouvre la boîte de A
        candidats = b[b.intersects(da.geometry)]
        meilleur, iou_max = None, 0.0
        for jb, db in candidats.iterrows():
            if jb in pris_b:
                continue
            iou = da.geometry.intersection(db.geometry).area / da.geometry.union(db.geometry).area
            if iou > iou_max:
                meilleur, iou_max = jb, iou
        if meilleur is not None and iou_max >= args.iou:
            pris_b.add(meilleur)
            db = b.loc[meilleur]
            geom = da.geometry.union(db.geometry).envelope
            lignes.append({"conf_a": da.confiance, "conf_b": db.confiance, "geometry": geom})
        else:
            lignes.append({"conf_a": da.confiance, "conf_b": None, "geometry": da.geometry})
    for jb, db in b.iterrows():
        if jb not in pris_b:
            lignes.append({"conf_a": None, "conf_b": db.confiance, "geometry": db.geometry})

    c = gpd.GeoDataFrame(lignes, geometry="geometry", crs=CRS_L93)
    c["vu_par"] = np.where(c.conf_a.notna() & c.conf_b.notna(), "les_deux",
                           np.where(c.conf_a.notna(), args.nom_a, args.nom_b))
    c["controle"] = None  # à remplir dans QGIS : passage / faux / passage découpé / doute
    # Statut OSM repris de l'un ou l'autre fichier (même commune, mêmes points)
    osm = None
    for f in (args.a, args.b):
        try:
            osm = gpd.read_file(f, layer="osm_crossing").to_crs(CRS_L93)
            break
        except Exception:
            continue
    if osm is not None and not osm.empty:
        proche = unary_union(osm.geometry.buffer(10).values)
        c["statut_osm"] = np.where(c.intersects(proche), "confirme_osm", "a_verifier")
    c = c.sort_values(["vu_par", "conf_a", "conf_b"], ascending=False).reset_index(drop=True)
    c.insert(0, "num", range(1, len(c) + 1))

    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    fichier = sortie / f"comparaison_{time.strftime('%Y%m%d_%H%M%S')}.gpkg"
    c.to_file(fichier, layer="detections", driver="GPKG")
    if osm is not None and not osm.empty:
        osm.to_file(fichier, layer="osm_crossing", driver="GPKG")
    print(c.vu_par.value_counts().to_string())
    print(f"\nÀ contrôler dans QGIS (champ controle) : {fichier}")


def cmd_bilan(args):
    """Précision et rappel de chaque modèle, par seuil, à partir de la couche de comparaison contrôlée.

    - précision = vrais passages / détections du modèle au-dessus du seuil ;
    - rappel relatif = vrais passages trouvés par le modèle / tous les vrais passages trouvés
      par l'un OU l'autre modèle (les passages ratés par les deux ne sont pas comptés :
      c'est un rappel relatif, pas absolu).
    """
    c = gpd.read_file(args.comparaison, layer="detections")
    c["controle"] = c["controle"].fillna("")
    vrais_tous = c.controle.isin(["passage", "passage découpé"])
    controles = c.controle.isin(["passage", "passage découpé", "faux"])
    print(f"Entités : {len(c)}, contrôlées : {int(controles.sum())}, vrais passages : {int(vrais_tous.sum())}")
    if (~controles).any():
        print(f"ATTENTION : {int((~controles).sum())} entités sans contrôle (ou 'doute') : exclues des calculs.")
    print(f"\n{'modèle':10s} {'seuil':>6s} {'détections':>11s} {'vrais':>6s} {'faux':>5s} {'précision':>10s} {'rappel rel.':>12s}")
    for col, nom in (("conf_a", "A"), ("conf_b", "B")):
        for seuil in [float(v) for v in args.seuils.split(",")]:
            sel = c[col].notna() & (c[col] >= seuil) & controles
            n = int(sel.sum())
            v = int((sel & vrais_tous).sum())
            prec = v / n if n else float("nan")
            rap = v / int(vrais_tous.sum()) if vrais_tous.any() else float("nan")
            print(f"{nom:10s} {seuil:6.2f} {n:11d} {v:6d} {n - v:5d} {prec:10.0%} {rap:12.0%}")


# ---------------------------------------------------------------------------
# Ligne de commande
# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Chaîne YOLO passages piétons")
    sp = p.add_subparsers(dest="etape", required=True)

    # « pologne » : ancien nom, gardé pour ne pas casser les commandes existantes
    a = sp.add_parser("osm-yolo", aliases=["pologne"], help="Convertir le jeu osm-yolo-crossings")
    a.add_argument("--depot", required=True, help="Dossier du dépôt cloné osm-yolo-crossings")
    a.add_argument("--sortie", required=True, help="Dossier du jeu converti")
    a.add_argument("--part-validation", type=float, default=0.1)
    a.add_argument("--seg", action="store_true", help="Étiquettes polygones (YOLO-seg) au lieu de boîtes")
    a.set_defaults(fonction=cmd_osm_yolo)

    a = sp.add_parser("preparer", help="Pré-annotation depuis OSM")
    a.add_argument("--ortho", required=True)
    a.add_argument("--sortie", required=True, help="Fichier annotation.gpkg à créer")
    a.add_argument("--voirie-test", default=None, help="Voirie de la commune gardée pour le test")
    a.add_argument("--cote-passage", type=float, default=6.0, help="Côté des carrés de passage (m)")
    a.add_argument("--cote-zone", type=float, default=44.8, help="Côté des zones (m)")
    a.add_argument("--osm-fichier", default=None, help="Points OSM déjà téléchargés (au lieu d'Overpass)")
    a.set_defaults(fonction=cmd_preparer)

    a = sp.add_parser("exporter", help="Découper les vignettes et écrire le jeu YOLO")
    a.add_argument("--ortho", required=True)
    a.add_argument("--annotation", default="", help="annotation.gpkg corrigé (vide = jeu osm-yolo-crossings seul)")
    a.add_argument("--sortie", required=True, help="Dossier du jeu (régénéré)")
    # --pologne : ancien nom de l'option, toujours accepté
    a.add_argument("--osm-yolo", "--pologne", dest="osm_yolo", default=None,
                   help="Dossier du jeu osm-yolo-crossings converti (option)")
    a.add_argument("--controles", nargs="+", default=None,
                   help="Un ou plusieurs GeoPackage de détections contrôlées (champ controle : passage / faux / passage découpé)")
    a.add_argument("--recouvrement", type=float, default=0.5)
    a.add_argument("--seg", action="store_true", help="Jeu de segmentation (étiquettes polygones)")
    a.add_argument("--polygones", nargs="+", default=None,
                   help="Seg : fichiers ..._peinture.gpkg corrigés (couche rectangles, a_verifier != oui)")
    a.add_argument("--part-validation", type=float, default=0.15)
    a.set_defaults(fonction=cmd_exporter)

    a = sp.add_parser("entrainer", help="Entraîner YOLO11 et exporter pour Deepness")
    a.add_argument("--donnees", required=True, help="data.yaml")
    a.add_argument("--sortie", required=True, help="Dossier des entraînements")
    a.add_argument("--nom", default="passages")
    a.add_argument("--modele", default="yolo11s.pt", help="Point de départ : yolo11s.pt ou un best.pt à affiner")
    a.add_argument("--epochs", type=int, default=100)
    a.add_argument("--batch", type=int, default=32)
    a.add_argument("--patience", type=int, default=30)
    a.add_argument("--seuil-deepness", type=float, default=0.3, help="Seuil de confiance écrit pour Deepness")
    a.add_argument("--cpu", dest="gpu", action="store_false", help="Forcer le CPU (très lent)")
    a.set_defaults(fonction=cmd_entrainer)

    a = sp.add_parser("detecter", help="Détecter sur la voirie et comparer à OSM")
    a.add_argument("--modele", required=True, help="best.pt (ou .onnx)")
    a.add_argument("--ortho", required=True)
    a.add_argument("--voirie", required=True)
    a.add_argument("--couche-voirie", default=None)
    a.add_argument("--sortie", required=True)
    a.add_argument("--emprise", default=None)
    a.add_argument("--centre", default=None)
    a.add_argument("--rayon", type=float, default=50.0)
    a.add_argument("--tampon", type=float, default=8.0)
    a.add_argument("--recouvrement", type=float, default=0.25)
    a.add_argument("--seuil", type=float, default=0.25)
    a.add_argument("--paquet", type=int, default=32, help="Tuiles traitées ensemble sur le GPU")
    a.add_argument("--distance-osm", type=float, default=10.0)
    a.add_argument("--sans-osm", action="store_true")
    a.add_argument("--osm-fichier", default=None)
    a.set_defaults(fonction=cmd_detecter)

    a = sp.add_parser("contours", help="Pourtour des passages avec SAM, à partir des boîtes")
    a.add_argument("--detections", required=True, help="GeoPackage de detecter (couche detections), contrôlé ou non")
    a.add_argument("--ortho", required=True)
    a.add_argument("--sortie", required=True)
    a.add_argument("--champ", default="controle", help="Champ du contrôle visuel")
    a.add_argument("--valeurs", default="passage", help="Valeurs gardées, séparées par des virgules")
    a.add_argument("--tout", action="store_true", help="Traiter toutes les détections, sans filtre")
    a.add_argument("--modele-sam", default="vit_h", choices=["vit_h", "vit_l", "vit_b"])
    a.add_argument("--modele-seg", default=None, help="best.pt YOLO-seg : remplace SAM")
    a.add_argument("--conf-seg", type=float, default=0.25, help="Confiance minimale des masques YOLO-seg")
    a.add_argument("--marge", type=float, default=3.0, help="Marge lue autour de la boîte (m)")
    a.add_argument("--marge-boite", type=float, default=0.5, help="Le contour ne dépasse pas la boîte de plus de (m)")
    a.add_argument("--fermeture", type=float, default=0.4, help="Soudure des bandes (m)")
    a.add_argument("--simplification", type=float, default=0.05, help="Simplification du contour (m)")
    a.add_argument("--ratio-min", type=float, default=0.25, help="Surface contour / boîte minimale")
    a.add_argument("--ratio-max", type=float, default=1.3, help="Surface contour / boîte maximale")
    a.add_argument("--fusion", type=float, default=1.0,
                   help="Distance (m) en dessous de laquelle deux contours sont le même passage (0 = pas de fusion)")
    a.add_argument("--sans-peinture", dest="peinture", action="store_false",
                   help="Ne pas réduire les contours à la peinture blanche")
    a.add_argument("--marge-peinture", type=float, default=0.3, help="Marge autour du contour où chercher la peinture (m)")
    a.add_argument("--ratio-blanc", type=float, default=1.8, help="Peinture = au moins N fois plus clair que l'enrobé voisin")
    a.add_argument("--ecart-blanc", type=float, default=40, help="Écart de clarté minimal peinture - enrobé (0-255)")
    a.add_argument("--fenetre-fond", type=float, default=1.5, help="Fenêtre de mesure de l'enrobé voisin (m)")
    a.add_argument("--soudure-bandes", type=float, default=0.4, help="Fermeture qui soude les bandes (m)")
    a.add_argument("--peinture-min", type=float, default=1.0, help="Surface minimale de peinture (m²)")
    a.set_defaults(fonction=cmd_contours)

    a = sp.add_parser("extraits", help="Diagnostic : extraits de l'ortho autour de chaque contour")
    a.add_argument("--contours", required=True)
    a.add_argument("--ortho", required=True)
    a.add_argument("--sortie", required=True)
    a.add_argument("--marge", type=float, default=2.0, help="Marge autour du contour (m)")
    a.set_defaults(fonction=cmd_extraits)

    a = sp.add_parser("resserrer", help="Réduire après coup les contours à la peinture blanche (sans SAM)")
    a.add_argument("--contours", required=True, help="Fichier contours_....gpkg (fusionné ou non)")
    a.add_argument("--ortho", required=True)
    a.add_argument("--marge-peinture", type=float, default=0.3, help="Marge autour du contour où chercher la peinture (m)")
    a.add_argument("--ratio-blanc", type=float, default=1.8, help="Peinture = au moins N fois plus clair que l'enrobé voisin")
    a.add_argument("--ecart-blanc", type=float, default=40, help="Écart de clarté minimal peinture - enrobé (0-255)")
    a.add_argument("--fenetre-fond", type=float, default=1.5, help="Fenêtre de mesure de l'enrobé voisin (m)")
    a.add_argument("--soudure-bandes", type=float, default=0.4, help="Fermeture qui soude les bandes (m)")
    a.add_argument("--peinture-min", type=float, default=1.0, help="Surface minimale de peinture (m²)")
    a.set_defaults(fonction=cmd_resserrer)

    a = sp.add_parser("fusionner", help="Fusionner après coup les contours d'un même passage (sans SAM)")
    a.add_argument("--contours", required=True, help="Fichier contours_....gpkg de l'étape contours")
    a.add_argument("--distance", type=float, default=1.0, help="Distance de regroupement (m)")
    a.set_defaults(fonction=cmd_fusionner)

    a = sp.add_parser("comparer", help="Fusionner les détections de deux modèles pour un contrôle unique")
    a.add_argument("--a", required=True, help="Détections du modèle A (gpkg de detecter)")
    a.add_argument("--b", required=True, help="Détections du modèle B")
    a.add_argument("--nom-a", default="A")
    a.add_argument("--nom-b", default="B")
    a.add_argument("--iou", type=float, default=0.3, help="Recouvrement minimal pour dire « même objet »")
    a.add_argument("--sortie", required=True)
    a.set_defaults(fonction=cmd_comparer)

    a = sp.add_parser("bilan", help="Précision et rappel des deux modèles après contrôle")
    a.add_argument("--comparaison", required=True, help="comparaison_....gpkg contrôlé")
    a.add_argument("--seuils", default="0.25,0.45,0.55,0.65,0.75")
    a.set_defaults(fonction=cmd_bilan)

    args = p.parse_args()
    args.fonction(args)


if __name__ == "__main__":
    main()
