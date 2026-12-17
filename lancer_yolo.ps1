<#
.SYNOPSIS
    Chaîne YOLO des passages piétons : une étape par lancement (calcul dans WSL, GPU).

.DESCRIPTION
    Étapes, dans l'ordre :
      Installer   ajoute ultralytics, onnx et onnxruntime à l'environnement WSL (~/venv-passages)
      OsmYolo     télécharge le jeu osm-yolo-crossings (partie YOLO seulement) et le convertit
                  (ancien nom accepté : Pologne)
      Preparer    crée annotation.gpkg depuis les passages OSM, à corriger dans QGIS
      Exporter    découpe les vignettes des zones validées et assemble le jeu d'entraînement
      Entrainer   entraîne YOLO11 et exporte le modèle ONNX pour Deepness
      Detecter    applique un modèle sur la voirie de Saint-Denis et compare à OSM
      Contours    dessine le pourtour des passages contrôlés avec SAM (Segment Anything)
      Fusionner   regroupe les contours d'un même passage (boîtes en double, morceaux découpés)
      Resserrer   réduit les contours d'un fichier existant à la peinture blanche (sans relancer SAM)
      Extraits    diagnostic : petits extraits de l'ortho (GeoTIFF) autour de chaque contour

    Tous les fichiers sont dans le dossier de ce script. Rien n'est écrit en base.

.EXAMPLE
    .\lancer_yolo.ps1 -Etape Installer
    .\lancer_yolo.ps1 -Etape OsmYolo
    .\lancer_yolo.ps1 -Etape Exporter                        # jeu osm-yolo-crossings seul tant qu'aucune zone n'est validée
    .\lancer_yolo.ps1 -Etape Entrainer -Nom osm_yolo_seul
    .\lancer_yolo.ps1 -Etape Detecter -Modele "sorties_yolo\entrainements\osm_yolo_seul\weights\best.pt" -Centre "359458.3,6559069.6"
    .\lancer_yolo.ps1 -Etape Preparer
    # ... annotation dans QGIS ...
    .\lancer_yolo.ps1 -Etape Exporter
    .\lancer_yolo.ps1 -Etape Entrainer -Nom oleron_v1 -Depart "sorties_yolo\entrainements\osm_yolo_seul\weights\best.pt"
    .\lancer_yolo.ps1 -Etape Contours -Detections "sorties_yolo\detections\yolo_20261209_180518.gpkg"
    .\lancer_yolo.ps1 -Etape Resserrer -FichierContours "sorties_yolo\contours\contours_20261210_163932_fusion.gpkg"
#>
# CmdletBinding : une option mal écrite provoque une erreur au lieu d'être ignorée.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Installer", "OsmYolo", "Pologne", "Preparer", "Exporter", "Entrainer", "Detecter", "Contours", "Fusionner", "Resserrer", "Extraits", "Comparer", "Bilan")]
    [string]$Etape,
    # Ortho à 10 cm en Lambert 93 (GeoTIFF ou COG). Obligatoire pour les étapes qui lisent l'image.
    [string]$Ortho = "",
    # Voirie de la commune de test (exclue de l'entraînement, utilisée pour Detecter)
    [string]$Voirie = (Join-Path $PSScriptRoot "voirie_st_denis.gpkg"),
    # Entrainer : nom de l'entraînement (dossier de sortie)
    [string]$Nom = "passages",
    # Entrainer : point de départ (yolo11s.pt, ou un best.pt déjà entraîné à affiner)
    [string]$Depart = "yolo11s.pt",
    # Entrainer : nombre d'époques
    [int]$Epochs = 100,
    # Detecter : modèle à utiliser (best.pt)
    [string]$Modele = "",
    # Detecter : carré autour d'un point "x,y" (sinon toute la voirie)
    [string]$Centre = "",
    [int]$Rayon = 50,
    # Detecter : confiance minimale
    [double]$Seuil = 0.25,
    # Exporter : détections contrôlées à ajouter au jeu (champ controle : passage / faux / passage découpé),
    #            un ou plusieurs fichiers séparés par des virgules
    [string]$Controles = "",
    # Comparer : détections des modèles A et B sur la même commune (gpkg de Detecter)
    [string]$DetectionsA = "",
    [string]$DetectionsB = "",
    # Bilan : couche de comparaison contrôlée (champ controle)
    [string]$Comparaison = "",
    # Contours : GeoPackage de détections (contrôlé dans QGIS, champ controle)
    [string]$Detections = "",
    # Fusionner : fichier contours_....gpkg à fusionner (un polygone par passage), et distance en mètres
    [string]$FichierContours = "",
    [double]$Distance = 1.0,
    # Contours : valeurs du champ controle à garder (séparées par des virgules)
    [string]$Garder = "passage",
    # Contours : traiter toutes les détections, sans filtre sur le contrôle
    [switch]$Tout,
    # Ne pas interroger OSM
    [switch]$SansOsm,
    # Segmentation (YOLO-seg) : OsmYolo/Exporter/Entrainer en mode polygones (dossiers *_seg séparés)
    [switch]$Seg,
    # Exporter -Seg : rectangles corrigés dans QGIS (fichiers ..._peinture.gpkg, séparés par des virgules)
    [string]$Polygones = "",
    # Contours : modèle YOLO-seg (best.pt) à utiliser à la place de SAM
    [string]$ModeleSeg = "",
    [string]$Distro = "Ubuntu",
    [string]$Venv = "~/venv-passages"
)

$ErrorActionPreference = "Stop"
$inv = [Globalization.CultureInfo]::InvariantCulture

# Chemin Windows -> chemin WSL (/mnt/c/...)
function Convert-VersWsl([string]$chemin) {
    # Relatif au dossier courant de PowerShell ([IO.Path]::GetFullPath prendrait celui du processus,
    # souvent C:\Users\<nom>, d'où un chemin faux pour les fichiers donnés en relatif)
    $absolu = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($chemin)
    return (wsl -d $Distro -- wslpath -a ($absolu -replace '\\', '/')).Trim()
}

# Lance une commande bash dans WSL. ATTENTION : aucun guillemet double dans $cmd
# (PowerShell 5.1 les supprime en appelant wsl) ; utiliser des guillemets simples.
function Invoke-Wsl([string]$cmd) {
    $chrono = [System.Diagnostics.Stopwatch]::StartNew()
    wsl -d $Distro -- bash -lc $cmd
    $code = $LASTEXITCODE
    $chrono.Stop()
    if ($code -ne 0) { Write-Host "Échec (code $code), voir les messages ci-dessus." -ForegroundColor Red; exit $code }
    Write-Host ("Étape {0} terminée en {1:hh\:mm\:ss}." -f $Etape, $chrono.Elapsed) -ForegroundColor Green
}

# Chemins de travail (tous dans le dossier du script)
$dossier    = Convert-VersWsl $PSScriptRoot
$script     = "$dossier/yolo_passages.py"
# Les étapes qui lisent l'image ont besoin de -Ortho (aucune ortho par défaut dans la version publique)
if ($Etape -in @("Preparer", "Exporter", "Detecter", "Contours", "Resserrer", "Extraits") -and -not $Ortho) {
    Write-Host "Donner -Ortho <ortho à 10 cm en Lambert 93 (GeoTIFF ou COG)>" -ForegroundColor Red; exit 1
}
$orthoW     = if ($Ortho) { Convert-VersWsl $Ortho } else { "" }
$annotation = "$dossier/annotation.gpkg"
$depotPl    = "$dossier/sorties_yolo/osm-yolo-crossings"
$jeuPl      = "$dossier/sorties_yolo/jeu_osm_yolo"
$jeu        = "$dossier/sorties_yolo/jeu"
if ($Seg) {
    # Jeux de segmentation à part : les jeux de détection (boîtes) restent intacts
    $jeuPl = "$dossier/sorties_yolo/jeu_osm_yolo_seg"
    $jeu   = "$dossier/sorties_yolo/jeu_seg"
    # Point de départ par défaut : YOLO11s-seg (téléchargé au 1er lancement)
    if ($Depart -eq "yolo11s.pt") { $Depart = "yolo11s-seg.pt" }
}
# Ancien nom des dossiers (jeu_pologne, jeu_pologne_seg) : repris s'il existe déjà et pas le nouveau
$nomJeu = Split-Path $jeuPl -Leaf
$ancienJeu = $nomJeu -replace "^jeu_osm_yolo", "jeu_pologne"
if ((Test-Path (Join-Path $PSScriptRoot "sorties_yolo\$ancienJeu")) -and -not (Test-Path (Join-Path $PSScriptRoot "sorties_yolo\$nomJeu"))) {
    $jeuPl = "$dossier/sorties_yolo/$ancienJeu"
}
$activer    = "source $Venv/bin/activate && cd '$dossier'"

foreach ($f in @((Join-Path $PSScriptRoot "yolo_passages.py"), (Join-Path $PSScriptRoot "detect_passages_langsam.py"))) {
    if (-not (Test-Path $f)) { Write-Host "Fichier introuvable : $f" -ForegroundColor Red; exit 1 }
}
New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot "sorties_yolo") | Out-Null

switch ($Etape) {
    "Installer" {
        # ultralytics (YOLO11, licence AGPL-3.0), onnx + onnxslim pour l'export, onnxruntime pour le vérifier
        Invoke-Wsl "source $Venv/bin/activate && python -m pip install ultralytics onnx onnxslim onnxruntime && python -c 'import ultralytics; print(ultralytics.__version__)'"
    }
    { $_ -in "OsmYolo", "Pologne" } {
        # Clone partiel : seulement dataset/YOLO (140 Mo) et pas le jeu ATTRIB (1,2 Go)
        $cmd = "set -e; if [ ! -d '$depotPl' ]; then git clone --depth 1 --filter=blob:none --sparse https://github.com/zaczero/osm-yolo-crossings '$depotPl' && cd '$depotPl' && git sparse-checkout set dataset/YOLO; fi; $activer && python '$script' osm-yolo --depot '$depotPl' --sortie '$jeuPl'$(if ($Seg) {' --seg'})"
        Invoke-Wsl $cmd
    }
    "Preparer" {
        $argsPy = "preparer --ortho '$orthoW' --sortie '$annotation'"
        if (Test-Path $Voirie) { $argsPy += " --voirie-test '$(Convert-VersWsl $Voirie)'" }
        Invoke-Wsl "$activer && python '$script' $argsPy"
    }
    "Exporter" {
        $argsPy = "exporter --ortho '$orthoW' --annotation '$annotation' --sortie '$jeu' --osm-yolo '$jeuPl'"
        if (-not (Test-Path (Join-Path $PSScriptRoot "annotation.gpkg"))) {
            # Pas encore d'annotation : on exporte le jeu osm-yolo-crossings seul (fichier d'annotation vide créé à la volée)
            Write-Host "Pas d'annotation.gpkg : jeu osm-yolo-crossings seul." -ForegroundColor Yellow
            $argsPy = "exporter --ortho '$orthoW' --annotation '' --sortie '$jeu' --osm-yolo '$jeuPl'"
        }
        if ($Controles) {
            # Un ou plusieurs fichiers contrôlés, séparés par des virgules
            $listeW = @()
            foreach ($f in ($Controles -split ",")) {
                $f = $f.Trim()
                if (-not (Test-Path $f)) { Write-Host "Fichier introuvable : $f" -ForegroundColor Red; exit 1 }
                $listeW += "'$(Convert-VersWsl $f)'"
            }
            $argsPy += " --controles " + ($listeW -join " ")
        }
        if ($Seg) {
            $argsPy += " --seg"
            if ($Polygones) {
                $listeP = @()
                foreach ($f in ($Polygones -split ",")) {
                    $f = $f.Trim()
                    if (-not (Test-Path $f)) { Write-Host "Fichier introuvable : $f" -ForegroundColor Red; exit 1 }
                    $listeP += "'$(Convert-VersWsl $f)'"
                }
                $argsPy += " --polygones " + ($listeP -join " ")
            }
        }
        Invoke-Wsl "$activer && python '$script' $argsPy"
    }
    "Entrainer" {
        $departW = if (Test-Path $Depart) { "'$(Convert-VersWsl $Depart)'" } else { "'$Depart'" }
        Invoke-Wsl "$activer && python '$script' entrainer --donnees '$jeu/data.yaml' --sortie '$dossier/sorties_yolo/entrainements' --nom '$Nom' --modele $departW --epochs $Epochs"
    }
    "Comparer" {
        foreach ($f in @($DetectionsA, $DetectionsB)) {
            if (-not $f -or -not (Test-Path $f)) { Write-Host "Donner -DetectionsA et -DetectionsB (gpkg de Detecter)" -ForegroundColor Red; exit 1 }
        }
        Invoke-Wsl "$activer && python '$script' comparer --a '$(Convert-VersWsl $DetectionsA)' --b '$(Convert-VersWsl $DetectionsB)' --sortie '$dossier/sorties_yolo/comparaisons'"
    }
    "Bilan" {
        if (-not $Comparaison -or -not (Test-Path $Comparaison)) { Write-Host "Donner -Comparaison <comparaison_....gpkg contrôlé>" -ForegroundColor Red; exit 1 }
        Invoke-Wsl "$activer && python '$script' bilan --comparaison '$(Convert-VersWsl $Comparaison)'"
    }
    "Contours" {
        if (-not $Detections -or -not (Test-Path $Detections)) { Write-Host "Donner -Detections <fichier yolo_....gpkg contrôlé>" -ForegroundColor Red; exit 1 }
        # segment_anything est déjà installé (avec segment-geospatial) ; poids SAM vit_h en cache depuis le test LangSAM
        $argsPy = "contours --detections '$(Convert-VersWsl $Detections)' --ortho '$orthoW' --sortie '$dossier/sorties_yolo/contours' --valeurs '$Garder'"
        if ($Tout) { $argsPy += " --tout" }
        if ($ModeleSeg) {
            if (-not (Test-Path $ModeleSeg)) { Write-Host "Modèle introuvable : $ModeleSeg" -ForegroundColor Red; Write-Host "Modèles non téléchargés ? Lancer .\telecharger_modeles.ps1" -ForegroundColor Yellow; exit 1 }
            $argsPy += " --modele-seg '$(Convert-VersWsl $ModeleSeg)'"
        }
        Invoke-Wsl "$activer && python '$script' $argsPy"
    }
    "Fusionner" {
        if (-not $FichierContours -or -not (Test-Path $FichierContours)) { Write-Host "Donner -FichierContours <contours_....gpkg>" -ForegroundColor Red; exit 1 }
        # Regroupe les contours d'un même passage sans relancer SAM ; résultat : <nom>_fusion.gpkg
        Invoke-Wsl "$activer && python '$script' fusionner --contours '$(Convert-VersWsl $FichierContours)' --distance $($Distance.ToString($inv))"
    }
    "Resserrer" {
        if (-not $FichierContours -or -not (Test-Path $FichierContours)) { Write-Host "Donner -FichierContours <contours_....gpkg>" -ForegroundColor Red; exit 1 }
        # Réduit chaque contour à la peinture blanche qu'il contient ; résultat : <nom>_peinture.gpkg
        Invoke-Wsl "$activer && python '$script' resserrer --contours '$(Convert-VersWsl $FichierContours)' --ortho '$orthoW'"
    }
    "Extraits" {
        if (-not $FichierContours -or -not (Test-Path $FichierContours)) { Write-Host "Donner -FichierContours <contours_....gpkg>" -ForegroundColor Red; exit 1 }
        # Un GeoTIFF par passage dans sorties_yolo\extraits, pour régler la détection de la peinture
        Invoke-Wsl "$activer && python '$script' extraits --contours '$(Convert-VersWsl $FichierContours)' --ortho '$orthoW' --sortie '$dossier/sorties_yolo/extraits'"
    }
    "Detecter" {
        if (-not $Modele) { Write-Host "Donner -Modele <chemin vers le fichier .pt du modèle>" -ForegroundColor Red; exit 1 }
        if (-not (Test-Path $Modele)) {
            # Cas fréquent : les modèles ne sont pas dans le dépôt, ils se téléchargent à part
            Write-Host "Modèle introuvable : $Modele" -ForegroundColor Red
            Write-Host "Modèles non téléchargés ? Lancer .\telecharger_modeles.ps1" -ForegroundColor Yellow
            exit 1
        }
        $argsPy = "detecter --modele '$(Convert-VersWsl $Modele)' --ortho '$orthoW' --voirie '$(Convert-VersWsl $Voirie)' --sortie '$dossier/sorties_yolo/detections' --seuil $($Seuil.ToString($inv))"
        if ($Centre)  { $argsPy += " --centre '$Centre' --rayon $Rayon" }
        if ($SansOsm) { $argsPy += " --sans-osm" }
        Invoke-Wsl "$activer && python '$script' $argsPy"
    }
}
