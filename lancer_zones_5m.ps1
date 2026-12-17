<#
.SYNOPSIS
    Zones de 5 m en amont des passages piétons (loi LOM) + croisement OSM, calcul dans WSL.

.DESCRIPTION
    Lance zones_amont_5m.py dans l'environnement WSL déjà utilisé pour la chaîne YOLO
    (~/venv-passages, qui contient GeoPandas). Le script :
      - lit les rectangles de passages (couche rectangles, sans les a_verifier = oui) ;
      - télécharge les tronçons BD TOPO (Géoplateforme IGN) et leur sens de circulation ;
      - trace les zones de 5 m en amont, dans le sens de la circulation ;
      - télécharge les voies OSM et reporte le stationnement le long de la voie (parking:*) ;
      - écrit sorties_yolo\stationnement\zones_5m_<date_heure>.gpkg (couches zones_5m et passages).
    Le nom de sortie est horodaté pour ne jamais écraser un fichier ouvert dans QGIS.
    Rien n'est écrit en base.

.EXAMPLE
    .\lancer_zones_5m.ps1
    .\lancer_zones_5m.ps1 -Passages "sorties_yolo\contours\contours_20261211_112517.gpkg"   # Saint-Georges
    .\lancer_zones_5m.ps1 -Distance 8
    .\lancer_zones_5m.ps1 -SansOsm
#>
# CmdletBinding : une option mal écrite provoque une erreur au lieu d'être ignorée.
[CmdletBinding()]
param(
    # Rectangles de passages (défaut : Saint-Denis, fichier corrigé du 11/12)
    [string]$Passages = (Join-Path $PSScriptRoot "sorties_yolo\contours\contours_20261211_111241.gpkg"),
    # Longueur de la zone en amont, en mètres (5 = minimum légal)
    [double]$Distance = 5.0,
    # Débord de la zone sur le trottoir, en mètres (places en encoche)
    [double]$MargeTrottoir = 2.0,
    # Ne pas interroger OpenStreetMap
    [switch]$SansOsm,
    # Écarter aussi les passages a_verifier = oui (convention de La Brée : passages écartés)
    [switch]$ExclureAVerifier,
    [string]$Distro = "Ubuntu",
    [string]$Venv = "~/venv-passages"
)

$ErrorActionPreference = "Stop"
$inv = [Globalization.CultureInfo]::InvariantCulture

# Chemin Windows -> chemin WSL (/mnt/c/...)
# Un chemin relatif est pris depuis le dossier courant de PowerShell (Get-Location) :
# GetFullPath seul partirait du dossier de démarrage du processus (souvent C:\Users\<nom>).
function Convert-VersWsl([string]$chemin) {
    if (-not [System.IO.Path]::IsPathRooted($chemin)) { $chemin = Join-Path (Get-Location).Path $chemin }
    $absolu = [System.IO.Path]::GetFullPath($chemin)
    return (wsl -d $Distro -- wslpath -a ($absolu -replace '\\', '/')).Trim()
}

# Vérifications avant lancement
$script = Join-Path $PSScriptRoot "zones_amont_5m.py"
if (-not (Test-Path $script))   { throw "Script introuvable : $script" }
if (-not (Test-Path $Passages)) { throw "Fichier de passages introuvable : $Passages" }

# Dossier et nom de sortie horodaté
$dossierSortie = Join-Path $PSScriptRoot "sorties_yolo\stationnement"
New-Item -ItemType Directory -Force -Path $dossierSortie | Out-Null
$sortie = Join-Path $dossierSortie ("zones_5m_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".gpkg")

# Arguments Python : guillemets simples seulement (PowerShell 5.1 supprime les doubles vers wsl)
$argsPy = "--passages '$(Convert-VersWsl $Passages)' --sortie '$(Convert-VersWsl $sortie)'" +
          " --distance $($Distance.ToString($inv)) --marge-trottoir $($MargeTrottoir.ToString($inv))"
if ($SansOsm) { $argsPy += " --sans-osm" }
if ($ExclureAVerifier) { $argsPy += " --exclure-a-verifier" }

$cmd = "source $Venv/bin/activate && python '$(Convert-VersWsl $script)' $argsPy"
Write-Host "Lancement dans WSL ($Distro)..." -ForegroundColor Cyan
$chrono = [System.Diagnostics.Stopwatch]::StartNew()
wsl -d $Distro -- bash -lc $cmd
$code = $LASTEXITCODE
$chrono.Stop()
if ($code -ne 0) { throw "Échec (code $code) après $([int]$chrono.Elapsed.TotalSeconds) s" }
Write-Host "Terminé en $([int]$chrono.Elapsed.TotalSeconds) s : $sortie" -ForegroundColor Green
Write-Host "À ouvrir dans QGIS : couche zones_5m, champ controle à remplir (place marquée / stationnement de fait / rien)."
