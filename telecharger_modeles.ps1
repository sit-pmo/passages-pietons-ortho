<#
.SYNOPSIS
    Télécharge les modèles publiés (fichiers .pt et .onnx) et les range dans modeles\.

.DESCRIPTION
    Les modèles ne sont pas dans le dépôt (fichiers trop lourds pour Git) : ils sont joints
    à la version publiée sur GitHub. Ce script les télécharge, puis vérifie leur empreinte
    SHA-256 (preuve que le fichier est complet et non modifié).
    Un fichier déjà présent et intact n'est pas retéléchargé : on peut relancer sans risque.

.EXAMPLE
    .\telecharger_modeles.ps1
    .\telecharger_modeles.ps1 -Version v1.0
#>
[CmdletBinding()]
param(
    # Version publiée à télécharger (étiquette de la page Releases)
    [string]$Version = "v1.0"
)

# Adresse de base des pièces jointes de la version
$base = "https://github.com/sit-pmo/passages-pietons-ortho/releases/download/$Version"

# Fichiers attendus et leur empreinte SHA-256 (version v1.0, voir la note de version)
$modeles = [ordered]@{
    "passages-detection-10cm-v1.pt"      = "9c6d9e392fd8c550c3659dad61903a6bf6e0d786b50573f4818b4a54f567c0c5"
    "passages-detection-10cm-v1.onnx"    = "3975e7a3d9593a168fd2f0a4dbf00e8ca12ce3c6d32dc6adb31696787f00a263"
    "passages-detection-ign20cm-v1.pt"   = "5338bfb20df65ca91972ac12843bb0075d07d88cd6c98ccd106d8e752f6bd5cb"
    "passages-detection-ign20cm-v1.onnx" = "a0f59e3f13b28c284659d7aa504ebad9689284d12402e33545a7f5bd55cb750c"
    "passages-dessin-10cm-v1.pt"         = "a221985829c00f5097e37c4fe118318e2d9def2470b126f220629f0641cd8f00"
}

# Windows PowerShell 5.1 : forcer TLS 1.2 (exigé par GitHub) et couper la barre de progression,
# qui ralentit fortement Invoke-WebRequest
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"

# Dossier de destination : modeles\ à côté de ce script
$dossier = Join-Path $PSScriptRoot "modeles"
New-Item -ItemType Directory -Force -Path $dossier | Out-Null

$erreurs = 0
foreach ($nom in $modeles.Keys) {
    $cible = Join-Path $dossier $nom
    $attendu = $modeles[$nom]

    # Déjà présent et intact : on passe
    if ((Test-Path $cible) -and ((Get-FileHash $cible -Algorithm SHA256).Hash.ToLower() -eq $attendu)) {
        Write-Host "Déjà présent : $nom" -ForegroundColor Green
        continue
    }

    Write-Host "Téléchargement : $nom ..." -ForegroundColor Cyan
    try {
        Invoke-WebRequest -Uri "$base/$nom" -OutFile $cible -UseBasicParsing
    } catch {
        Write-Host "  Échec du téléchargement : $($_.Exception.Message)" -ForegroundColor Red
        $erreurs++
        continue
    }

    # Vérification de l'empreinte : un fichier tronqué ou modifié est supprimé
    $obtenu = (Get-FileHash $cible -Algorithm SHA256).Hash.ToLower()
    if ($obtenu -ne $attendu) {
        Write-Host "  Empreinte incorrecte (fichier incomplet ?) : supprimé, relancer le script." -ForegroundColor Red
        Remove-Item $cible
        $erreurs++
    } else {
        Write-Host "  OK" -ForegroundColor Green
    }
}

if ($erreurs -eq 0) {
    Write-Host "`nLes $($modeles.Count) modèles sont dans $dossier" -ForegroundColor Green
} else {
    Write-Host "`n$erreurs fichier(s) en échec : relancer .\telecharger_modeles.ps1" -ForegroundColor Red
    exit 1
}
