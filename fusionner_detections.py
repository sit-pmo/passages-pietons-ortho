#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fusionne les détections d'un territoire (detections_<INSEE>.gpkg, écrits par lancer_territoire.ps1)
en un seul GeoPackage, pour le contrôle dans QGIS.

- Couche « detections » : toutes les boîtes, avec la colonne code_insee (commune d'origine).
  La voirie d'une commune déborde de 50 m sur ses voisines : un passage en limite peut donc être
  détecté deux fois. Quand deux boîtes de communes différentes se recouvrent (IoU >= 0,3, même
  règle que la suppression des doublons de yolo_passages.py), on garde la plus sûre.
- Couche « osm_crossing » : passages OSM de toutes les communes, sans doublon (même géométrie).

Les fichiers par commune ne sont pas modifiés. Rien n'est écrit en base.
"""

import argparse
import re
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

CRS_L93 = "EPSG:2154"
IOU_DOUBLON = 0.3


def lire_couche(fichier, couche):
    """Lit une couche si elle existe (une commune sans détection n'a pas de couche detections)."""
    if couche not in [c[0] for c in pyogrio.list_layers(fichier)]:
        return None
    return gpd.read_file(fichier, layer=couche).to_crs(CRS_L93)


def retirer_doublons_limites(det):
    """Retire les boîtes en double entre deux communes voisines (on garde la plus haute confiance)."""
    det = det.sort_values("confiance", ascending=False).reset_index(drop=True)
    index = det.sindex
    retirees = set()
    for i, g in enumerate(det.geometry):
        if i in retirees:
            continue
        for j in index.query(g, predicate="intersects"):
            # Seulement des boîtes moins sûres (j > i) et d'une autre commune
            if j <= i or j in retirees or det.code_insee.iat[j] == det.code_insee.iat[i]:
                continue
            h = det.geometry.iat[j]
            inter = g.intersection(h).area
            union = g.area + h.area - inter
            if union > 0 and inter / union >= IOU_DOUBLON:
                retirees.add(j)
    return det.drop(index=sorted(retirees)).reset_index(drop=True), len(retirees)


def main():
    p = argparse.ArgumentParser(description="Fusion des detections_<INSEE>.gpkg d'un territoire")
    p.add_argument("--dossier", required=True, help="Dossier contenant les detections_<INSEE>.gpkg")
    p.add_argument("--sortie", required=True, help="GeoPackage fusionné à écrire (remplacé s'il existe)")
    args = p.parse_args()

    fichiers = sorted(f for f in Path(args.dossier).glob("detections_*.gpkg")
                      if re.fullmatch(r"detections_[0-9AB]{5}", f.stem))
    if not fichiers:
        raise SystemExit("Aucun fichier detections_<INSEE>.gpkg dans le dossier.")

    dets, osms = [], []
    for f in fichiers:
        insee = f.stem.split("_")[1]
        d = lire_couche(f, "detections")
        if d is not None and not d.empty:
            d.insert(0, "code_insee", insee)
            dets.append(d)
        o = lire_couche(f, "osm_crossing")
        if o is not None and not o.empty:
            osms.append(o)

    sortie = Path(args.sortie)
    # Un fichier fusionné déjà contrôlé dans QGIS (champ controle rempli) n'est jamais écrasé :
    # la nouvelle fusion va à côté, dans <nom>_nouveau.gpkg
    if sortie.exists():
        ancien = lire_couche(sortie, "detections")
        if ancien is not None and "controle" in ancien.columns and ancien["controle"].notna().any():
            sortie = sortie.with_name(sortie.stem + "_nouveau.gpkg")
            print(f"Le fichier fusionné est déjà contrôlé : il est gardé tel quel, nouvelle fusion dans {sortie.name}")
    tmp = sortie.with_name(sortie.stem + "_en_cours.gpkg")
    if tmp.exists():
        tmp.unlink()

    nb = 0
    if dets:
        det = gpd.GeoDataFrame(pd.concat(dets, ignore_index=True), geometry="geometry", crs=CRS_L93)
        avant = len(det)
        det, retirees = retirer_doublons_limites(det)
        det.to_file(tmp, layer="detections", driver="GPKG")
        nb = len(det)
        print(f"Détections : {nb} (sur {avant} ; {retirees} doublons en limite de commune retirés)")
    if osms:
        osm = gpd.GeoDataFrame(pd.concat(osms, ignore_index=True), geometry="geometry", crs=CRS_L93)
        osm = osm[~osm.geometry.to_wkb().duplicated()].reset_index(drop=True)
        osm.to_file(tmp, layer="osm_crossing", driver="GPKG")
        print(f"Passages OSM : {len(osm)}")
    if not tmp.exists():
        raise SystemExit("Aucune détection ni passage OSM à fusionner.")
    tmp.replace(sortie)
    print(f"{len(fichiers)} communes fusionnées : {sortie}")


if __name__ == "__main__":
    main()
