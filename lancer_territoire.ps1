<#
.SYNOPSIS
    Chaîne complète sur un territoire : voirie BD TOPO, ortho IGN, puis détection des passages, commune par commune.

.DESCRIPTION
    Enchaîne les trois lanceurs existants, sans les modifier :
      1. lancer_voirie.ps1     voirie BD TOPO de toutes les communes du territoire (voirie\bdtopo\)
      2. lancer_ortho_ign.ps1  ortho IGN 20 cm agrandie à 10 cm, pour une commune (sorties_ign\)
      3. lancer_yolo.ps1       détection (étape Detecter) sur cette ortho et cette voirie
    Les étapes 2 et 3 se font commune par commune. La détection n'est lancée que si l'ortho est complète.
    Si le flux IGN laisse des blocs en échec, l'ortho est relancée (3 fois au plus) : seuls les blocs
    manquants sont redemandés. Une commune en échec n'arrête pas les autres.

    Résultats dans sorties_territoire\<territoire>\ :
      detections_<INSEE>.gpkg   copie du fichier de détection (couches detections, tuiles, osm_crossing)
      suivi_territoire.csv      une ligne par commune : statut, nombre de détections, durées
      detections_<territoire>.gpkg  toutes les détections fusionnées (doublons en limite de commune retirés)
    Reprise : relancer la même commande. Une commune qui a déjà son detections_<INSEE>.gpkg est sautée.
    Rien n'est écrit en base. Le contrôle dans QGIS reste à faire, commune par commune.

.EXAMPLE
    .\lancer_territoire.ps1 -Communes 17219                        # une commune
    .\lancer_territoire.ps1 -Epci 200041614                        # CC Aunis Sud (24 communes)
    .\lancer_territoire.ps1 -Epci 200041614 -Estimer               # compte les requêtes WMS, sans rien télécharger
    .\lancer_territoire.ps1 -Epci 200041614 -SupprimerOrtho        # efface chaque ortho après sa détection (place disque)
#>
[CmdletBinding()]
param(
    # Territoire : un seul des trois
    [string]$Communes = "",
    [string]$Epci = "",
    [string]$Departement = "",
    # Modèle de détection (défaut : passages-detection-ign20cm-v1, fait pour l'ortho IGN 20 cm agrandie)
    [string]$Modele = "",
    # Confiance minimale (0,35 = réglage testé sur le bassin de Marennes)
    [double]$Seuil = 0.35,
    # Ne pas comparer à OSM (Overpass)
    [switch]$SansOsm,
    # Effacer l'ortho d'une commune une fois sa détection faite (~0,3 Go par commune)
    [switch]$SupprimerOrtho,
    # Compter seulement les requêtes et la taille des orthos (voirie téléchargée, rien d'autre)
    [switch]$Estimer,
    # Nombre de lancements de l'ortho au plus, si le flux laisse des blocs en échec
    [int]$EssaisOrtho = 3,
    [string]$Distro = "Ubuntu",
    [string]$Venv = "~/venv-passages"
)

$ErrorActionPreference = "Stop"

# WSL écrit en UTF-8. Sans ce réglage, PowerShell relit le texte capté (Tee-Object) en page de code
# de la console (850) et les accents sortent en « ├® ». Simple affichage : les fichiers ne sont pas touchés.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# Chemin Windows -> chemin WSL (/mnt/d/...), comme dans les autres lanceurs
function Convert-VersWsl([string]$chemin) {
    $absolu = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($chemin)
    return (wsl -d $Distro -- wslpath -a ($absolu -replace '\\', '/')).Trim()
}

# --- Territoire : un seul à la fois, et un nom pour le dossier de sortie
$choix = @($Communes, $Epci, $Departement) | Where-Object { $_ }
if ($choix.Count -ne 1) { Write-Host "Donner un seul territoire : -Communes, -Epci ou -Departement." -ForegroundColor Red; exit 1 }
if ($Communes)    { $Communes = $Communes -replace '\s', ''; $nom = "communes_" + ($Communes -replace ',', '_') }
if ($Epci)        { $nom = "epci_$Epci" }
if ($Departement) { $nom = "dep_$Departement" }
if ($nom.Length -gt 60) { $nom = $nom.Substring(0, 60) }   # longue liste de communes : nom raccourci

# Modèle par défaut : nom de la version publiée (telecharger_modeles.ps1), sinon rangement interne (weights\best.pt)
if (-not $Modele) {
    $Modele = Join-Path $PSScriptRoot "modeles\passages-detection-ign20cm-v1.pt"
    $interne = Join-Path $PSScriptRoot "modeles\ign20_c\weights\best.pt"
    if (-not (Test-Path $Modele) -and (Test-Path $interne)) { $Modele = $interne }
}
if (-not $Estimer -and -not (Test-Path $Modele)) {
    Write-Host "Modèle introuvable : $Modele" -ForegroundColor Red
    Write-Host "Modèles non téléchargés ? Lancer .\telecharger_modeles.ps1" -ForegroundColor Yellow; exit 1
}

# --- Vérification : les scripts utilisés doivent être présents, et dans la bonne version
#     (lancer_voirie.ps1 doit connaître -Liste, ajouté le 17/12/2026)
$manquants = @("lancer_voirie.ps1", "voirie_bdtopo.py", "lancer_ortho_ign.ps1", "ortho_ign.py", "lancer_yolo.ps1", "yolo_passages.py") |
    Where-Object { -not (Test-Path (Join-Path $PSScriptRoot $_)) }
if ($manquants) { Write-Host "Scripts absents de ce dossier : $($manquants -join ', ')" -ForegroundColor Red; exit 1 }
if (-not (Get-Command (Join-Path $PSScriptRoot "lancer_voirie.ps1")).Parameters.ContainsKey("Liste")) {
    Write-Host "lancer_voirie.ps1 est trop ancien (pas d'option -Liste) : recopier lancer_voirie.ps1 et voirie_bdtopo.py" -ForegroundColor Red
    Write-Host "depuis le dossier de référence." -ForegroundColor Red; exit 1
}

$dossier     = Join-Path $PSScriptRoot "sorties_territoire\$nom"
$dossierVoie = Join-Path $PSScriptRoot "voirie\bdtopo"
$liste       = Join-Path $dossier "communes.csv"
$suivi       = Join-Path $dossier "suivi_territoire.csv"
$dossierDet  = Join-Path $PSScriptRoot "sorties_yolo\detections"
New-Item -ItemType Directory -Force -Path $dossier | Out-Null

# Ajoute une ligne au suivi CSV (séparateur ; pour Excel en français)
function Write-Suivi([string]$insee, [string]$commune, [string]$statut, [string]$detections, [string]$message,
                     [TimeSpan]$duree, [TimeSpan]$dureeOrtho = [TimeSpan]::Zero, [TimeSpan]$dureeDet = [TimeSpan]::Zero) {
    [pscustomobject]@{
        date = (Get-Date -Format "yyyy-MM-dd HH:mm:ss"); code_insee = $insee; commune = $commune; statut = $statut
        detections = $detections; duree_min = [math]::Round($duree.TotalMinutes, 1)
        duree_ortho_min = [math]::Round($dureeOrtho.TotalMinutes, 1); duree_detection_min = [math]::Round($dureeDet.TotalMinutes, 1)
        message = $message
    } | Export-Csv -Path $suivi -Append -Force -NoTypeInformation -Delimiter ';' -Encoding UTF8
}

# Durée lisible (h:mm:ss) pour le bilan
function Format-Duree([TimeSpan]$d) { return "{0}:{1:mm\:ss}" -f [math]::Floor($d.TotalHours), $d }

$chronoTotal = [System.Diagnostics.Stopwatch]::StartNew()
$chronoVoirie = [System.Diagnostics.Stopwatch]::new()
$chronoOrtho  = [System.Diagnostics.Stopwatch]::new()
$chronoDet    = [System.Diagnostics.Stopwatch]::new()
$chronoFusion = [System.Diagnostics.Stopwatch]::new()
$stats = @{ detections = 0; essaisOrtho = 0; relancesOrtho = 0 }

# --- 1. Voirie de tout le territoire (les communes déjà faites ne sont pas redemandées)
Write-Host "`n=== 1. Voirie BD TOPO ($nom) ===" -ForegroundColor Cyan
$argsVoirie = @{ Sortie = $dossierVoie; Liste = $liste; Distro = $Distro; Venv = $Venv }
if ($Communes)    { $argsVoirie.Communes = $Communes }
if ($Epci)        { $argsVoirie.Epci = $Epci }
if ($Departement) { $argsVoirie.Departement = $Departement }
$chronoVoirie.Start()
& (Join-Path $PSScriptRoot "lancer_voirie.ps1") @argsVoirie
$chronoVoirie.Stop()
# Code 2 = quelques communes en erreur : on continue avec les autres
if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne 2) { Write-Host "Voirie : échec, arrêt." -ForegroundColor Red; exit 1 }
if (-not (Test-Path $liste)) { Write-Host "Liste des communes absente : $liste" -ForegroundColor Red; exit 1 }
$communesTerritoire = Import-Csv -Path $liste -Delimiter ';' -Encoding UTF8

# --- 2 et 3. Ortho puis détection, commune par commune
$bilan = @{ ok = 0; deja = 0; echec = 0 }
$i = 0
foreach ($c in $communesTerritoire) {
    $i++
    $insee = $c.code_insee
    $tete = "[$i/$($communesTerritoire.Count)] $insee $($c.commune)"
    $resultat = Join-Path $dossier "detections_$insee.gpkg"
    $voirie = Join-Path $dossierVoie "voirie_$insee.gpkg"
    $chrono = [System.Diagnostics.Stopwatch]::StartNew()

    # Reprise : commune déjà détectée
    if ((Test-Path $resultat) -and -not $Estimer) { Write-Host "$tete : déjà faite" ; $bilan.deja++; continue }
    if ($c.statut -ne "ok" -or -not (Test-Path $voirie)) {
        Write-Host "$tete : pas de voirie, commune sautée" -ForegroundColor Yellow
        Write-Suivi $insee $c.commune "echec_voirie" "" "voirie BD TOPO non téléchargée" $chrono.Elapsed
        $bilan.echec++; continue
    }

    # 2. Ortho IGN (relancée si des blocs restent en échec)
    Write-Host "`n=== $tete : ortho IGN ===" -ForegroundColor Cyan
    $ortho = Join-Path $PSScriptRoot "sorties_ign\$insee\ortho_$($insee)_10cm.tif"
    $argsOrtho = @{ Commune = $insee; Voirie = $voirie; Sortie = $ortho; Distro = $Distro; Venv = $Venv }
    if ($Estimer) { $argsOrtho.Estimer = $true }
    $complete = $false
    $debutOrtho = $chronoOrtho.Elapsed
    $chronoOrtho.Start()
    for ($essai = 1; $essai -le $EssaisOrtho; $essai++) {
        $stats.essaisOrtho++
        if ($essai -gt 1) { $stats.relancesOrtho++ }
        # On garde le texte affiché pour repérer « Incomplet » (ortho_ign.py rend 0 même dans ce cas).
        # 6>&1 : on capte les Write-Host, pas les erreurs (sous PowerShell 5.1, rediriger les erreurs
        # de WSL ferait s'arrêter les lanceurs au premier avertissement Python).
        & (Join-Path $PSScriptRoot "lancer_ortho_ign.ps1") @argsOrtho 6>&1 | Tee-Object -Variable sortieOrtho | Out-Host
        $codeOrtho = $LASTEXITCODE
        $incomplet = ($sortieOrtho | Out-String) -match "Incomplet :"
        if ($codeOrtho -eq 0 -and -not $incomplet) { $complete = $true; break }
        Write-Host "$tete : ortho incomplète (essai $essai/$EssaisOrtho)" -ForegroundColor Yellow
    }
    $chronoOrtho.Stop()
    $dureeOrtho = $chronoOrtho.Elapsed - $debutOrtho
    if ($Estimer) { continue }
    if (-not $complete) {
        Write-Suivi $insee $c.commune "echec_ortho" "" "ortho incomplète après $EssaisOrtho essais : relancer" $chrono.Elapsed $dureeOrtho
        $bilan.echec++; continue
    }

    # 3. Détection (même voirie que l'ortho)
    Write-Host "`n=== $tete : détection ===" -ForegroundColor Cyan
    $debutDet = Get-Date
    $argsYolo = @{ Etape = "Detecter"; Modele = $Modele; Seuil = $Seuil; Ortho = $ortho; Voirie = $voirie; Distro = $Distro; Venv = $Venv }
    if ($SansOsm) { $argsYolo.SansOsm = $true }
    # « exit » dans lancer_yolo.ps1 n'arrête que ce script, pas la boucle. On garde le texte pour le bilan.
    $debutDetChrono = $chronoDet.Elapsed
    $chronoDet.Start()
    & (Join-Path $PSScriptRoot "lancer_yolo.ps1") @argsYolo 6>&1 | Tee-Object -Variable sortieYolo | Out-Host
    $codeYolo = $LASTEXITCODE
    $chronoDet.Stop()
    $dureeDet = $chronoDet.Elapsed - $debutDetChrono
    if ($codeYolo -ne 0) {
        Write-Suivi $insee $c.commune "echec_detection" "" "lancer_yolo.ps1 code $codeYolo" $chrono.Elapsed $dureeOrtho $dureeDet
        $bilan.echec++; continue
    }
    # Fichier écrit par la détection : le yolo_*.gpkg le plus récent, créé après le lancement
    $nouveau = Get-ChildItem -Path $dossierDet -Filter "yolo_*.gpkg" -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -ge $debutDet } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $nouveau) {
        Write-Suivi $insee $c.commune "echec_detection" "" "fichier de détection introuvable" $chrono.Elapsed $dureeOrtho $dureeDet
        $bilan.echec++; continue
    }
    Copy-Item $nouveau.FullName $resultat
    # Nombre de détections : ligne « detections   N » du bilan affiché par yolo_passages.py
    $nbDet = ""
    if (($sortieYolo | Out-String) -match "(?m)^detections\s+(\d+)") { $nbDet = $Matches[1]; $stats.detections += [int]$nbDet }
    Write-Host "$tete : $nbDet détections -> $resultat" -ForegroundColor Green
    Write-Suivi $insee $c.commune "ok" $nbDet "$($nouveau.Name)" $chrono.Elapsed $dureeOrtho $dureeDet
    $bilan.ok++
    if ($SupprimerOrtho) { Remove-Item $ortho, ($ortho -replace '\.tif$', '.suivi.json') -ErrorAction SilentlyContinue }
}

# --- 4. Fusion de toutes les détections du territoire en un seul fichier (contrôle QGIS)
#     Refaite à chaque lancement : relancer la même commande la met à jour.
if (-not $Estimer -and (Get-ChildItem -Path $dossier -Filter "detections_*.gpkg" -ErrorAction SilentlyContinue)) {
    $fusion = Join-Path $dossier "detections_$nom.gpkg"
    $scriptFusion = Join-Path $PSScriptRoot "fusionner_detections.py"
    if (Test-Path $scriptFusion) {
        Write-Host "`n=== Fusion des détections ($nom) ===" -ForegroundColor Cyan
        $chronoFusion.Start()
        wsl -d $Distro -- bash -lc "source $Venv/bin/activate && python '$(Convert-VersWsl $scriptFusion)' --dossier '$(Convert-VersWsl $dossier)' --sortie '$(Convert-VersWsl $fusion)'" |
            Tee-Object -Variable sortieFusion | Out-Host
        $chronoFusion.Stop()
        if (($sortieFusion | Out-String) -match "D\S+tections : (\d+) \(sur (\d+) ; (\d+) doublons") {
            $stats.fusionnees = [int]$Matches[1]; $stats.doublons = [int]$Matches[3]
        }
        if ($LASTEXITCODE -ne 0) { Write-Host "Fusion : échec (les fichiers par commune sont intacts)." -ForegroundColor Yellow }
    } else { Write-Host "fusionner_detections.py absent : pas de fichier fusionné." -ForegroundColor Yellow }
}

# --- 5. Bilan chiffré : affiché et gardé dans bilan_AAAAMMJJ_HHMMSS.txt
#     Durées et détections de CE lancement (les communes déjà faites ne sont pas recomptées) ;
#     « dans le fichier fusionné » compte tout le territoire.
$chronoTotal.Stop()
$taille = (Get-ChildItem -Path (Join-Path $PSScriptRoot "sorties_ign") -Recurse -Filter "ortho_*_10cm.tif" -ErrorAction SilentlyContinue |
    Where-Object { $communesTerritoire.code_insee -contains ($_.Name -replace '^ortho_(.+)_10cm\.tif$', '$1') } |
    Measure-Object -Property Length -Sum).Sum
$lignes = @(
    "Bilan $nom ($(Get-Date -Format 'dd/MM/yyyy HH:mm'))",
    "communes_territoire      $($communesTerritoire.Count)",
    "communes_traitees        $($bilan.ok)",
    "communes_deja_faites     $($bilan.deja)",
    "communes_en_echec        $($bilan.echec)",
    "duree_voirie             $(Format-Duree $chronoVoirie.Elapsed)",
    "duree_telechargement_ign $(Format-Duree $chronoOrtho.Elapsed)  ($($stats.essaisOrtho) lancements, dont $($stats.relancesOrtho) relances)",
    "duree_detection          $(Format-Duree $chronoDet.Elapsed)",
    "duree_fusion             $(Format-Duree $chronoFusion.Elapsed)",
    "duree_totale             $(Format-Duree $chronoTotal.Elapsed)",
    "detections_lancement     $($stats.detections)  (communes traitées dans ce lancement)"
)
if ($null -ne $stats.fusionnees) {
    $lignes += "detections_totales       $($stats.fusionnees)  (fichier fusionné, après $($stats.doublons) doublons en limite retirés)"
}
if ($bilan.ok) {
    $lignes += "duree_moyenne_commune    $(Format-Duree ([TimeSpan]::FromTicks(($chronoOrtho.Elapsed + $chronoDet.Elapsed).Ticks / $bilan.ok)))  (ortho + détection)"
}
if ($taille) { $lignes += "orthos_sur_disque        {0:N2} Go" -f ($taille / 1GB) }
$lignes += "resultats                $dossier"

Write-Host ""
$lignes | ForEach-Object { Write-Host $_ -ForegroundColor Green }
if (-not $Estimer) {
    $lignes | Set-Content -Path (Join-Path $dossier ("bilan_{0}.txt" -f (Get-Date -Format "yyyyMMdd_HHmmss"))) -Encoding UTF8
}
if ($bilan.echec) { Write-Host "Relancer la même commande pour reprendre les communes en échec (voir suivi_territoire.csv)." -ForegroundColor Yellow; exit 2 }
