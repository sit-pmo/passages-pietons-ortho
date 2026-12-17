<#
.SYNOPSIS
    Prépare l'ortho IGN 20 cm (flux WMS Géoplateforme) d'une commune, à 10 cm, pour la chaîne YOLO.

.DESCRIPTION
    Lance ortho_ign.py dans WSL (même environnement que lancer_yolo.ps1).
    Le script demande au flux IGN les blocs qui touchent la voirie, les agrandit 2 fois
    (cubique, 20 cm -> 10 cm) et écrit un GeoTIFF creux à 10 cm dans sorties_ign\.
    Il écrit aussi la voirie utilisée (voirie_<code INSEE>.gpkg), à donner à l'étape Detecter.
    Relancer la même commande après une coupure : les blocs déjà faits ne sont pas redemandés.
    Rien n'est écrit en base.

.EXAMPLE
    .\lancer_ortho_ign.ps1 -Estimer                                   # compte les requêtes et la taille, sans télécharger
    .\lancer_ortho_ign.ps1                                            # Marennes-Hiers-Brouage, voirie BD TOPO (flux WFS)
    .\lancer_ortho_ign.ps1 -Voirie "voirie_marennes.gpkg"             # avec la voirie préparée dans QGIS
    .\lancer_ortho_ign.ps1 -Voirie "bdtopo\troncon_de_route.shp"      # BD TOPO locale (découpée sur la commune)
#>
[CmdletBinding()]
param(
    # Code INSEE de la commune (17219 = Marennes-Hiers-Brouage)
    [string]$Commune = "17219",
    # Voirie (gpkg ou shp). Vide = BD TOPO lue sur le flux WFS de l'IGN
    [string]$Voirie = "",
    [string]$CoucheVoirie = "",
    # Natures BD TOPO gardées (si la voirie a un champ nature). "tout" = pas de filtre
    [string]$Natures = "",
    # Demi-largeur couverte autour des axes, en mètres
    [double]$Tampon = 40,
    # Couche WMS de l'IGN (BD ORTHO 2024 à 20 cm pour la Charente-Maritime)
    [string]$Couche = "ORTHOIMAGERY.ORTHOPHOTOS2024",
    # GeoTIFF de sortie (défaut : sorties_ign\ortho_<commune>_10cm.tif)
    [string]$Sortie = "",
    # Test : emprise "xmin,ymin,xmax,ymax" en Lambert 93
    [string]$Emprise = "",
    # Test : nombre maximal de blocs de 204,8 m
    [int]$MaxBlocs = 0,
    # Requêtes WMS en parallèle (l'IGN accepte 40 requêtes/s par adresse IP)
    [int]$Fils = 6,
    # Compression du GeoTIFF : jpeg (petit) ou deflate (sans perte, ~5 fois plus gros)
    [ValidateSet("jpeg", "deflate")]
    [string]$Compression = "jpeg",
    # Compter seulement (pas de téléchargement)
    [switch]$Estimer,
    [string]$Distro = "Ubuntu",
    [string]$Venv = "~/venv-passages"
)

$ErrorActionPreference = "Stop"
$inv = [Globalization.CultureInfo]::InvariantCulture

# Chemin Windows -> chemin WSL (/mnt/d/...)
function Convert-VersWsl([string]$chemin) {
    # Relatif au dossier courant de PowerShell (GetFullPath seul partirait de C:\Users\<nom>)
    $absolu = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($chemin)
    return (wsl -d $Distro -- wslpath -a ($absolu -replace '\\', '/')).Trim()
}

$scriptPy = Join-Path $PSScriptRoot "ortho_ign.py"
if (-not (Test-Path $scriptPy)) { Write-Host "Fichier introuvable : $scriptPy" -ForegroundColor Red; exit 1 }
if (-not $Sortie) { $Sortie = Join-Path $PSScriptRoot "sorties_ign\ortho_$($Commune)_10cm.tif" }
New-Item -ItemType Directory -Force -Path (Split-Path $Sortie) | Out-Null

# Arguments du script Python. ATTENTION : pas de guillemets doubles dans la commande WSL
# (PowerShell 5.1 les supprime) ; on utilise des guillemets simples.
$argsPy = "--commune '$Commune' --sortie '$(Convert-VersWsl $Sortie)' --tampon $($Tampon.ToString($inv)) --couche '$Couche' --fils $Fils --compression $Compression"
if ($Voirie) {
    if (-not (Test-Path $Voirie)) { Write-Host "Voirie introuvable : $Voirie" -ForegroundColor Red; exit 1 }
    $argsPy += " --voirie '$(Convert-VersWsl $Voirie)'"
    if ($CoucheVoirie) { $argsPy += " --couche-voirie '$CoucheVoirie'" }
}
if ($Natures -eq "tout") { $argsPy += " --natures ''" }
elseif ($Natures)       { $argsPy += " --natures '$Natures'" }
if ($Emprise)  { $argsPy += " --emprise '$Emprise'" }
if ($MaxBlocs) { $argsPy += " --max-blocs $MaxBlocs" }
if ($Estimer)  { $argsPy += " --estimer" }

$chrono = [System.Diagnostics.Stopwatch]::StartNew()
wsl -d $Distro -- bash -lc "source $Venv/bin/activate && cd '$(Convert-VersWsl $PSScriptRoot)' && python '$(Convert-VersWsl $scriptPy)' $argsPy"
if ($LASTEXITCODE -ne 0) { Write-Host "Échec (code $LASTEXITCODE), voir les messages ci-dessus." -ForegroundColor Red; exit $LASTEXITCODE }
Write-Host ("Terminé en {0:hh\:mm\:ss}." -f $chrono.Elapsed) -ForegroundColor Green

if (-not $Estimer) {
    # Rappel de la commande suivante (détection avec le modèle retenu sur Oléron)
    $voirieUtilisee = Join-Path (Split-Path $Sortie) "voirie_$Commune.gpkg"
    Write-Host "`nÉtape suivante (détection) :" -ForegroundColor Cyan
    Write-Host ".\lancer_yolo.ps1 -Etape Detecter -Modele `"modeles\passages-detection-ign20cm-v1.pt`" -Seuil 0.35 -Ortho `"$Sortie`" -Voirie `"$voirieUtilisee`""
}
