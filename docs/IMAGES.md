# Retrouver les images sous les étiquettes

Les images ne sont pas dans le dépôt (plusieurs Go). On les reconstitue ainsi.

## BD ORTHO IGN 2024, 20 cm (bassin de Marennes et Oléron)

Libre ([Licence Ouverte 2.0](https://www.etalab.gouv.fr/licence-ouverte-open-licence/), mention « IGN, BD ORTHO 2024 »).
`lancer_ortho_ign.ps1` télécharge le flux WMS de la [Géoplateforme](https://data.geopf.fr/wms-r/wms)
(couche `ORTHOIMAGERY.ORTHOPHOTOS2024`) le long de la voirie, et l'agrandit à 10 cm.

```powershell
# Une commune, voirie BD TOPO lue sur le flux WFS de l'IGN
.\lancer_ortho_ign.ps1 -Commune 17219
```

Codes INSEE des 14 communes : Oléron 17486 La Brée-les-Bains, 17323 Saint-Denis-d'Oléron, 17337 Saint-Georges-d'Oléron,
17385 Saint-Pierre-d'Oléron, 17140 Dolus-d'Oléron, 17093 Le Château-d'Oléron, 17411 Saint-Trojan-les-Bains,
17485 Le Grand-Village-Plage ; bassin de Marennes 17219 Marennes-Hiers-Brouage, 17058 Bourcefranc-le-Chapus,
17185 Le Gua, 17265 Nieulle-sur-Seudre, 17351 Saint-Just-Luzac, 17406 Saint-Sornin.

Le flux est limité à 40 requêtes par seconde et par adresse IP
([fiche de l'API](https://www.data.gouv.fr/dataservices/api-geoplateforme-diffusion-dimages-wms-raster/)).
Mesure : 14,7 min et 0,35 Go pour Marennes-Hiers-Brouage ([MODE_EMPLOI_ORTHO_IGN.md](MODE_EMPLOI_ORTHO_IGN.md)).

## Ortho d'Oléron 2026, 10 cm

Orthophotographie d'Oléron du 14/09/2026, 10 cm, Lambert 93. Prises de vue en ULM par L'Europe Vue du Ciel,
financées par le service Espaces naturels de la Communauté de communes de l'île d'Oléron (propriétaire).
Licence Ouverte 2.0. Fiche de métadonnées :
[catalogue du Pôle Marennes Oléron](https://carto.marennes-oleron.com/geonetwork/srv/fre/catalog.search#/metadata/a3408fa7-c7d3-11f1-ad3b-47999d2f0eef).

Accès : flux WMS indiqué dans la fiche, ou [page de téléchargement des données ouvertes](https://carto.marennes-oleron.com/geo_open_data/).
Pour la chaîne, il faut un GeoTIFF à 10 cm : télécharger le fichier, ou enregistrer le flux à 10 cm dans QGIS.

À défaut, les étiquettes d'Oléron se servent aussi sur la BD ORTHO IGN 2024 (c'est ainsi qu'`passages-detection-ign20cm-v1` a été entraîné).

## Jeu osm-yolo-crossings

Téléchargé par la chaîne : `.\lancer_yolo.ps1 -Etape OsmYolo` (et `-Seg` pour les polygones).
Source : [osm-yolo-crossings](https://github.com/Zaczero/osm-yolo-crossings), AGPL-3.0.
