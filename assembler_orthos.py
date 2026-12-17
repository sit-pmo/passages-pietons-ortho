#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Assemble les orthos de plusieurs communes (GeoTIFF à 10 cm écrits par ortho_ign.py) en une seule
ortho virtuelle (VRT GDAL), sans recopier les images.

Sert à dessiner (étape Contours) en une fois les passages de tout un territoire : l'étape Contours
ne lit qu'une ortho, et lancer_territoire.ps1 en télécharge une par commune.

Les orthos d'ortho_ign.py sont toutes calées sur la même grille (multiples de 204,8 m, pixels de 10 cm) :
elles se superposent donc pixel pour pixel. Là où une commune n'a pas d'image (hors de sa voirie),
le pixel vaut 0 : il est déclaré « sans donnée » pour ne pas masquer l'image d'une commune voisine.

Le VRT référence les GeoTIFF par des chemins relatifs : il s'ouvre aussi bien dans WSL que dans QGIS
sous Windows, tant que les dossiers ne bougent pas l'un par rapport à l'autre.
"""

import argparse
import os
from pathlib import Path
from xml.sax.saxutils import escape

import rasterio

COULEURS = {1: "Red", 2: "Green", 3: "Blue"}


def main():
    p = argparse.ArgumentParser(description="Orthos de communes -> une ortho virtuelle (VRT)")
    p.add_argument("--orthos", nargs="+", required=True, help="GeoTIFF à assembler (même résolution, même projection)")
    p.add_argument("--sortie", required=True, help="Fichier .vrt à écrire")
    args = p.parse_args()

    sortie = Path(args.sortie).resolve()
    infos = []
    for f in args.orthos:
        with rasterio.open(f) as src:
            infos.append((Path(f).resolve(), src.transform, src.width, src.height, src.count, src.dtypes[0], src.crs))
    if not infos:
        raise SystemExit("Aucune ortho à assembler.")

    # Contrôles : même résolution, même projection, grilles calées entre elles
    res = (infos[0][1].a, infos[0][1].e)
    crs = infos[0][6]
    for f, tr, *_ , c in infos:
        if (tr.a, tr.e) != res or c != crs:
            raise SystemExit(f"{f.name} : résolution ou projection différente des autres orthos.")

    # Emprise totale
    xmin = min(tr.c for _, tr, *_ in infos)
    ymax = max(tr.f for _, tr, *_ in infos)
    xmax = max(tr.c + w * tr.a for _, tr, w, *_ in infos)
    ymin = min(tr.f + h * tr.e for _, tr, _, h, *_ in infos)
    largeur = round((xmax - xmin) / res[0])
    hauteur = round((ymin - ymax) / res[1])
    nb_bandes = min(i[4] for i in infos)
    type_gdal = {"uint8": "Byte", "uint16": "UInt16", "float32": "Float32"}.get(infos[0][5], "Byte")

    lignes = [f'<VRTDataset rasterXSize="{largeur}" rasterYSize="{hauteur}">',
              f"  <SRS>{escape(crs.to_wkt())}</SRS>",
              f"  <GeoTransform>{xmin!r}, {res[0]!r}, 0, {ymax!r}, 0, {res[1]!r}</GeoTransform>"]
    for b in range(1, nb_bandes + 1):
        lignes.append(f'  <VRTRasterBand dataType="{type_gdal}" band="{b}">')
        lignes.append("    <NoDataValue>0</NoDataValue>")
        lignes.append(f"    <ColorInterp>{COULEURS.get(b, 'Undefined')}</ColorInterp>")
        for f, tr, w, h, *_ in infos:
            # Décalage de l'ortho de la commune dans la grille totale (en pixels entiers)
            dx = (tr.c - xmin) / res[0]
            dy = (tr.f - ymax) / res[1]
            if abs(dx - round(dx)) > 1e-6 or abs(dy - round(dy)) > 1e-6:
                raise SystemExit(f"{f.name} : grille décalée d'une fraction de pixel, assemblage impossible.")
            rel = os.path.relpath(f, sortie.parent).replace("\\", "/")
            lignes += ["    <ComplexSource>",
                       f'      <SourceFilename relativeToVRT="1">{escape(rel)}</SourceFilename>',
                       f"      <SourceBand>{b}</SourceBand>",
                       f'      <SrcRect xOff="0" yOff="0" xSize="{w}" ySize="{h}"/>',
                       f'      <DstRect xOff="{round(dx)}" yOff="{round(dy)}" xSize="{w}" ySize="{h}"/>',
                       "      <NODATA>0</NODATA>",
                       "    </ComplexSource>"]
        lignes.append("  </VRTRasterBand>")
    lignes.append("</VRTDataset>")
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    print(f"Ortho virtuelle : {sortie} ({len(infos)} orthos, {largeur} x {hauteur} px)")


if __name__ == "__main__":
    main()
