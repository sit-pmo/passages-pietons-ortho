#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Voirie BD TOPO (flux WFS de la Géoplateforme IGN) -> un GeoPackage par commune.

Remplace l'export de voirie fait à la main dans QGIS. On donne un territoire :
  - un ou plusieurs codes INSEE de communes (--communes 17219,17058),
  - un EPCI par son code SIREN (--epci 241700699 = CC du Bassin de Marennes),
  - ou un département (--departement 17).
Le script écrit voirie_<INSEE>.gpkg (couche « voirie ») pour chaque commune, prêt pour
lancer_ortho_ign.ps1 -Voirie et lancer_yolo.ps1 -Voirie.

Principe, pour chaque commune :
  1. Contour de la commune (BDTOPO_V3:commune).
  2. Tronçons de route dans l'emprise de la commune agrandie de la marge (BDTOPO_V3:troncon_de_route),
     filtrés côté serveur sur la nature et l'état (« En service »).
  3. On garde les tronçons qui touchent le contour + marge (50 m : carrefours en limite de commune),
     comme le faisait ortho_ign.py.

Robustesse :
  - Pagination triée sur cleabs (SORTBY) : pages stables, sans doublon ni trou ; le nombre lu est
    comparé au nombre annoncé par le serveur (numberMatched).
  - Reprises automatiques sur les coupures et les erreurs 429 / 5xx du flux (attente croissante).
  - Reprise : chaque commune est écrite dès qu'elle est finie (fichier temporaire puis renommage).
    Relancer la même commande après une erreur ne redemande que les communes manquantes
    (--rafraichir pour tout reprendre, par exemple après une mise à jour de la BD TOPO).
  - Journal : <sortie>/journal_voirie.csv (une ligne par commune et par passage : statut, nombre, km).
  - Une commune en erreur n'arrête pas les autres ; le code de sortie vaut 2 s'il en reste.

Sources (vérifiées le 17/12/2026 sur le GetCapabilities et le DescribeFeatureType du flux) :
  - Flux WFS : https://data.geopf.fr/wfs/ows (WFS 2.0.0, 5 000 objets par page au plus).
  - BDTOPO_V3:commune : code_insee, nom_officiel, code_insee_du_departement, codes_siren_des_epci.
  - BDTOPO_V3:epci : code_siren, nom_officiel, codes_insee_des_communes_membres (séparés par « / »).
  - BDTOPO_V3:troncon_de_route : cleabs, nature, etat_de_l_objet, insee_commune_gauche/droite...
  - Descriptif BD TOPO : https://geoservices.ign.fr/documentation/donnees/vecteur/bdtopo
  - Licence : Licence Ouverte Etalab 2.0 (https://www.etalab.gouv.fr/licence-ouverte-open-licence/).

Aucune écriture en base. Seuls des fichiers sont écrits dans le dossier de sortie.
"""

import argparse
import csv
import http.client
import io
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import geopandas as gpd
import pandas as pd

CRS_L93 = "EPSG:2154"
URL_WFS = "https://data.geopf.fr/wfs/ows"
AGENT = "sit-passages-pietons/1.0"   # nom de client générique, sans donnée personnelle
PAGE = 5000                         # taille de page maximale du flux (CountDefault du GetCapabilities)

# Natures BD TOPO gardées par défaut (routes où un passage peint est possible) : mêmes que ortho_ign.py
NATURES_DEFAUT = "Route à 1 chaussée,Route à 2 chaussées,Rond-point,Bretelle,Type autoroutier"

# Champs gardés dans la voirie écrite (sens_de_circulation sert aux zones de 5 m de la loi LOM)
CHAMPS_TRONCON = ("cleabs,nature,importance,etat_de_l_objet,fictif,position_par_rapport_au_sol,"
                  "sens_de_circulation,urbain,nom_collaboratif_gauche,nom_collaboratif_droite,"
                  "insee_commune_gauche,insee_commune_droite,date_modification,geometrie")

# Colonnes du journal CSV
COLONNES_JOURNAL = ["date", "code_insee", "commune", "statut", "troncons", "km", "fichier", "message"]


# ---------------------------------------------------------------------------
# Accès au flux WFS
# ---------------------------------------------------------------------------
def http_get(params, essais=6):
    """GET sur le flux WFS avec reprises. Renvoie les octets de la réponse.

    On reprend sur les coupures réseau, les réponses tronquées, le 429 (« trop de requêtes ») et les erreurs 5xx,
    avec une attente croissante (2, 4, 8, 16, 32 s). Une erreur 4xx autre que 429 (requête
    mal formée, couche inconnue) est renvoyée tout de suite : la reprendre ne servirait à rien.
    """
    adresse = URL_WFS + "?" + urllib.parse.urlencode(params)
    derniere = None
    for n in range(essais):
        try:
            req = urllib.request.Request(adresse, headers={"User-Agent": AGENT})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500 and e.code != 429:
                detail = e.read()[:400].decode("utf-8", "replace")
                raise RuntimeError(f"requête refusée par le flux (HTTP {e.code}) : {detail}") from e
            derniere = e
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            # Coupures réseau, délai dépassé, réponse tronquée (IncompleteRead)
            derniere = e
        attente = 2 ** (n + 1)
        print(f"    flux indisponible ({derniere}), nouvel essai dans {attente} s")
        time.sleep(attente)
    raise RuntimeError(f"échec après {essais} essais : {derniere}")


def wfs_lire(couche, filtre=None, proprietes=None):
    """Lit une couche WFS en GeoDataFrame Lambert 93, toutes pages comprises.

    Les pages sont triées sur cleabs (identifiant unique BD TOPO) : sans tri, le serveur
    peut renvoyer les objets dans un ordre différent d'une page à l'autre.
    """
    morceaux, debut, annonce = [], 0, None
    while True:
        p = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": couche,
             "OUTPUTFORMAT": "application/json", "SRSNAME": CRS_L93, "COUNT": PAGE,
             "STARTINDEX": debut, "SORTBY": "cleabs"}
        if filtre:
            p["CQL_FILTER"] = filtre
        if proprietes:
            p["PROPERTYNAME"] = proprietes
        octets = http_get(p)
        try:
            donnees = json.loads(octets)
        except ValueError:
            # Le serveur répond parfois en XML (exception WFS) avec un code 200
            raise RuntimeError(f"réponse illisible du flux : {octets[:300]!r}")
        if annonce is None:
            annonce = donnees.get("numberMatched")
        nb = len(donnees.get("features", []))
        if nb:
            morceaux.append(gpd.read_file(io.BytesIO(octets)))
        if nb < PAGE:
            break
        debut += PAGE
        print(f"    {debut} objets lus sur {annonce}...")
    if not morceaux:
        return gpd.GeoDataFrame(geometry=[], crs=CRS_L93)
    g = gpd.GeoDataFrame(pd.concat(morceaux, ignore_index=True), geometry="geometry")
    g = g.set_crs(CRS_L93, allow_override=True)
    # Contrôle : on doit avoir lu exactement ce que le serveur a annoncé
    if isinstance(annonce, int) and len(g) != annonce:
        raise RuntimeError(f"{couche} : {len(g)} objets lus, {annonce} annoncés (flux instable, relancer)")
    if "cleabs" in g.columns:
        g = g.drop_duplicates("cleabs")
    return g


def cql_texte(valeur):
    """Met une valeur entre apostrophes pour un filtre CQL (apostrophe doublée)."""
    return "'" + str(valeur).replace("'", "''") + "'"


# ---------------------------------------------------------------------------
# Territoire : liste des communes à traiter
# ---------------------------------------------------------------------------
def communes_du_territoire(args):
    """Contours des communes demandées (code_insee, nom_officiel, geometry), triés par code INSEE."""
    champs = "code_insee,nom_officiel,code_insee_du_departement,geometrie"
    if args.communes:
        codes = sorted({c.strip() for c in args.communes.replace(";", ",").split(",") if c.strip()})
        filtre = "code_insee IN (" + ",".join(cql_texte(c) for c in codes) + ")"
        nom_territoire = codes[0] if len(codes) == 1 else f"{len(codes)}_communes"
    elif args.epci:
        e = wfs_lire("BDTOPO_V3:epci", filtre=f"code_siren={cql_texte(args.epci)}",
                     proprietes="code_siren,nom_officiel,codes_insee_des_communes_membres")
        if e.empty:
            raise SystemExit(f"EPCI {args.epci} introuvable dans BDTOPO_V3:epci (code SIREN à 9 chiffres).")
        codes = sorted(e.codes_insee_des_communes_membres.iloc[0].split("/"))
        print(f"EPCI : {e.nom_officiel.iloc[0]} ({args.epci}), {len(codes)} communes")
        filtre = "code_insee IN (" + ",".join(cql_texte(c) for c in codes) + ")"
        nom_territoire = f"epci_{args.epci}"
    else:
        codes = None
        filtre = f"code_insee_du_departement={cql_texte(args.departement)}"
        nom_territoire = f"dep_{args.departement}"

    c = wfs_lire("BDTOPO_V3:commune", filtre=filtre, proprietes=champs)
    if c.empty:
        raise SystemExit("Aucune commune trouvée pour ce territoire.")
    if codes is not None:
        manquantes = sorted(set(codes) - set(c.code_insee))
        if manquantes:
            # Code INSEE faux ou commune fusionnée depuis : on le signale sans arrêter
            print(f"ATTENTION : codes INSEE absents de la BD TOPO : {', '.join(manquantes)}")
    c = c.sort_values("code_insee").reset_index(drop=True)
    print(f"Territoire : {len(c)} commune(s) ({nom_territoire})")
    return c, nom_territoire


# ---------------------------------------------------------------------------
# Voirie d'une commune
# ---------------------------------------------------------------------------
def voirie_commune(commune, natures, marge):
    """Tronçons BD TOPO qui touchent le contour de la commune agrandi de la marge (m)."""
    zone = commune.geometry.buffer(marge)
    x0, y0, x1, y1 = zone.bounds
    # Filtre côté serveur : emprise + nature + état, pour ne télécharger que l'utile
    morceaux = [f"BBOX(geometrie,{x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f},'{CRS_L93}')",
                "etat_de_l_objet='En service'"]
    if natures:
        morceaux.append("nature IN (" + ",".join(cql_texte(n) for n in natures) + ")")
    v = wfs_lire("BDTOPO_V3:troncon_de_route", filtre=" AND ".join(morceaux), proprietes=CHAMPS_TRONCON)
    if v.empty:
        return v
    v["geometry"] = v.geometry.force_2d()   # la BD TOPO est en 3D, la chaîne travaille en 2D
    # Découpe fine : l'emprise (rectangle) déborde de la commune
    v = v[v.intersects(zone)].copy()
    # Commune de rattachement de la voirie écrite (pour s'y retrouver après fusion)
    v["commune_traitee"] = commune.code_insee
    return v


def ecrire_gpkg(gdf, fichier):
    """Écrit un GeoPackage d'un coup : fichier temporaire puis renommage (pas de fichier à moitié écrit)."""
    tmp = fichier.with_name(fichier.stem + "_en_cours.gpkg")
    if tmp.exists():
        tmp.unlink()
    gdf.to_file(tmp, layer="voirie", driver="GPKG")
    tmp.replace(fichier)


def journaliser(journal, ligne):
    """Ajoute une ligne au journal CSV (créé avec son en-tête au premier appel)."""
    nouveau = not journal.exists()
    with open(journal, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLONNES_JOURNAL, delimiter=";")
        if nouveau:
            w.writeheader()
        w.writerow(ligne)


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Voirie BD TOPO (flux WFS IGN) -> voirie_<INSEE>.gpkg par commune")
    t = p.add_mutually_exclusive_group(required=True)
    t.add_argument("--communes", help="Codes INSEE séparés par des virgules (ex. 17219,17058)")
    t.add_argument("--epci", help="Code SIREN de l'EPCI (ex. 241700699 = CC du Bassin de Marennes)")
    t.add_argument("--departement", help="Code du département (ex. 17)")
    p.add_argument("--sortie", required=True, help="Dossier où écrire voirie_<INSEE>.gpkg")
    p.add_argument("--natures", default=NATURES_DEFAUT,
                   help="Natures BD TOPO gardées, séparées par des virgules ('' = toutes)")
    p.add_argument("--marge", type=float, default=50.0,
                   help="Marge autour du contour de la commune, en m (carrefours en limite)")
    p.add_argument("--rafraichir", action="store_true",
                   help="Retélécharger même les communes déjà faites")
    p.add_argument("--liste", default=None,
                   help="CSV à écrire : communes du territoire et statut (utilisé par lancer_territoire.ps1)")
    p.add_argument("--fusion", action="store_true",
                   help="Écrire aussi un fichier unique pour tout le territoire")
    args = p.parse_args()

    debut = time.time()
    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    journal = sortie / "journal_voirie.csv"
    natures = [n.strip() for n in args.natures.split(",") if n.strip()]
    print(f"Natures gardées : {', '.join(natures) if natures else 'toutes'}")

    communes, nom_territoire = communes_du_territoire(args)

    faites, erreurs, deja = [], [], 0
    for i, c in enumerate(communes.itertuples(index=False), start=1):
        fichier = sortie / f"voirie_{c.code_insee}.gpkg"
        entete = f"[{i}/{len(communes)}] {c.code_insee} {c.nom_officiel}"
        # Reprise : une commune déjà écrite n'est pas redemandée (sauf --rafraichir)
        if fichier.exists() and not args.rafraichir:
            deja += 1
            faites.append(fichier)
            print(f"{entete} : déjà faite, gardée")
            continue
        try:
            v = voirie_commune(c, natures, args.marge)
            if v.empty:
                raise RuntimeError("aucun tronçon de route dans la commune")
            ecrire_gpkg(v, fichier)
            km = v.length.sum() / 1000
            print(f"{entete} : {len(v)} tronçons, {km:.1f} km")
            journaliser(journal, {"date": datetime.now().isoformat(timespec="seconds"),
                                  "code_insee": c.code_insee, "commune": c.nom_officiel, "statut": "ok",
                                  "troncons": len(v), "km": round(km, 1), "fichier": fichier.name, "message": ""})
            faites.append(fichier)
        except Exception as e:  # une commune en erreur n'arrête pas les autres
            print(f"{entete} : ERREUR {e}")
            erreurs.append(c.code_insee)
            journaliser(journal, {"date": datetime.now().isoformat(timespec="seconds"),
                                  "code_insee": c.code_insee, "commune": c.nom_officiel, "statut": "erreur",
                                  "troncons": "", "km": "", "fichier": "", "message": str(e)[:300]})

    # Fichier unique pour le territoire (option) : on relit les fichiers par commune
    if args.fusion and faites:
        tout = gpd.GeoDataFrame(pd.concat([gpd.read_file(f, layer="voirie") for f in faites],
                                          ignore_index=True), crs=CRS_L93)
        # Un tronçon en limite de commune est dans deux fichiers : on ne le garde qu'une fois
        tout = tout.drop_duplicates("cleabs")
        fichier_fusion = sortie / f"voirie_{nom_territoire}.gpkg"
        ecrire_gpkg(tout, fichier_fusion)
        print(f"Fusion : {fichier_fusion} ({len(tout)} tronçons, {tout.length.sum() / 1000:.1f} km)")

    # Liste des communes du territoire (option) : sert au lanceur de la chaîne complète
    if args.liste:
        lignes = [{"code_insee": c.code_insee, "commune": c.nom_officiel,
                   "statut": "erreur" if c.code_insee in erreurs else "ok",
                   "voirie": "" if c.code_insee in erreurs else str(sortie / f"voirie_{c.code_insee}.gpkg")}
                  for c in communes.itertuples(index=False)]
        Path(args.liste).parent.mkdir(parents=True, exist_ok=True)
        with open(args.liste, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=["code_insee", "commune", "statut", "voirie"], delimiter=";")
            w.writeheader()
            w.writerows(lignes)
        print(f"Liste des communes : {args.liste}")

    duree = time.time() - debut
    print(f"\nBilan : {len(faites) - deja} communes téléchargées, {deja} déjà faites, "
          f"{len(erreurs)} en erreur, en {duree / 60:.1f} min. Journal : {journal}")
    if erreurs:
        print(f"Communes en erreur : {', '.join(erreurs)}. Relancer la même commande pour les reprendre.")
        sys.exit(2)


if __name__ == "__main__":
    main()
