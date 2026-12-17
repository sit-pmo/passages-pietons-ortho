# -*- coding: utf-8 -*-
"""
Ortho IGN 20 cm (flux WMS de la Géoplateforme) -> GeoTIFF à 10 cm le long de la voirie.

But : faire tourner la chaîne YOLO des passages piétons (réglée pour une ortho à 10 cm)
sur la BD ORTHO 20 cm de l'IGN, sans réentraîner les modèles.

Principe :
  1. On prend la voirie (fichier donné, ou BD TOPO par le flux WFS de l'IGN), découpée
     sur la commune, et on trace un tampon autour des axes.
  2. On découpe l'emprise en blocs de 204,8 m. Seuls les blocs qui touchent le tampon
     sont demandés au flux WMS, à la résolution d'origine (20 cm, 1024 px + marge).
  3. Chaque bloc est agrandi 2 fois (rééchantillonnage cubique) -> 10 cm, puis écrit
     dans un GeoTIFF tuilé « creux » : seules les tuiles de 51,2 m qui touchent le
     tampon sont écrites, le reste n'occupe pas de place et se lit comme du noir (0),
     ce que la chaîne YOLO traite comme « pas d'image ».
  4. On peut relancer après une coupure : les blocs déjà faits sont notés dans un
     fichier .json à côté du GeoTIFF et ne sont pas redemandés.

Le GeoTIFF obtenu se passe tel quel à la chaîne YOLO (-Ortho), comme l'ortho d'Oléron.

Sources :
  - Flux WMS-Raster de la Géoplateforme : https://data.geopf.fr/wms-r/wms (WMS 1.3.0,
    limite d'usage 40 requêtes/s par adresse IP, images de 5010 px au plus).
  - Couche par défaut : ORTHOIMAGERY.ORTHOPHOTOS2024 (« Photographies aériennes 2024 ») :
    la BD ORTHO de Charente-Maritime est de 2024, à 20 cm (tableau IGN des dates de prise
    de vue : https://data.geopf.fr/annexes/ressources/fiches/photographies-aeriennes-RVB/geoportail_dates_des_prises_de_vues_aeriennes-RVB.pdf).
  - Voirie de secours : BD TOPO, couche BDTOPO_V3:troncon_de_route, flux WFS
    https://data.geopf.fr/wfs/ows ; limite de commune : BDTOPO_V3:commune.

Licence des données IGN : Licence Ouverte Etalab 2.0 (à citer : « IGN, BD ORTHO 2024 »).

Rien n'est écrit en base.
"""
import argparse
import io
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject
from rasterio.windows import Window
from shapely.geometry import box
from shapely.ops import unary_union
from shapely.prepared import prep

CRS_L93 = "EPSG:2154"
URL_WMS = "https://data.geopf.fr/wms-r/wms"
URL_WFS = "https://data.geopf.fr/wfs/ows"
AGENT = "sit-passages-pietons/1.0"   # nom de client générique, sans donnée personnelle

RES_FLUX = 0.20          # résolution d'origine de la BD ORTHO (m/px)
RES_SORTIE = 0.10        # résolution attendue par la chaîne YOLO (m/px)
TUILE = 512              # tuiles internes du GeoTIFF à 10 cm (512 px = 51,2 m)
BLOC = 2048              # bloc traité d'un coup, en px à 10 cm (= 204,8 m = 1024 px à 20 cm)
MARGE_FLUX = 8           # marge demandée autour de chaque bloc (px à 20 cm), pour un cubique propre aux bords

# Natures BD TOPO gardées par défaut (routes où un passage peint est possible)
NATURES_DEFAUT = "Route à 1 chaussée,Route à 2 chaussées,Rond-point,Bretelle,Type autoroutier"


# ---------------------------------------------------------------------------
# Accès aux flux IGN
# ---------------------------------------------------------------------------
def http_get(url, params, essais=6, delai=10):
    """GET avec reprises (coupures réseau, 429 « trop de requêtes », 5xx). Renvoie les octets."""
    adresse = url + "?" + urllib.parse.urlencode(params)
    derniere = None
    for n in range(essais):
        try:
            req = urllib.request.Request(adresse, headers={"User-Agent": AGENT})
            with urllib.request.urlopen(req, timeout=delai * 6) as r:
                return r.read(), r.headers.get("Content-Type", "")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            derniere = e
            # Attente croissante : 2 s, 4 s, 8 s...
            time.sleep(2 ** (n + 1))
    raise RuntimeError(f"échec après {essais} essais : {derniere} ({adresse[:200]})")


def wfs_geojson(couche, filtre=None, bbox=None, proprietes=None):
    """Lit une couche WFS de la Géoplateforme en GeoDataFrame Lambert 93 (pagination par 5000)."""
    morceaux, debut = [], 0
    while True:
        p = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": couche,
             "OUTPUTFORMAT": "application/json", "SRSNAME": CRS_L93, "COUNT": 5000, "STARTINDEX": debut}
        if filtre:
            p["CQL_FILTER"] = filtre
        if bbox is not None:
            p["BBOX"] = ",".join(f"{v:.1f}" for v in bbox) + "," + CRS_L93
        if proprietes:
            p["PROPERTYNAME"] = proprietes
        octets, _ = http_get(URL_WFS, p)
        g = gpd.read_file(io.BytesIO(octets))
        morceaux.append(g)
        if len(g) < 5000:
            break
        debut += 5000
    g = gpd.GeoDataFrame(pd.concat(morceaux, ignore_index=True), geometry="geometry")
    return g.set_crs(CRS_L93, allow_override=True)


def commune_ign(code_insee):
    """Limite de la commune (BD TOPO, flux WFS)."""
    g = wfs_geojson("BDTOPO_V3:commune", filtre=f"code_insee='{code_insee}'",
                    proprietes="code_insee,nom_officiel,geometrie")
    if g.empty:
        raise SystemExit(f"Commune {code_insee} introuvable dans BDTOPO_V3:commune.")
    print(f"Commune : {g.nom_officiel.iloc[0]} ({code_insee}), {g.area.iloc[0] / 1e6:.1f} km²")
    return g


def demander_bloc(couche, x0, y_haut, taille_px, fmt):
    """Demande au WMS un carré de taille_px à 20 cm dont le coin haut-gauche est (x0, y_haut).

    Renvoie un tableau (3, h, l) uint8, ou None si l'image est vide (blanc uni = hors couverture).
    """
    cote = taille_px * RES_FLUX
    p = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": couche, "STYLES": "",
         "CRS": CRS_L93, "BBOX": f"{x0:.2f},{y_haut - cote:.2f},{x0 + cote:.2f},{y_haut:.2f}",
         "WIDTH": taille_px, "HEIGHT": taille_px, "FORMAT": fmt}
    octets, type_mime = http_get(URL_WMS, p)
    if not type_mime.startswith("image/"):
        # Le serveur renvoie du XML en cas d'erreur (couche inconnue, paramètre refusé...)
        raise RuntimeError(f"réponse non image ({type_mime}) : {octets[:300]!r}")
    img = np.array(Image.open(io.BytesIO(octets)).convert("RGB"))
    if img.min() == 255:
        return None   # blanc uni : pas d'image à cet endroit
    return np.transpose(img, (2, 0, 1))


# ---------------------------------------------------------------------------
# Voirie et zone à couvrir
# ---------------------------------------------------------------------------
def charger_voirie(args, limite):
    """Voirie de la commune : fichier donné, sinon BD TOPO (WFS). Écrit la voirie utilisée."""
    if args.voirie:
        v = gpd.read_file(args.voirie, layer=args.couche_voirie)
        if v.crs is None:
            raise SystemExit("La voirie n'a pas de projection : la définir dans QGIS.")
        v = v.to_crs(CRS_L93)
        source = args.voirie
    else:
        print("Pas de voirie donnée : BD TOPO (troncon_de_route) par le flux WFS de l'IGN.")
        v = wfs_geojson("BDTOPO_V3:troncon_de_route", bbox=limite.total_bounds,
                        proprietes="cleabs,nature,importance,nom_collaboratif_gauche,insee_commune_gauche,geometrie")
        source = "BDTOPO_V3:troncon_de_route (WFS IGN)"
    v["geometry"] = v.geometry.force_2d()
    # Natures : par défaut, filtre seulement la BD TOPO lue sur le flux
    if args.natures is None:
        args.natures = "" if args.voirie else NATURES_DEFAUT
    # Filtre sur la nature (BD TOPO) si la colonne existe
    if args.natures and "nature" in v.columns:
        natures = [n.strip() for n in args.natures.split(",")]
        avant = len(v)
        v = v[v["nature"].isin(natures)]
        print(f"Filtre nature : {len(v)}/{avant} tronçons gardés ({', '.join(natures)})")
    # Découpe sur la commune (tampon de 50 m pour garder les carrefours en limite)
    if limite is not None:
        v = v[v.intersects(limite.geometry.iloc[0].buffer(50))].copy()
    if v.empty:
        raise SystemExit("Aucun tronçon de voirie dans la zone.")
    print(f"Voirie : {len(v)} tronçons, {v.length.sum() / 1000:.1f} km d'axes (source : {source})")
    return v


def lister_blocs(zone, x_org, y_org):
    """Blocs de 204,8 m (grille calée sur l'origine du GeoTIFF) qui touchent la zone.

    Renvoie [(i, j, [(ti, tj), ...])] : indice du bloc et tuiles internes de 512 px à écrire.
    """
    cote_bloc = BLOC * RES_SORTIE
    cote_tuile = TUILE * RES_SORTIE
    par_bloc = BLOC // TUILE
    zp = prep(zone)
    xmin, ymin, xmax, ymax = zone.bounds
    blocs = []
    for i in range(int((y_org - ymax) // cote_bloc), int(math.ceil((y_org - ymin) / cote_bloc))):
        for j in range(int((xmin - x_org) // cote_bloc), int(math.ceil((xmax - x_org) / cote_bloc))):
            xb, yb = x_org + j * cote_bloc, y_org - i * cote_bloc
            if not zp.intersects(box(xb, yb - cote_bloc, xb + cote_bloc, yb)):
                continue
            tuiles = []
            for ti in range(par_bloc):
                for tj in range(par_bloc):
                    xt, yt = xb + tj * cote_tuile, yb - ti * cote_tuile
                    if zp.intersects(box(xt, yt - cote_tuile, xt + cote_tuile, yt)):
                        tuiles.append((ti, tj))
            blocs.append((i, j, tuiles))
    return blocs


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------
def agrandir(bloc20, x0_20, y0_20, x0_10, y0_10):
    """Passe un bloc 20 cm (avec marge) à 10 cm, rééchantillonnage cubique, sur la grille de sortie."""
    dst = np.zeros((3, BLOC, BLOC), dtype=np.uint8)
    reproject(bloc20, dst,
              src_transform=from_origin(x0_20, y0_20, RES_FLUX, RES_FLUX), src_crs=CRS_L93,
              dst_transform=from_origin(x0_10, y0_10, RES_SORTIE, RES_SORTIE), dst_crs=CRS_L93,
              resampling=Resampling.cubic)
    return dst


def main():
    p = argparse.ArgumentParser(description="Ortho IGN 20 cm (WMS) -> GeoTIFF 10 cm le long de la voirie")
    p.add_argument("--commune", default="17219", help="Code INSEE (défaut : Marennes-Hiers-Brouage)")
    p.add_argument("--voirie", default=None, help="Voirie (gpkg/shp). Sans : BD TOPO par WFS")
    p.add_argument("--couche-voirie", default=None)
    p.add_argument("--natures", default=None,
                   help="Natures BD TOPO gardées (si colonne nature), séparées par des virgules. "
                        "Défaut : routes revêtues pour la BD TOPO du flux, pas de filtre pour une voirie donnée. "
                        "Vide = tout garder")
    p.add_argument("--tampon", type=float, default=40.0,
                   help="Demi-largeur couverte autour des axes (m). 40 m = tampon détection 8 m "
                        "+ tuile de 22,4 m + marge des contours 3 m + sécurité")
    p.add_argument("--couche", default="ORTHOIMAGERY.ORTHOPHOTOS2024", help="Couche WMS IGN")
    p.add_argument("--format", default="image/png", choices=["image/png", "image/jpeg"],
                   help="Format demandé au flux (png : pas de seconde compression)")
    p.add_argument("--compression", default="jpeg", choices=["jpeg", "deflate"],
                   help="Compression du GeoTIFF (jpeg qualité 92 : ~5 fois plus petit)")
    p.add_argument("--sortie", required=True, help="GeoTIFF à créer (ou à compléter)")
    p.add_argument("--fils", type=int, default=6, help="Requêtes WMS en parallèle (limite IGN : 40/s)")
    p.add_argument("--emprise", default=None, help="Test : xmin,ymin,xmax,ymax (L93) pour limiter la zone")
    p.add_argument("--max-blocs", type=int, default=0, help="Test : nombre maximal de blocs (0 = tous)")
    p.add_argument("--sans-apercus", dest="apercus", action="store_false",
                   help="Ne pas calculer les aperçus (affichage QGIS plus lent)")
    p.add_argument("--estimer", action="store_true", help="Compter les blocs et la taille, sans télécharger")
    args = p.parse_args()

    debut = time.time()
    sortie = Path(args.sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)

    # 1. Commune et voirie
    limite = commune_ign(args.commune) if args.commune else None
    voirie = charger_voirie(args, limite)
    fichier_voirie = sortie.with_name(f"voirie_{args.commune or 'zone'}.gpkg")
    voirie.to_file(fichier_voirie, layer="voirie", driver="GPKG")
    print(f"Voirie utilisée écrite : {fichier_voirie} (à donner à l'étape Detecter)")

    zone = unary_union(voirie.buffer(args.tampon).values)
    if args.emprise:
        zone = zone.intersection(box(*[float(v) for v in args.emprise.split(",")]))
        if zone.is_empty:
            raise SystemExit("L'emprise ne touche pas la voirie.")
    print(f"Zone couverte (tampon {args.tampon:g} m) : {zone.area / 1e6:.2f} km²")

    # 2. Grille du GeoTIFF : calée sur des multiples de 204,8 m pour que les blocs tombent juste
    cote_bloc = BLOC * RES_SORTIE
    xmin, ymin, xmax, ymax = zone.bounds
    x_org = math.floor(xmin / cote_bloc) * cote_bloc
    y_org = math.ceil(ymax / cote_bloc) * cote_bloc
    largeur = int(math.ceil((xmax - x_org) / cote_bloc)) * BLOC
    hauteur = int(math.ceil((y_org - ymin) / cote_bloc)) * BLOC

    blocs = lister_blocs(zone, x_org, y_org)
    nb_tuiles = sum(len(t) for _, _, t in blocs)
    brut_go = nb_tuiles * TUILE * TUILE * 3 / 1e9
    print(f"Grille : {largeur} x {hauteur} px à 10 cm ; {len(blocs)} requêtes WMS de 1040 px ; "
          f"{nb_tuiles} tuiles de 51,2 m écrites ({brut_go:.1f} Go non compressé)")
    if args.estimer:
        return

    # 3. Reprise : blocs déjà faits
    fichier_suivi = sortie.with_suffix(".suivi.json")
    faits = set()
    if sortie.exists() and fichier_suivi.exists():
        suivi = json.loads(fichier_suivi.read_text(encoding="utf-8"))
        if suivi.get("origine") != [x_org, y_org] or suivi.get("couche") != args.couche:
            raise SystemExit("Le GeoTIFF existant a une autre emprise ou une autre couche : "
                             "changer --sortie ou le supprimer.")
        faits = {tuple(b) for b in suivi["faits"]}
        print(f"Reprise : {len(faits)} blocs déjà faits")
    a_faire = [b for b in blocs if (b[0], b[1]) not in faits]
    if args.max_blocs:
        a_faire = a_faire[:args.max_blocs]

    profil = dict(driver="GTiff", width=largeur, height=hauteur, count=3, dtype="uint8", crs=CRS_L93,
                  transform=from_origin(x_org, y_org, RES_SORTIE, RES_SORTIE),
                  tiled=True, blockxsize=TUILE, blockysize=TUILE, BIGTIFF="YES", SPARSE_OK=True)
    if args.compression == "jpeg":
        profil.update(compress="JPEG", photometric="YCBCR", jpeg_quality=92, interleave="pixel")
    else:
        profil.update(compress="DEFLATE", predictor=2, zlevel=6)
    mode = "r+" if (sortie.exists() and faits) else "w"
    if mode == "w" and sortie.exists():
        sortie.unlink()   # GeoTIFF incomplet sans suivi : on repart de zéro

    def telecharger(bloc):
        """Télécharge un bloc 20 cm avec sa marge (exécuté dans un fil)."""
        i, j, tuiles = bloc
        x0 = x_org + j * cote_bloc - MARGE_FLUX * RES_FLUX
        y0 = y_org - i * cote_bloc + MARGE_FLUX * RES_FLUX
        try:
            img = demander_bloc(args.couche, x0, y0, BLOC // 2 + 2 * MARGE_FLUX, args.format)
        except Exception as e:      # bloc en échec : il sera redemandé au prochain lancement
            return bloc, x0, y0, e
        return bloc, x0, y0, img

    vides, echecs = 0, 0
    ouverture = dict(profil) if mode == "w" else {}
    pool = ThreadPoolExecutor(args.fils)
    try:
        with rasterio.open(sortie, mode, **ouverture) as dst:
            travaux = [pool.submit(telecharger, b) for b in a_faire]
            for n, t in enumerate(as_completed(travaux), 1):
                (i, j, tuiles), x0, y0, img = t.result()
                if isinstance(img, Exception):
                    echecs += 1
                    print(f"  bloc {i},{j} en échec ({img}) : à refaire")
                    continue
                if img is None:
                    vides += 1
                else:
                    xb, yb = x_org + j * cote_bloc, y_org - i * cote_bloc
                    img10 = agrandir(img, x0, y0, xb, yb)
                    # Seules les tuiles qui touchent la zone sont écrites (fichier creux)
                    for ti, tj in tuiles:
                        morceau = img10[:, ti * TUILE:(ti + 1) * TUILE, tj * TUILE:(tj + 1) * TUILE]
                        # Pixel noir pur réservé à « pas d'image » : on le remonte à 1
                        morceau = np.where(morceau == 0, 1, morceau).astype(np.uint8)
                        dst.write(morceau, window=Window(j * BLOC + tj * TUILE, i * BLOC + ti * TUILE, TUILE, TUILE))
                faits.add((i, j))
                if n % 25 == 0 or n == len(travaux):
                    print(f"  {n}/{len(travaux)} blocs ({vides} vides, {echecs} en échec), "
                          f"{(time.time() - debut) / 60:.1f} min")
            dst.update_tags(SOURCE=f"IGN, {args.couche}, flux {URL_WMS}, rééchantillonné 20 cm -> 10 cm (cubique)",
                            LICENCE="Licence Ouverte Etalab 2.0")
    finally:
        # Arrêt (Ctrl+C, erreur) : on abandonne les requêtes en attente. Le GeoTIFF est déjà
        # refermé proprement (bloc with), on note alors les blocs écrits pour la reprise.
        pool.shutdown(wait=False, cancel_futures=True)
        fichier_suivi.write_text(json.dumps({"origine": [x_org, y_org], "couche": args.couche,
                                             "faits": sorted(faits)}), encoding="utf-8")

    # 4. Aperçus (pyramides) pour un affichage rapide dans QGIS
    if args.apercus and len(faits) == len(blocs):
        print("Calcul des aperçus...")
        with rasterio.Env(GDAL_TIFF_OVR_BLOCKSIZE=512):
            with rasterio.open(sortie, "r+") as dst:
                dst.build_overviews([2, 4, 8, 16, 32, 64], Resampling.average)
    elif len(faits) < len(blocs):
        print(f"Incomplet : {len(blocs) - len(faits)} blocs restent. Relancer la même commande pour finir.")

    taille = sortie.stat().st_size / 1e9
    print(f"\nGeoTIFF : {sortie} ({taille:.2f} Go), {(time.time() - debut) / 60:.1f} min")


if __name__ == "__main__":
    sys.exit(main())
