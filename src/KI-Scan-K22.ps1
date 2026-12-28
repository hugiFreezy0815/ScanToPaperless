<#
KI-Scan V4.8.0 K22 - Paket pruefen und Schritte ausfuehren (Windows PowerShell 5.1)

  -Aktion Pruefen           Pruefsumme, Entpacken, Windows-Pruefung mit eigenen Testdaten (aendert keine Installation)
  -Aktion Testinstallation  zusaetzlich: Vollsicherung der Testinstallation, Rueckstellprobe, Installation, Archivvergleich
  -Aktion Sicherung         nur Vollsicherung der Testinstallation mit Rueckstellprobe
  -Aktion Rueckstellung     Testinstallation sichern und auf den vorherigen Stand zuruecksetzen

Die Produktion (Ordner "KI-Scan") wird von diesem Skript nie als Ziel angenommen.
Eine abweichende Pruefsumme kann nicht uebergangen werden.
#>
[CmdletBinding()]
param(
    [ValidateSet('Pruefen', 'Testinstallation', 'Sicherung', 'Rueckstellung')]
    [string]$Aktion = 'Pruefen',
    [string]$Zip = '',
    [string]$Ziel = 'H:\KI-Scan-Test',
    [string]$Python = 'H:\KI-Scan\Programm\.venv\Scripts\python.exe',
    [string]$Arbeitsordner = '',
    [string]$SicherungNach = ''
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

$Stempel = Get-Date -Format 'yyyyMMdd-HHmmss'
$Protokollordner = Join-Path $env:USERPROFILE 'KI-Scan-K22-Protokolle'
New-Item -ItemType Directory -Force -Path $Protokollordner | Out-Null
$Log = Join-Path $Protokollordner ('K22_{0}_{1}.log' -f $Aktion, $Stempel)
$script:LetzteAusgabe = @()

function Protokoll([string]$Text) {
    Write-Host $Text
    Add-Content -LiteralPath $Log -Value $Text -Encoding UTF8
}

function Pfad([string]$Wert) {
    if ($Wert -match '^[A-Za-z]:\\?$') { return $Wert.Substring(0, 2) + '\' }
    return $Wert.TrimEnd('\')
}

function Schritt([string]$Name, [string[]]$Argumente) {
    Protokoll ''
    Protokoll ('--- ' + $Name)
    Protokoll ('> python -B ' + ($Argumente -join ' '))
    $script:LetzteAusgabe = @()
    $alt = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'     # Meldungen von Python auf der Fehlerausgabe sind kein PowerShell-Abbruch
    & $Python -B @Argumente 2>&1 | ForEach-Object {
        $zeile = [string]$_
        $script:LetzteAusgabe += $zeile
        Protokoll $zeile
    }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $alt
    Protokoll ('Exitcode: ' + $code)
    if ($code -ne 0) { throw ('Schritt "' + $Name + '" fehlgeschlagen (Exitcode ' + $code + ').') }
}

function Vollsicherung([string]$Installer) {
    Schritt 'Vollsicherung der Testinstallation' @($Installer, '--vollsicherung', $SicherungNach, '--ziel', $Ziel)
    $treffer = @($script:LetzteAusgabe | Where-Object { $_ -match '^Vollsicherung erstellt und geprueft: ' })
    if ($treffer.Count -ne 1) { throw 'Der Sicherungsordner wurde nicht gemeldet.' }
    $ordner = $treffer[0] -replace '^Vollsicherung erstellt und geprueft: ', ''
    Schritt 'Rueckstellprobe der Sicherung' @($Installer, '--sicherung-pruefen', $ordner.Trim(), '--ziel', $Ziel)
    Protokoll ('Sicherung: ' + $ordner.Trim())
}

$ergebnis = 1
try {
    Protokoll ('KI-Scan K22, Aktion ' + $Aktion + ', ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
    Protokoll ('Windows: ' + [Environment]::OSVersion.VersionString + ', PowerShell ' + $PSVersionTable.PSVersion)

    if (-not $Zip) { $Zip = Join-Path $PSScriptRoot 'KI-Scan-V480-K22.zip' }
    $Ziel = Pfad ([IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Ziel)))
    if (($Ziel -split '\\') -contains 'KI-Scan') {
        throw ('Das Ziel "' + $Ziel + '" liegt in einem Ordner "KI-Scan" (Produktion). K22 wird nur in einer Testinstallation verwendet.')
    }
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw ('Python nicht gefunden: ' + $Python + ' - bitte mit -Python den Pfad zu python.exe angeben.')
    }
    $Python = (Resolve-Path -LiteralPath $Python).ProviderPath

    $shaDatei = $Zip + '.sha256'
    $fehlt = @()
    if (-not (Test-Path -LiteralPath $Zip -PathType Leaf)) { $fehlt += $Zip }
    if (-not (Test-Path -LiteralPath $shaDatei -PathType Leaf)) { $fehlt += $shaDatei }
    if ($fehlt.Count -gt 0) {
        throw ('Es fehlt: ' + ($fehlt -join ' und ') + ' - ZIP und .sha256-Datei in denselben Ordner legen wie dieses Skript (oder -Zip angeben) und erneut starten.')
    }
    $Zip = (Resolve-Path -LiteralPath $Zip).ProviderPath
    $zeile = [string](Get-Content -LiteralPath $shaDatei -TotalCount 1)
    $soll = ($zeile.Trim() -split '\s+')[0].ToLowerInvariant()
    if ($soll -notmatch '^[0-9a-f]{64}$') { throw ('Die Datei enthaelt keine SHA-256-Pruefsumme: ' + $shaDatei) }
    $ist = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
    Protokoll ('SHA-256 erwartet: ' + $soll)
    Protokoll ('SHA-256 gefunden: ' + $ist)
    if ($ist -ne $soll) { throw 'Die Pruefsumme stimmt NICHT. Datei neu herunterladen; nicht entpacken, nicht installieren.' }

    $laufwerk = Split-Path -Qualifier $Ziel
    if (-not $Arbeitsordner) { $Arbeitsordner = $laufwerk + '\KS22' }
    if (-not $SicherungNach) { $SicherungNach = $laufwerk + '\KS22\Sicherungen' }
    $SicherungNach = Pfad $SicherungNach
    $entpackt = Join-Path (Pfad $Arbeitsordner) $Stempel
    $n = 1
    while (Test-Path -LiteralPath $entpackt) {       # vorhandene Ordner werden nie ueberschrieben
        $n++
        $entpackt = Join-Path (Pfad $Arbeitsordner) ($Stempel + '-' + $n)
    }
    Expand-Archive -LiteralPath $Zip -DestinationPath $entpackt
    Protokoll ('Entpackt nach: ' + $entpackt)
    $installer = Join-Path $entpackt 'Install_KI_Scan_V480.py'

    if ($Aktion -eq 'Pruefen') {
        $bericht = Join-Path $Protokollordner ('Pruefung_' + $Stempel)
        Schritt 'Windows-Pruefung mit Testdaten (dauert laenger; kurz erscheinen Fenster)' @((Join-Path $entpackt 'Pruefskript_K22.py'), '--ausgabe', $bericht)
        Protokoll ('Pruefbericht: ' + (Join-Path $bericht 'Pruefbericht_K22.txt'))
    }
    else {
        if (-not (Test-Path -LiteralPath (Join-Path $Ziel 'Programm') -PathType Container)) {
            throw ('Keine Testinstallation in ' + $Ziel + '. Zuerst nach INSTALLATION_V480.md eine Testkopie anlegen.')
        }
        $steuerung = Join-Path $Ziel 'Programm\ki_scan_control_v480.py'
        if (Test-Path -LiteralPath $steuerung) { Schritt 'KI-Scan der Testinstallation beenden' @($steuerung, '--stop') }
        New-Item -ItemType Directory -Force -Path $SicherungNach | Out-Null
        $liste = Join-Path $Protokollordner ('archivliste-vor_' + $Stempel + '.json')
        Schritt 'Archivliste vorher (nur lesen)' @($installer, '--archivliste', $liste, '--ziel', $Ziel)
        if ($Aktion -eq 'Testinstallation') {
            Schritt 'Vorpruefung (aendert nichts)' @($installer, '--pruefen', '--ziel', $Ziel)
        }
        Vollsicherung $installer
        if ($Aktion -eq 'Testinstallation') {
            Schritt 'Installation in der Testinstallation' @($installer, '--installieren', '--ziel', $Ziel)
            Schritt 'Stand nach der Installation' @($installer, '--vorschau', '--ziel', $Ziel)
        }
        if ($Aktion -eq 'Rueckstellung') {
            Schritt 'Zuruecksetzen auf den vorherigen Stand' @($installer, '--zuruecksetzen', '--letzte', '--ziel', $Ziel)
        }
        Schritt 'Archivvergleich (Exitcode 0 = keine PDF geaendert)' @($installer, '--archivvergleich', $liste, '--ziel', $Ziel)
        Protokoll 'KI-Scan wurde NICHT automatisch gestartet.'
    }
    $ergebnis = 0
}
catch {
    Protokoll ''
    Protokoll ('ABBRUCH: ' + $_.Exception.Message)
    Protokoll 'Nichts loeschen. Nach dem Beheben der Ursache kann derselbe Befehl erneut ausgefuehrt werden.'
}
Protokoll ''
Protokoll ('Ergebnis (Exitcode): ' + $ergebnis)
Protokoll ('Protokoll: ' + $Log)
exit $ergebnis
