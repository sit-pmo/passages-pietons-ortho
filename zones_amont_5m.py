# -*- coding: utf-8 -*-
"""
zones_amont_5m.py : zones de 5 m en amont des passages piétons (loi LOM, art. L118-5-1 CVR).

Principe (méthode 1 + méthode 3 de la note « Stationnement à 5 m des passages piétons ») :
  1. on lit les rectangles de passages détectés (couche `rectangles` des GeoPackage finaux) ;
  2. on télécharge les tronçons de route de la BD TOPO (Géoplateforme IGN, WFS) autour des passages ;
  3. pour chaque passage, on prend le tronçon qui le traverse, sa direction locale et son sens
     de circulation, puis on trace la zone de 5 m « en amont dans le sens de la circulation »
     (code de la route, R417-11) de chaque côté concerné :
        - double sens : une zone par demi-chaussée, de part et d'autre du passage (en quinconce) ;
        - sens unique : deux zones (gauche et droite), toutes deux avant le passage ;
  4. (option) on télécharge les voies OSM et leurs étiquettes de stationnement le long des voies
     (parking:left / parking:right / parking:both, et l'ancien schéma parking:lane:*) et on
     reporte sur chaque zone la valeur du côté correspondant ;
  5. on écrit un GeoPackage : couche `zones_5m` (à contrôler à l'œil) et couche `passages`.

Rien n'est écrit en base. Données : BD TOPO (Licence Ouverte), OSM (ODbL), passages (données internes).

Exemples (PowerShell) :
  python zones_amont_5m.py --passages contours_20261211_111241.gpkg --sortie zones_st_denis.gpkg
  python zones_amont_5m.py --passages ... --sortie ... --sans-osm      # sans OpenStreetMap
  python zones_amont_5m.py --passages ... --sortie ... --distance 8    # 8 m au lieu de 5
"""

import argparse
import json
import math
import sys
import time
import urllib.parse
import urllib.request

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Polygon, Point
from shapely.ops import substring

CRS_L93 = "EPSG:2154"

# Natures BD TOPO gardées : routes circulées par les voitures (sentiers, chemins et bacs écartés).
NATURES_ROUTE = {
    "Route à 1 chaussée", "Route à 2 chaussées", "Rond-point", "Bretelle",
    "Type autoroutier", "Route empierrée",
}

WFS_GEOPF = "https://data.geopf.fr/wfs/ows"
# Serveurs Overpass essayés dans l'ordre (le premier répond parfois 504 aux heures chargées).
SERVEURS_OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]


# ----------------------------------------------------------------------------------------------
# Lecture des données
# ----------------------------------------------------------------------------------------------

def lire_passages(chemin, couche="rectangles", exclure_a_verifier=False):
    """Lit les passages (rectangles ou contours), en Lambert 93.

    On écarte ceux contrôlés comme faux (champ controle = faux). Ceux marqués a_verifier = oui
    (calage sur les bandes incertain) sont gardés, sauf avec exclure_a_verifier : à La Brée ce
    champ a servi à marquer les passages écartés, ailleurs c'est un simple signalement.
    """
    p = gpd.read_file(chemin, layer=couche).to_crs(CRS_L93)
    n0 = len(p)
    if "controle" in p.columns:
        p = p[~p["controle"].astype(str).str.lower().eq("faux")]
    if exclure_a_verifier and "a_verifier" in p.columns:
        p = p[~p["a_verifier"].astype(str).str.lower().eq("oui")]
    print(f"Passages ({couche}) : {n0} lus, {n0 - len(p)} écartés, {len(p)} gardés")
    p = p[p.geometry.notna() & ~p.geometry.is_empty].copy()
    # Identifiant stable pour relier zones et passages (num s'il existe, sinon numéro de ligne)
    p["id_passage"] = p["num"].astype(str) if "num" in p.columns else (p.index + 1).astype(str)
    return p.reset_index(drop=True)


def telecharger_bdtopo(emprise, marge=100):
    """Télécharge les tronçons de route BD TOPO dans l'emprise (+ marge en m), par pages de 5 000."""
    x0, y0, x1, y1 = emprise
    bbox = f"{x0 - marge},{y0 - marge},{x1 + marge},{y1 + marge},{CRS_L93}"
    morceaux, debut = [], 0
    while True:
        params = {
            "SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature",
            "TYPENAMES": "BDTOPO_V3:troncon_de_route", "SRSNAME": CRS_L93,
            "BBOX": bbox, "OUTPUTFORMAT": "application/json",
            "COUNT": 5000, "STARTINDEX": debut,
        }
        url = WFS_GEOPF + "?" + urllib.parse.urlencode(params)
        with urllib.request.urlopen(url, timeout=120) as r:
            page = gpd.read_file(r.read().decode("utf-8"))
        morceaux.append(page)
        if len(page) < 5000:
            break
        debut += 5000
    t = pd.concat(morceaux, ignore_index=True)
    t = gpd.GeoDataFrame(t, geometry="geometry", crs=CRS_L93)
    # Géométries 3D -> 2D (le Z ne sert pas ici)
    t["geometry"] = t.geometry.force_2d()
    t = t[t["nature"].isin(NATURES_ROUTE)].copy()
    print(f"BD TOPO : {len(t)} tronçons de route gardés")
    return t.reset_index(drop=True)


def telecharger_osm(emprise_l93, marge=100):
    """Télécharge les voies OSM (highway) de l'emprise avec leurs étiquettes, via Overpass.

    Renvoie un GeoDataFrame en Lambert 93, ou None si aucun serveur ne répond.
    """
    x0, y0, x1, y1 = emprise_l93
    coin = gpd.GeoSeries([Point(x0 - marge, y0 - marge), Point(x1 + marge, y1 + marge)],
                         crs=CRS_L93).to_crs("EPSG:4326")
    s, o, n, e = coin.iloc[0].y, coin.iloc[0].x, coin.iloc[1].y, coin.iloc[1].x
    requete = f"""[out:json][timeout:120];
way["highway"]({s},{o},{n},{e});
out tags geom;"""
    donnees = None
    for serveur in SERVEURS_OVERPASS:
        try:
            corps = urllib.parse.urlencode({"data": requete}).encode()
            req = urllib.request.Request(serveur, data=corps,
                                         headers={"User-Agent": "zones-amont-5m/1.0"})
            with urllib.request.urlopen(req, timeout=180) as r:
                donnees = json.loads(r.read().decode("utf-8"))
            print(f"OSM : réponse de {serveur}")
            break
        except Exception as err:  # serveur saturé ou injoignable : on passe au suivant
            print(f"OSM : {serveur} indisponible ({err}), serveur suivant…")
            time.sleep(2)
    if donnees is None:
        print("OSM : aucun serveur n'a répondu, croisement OSM ignoré")
        return None
    lignes = []
    for el in donnees.get("elements", []):
        if el.get("type") != "way" or "geometry" not in el:
            continue
        coords = [(pt["lon"], pt["lat"]) for pt in el["geometry"]]
        if len(coords) < 2:
            continue
        lignes.append({"osm_id": el["id"], "tags": el.get("tags", {}),
                       "highway": el.get("tags", {}).get("highway"),
                       "geometry": LineString(coords)})
    if not lignes:
        return None
    w = gpd.GeoDataFrame(lignes, geometry="geometry", crs="EPSG:4326").to_crs(CRS_L93)
    # Les voies piétonnes / chemins ne portent pas de stationnement le long de la voie
    w = w[~w["highway"].isin(["footway", "path", "cycleway", "steps", "pedestrian", "track",
                               "bridleway", "corridor", "proposed", "construction"])]
    # Contrôle : combien de voies portent une étiquette de stationnement le long de la voie ?
    nb_parking = w["tags"].apply(lambda t: any(k.startswith("parking:") for k in t)).sum()
    print(f"OSM : {len(w)} voies, dont {nb_parking} avec une étiquette parking:*")
    return w.reset_index(drop=True)


# ----------------------------------------------------------------------------------------------
# Géométrie
# ----------------------------------------------------------------------------------------------

def direction_locale(ligne, point, pas=3.0):
    """Abscisse du point projeté sur la ligne et vecteur unitaire de la ligne autour de ce point."""
    s = ligne.project(point)
    a = ligne.interpolate(max(s - pas, 0))
    b = ligne.interpolate(min(s + pas, ligne.length))
    dx, dy = b.x - a.x, b.y - a.y
    norme = math.hypot(dx, dy) or 1.0
    return s, np.array([dx / norme, dy / norme])


def axes_rectangle(rect):
    """Axes du rectangle orienté minimal : (vecteur unitaire du petit côté, rapport long/court).

    Sur un passage piéton, les bandes sont parallèles à la route et le passage s'étend
    en travers de la chaussée : le petit côté du rectangle suit en général la route.
    """
    r = rect.minimum_rotated_rectangle
    c = np.array(r.exterior.coords)[:3]
    v1, v2 = c[1] - c[0], c[2] - c[1]
    l1, l2 = np.linalg.norm(v1), np.linalg.norm(v2)
    if min(l1, l2) == 0:
        return None, 1.0
    court = v1 / l1 if l1 < l2 else v2 / l2
    return court, max(l1, l2) / min(l1, l2)


def troncon_du_passage(rect, troncons, index, rayon=8.0, ratio_min=1.3):
    """Choisit le tronçon BD TOPO que traverse le passage.

    Candidats : tronçons à moins de `rayon` m du passage (l'axe BD TOPO est parfois décalé
    de plusieurs mètres). Si le rectangle est nettement allongé (rapport >= ratio_min), on garde
    le tronçon le plus parallèle au petit côté du rectangle (donc à la route) ; sinon le plus
    proche. Renvoie (indice, nombre de candidats, direction du rectangle ou None).
    """
    c = rect.centroid
    zone = rect.buffer(rayon)
    candidats = [i for i in index.query(zone) if troncons.geometry.iloc[i].intersects(zone)]
    if not candidats:
        return None, 0, None
    court, ratio = axes_rectangle(rect)
    if court is not None and ratio >= ratio_min:
        def score(i):
            _, d = direction_locale(troncons.geometry.iloc[i], c)
            alignement = abs(float(d @ court))           # 1 = parallèle à la route du passage
            dist = troncons.geometry.iloc[i].distance(c)
            return alignement - dist / (4 * rayon)       # léger malus pour les tronçons éloignés
        meilleur = max(candidats, key=score)
        return meilleur, len(candidats), court
    meilleur = min(candidats, key=lambda i: troncons.geometry.iloc[i].distance(c))
    return meilleur, len(candidats), None


def rectangle_local(origine, d, s0, s1, t0, t1):
    """Rectangle dans le repère local (s le long de la route, t vers la gauche du sens direct)."""
    n = np.array([-d[1], d[0]])  # normale à gauche du sens de numérisation
    coins = [origine + d * s + n * t for s, t in [(s0, t0), (s1, t0), (s1, t1), (s0, t1)]]
    return Polygon([tuple(c) for c in coins])


def zones_du_passage(rect, ligne, sens, distance, marge_trottoir, dir_rect=None):
    """Trace les zones amont d'un passage.

    Repère local centré sur le passage (l'axe BD TOPO peut être décalé) : s le long de la route,
    orienté comme la numérisation du tronçon BD TOPO, t vers la gauche. Direction de la route :
    petit côté du rectangle s'il est allongé (plus fidèle à la photo), sinon tronçon BD TOPO.
    En France on roule à droite :
      - le flux « sens direct » longe le côté droit (t < 0), son amont est s < s_min ;
      - le flux « sens inverse » longe le côté gauche (t > 0), son amont est s > s_max.
    Renvoie une liste de dicts {cote_axe, flux, geometry}.
    """
    centre = rect.centroid
    _, d_troncon = direction_locale(ligne, centre)
    d = d_troncon
    if dir_rect is not None:
        # même direction que le rectangle, même sens que la numérisation du tronçon
        d = dir_rect if float(dir_rect @ d_troncon) >= 0 else -dir_rect
    origine = np.array([centre.x, centre.y])
    n = np.array([-d[1], d[0]])

    # Étendue du rectangle dans le repère local
    xy = np.array(rect.exterior.coords) - origine
    s_proj, t_proj = xy @ d, xy @ n
    s_min, s_max = s_proj.min(), s_proj.max()

    # Demi-largeur de chaussée = demi-longueur du passage ; la zone déborde sur le trottoir
    bord = np.abs(t_proj).max() + marge_trottoir

    if sens == "Sens direct":
        cas = [("droite", "sens direct", (s_min - distance, s_min), (-bord, 0)),
               ("gauche", "sens direct", (s_min - distance, s_min), (0, bord))]
    elif sens == "Sens inverse":
        cas = [("droite", "sens inverse", (s_max, s_max + distance), (-bord, 0)),
               ("gauche", "sens inverse", (s_max, s_max + distance), (0, bord))]
    else:  # double sens, ou sens inconnu traité comme double sens
        cas = [("droite", "sens direct", (s_min - distance, s_min), (-bord, 0)),
               ("gauche", "sens inverse", (s_max, s_max + distance), (0, bord))]

    return [{"cote_axe": cote, "flux": flux,
             "geometry": rectangle_local(origine, d, s0, s1, t0, t1)}
            for cote, flux, (s0, s1), (t0, t1) in cas]


# ----------------------------------------------------------------------------------------------
# Croisement OSM
# ----------------------------------------------------------------------------------------------

def stationnement_osm(tags, cote):
    """Valeur de stationnement OSM pour un côté de voie ('left' / 'right').

    Nouveau schéma (Street parking) : parking:left / parking:right / parking:both.
    Ancien schéma : parking:lane:left / :right / :both. Renvoie (valeur, clé) ou (None, None).
    """
    for cle in (f"parking:{cote}", "parking:both", f"parking:lane:{cote}", "parking:lane:both"):
        if cle in tags:
            return tags[cle], cle
    return None, None


def croiser_osm(zones, osm, dist_max=8.0):
    """Reporte sur chaque zone le stationnement OSM du côté de la voie où elle se trouve.

    Pour chaque zone : voie OSM la plus proche du milieu de la bordure de la zone côté axe,
    à moins de dist_max m ; on regarde de quel côté de cette voie (gauche/droite de son sens
    de numérisation) se trouve le centre de la zone, puis on lit l'étiquette de ce côté.
    """
    osm_index = osm.sindex
    vals, cles, ids, cotes = [], [], [], []
    for _, z in zones.iterrows():
        c = z.geometry.centroid
        proches = list(osm_index.query(c.buffer(dist_max)))
        if not proches:
            vals.append("pas de voie OSM"); cles.append(None); ids.append(None); cotes.append(None)
            continue
        i = min(proches, key=lambda k: osm.geometry.iloc[k].distance(c))
        ligne = osm.geometry.iloc[i]
        s, d = direction_locale(ligne, c)
        p = ligne.interpolate(s)
        # Produit vectoriel : > 0 = centre à gauche de la voie OSM
        prod = d[0] * (c.y - p.y) - d[1] * (c.x - p.x)
        cote = "left" if prod > 0 else "right"
        v, k = stationnement_osm(osm["tags"].iloc[i], cote)
        vals.append(v if v is not None else "non renseigné")
        cles.append(k); ids.append(int(osm["osm_id"].iloc[i])); cotes.append(cote)
    zones["osm_stationnement"] = vals
    zones["osm_cle"] = cles
    zones["osm_way_id"] = ids
    zones["osm_cote"] = cotes
    return zones


# ----------------------------------------------------------------------------------------------
# Programme principal
# ----------------------------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--passages", required=True, help="GeoPackage des passages (couche rectangles)")
    ap.add_argument("--couche", default="rectangles", help="Couche des passages (défaut : rectangles)")
    ap.add_argument("--sortie", required=True, help="GeoPackage de sortie")
    ap.add_argument("--distance", type=float, default=5.0, help="Longueur de la zone amont en m (défaut 5)")
    ap.add_argument("--marge-trottoir", type=float, default=2.0,
                    help="Débord de la zone au-delà du bord de chaussée, en m (défaut 2)")
    ap.add_argument("--exclure-a-verifier", action="store_true",
                    help="Écarter aussi les passages a_verifier = oui (convention de La Brée)")
    ap.add_argument("--sans-osm", action="store_true", help="Ne pas interroger OpenStreetMap")
    ap.add_argument("--troncons", help="Fichier de tronçons BD TOPO déjà téléchargé (sinon WFS)")
    a = ap.parse_args()

    passages = lire_passages(a.passages, a.couche, a.exclure_a_verifier)
    if passages.empty:
        sys.exit("Aucun passage à traiter.")
    emprise = passages.total_bounds

    if a.troncons:
        troncons = gpd.read_file(a.troncons).to_crs(CRS_L93)
        troncons["geometry"] = troncons.geometry.force_2d()
        troncons = troncons[troncons["nature"].isin(NATURES_ROUTE)].reset_index(drop=True)
    else:
        troncons = telecharger_bdtopo(emprise)
    index = troncons.sindex

    # --- Zones amont ---
    lignes_zones, infos_passages = [], []
    for _, p in passages.iterrows():
        i, nb, dir_rect = troncon_du_passage(p.geometry, troncons, index)
        info = {"id_passage": p["id_passage"], "geometry": p.geometry, "nb_troncons": nb}
        if i is None:
            info.update(statut="pas de tronçon BD TOPO", sens=None, nb_zones=0)
            infos_passages.append(info)
            continue
        t = troncons.iloc[i]
        sens = t.get("sens_de_circulation")
        zs = zones_du_passage(p.geometry, t.geometry, sens, a.distance, a.marge_trottoir, dir_rect)
        a_verifier = []
        if sens not in ("Double sens", "Sens direct", "Sens inverse"):
            a_verifier.append("sens inconnu, traité en double sens")
        if nb > 2:
            a_verifier.append(f"{nb} tronçons à moins de 8 m (carrefour ?)")
        for z in zs:
            lignes_zones.append({
                "id_passage": p["id_passage"], "cote_axe": z["cote_axe"], "flux": z["flux"],
                "sens_bdtopo": sens, "troncon_cleabs": t.get("cleabs"),
                "nom_voie": t.get("nom_voie_ban_gauche") or t.get("nom_collaboratif_gauche"),
                "direction": "passage" if dir_rect is not None else "BD TOPO (passage carré)",
                "distance_m": a.distance, "a_verifier": "; ".join(a_verifier) or None,
                # Champs à remplir au contrôle visuel (ortho, Panoramax)
                "controle": None, "commentaire": None,
                "geometry": z["geometry"],
            })
        info.update(statut="ok" if not a_verifier else "; ".join(a_verifier),
                    sens=sens, nb_zones=len(zs), troncon_cleabs=t.get("cleabs"))
        infos_passages.append(info)

    zones = gpd.GeoDataFrame(lignes_zones, geometry="geometry", crs=CRS_L93)
    infos = gpd.GeoDataFrame(infos_passages, geometry="geometry", crs=CRS_L93)

    # --- Croisement OSM ---
    if not a.sans_osm and not zones.empty:
        osm = telecharger_osm(emprise)
        if osm is not None and not osm.empty:
            zones = croiser_osm(zones, osm)

    # --- Écriture ---
    zones.to_file(a.sortie, layer="zones_5m", driver="GPKG")
    infos.to_file(a.sortie, layer="passages", driver="GPKG")

    # --- Bilan console ---
    print(f"\nSortie : {a.sortie}")
    print(f"Passages traités : {len(infos)}, dont sans tronçon : {(infos.nb_zones == 0).sum()}")
    print(f"Zones de {a.distance:g} m : {len(zones)}")
    if not zones.empty:
        print("Sens de circulation (BD TOPO) des zones :")
        print(zones["sens_bdtopo"].fillna("inconnu").value_counts().to_string())
        print(f"Zones à vérifier (carrefour, sens inconnu) : {zones['a_verifier'].notna().sum()}")
        if "osm_stationnement" in zones.columns:
            print("Stationnement OSM du côté de chaque zone :")
            print(zones["osm_stationnement"].value_counts().to_string())


if __name__ == "__main__":
    main()
