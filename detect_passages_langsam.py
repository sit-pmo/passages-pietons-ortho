# -*- coding: utf-8 -*-
"""
Test de faisabilité : détection des passages piétons sur l'ortho, sans entraînement.

Méthode
-------
1. On lit la voirie de la commune (export GeoPackage de voirie_st_denis) et on crée
   un tampon autour des axes. Seules les tuiles de l'ortho qui touchent ce tampon
   sont calculées (gain de temps et beaucoup moins de faux positifs).
2. Pour chaque tuile, LangSAM (segment-geospatial) cherche les objets décrits par
   une requête texte (« zebra crossing » par défaut) :
   - GroundingDINO propose des boîtes avec un score ;
   - SAM découpe le contour de l'objet dans chaque boîte.
3. Les contours sont vectorisés en Lambert 93, filtrés (surface, tampon voirie),
   puis fusionnés quand ils se chevauchent (une même détection vue par deux tuiles).
4. Comparaison avec les points OSM highway=crossing (données publiques, ODbL) :
   - combien de passages OSM ont une détection à moins de N mètres ;
   - quelles détections sont « confirmées OSM » ou « à vérifier ».
   OSM n'est pas une vérité terrain : il manque des passages et certains sont
   « unmarked » (sans peinture). Les chiffres sont des indicateurs, pas une précision.

Sorties (dans --sortie)
-----------------------
- passages_AAAAMMJJ_HHMMSS.gpkg (un fichier par lancement), couches :
    detections   : polygones fusionnés, score max, nb de détections fusionnées, statut OSM
    boites       : boîtes brutes de GroundingDINO (pour comprendre ce que voit le modèle)
    osm_crossing : points OSM avec le champ « detecte » (oui/non)
    tuiles       : emprise des tuiles calculées
- bilan_AAAAMMJJ_HHMMSS.csv : chiffres du test (chaque chiffre vient de ce script, voir les commentaires).

Exécution : dans WSL (Ubuntu 24.04, GPU), via le lanceur PowerShell lancer_passages.ps1.
Aucune écriture en base : la voirie est lue depuis un fichier.
"""

import argparse
import csv
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from PIL import Image
from rasterio import features
from rasterio.windows import Window, from_bounds
from shapely.geometry import box, shape
from shapely.ops import unary_union

# Projection de travail : Lambert 93 (celle de l'ortho et de la voirie).
CRS_L93 = "EPSG:2154"


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------
def lire_arguments():
    """Lit les options de la ligne de commande (toutes ont une valeur par défaut sauf les fichiers)."""
    p = argparse.ArgumentParser(description="Détection des passages piétons avec LangSAM")
    p.add_argument("--ortho", required=True, help="Chemin de l'ortho (COG, GeoTIFF) en EPSG:2154")
    p.add_argument("--voirie", required=True, help="Fichier vecteur de la voirie (GeoPackage, shapefile...)")
    p.add_argument("--couche-voirie", default=None, help="Nom de la couche dans le GeoPackage (si plusieurs)")
    p.add_argument("--sortie", required=True, help="Dossier de sortie")
    p.add_argument("--emprise", default=None,
                   help="Limiter à une emprise 'xmin,ymin,xmax,ymax' en Lambert 93 (petit test)")
    p.add_argument("--centre", default=None,
                   help="Limiter à un carré autour d'un point 'x,y' en Lambert 93 (avec --rayon)")
    p.add_argument("--rayon", type=float, default=50.0, help="Demi-côté du carré autour de --centre, en mètres")
    p.add_argument("--max-tuiles", type=int, default=0,
                   help="Arrêter après N tuiles (0 = toutes). Utile pour mesurer le temps.")
    p.add_argument("--requete", default="zebra crossing",
                   help="Requête texte pour GroundingDINO (en anglais)")
    p.add_argument("--seuil-boite", type=float, default=0.25, help="box_threshold GroundingDINO")
    p.add_argument("--seuil-texte", type=float, default=0.25, help="text_threshold GroundingDINO")
    p.add_argument("--tampon", type=float, default=8.0,
                   help="Demi-largeur du tampon autour des axes de voirie, en mètres")
    p.add_argument("--taille-tuile", type=int, default=600, help="Taille des tuiles en pixels")
    p.add_argument("--recouvrement", type=float, default=0.2, help="Recouvrement des tuiles (0 à 0,5)")
    p.add_argument("--surface-min", type=float, default=3.0, help="Surface minimale d'une détection (m²)")
    p.add_argument("--surface-max", type=float, default=150.0, help="Surface maximale d'une détection (m²)")
    p.add_argument("--modele-sam", default="vit_h",
                   help="Modèle SAM : vit_h, vit_l, vit_b ou sam2-hiera-large/base-plus/small/tiny")
    p.add_argument("--distance-osm", type=float, default=10.0,
                   help="Distance max (m) entre une détection et un point OSM pour les apparier")
    p.add_argument("--sans-osm", action="store_true", help="Ne pas interroger OSM (pas d'accès internet)")
    p.add_argument("--osm-fichier", default=None,
                   help="Fichier de points OSM déjà téléchargé (GeoJSON), à la place de l'API Overpass")
    return p.parse_args()


# ---------------------------------------------------------------------------
# Zone de calcul
# ---------------------------------------------------------------------------
def preparer_zone(args):
    """Charge la voirie, la passe en Lambert 93 et renvoie le tampon (une seule géométrie)."""
    voirie = gpd.read_file(args.voirie, layer=args.couche_voirie)
    if voirie.crs is None:
        raise SystemExit("La couche de voirie n'a pas de projection : la définir dans QGIS avant export.")
    voirie = voirie.to_crs(CRS_L93)
    # Les géométries de voirie_st_denis sont en LineStringZ : le Z ne sert à rien ici.
    voirie["geometry"] = voirie.geometry.force_2d()
    print(f"Voirie : {len(voirie)} tronçons, {voirie.length.sum() / 1000:.1f} km d'axes")

    zone = unary_union(voirie.buffer(args.tampon).values)
    if args.centre:
        # Formats acceptés : "359458.3,6559069.6" ou, copié de QGIS en français, "359458,3 6559069,6"
        # (virgule décimale, espace entre X et Y).
        texte = args.centre.strip()
        if " " in texte or ";" in texte:
            morceaux = texte.replace(";", " ").split()
            x, y = [float(v.replace(",", ".")) for v in morceaux[:2]]
        else:
            x, y = [float(v) for v in texte.split(",")]
        args.emprise = f"{x - args.rayon},{y - args.rayon},{x + args.rayon},{y + args.rayon}"
    if args.emprise:
        xmin, ymin, xmax, ymax = [float(v) for v in args.emprise.split(",")]
        zone = zone.intersection(box(xmin, ymin, xmax, ymax))
        if zone.is_empty:
            raise SystemExit("L'emprise demandée ne touche pas la voirie.")
    print(f"Zone de calcul (tampon {args.tampon} m) : {zone.area / 10000:.1f} ha")
    return zone


def lister_tuiles(src, zone, taille, recouvrement):
    """Découpe l'ortho en fenêtres régulières et garde celles qui touchent la zone.

    On parcourt seulement l'emprise de la zone (pas toute l'île).
    Renvoie une liste de (fenêtre rasterio, rectangle shapely en Lambert 93).
    """
    pas = max(1, int(taille * (1 - recouvrement)))
    # Fenêtre de l'ortho qui couvre l'emprise de la zone, arrondie aux pixels.
    fen = from_bounds(*zone.bounds, transform=src.transform).round_offsets().round_lengths()
    col0, lig0 = max(0, int(fen.col_off)), max(0, int(fen.row_off))
    col1 = min(src.width, int(fen.col_off + fen.width))
    lig1 = min(src.height, int(fen.row_off + fen.height))

    # Index spatial préparé pour tester vite l'intersection.
    from shapely.prepared import prep
    zone_p = prep(zone)

    tuiles = []
    for lig in range(lig0, lig1, pas):
        for col in range(col0, col1, pas):
            w = Window(col, lig, min(taille, src.width - col), min(taille, src.height - lig))
            rect = box(*rasterio.windows.bounds(w, src.transform))
            if zone_p.intersects(rect):
                tuiles.append((w, rect))
    return tuiles


# ---------------------------------------------------------------------------
# Détection
# ---------------------------------------------------------------------------
def charger_modele(nom_sam):
    """Charge LangSAM (GroundingDINO + SAM). Téléchargement des poids au premier lancement."""
    import torch
    from samgeo.text_sam import LangSAM

    if torch.cuda.is_available():
        print(f"GPU : {torch.cuda.get_device_name(0)}")
    else:
        print("ATTENTION : pas de GPU visible, le calcul sera très lent sur CPU.")
    return LangSAM(model_type=nom_sam)


def lire_tuile(src, fenetre):
    """Lit une tuile en RVB 8 bits. Renvoie None si la tuile est vide (hors ortho / masquée)."""
    rvb = src.read([1, 2, 3], window=fenetre, boundless=False)
    if rvb.size == 0 or not rvb.any():
        return None
    # Le masque interne du COG : pixels sans donnée -> on ne les compte pas.
    masque = src.read_masks(1, window=fenetre)
    if masque.max() == 0:
        return None
    return Image.fromarray(np.transpose(rvb, (1, 2, 0)).astype(np.uint8))


def detecter_tuile(sam, image, transform_tuile, args, num_tuile):
    """Lance LangSAM sur une tuile et renvoie (liste de polygones, liste de boîtes) en Lambert 93."""
    import torch

    # source=None : LangSAM travaille sur l'image PIL passée, pas sur un fichier.
    sam.source = None
    res = sam.predict(image, args.requete, args.seuil_boite, args.seuil_texte, return_results=True)
    if res is None:
        return [], []
    masques, boites, phrases, scores = res
    if boites is None or len(boites) == 0:
        return [], []

    polys, rects = [], []
    for i in range(len(boites)):
        score = float(scores[i])
        phrase = str(phrases[i])

        # Boîte GroundingDINO en pixels (x0, y0, x1, y1) -> coordonnées Lambert 93.
        x0, y0, x1, y1 = [float(v) for v in boites[i]]
        X0, Y0 = transform_tuile * (x0, y0)
        X1, Y1 = transform_tuile * (x1, y1)
        rects.append({"geometry": box(min(X0, X1), min(Y0, Y1), max(X0, X1), max(Y0, Y1)),
                      "score": score, "phrase": phrase, "tuile": num_tuile})

        # Masque SAM (tenseur torch pour SAM 1, tableau numpy pour SAM 2).
        m = masques[i]
        if isinstance(m, torch.Tensor):
            m = m.cpu().numpy()
        m = np.squeeze(np.asarray(m)).astype(np.uint8)
        if m.ndim != 2 or m.max() == 0:
            continue
        # Vectorisation du masque avec le géoréférencement de la tuile.
        for geom, val in features.shapes(m, mask=m > 0, transform=transform_tuile):
            if val:
                polys.append({"geometry": shape(geom), "score": score,
                              "phrase": phrase, "tuile": num_tuile})
    return polys, rects


def fusionner(detections, zone, args):
    """Filtre les polygones bruts puis fusionne ceux qui se chevauchent.

    Une même bande peinte est souvent vue par 2 ou 4 tuiles (recouvrement) :
    on fusionne les polygones qui se touchent et on garde le score maximal.
    """
    if detections.empty:
        return detections
    det = detections.copy()
    det["geometry"] = det.geometry.buffer(0)  # répare les polygones invalides éventuels
    # Le centre de la détection doit tomber dans le tampon voirie.
    det = det[det.geometry.representative_point().within(zone)]

    # Regroupement des polygones qui se touchent (composantes connexes).
    union = unary_union(det.geometry.values)
    morceaux = list(union.geoms) if hasattr(union, "geoms") else [union]
    groupes = gpd.GeoDataFrame(geometry=morceaux, crs=CRS_L93)
    groupes["id"] = range(1, len(groupes) + 1)
    jointure = gpd.sjoin(det, groupes, predicate="intersects", how="inner")
    stats = jointure.groupby("id").agg(score_max=("score", "max"), nb_vues=("score", "size"),
                                       phrase=("phrase", "first")).reset_index()
    groupes = groupes.merge(stats, on="id", how="left")
    groupes["surface_m2"] = groupes.area.round(1)
    # Filtre de surface : un passage fait en général quelques m² à quelques dizaines de m².
    groupes = groupes[(groupes.surface_m2 >= args.surface_min) & (groupes.surface_m2 <= args.surface_max)]
    return groupes.reset_index(drop=True)


# ---------------------------------------------------------------------------
# OSM
# ---------------------------------------------------------------------------
def charger_osm(zone, args):
    """Récupère les nœuds highway=crossing dans l'emprise de la zone (API Overpass, données publiques).

    On interroge par rectangle (emprise de la voirie) pour ne pas dépendre d'un code commune.
    """
    if args.osm_fichier:
        osm = gpd.read_file(args.osm_fichier).to_crs(CRS_L93)
    else:
        emprise = gpd.GeoSeries([box(*zone.bounds)], crs=CRS_L93).to_crs("EPSG:4326").total_bounds
        sud, ouest, nord, est = emprise[1], emprise[0], emprise[3], emprise[2]
        requete = f'[out:json][timeout:60];node["highway"="crossing"]({sud},{ouest},{nord},{est});out;'
        data = urllib.parse.urlencode({"data": requete}).encode()
        # Plusieurs serveurs Overpass publics : si le premier est saturé (erreur 504), on essaie le suivant.
        serveurs = ["https://overpass-api.de/api/interpreter",
                    "https://overpass.kumi.systems/api/interpreter",
                    "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
        elements, derniere_erreur = None, None
        for url in serveurs:
            try:
                req = urllib.request.Request(url, data=data, headers={"User-Agent": "test-passages-pietons"})
                with urllib.request.urlopen(req, timeout=90) as r:
                    elements = json.load(r)["elements"]
                print(f"OSM : {len(elements)} points highway=crossing reçus de {url}")
                break
            except Exception as e:
                print(f"OSM : échec sur {url} ({e}), serveur suivant...")
                derniere_erreur = e
        if elements is None:
            raise RuntimeError(f"aucun serveur Overpass n'a répondu ({derniere_erreur})")
        lignes = [{"osm_id": e["id"],
                   "crossing": e.get("tags", {}).get("crossing", ""),
                   "crossing_markings": e.get("tags", {}).get("crossing:markings", ""),
                   "lon": e["lon"], "lat": e["lat"]} for e in elements]
        osm = gpd.GeoDataFrame(lignes, geometry=gpd.points_from_xy([l["lon"] for l in lignes],
                                                                   [l["lat"] for l in lignes]),
                               crs="EPSG:4326").to_crs(CRS_L93)
    # On garde seulement les points dans la zone calculée (sinon ils comptent comme « non détectés »).
    osm = osm[osm.within(zone)].copy()
    # Les passages « unmarked » n'ont pas de peinture : on ne peut pas les voir sur l'ortho.
    if "crossing" not in osm.columns:
        osm["crossing"] = ""
    osm["peint"] = np.where(osm["crossing"].astype(str).isin(["unmarked", "no"]), "non", "oui/inconnu")
    return osm


def comparer_osm(detections, osm, distance):
    """Apparie détections et points OSM à moins de `distance` mètres, dans les deux sens."""
    osm = osm.copy()
    if detections.empty or osm.empty:
        osm["detecte"] = "non"
        detections = detections.copy()
        detections["statut_osm"] = "a_verifier"
        return detections, osm
    proche = detections.geometry.buffer(distance)
    osm["detecte"] = np.where(osm.geometry.apply(lambda p: proche.intersects(p).any()), "oui", "non")
    zone_osm = unary_union(osm.geometry.buffer(distance).values)
    detections = detections.copy()
    detections["statut_osm"] = np.where(detections.intersects(zone_osm), "confirme_osm", "a_verifier")
    return detections, osm


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------
def main():
    args = lire_arguments()
    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    # Un fichier par lancement, horodaté : jamais d'écrasement, et pas de blocage
    # si un résultat précédent est ouvert dans QGIS (Windows verrouille le fichier).
    horodatage = time.strftime("%Y%m%d_%H%M%S")
    gpkg = sortie / f"passages_{horodatage}.gpkg"
    fichier_bilan = sortie / f"bilan_{horodatage}.csv"
    debut = time.time()

    zone = preparer_zone(args)

    with rasterio.open(args.ortho) as src:
        if src.crs is None or src.crs.to_epsg() != 2154:
            raise SystemExit(f"L'ortho doit être en EPSG:2154 (trouvé : {src.crs}).")
        print(f"Ortho : {src.width} x {src.height} px, résolution {src.res[0]:.2f} m")

        tuiles = lister_tuiles(src, zone, args.taille_tuile, args.recouvrement)
        # Nombre total de tuiles de la zone, affiché même en mode test pour estimer la durée complète.
        print(f"Tuiles dans toute la zone : {len(tuiles)}")
        if args.max_tuiles:
            tuiles = tuiles[: args.max_tuiles]
        print(f"Tuiles à calculer : {len(tuiles)} ({args.taille_tuile} px, recouvrement {args.recouvrement:.0%})")

        sam = charger_modele(args.modele_sam)
        t_modele = time.time()

        polys, rects, emprises = [], [], []
        for n, (fenetre, rect) in enumerate(tuiles, start=1):
            image = lire_tuile(src, fenetre)
            emprises.append({"geometry": rect, "tuile": n, "vide": image is None})
            if image is None:
                continue
            p, r = detecter_tuile(sam, image, src.window_transform(fenetre), args, n)
            polys += p
            rects += r
            if n % 50 == 0 or n == len(tuiles):
                ecoule = time.time() - t_modele
                print(f"  {n}/{len(tuiles)} tuiles, {len(rects)} boîtes, "
                      f"{ecoule / n:.2f} s/tuile, reste ~{ecoule / n * (len(tuiles) - n) / 60:.0f} min")

    # --- Mise en forme des résultats ---
    brut = gpd.GeoDataFrame(polys, geometry="geometry", crs=CRS_L93) if polys else \
        gpd.GeoDataFrame({"score": [], "phrase": [], "tuile": []}, geometry=[], crs=CRS_L93)
    detections = fusionner(brut, zone, args)
    boites = gpd.GeoDataFrame(rects, geometry="geometry", crs=CRS_L93) if rects else None
    tuiles_gdf = gpd.GeoDataFrame(emprises, geometry="geometry", crs=CRS_L93)

    # --- Comparaison OSM (facultative) ---
    osm = None
    if not args.sans_osm:
        try:
            osm = charger_osm(zone, args)
            detections, osm = comparer_osm(detections, osm, args.distance_osm)
        except Exception as e:  # pas d'internet, Overpass saturé...
            print(f"OSM non chargé ({e}). Relancer avec --osm-fichier ou --sans-osm.")
            osm = None

    # --- Écriture ---
    if not detections.empty:
        detections.to_file(gpkg, layer="detections", driver="GPKG")
    if boites is not None:
        boites.to_file(gpkg, layer="boites", driver="GPKG")
    tuiles_gdf.to_file(gpkg, layer="tuiles", driver="GPKG")
    if osm is not None and not osm.empty:
        osm.to_file(gpkg, layer="osm_crossing", driver="GPKG")

    # --- Bilan chiffré : chaque ligne indique d'où vient le chiffre ---
    duree = time.time() - debut
    bilan = [
        ("requete", args.requete, "paramètre --requete"),
        ("seuil_boite / seuil_texte", f"{args.seuil_boite} / {args.seuil_texte}", "paramètres"),
        ("taille_tuile_px", args.taille_tuile, "paramètre --taille-tuile"),
        ("emprise", args.emprise or "toute la voirie", "paramètres --centre/--rayon ou --emprise"),
        ("tuiles_calculees", len(tuiles), "lister_tuiles()"),
        ("boites_brutes", len(rects), "sorties GroundingDINO"),
        ("detections_fusionnees", len(detections), "fusionner() : tampon + surface + fusion"),
        ("duree_totale_min", round(duree / 60, 1), "chronomètre du script"),
    ]
    if osm is not None:
        peints = osm[osm.peint == "oui/inconnu"]
        bilan += [
            ("osm_crossing_dans_zone", len(osm), "Overpass highway=crossing dans le tampon"),
            ("osm_peints_ou_inconnus", len(peints), "crossing différent de unmarked/no"),
            ("osm_peints_detectes", int((peints.detecte == "oui").sum()),
             f"détection à moins de {args.distance_osm} m"),
            ("detections_confirmees_osm", int((detections.get("statut_osm") == "confirme_osm").sum())
             if not detections.empty else 0, f"point OSM à moins de {args.distance_osm} m"),
            ("detections_a_verifier", int((detections.get("statut_osm") == "a_verifier").sum())
             if not detections.empty else 0, "pas de point OSM proche : contrôle visuel"),
        ]
    with open(fichier_bilan, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["indicateur", "valeur", "source"])
        w.writerows(bilan)

    print("\n=== Bilan ===")
    for nom, val, _ in bilan:
        print(f"{nom:28s} {val}")
    print(f"\nRésultats : {gpkg}\nBilan     : {fichier_bilan}")


if __name__ == "__main__":
    main()
