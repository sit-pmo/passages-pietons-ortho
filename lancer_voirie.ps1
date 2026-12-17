<#
.SYNOPSIS
    Récupère la voirie BD TOPO (flux WFS de l'IGN) d'une ou plusieurs communes, d'un EPCI ou d'un département.

.DESCRIPTION
    Lance voirie_bdtopo.py dans WSL (même environnement que lancer_yolo.ps1).
    Écrit un fichier voirie_<INSEE>.gpkg par commune (couche « voirie ») dans voirie\bdtopo\,
    prêt pour lancer_ortho_ign.ps1 -Voirie et lancer_yolo.ps1 -Voirie.
    Par défaut : routes revêtues en service (Route à 1 ou 2 chaussées, Rond-point, Bretelle,
    Type autoroutier), tronçons qui touchent la commune + 50 m.
    Relancer la même commande après une coupure : les communes déjà faites ne sont pas redemandées.
    Journal : voirie\bdtopo\journal_voirie.csv. Rien n'est écrit en base.

.EXAMPLE
    .\lancer_voirie.ps1 -Communes 17219                 # Marennes-Hiers-Brouage
    .\lancer_voirie.ps1 -Communes "17219,17058"         # plusieurs communes
    .\lancer_voirie.ps1 -Epci 241700699 -Fusion         # CC du Bassin de Marennes, + un fichier unique
    .\lancer_voirie.ps1 -Departement 17                 # les 462 communes de Charente-Maritime
    .\lancer_voirie.ps1 -Communes 17219 -Natures tout   # toutes les natures (chemins, sentiers...)
#>
[CmdletBinding()]
param(
    # Codes INSEE séparés par des virgules
    [string]$Communes = "",
    # Code SIREN de l'EPCI (241700699 = CC du Bassin de Marennes)
    [string]$Epci = "",
    # Code du département (17 = Charente-Maritime)
    [string]$Departement = "",
    # Dossier de sortie (défaut : voirie\bdtopo\ ; les exports faits à la main dans voirie\ ne sont pas touchés)
    [string]$Sortie = "",
    # Natures BD TOPO gardées, séparées par des virgules. Vide = routes revêtues ; "tout" = pas de filtre
    [string]$Natures = "",
    # Marge autour du contour de la commune, en mètres
    [double]$Marge = 50,
    # Retélécharger même les communes déjà faites (après une mise à jour de la BD TOPO)
    [switch]$Rafraichir,
    # Écrire aussi un fichier unique pour tout le territoire
    [switch]$Fusion,
    # CSV à écrire avec la liste des communes du territoire (utilisé par lancer_territoire.ps1)
    [string]$Liste = "",
    [string]$Distro = "Ubuntu",
    [string]$Venv = "~/venv-passages"
)

$ErrorActionPreference = "Stop"
$inv = [Globalization.CultureInfo]::InvariantCulture

# Un seul territoire à la fois
$choix = @($Communes, $Epci, $Departement) | Where-Object { $_ }
if ($choix.Count -ne 1) {
    Write-Host "Donner un seul territoire : -Communes, -Epci ou -Departement." -ForegroundColor Red; exit 1
}

# Chemin Windows -> chemin WSL (/mnt/d/...)
function Convert-VersWsl([string]$chemin) {
    # Relatif au dossier courant de PowerShell (GetFullPath seul partirait de C:\Users\<nom>)
    $absolu = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($chemin)
    return (wsl -d $Distro -- wslpath -a ($absolu -replace '\\', '/')).Trim()
}

$scriptPy = Join-Path $PSScriptRoot "voirie_bdtopo.py"
if (-not (Test-Path $scriptPy)) { Write-Host "Fichier introuvable : $scriptPy" -ForegroundColor Red; exit 1 }
if (-not $Sortie) { $Sortie = Join-Path $PSScriptRoot "voirie\bdtopo" }
New-Item -ItemType Directory -Force -Path $Sortie | Out-Null

# Arguments du script Python. ATTENTION : pas de guillemets doubles dans la commande WSL
# (PowerShell 5.1 les supprime) ; on utilise des guillemets simples.
$argsPy = "--sortie '$(Convert-VersWsl $Sortie)' --marge $($Marge.ToString($inv))"
if ($Communes)    { $argsPy += " --communes '$($Communes -replace '\s', '')'" }
if ($Epci)        { $argsPy += " --epci '$Epci'" }
if ($Departement) { $argsPy += " --departement '$Departement'" }
if ($Natures -eq "tout") { $argsPy += " --natures ''" }
elseif ($Natures)       { $argsPy += " --natures '$Natures'" }
if ($Rafraichir) { $argsPy += " --rafraichir" }
if ($Fusion)     { $argsPy += " --fusion" }
if ($Liste)      { $argsPy += " --liste '$(Convert-VersWsl $Liste)'" }

$chrono = [System.Diagnostics.Stopwatch]::StartNew()
wsl -d $Distro -- bash -lc "source $Venv/bin/activate && cd '$(Convert-VersWsl $PSScriptRoot)' && python '$(Convert-VersWsl $scriptPy)' $argsPy"
$code = $LASTEXITCODE
if ($code -eq 2) {
    Write-Host "Des communes sont en erreur (voir ci-dessus) : relancer la même commande pour les reprendre." -ForegroundColor Yellow
    exit 2
}
if ($code -ne 0) { Write-Host "Échec (code $code), voir les messages ci-dessus." -ForegroundColor Red; exit $code }
Write-Host ("Terminé en {0:hh\:mm\:ss}." -f $chrono.Elapsed) -ForegroundColor Green

# Rappel de l'étape suivante, sur l'exemple de la première commune écrite
# (fichiers par commune seulement : voirie_ + code INSEE à 5 caractères, 2A/2B compris)
$premier = Get-ChildItem -Path $Sortie -Filter "voirie_*.gpkg" |
    Where-Object { $_.BaseName -match '^voirie_[0-9AB]{5}$' } | Sort-Object Name | Select-Object -First 1
if ($premier) {
    $insee = $premier.BaseName -replace '^voirie_', ''
    Write-Host "`nÉtape suivante (ortho IGN de la commune, avec cette voirie) :" -ForegroundColor Cyan
    Write-Host ".\lancer_ortho_ign.ps1 -Commune $insee -Voirie `"$($premier.FullName)`""
}
