# modèle cloud-init : passé par copy-userdata.bat (dossier du .bat), sinon à côté de ce script
param([string]$Template = "")
$templatePath = if ($Template) { $Template } else { Join-Path $PSScriptRoot "user-data-template.yaml" }
if (-not (Test-Path $templatePath)) {
    Write-Host "ERREUR : user-data-template.yaml introuvable ($templatePath)."
    Write-Host "Placez-le dans le meme dossier que copy-userdata.bat."
    pause
    exit 1
}

# Auto-detection de la partition bootfs (contient un fichier user-data)
$drive = Get-PSDrive -PSProvider FileSystem |
    Where-Object { Test-Path (Join-Path $_.Root "user-data") } |
    Select-Object -First 1 -ExpandProperty Root
$drive = if ($drive) { $drive.TrimEnd('\') } else { $null }

if (-not $drive) {
    Write-Host "Partition bootfs introuvable. Entrez la lettre de lecteur (ex: D, E, H) :"
    $letter = Read-Host
    $drive = "$($letter.TrimEnd(':')):"
}

if (-not (Test-Path "$drive\user-data")) {
    Write-Host "ERREUR : $drive\user-data introuvable."
    pause
    exit 1
}

Write-Host "Partition bootfs detectee : $drive"

# Extraire le hash genere par Pi Imager
$piData = [System.IO.File]::ReadAllText("$drive\user-data")
$hash = [regex]::Match($piData, 'passwd:\s+"([^"]+)"').Groups[1].Value

if (-not $hash) {
    Write-Host "ERREUR : hash non trouve dans $drive\user-data"
    Write-Host "Verifiez que Pi Imager a bien configure un utilisateur avec mot de passe."
    pause
    exit 1
}

Write-Host "Hash extrait : $($hash.Substring(0, 20))..."

# Injecter le hash dans le template et ecrire sur la SD
$template = [System.IO.File]::ReadAllText($templatePath)
$updated = $template -replace 'passwd: "\$y\$[^"]*"', ('passwd: "' + $hash + '"')
[System.IO.File]::WriteAllText("$drive\user-data", $updated, (New-Object System.Text.UTF8Encoding $false))

Write-Host "OK - user-data mis a jour sur $drive"
Write-Host "Vous pouvez retirer la carte SD et demarrer le Pi."
pause
