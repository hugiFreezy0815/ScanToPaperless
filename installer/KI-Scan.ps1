<#
KI-Scan V4.8.0 K24 - Paket pruefen und Schritte ausfuehren (Windows PowerShell 5.1)

  -Aktion Vorabcheck        nur Pruefsumme und alle Vorbedingungen der Testinstallation (aendert nichts)
  -Aktion Pruefen           Pruefsumme, Entpacken, Windows-Pruefung mit eigenen Testdaten (aendert keine Installation)
  -Aktion Testinstallation  Vollsicherung der Testinstallation, Rueckstellprobe, Installation, Archivvergleich
  -Aktion Sicherung         nur Vollsicherung der Testinstallation mit Rueckstellprobe
  -Aktion Rueckstellung     Testinstallation sichern und auf den vorherigen Stand zuruecksetzen
  -Aktion Testdaten         synthetische Dokumente und Vergleichsliste fuer die fachliche Abnahme erzeugen;
                            legt eine Scan-PDF im Archiv der TESTINSTALLATION ab
  -Aktion Messung           K22 gegen K24: elf synthetische Monatsabrechnungen mit der echten lokalen KI (mehrere
                            Stunden; aendert keine Installation; braucht zusaetzlich das K22-Paket)

Jeder Lauf schreibt ein eigenes Protokoll und einen Abschlussbericht. Die Produktion wird nur gelesen; ihr
Bestand wird vor und nach jedem Lauf verglichen. Eine abweichende Pruefsumme kann nicht uebergangen werden.

Exitcode  0 = erfolgreich
          1 = abgebrochen, bevor eine Installation geaendert wurde (derselbe Befehl kann wiederholt werden)
          2 = abgebrochen, nachdem Installation oder Rueckstellung gestartet wurde (Stand zuerst pruefen)
          3 = Bestand der Produktion weicht ab (sofort melden, nichts weiter ausfuehren)
          4 = Pruefung UNVOLLSTAENDIG, nicht freigabefaehig (nichts fehlgeschlagen, aber Pflichtpruefungen offen)
          5 = Messung mit Abweichung (Zuordnung nicht bestaetigt, siehe Messbericht)

-Aktion Pruefen allein ergibt nie einen Freigabenachweis: Der Skripttest selbst (F05), die Upgradewege und der
Rechnerneustart gehoeren nicht dazu und stehen im Pruefbericht als offen (Exitcode 4).
#>
[CmdletBinding()]
param(
    [ValidateSet('Vorabcheck', 'Pruefen', 'Testinstallation', 'Sicherung', 'Rueckstellung', 'Testdaten', 'Messung')]
    [string]$Aktion = 'Pruefen',
    [string]$Zip = '',
    [string]$VergleichsZip = '',
    [string]$Ziel = 'H:\KI-Scan-Test',
    [string]$Produktion = 'H:\KI-Scan',
    [string]$ProduktionBuild = 'V480-K14-20261220',
    [switch]$OhneProduktion,
    [string]$Python = 'H:\KI-Scan\Programm\.venv\Scripts\python.exe',
    [string]$Arbeitsordner = '',
    [string]$SicherungNach = '',
    [string]$Protokollordner = ''
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

$Paketpruefsumme = '@@PAKET_SHA256@@'          # wird beim Erstellen der Lieferung eingesetzt
$Paketname = 'KI-Scan-V480-K24.zip'
$K22Pruefsumme = 'cd3f10e717c2a8fe0502b0724885e9ca5422533e9ec90ddaf70eefd5c8812a60'
$NeuerBuild = 'V480-K24-20261229'
$Ausgangsbuilds = @('V480-K14-20261220', 'V480-K21-20261222', 'V480-K22-20261222', 'V480-K23-20261223',
                   'V480-K24-20261229')

$Beginn = Get-Date
$Kennung = $Beginn.ToString('yyyyMMdd-HHmmss') + '-' + $PID + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6)
$script:Zeilen = New-Object 'System.Collections.Generic.List[string]'
$script:Writer = $null
$script:Log = ''
$script:Protokolle = New-Object 'System.Collections.Generic.List[string]'
$script:Protokollprobleme = New-Object 'System.Collections.Generic.List[string]'
$script:Schritte = New-Object 'System.Collections.Generic.List[string]'
$script:LetzteAusgabe = New-Object 'System.Collections.Generic.List[string]'
$script:Veraendernd = $false
$script:LetzterCode = 0

# ---------------------------------------------------------------- Protokoll
# Die Datei wird je Lauf neu angelegt und bis zum Ende offen gehalten. Andere Programme duerfen mitlesen, aber
# nicht schreiben. Ein Protokollfehler bricht niemals einen Schritt ab: Es wird eine neue Datei mit dem
# vollstaendigen bisherigen Verlauf begonnen, notfalls in %TEMP%.
function Protokollorte {
    $orte = @()
    if ($Protokollordner) { $orte += $Protokollordner }
    elseif ($env:USERPROFILE) { $orte += [IO.Path]::Combine($env:USERPROFILE, 'KI-Scan-K24-Protokolle') }
    $orte += [IO.Path]::Combine([IO.Path]::GetTempPath(), 'KI-Scan-K24-Protokolle')
    return $orte
}

function Melde([string]$Text) {
    $script:Protokollprobleme.Add($Text)
    $script:Zeilen.Add('PROTOKOLL: ' + $Text)
    try { Write-Host ('PROTOKOLL: ' + $Text) -ForegroundColor Yellow } catch { }
}

function Open-Protokoll {
    $nr = $script:Protokolle.Count + 1
    foreach ($ordner in @(Protokollorte)) {
        $strom = $null
        $w = $null
        try {
            [void][IO.Directory]::CreateDirectory($ordner)
            $datei = [IO.Path]::Combine($ordner, ('K24_{0}_{1}_{2}.log' -f $Aktion, $Kennung, $nr))
            $strom = New-Object IO.FileStream($datei, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
            $w = New-Object IO.StreamWriter($strom, (New-Object Text.UTF8Encoding($true)))
            foreach ($z in $script:Zeilen) { $w.WriteLine($z) }
            $w.Flush()
            $w.AutoFlush = $true
            $script:Writer = $w
            $script:Log = $datei
            $script:Protokolle.Add($datei)
            return
        }
        catch {
            if ($null -ne $w) { try { $w.Dispose() } catch { } }
            if ($null -ne $strom) { try { $strom.Dispose() } catch { } }
            Melde ('Datei nicht verfuegbar in ' + $ordner + ': ' + $_.Exception.Message)
        }
    }
}

function Protokoll([string]$Text) {
    try { Write-Host $Text } catch { }
    $script:Zeilen.Add($Text)
    if ($null -eq $script:Writer) { return }
    try { $script:Writer.WriteLine($Text) }
    catch {
        $grund = $_.Exception.Message
        $alt = $script:Writer
        $script:Writer = $null
        try { $alt.Dispose() } catch { }
        Melde ('Schreibfehler in ' + $script:Log + ' (' + $grund + ') - neue Protokolldatei')
        if ($script:Protokolle.Count -lt 5) { Open-Protokoll }
    }
}

# ---------------------------------------------------------------- Hilfen
function Pfad([string]$Wert) {
    $voll = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Wert))
    if ($voll -match '^[A-Za-z]:\\?$') { return $voll.Substring(0, 2) + '\' }
    return $voll.TrimEnd('\')
}

function Liegt-In([string]$Unterordner, [string]$Ordner) {
    return ($Unterordner + '\').StartsWith($Ordner + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Build-Von([string]$Basis) {
    # Bis K23 heisst die Datei ki_scan_base_v480.py. Der alte Name geht vor: beide gibt es nur nach einer aelteren Installation.
    # Neben ki_scan_v473.py ist ki_scan_base.py nur ein Rest: dann laeuft V4.7.3 (ohne Build).
    $datei = @('ki_scan_base_v480.py', 'ki_scan_v473.py', 'ki_scan_base.py') | ForEach-Object { [IO.Path]::Combine($Basis, 'Programm', $_) } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if (-not $datei -or $datei.EndsWith('ki_scan_v473.py')) { return '' }
    $treffer = Select-String -LiteralPath $datei -Pattern "^BUILD = '([^']+)'" | Select-Object -First 1
    if ($null -eq $treffer) { return '' }
    return $treffer.Matches[0].Groups[1].Value
}

function Keine-Verknuepfung([string[]]$Ordner) {
    foreach ($p in $Ordner) {
        if ($p -and (Test-Path -LiteralPath $p) -and
            ((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw ('Verzeichnisverknuepfung (nicht zulaessig): ' + $p)
        }
    }
}

function Keine-offenen-Vorgaenge([string]$Basis) {
    if (Test-Path -LiteralPath ([IO.Path]::Combine($Basis, 'Programm\installation.state.json'))) {
        throw ('Unterbrochene Installation in ' + $Basis + '. Zuerst -Aktion Rueckstellung ausfuehren (stellt den Stand vor der abgebrochenen Installation wieder her), danach denselben Befehl erneut.')
    }
    foreach ($marke in @('processing.pending.json', 'installation.lock', 'installation.state.json', '.staging-v480')) {
        if (Test-Path -LiteralPath ([IO.Path]::Combine($Basis, 'Programm\' + $marke))) {
            throw ('Offener Vorgang in ' + $Basis + ': Programm\' + $marke + ' - zuerst klaeren.')
        }
    }
}

function Schritt([string]$Name, [string[]]$Argumente, [int[]]$Zulaessig = @(0)) {
    Protokoll ''
    Protokoll ('--- ' + $Name)
    Protokoll ('> python -B ' + ($Argumente -join ' '))
    $script:LetzteAusgabe.Clear()
    $uhr = [Diagnostics.Stopwatch]::StartNew()
    $alt = $ErrorActionPreference
    $code = -1
    $ErrorActionPreference = 'Continue'     # Meldungen von Python auf der Fehlerausgabe sind kein PowerShell-Abbruch
    $global:LASTEXITCODE = -1
    try {
        & $Python -B @Argumente 2>&1 | ForEach-Object {
            $zeile = [string]$_
            $script:LetzteAusgabe.Add($zeile)
            Protokoll $zeile
        }
        $code = $global:LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $alt
        $script:Schritte.Add(('{0}: Exitcode {1}, {2:N0} s' -f $Name, $code, $uhr.Elapsed.TotalSeconds))
    }
    Protokoll ('Exitcode: ' + $code)
    $script:LetzterCode = $code
    if ($Zulaessig -notcontains $code) { throw ('Schritt "' + $Name + '" fehlgeschlagen (Exitcode ' + $code + ').') }
}

function Vollsicherung {
    Schritt 'Vollsicherung der Testinstallation' @($installer, '--vollsicherung', $SicherungNach, '--ziel', $Ziel)
    $treffer = @($script:LetzteAusgabe | Where-Object { $_ -match '^Vollsicherung erstellt und geprueft: ' })
    if ($treffer.Count -ne 1) { throw 'Der Sicherungsordner wurde nicht gemeldet.' }
    $script:Sicherung = ($treffer[0] -replace '^Vollsicherung erstellt und geprueft: ', '').Trim()
    Schritt 'Rueckstellprobe der Sicherung' @($installer, '--sicherung-pruefen', $script:Sicherung, '--ziel', $Ziel)
}

# ---------------------------------------------------------------- Ablauf
$ergebnis = 1
$befund = 0          # 4 = Pruefung unvollstaendig, 5 = Messung mit Abweichung: kein Abbruch, aber nie "erfolgreich"
$grund = ''
$installer = ''
$script:Sicherung = ''
$inventarVorher = ''
$archivVorher = ''
$zielBuildVorher = ''
$schreibend = @('Testinstallation', 'Sicherung', 'Rueckstellung') -contains $Aktion
try {
    Open-Protokoll
    Protokoll ('KI-Scan K24, Aktion ' + $Aktion + ', ' + $Beginn.ToString('yyyy-MM-dd HH:mm:ss'))
    Protokoll ('Windows: ' + [Environment]::OSVersion.VersionString + ', PowerShell ' + $PSVersionTable.PSVersion)
    if ($null -eq $script:Writer) { throw 'Es kann kein Protokoll geschrieben werden. Es wurde nichts ausgefuehrt.' }
    if ($env:KI_SCAN_ROOT) { throw 'KI_SCAN_ROOT ist gesetzt. Bitte in einer neuen Sitzung ohne diese Variable starten.' }

    if (-not $Zip) { $Zip = Join-Path $PSScriptRoot $Paketname }
    $Ziel = Pfad $Ziel
    if (($Ziel -split '\\') -contains 'KI-Scan') {
        throw ('Das Ziel "' + $Ziel + '" liegt in einem Ordner "KI-Scan" (Produktion). K24 wird nur in einer Testinstallation verwendet.')
    }
    if ($OhneProduktion) { $Produktion = '' } else { $Produktion = Pfad $Produktion }
    if ($Produktion -and ((Liegt-In $Ziel $Produktion) -or (Liegt-In $Produktion $Ziel))) {
        throw 'Testinstallation und Produktion duerfen nicht ineinander liegen.'
    }
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw ('Python nicht gefunden: ' + $Python + ' - bitte mit -Python den Pfad zu python.exe angeben.')
    }
    $Python = (Resolve-Path -LiteralPath $Python).ProviderPath

    $laufwerk = Split-Path -Qualifier $Ziel
    if (-not $Arbeitsordner) { $Arbeitsordner = $laufwerk + '\KS24' }
    if (-not $SicherungNach) { $SicherungNach = $laufwerk + '\KS24\Sicherungen' }
    $Arbeitsordner = Pfad $Arbeitsordner
    $SicherungNach = Pfad $SicherungNach
    foreach ($o in @($Arbeitsordner, $SicherungNach)) {
        if ((Liegt-In $o $Ziel) -or ($Produktion -and (Liegt-In $o $Produktion))) {
            throw ('Arbeits- und Sicherungsordner muessen ausserhalb der Installationen liegen: ' + $o)
        }
    }

    # Paket: Pruefsumme aus der Lieferung UND aus der .sha256-Datei
    if ($Paketpruefsumme -notmatch '^[0-9a-f]{64}$') { throw 'Dieses Skript stammt nicht aus einer Lieferung (keine Pruefsumme eingetragen).' }
    $shaDatei = $Zip + '.sha256'
    $fehlt = @()
    if (-not (Test-Path -LiteralPath $Zip -PathType Leaf)) { $fehlt += $Zip }
    if (-not (Test-Path -LiteralPath $shaDatei -PathType Leaf)) { $fehlt += $shaDatei }
    if ($fehlt.Count -gt 0) {
        throw ('Es fehlt: ' + ($fehlt -join ' und ') + ' - ZIP und .sha256-Datei in denselben Ordner legen wie dieses Skript (oder -Zip angeben).')
    }
    $Zip = (Resolve-Path -LiteralPath $Zip).ProviderPath
    $zeile = [string](Get-Content -LiteralPath $shaDatei -TotalCount 1)
    $soll = ($zeile.Trim() -split '\s+')[0].ToLowerInvariant()
    $ist = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
    Protokoll ('SHA-256 erwartet: ' + $Paketpruefsumme)
    Protokoll ('SHA-256 gefunden: ' + $ist)
    if ($ist -ne $Paketpruefsumme -or $soll -ne $Paketpruefsumme) {
        throw 'Die Pruefsumme stimmt NICHT. Datei neu herunterladen; nicht entpacken, nicht installieren.'
    }

    # Vorbedingungen
    Keine-Verknuepfung @($Arbeitsordner, $SicherungNach)
    if ($Produktion -and ($Aktion -ne 'Pruefen' -or (Test-Path -LiteralPath $Produktion))) {
        Keine-Verknuepfung @($Produktion, "$Produktion\Programm", "$Produktion\01_Fertig", "$Produktion\02_Pruefen", "$Produktion\03_Originale")
        $pb = Build-Von $Produktion
        if ($pb -ne $ProduktionBuild) {
            throw ('Produktion "' + $Produktion + '" hat den Stand "' + $pb + '" statt "' + $ProduktionBuild + '" (anderer Ordner: -Produktion; ohne Produktion: -OhneProduktion).')
        }
        Protokoll ('Produktion: ' + $pb + ' (wird nur gelesen)')
    }
    elseif (-not $Produktion) { Protokoll 'Ohne Produktion (-OhneProduktion).' }
    else { Protokoll ('Keine Produktion unter ' + $Produktion + ' - Bestandsvergleich entfaellt.') }

    $pruefeInstallation = $schreibend -or $Aktion -eq 'Vorabcheck'
    if ($pruefeInstallation) {
        if (-not (Test-Path -LiteralPath (Join-Path $Ziel 'Programm') -PathType Container)) {
            throw ('Keine Testinstallation in ' + $Ziel + '. Zuerst nach INSTALLATION_V480.md eine Testkopie anlegen.')
        }
        Keine-Verknuepfung @($Ziel, "$Ziel\Programm", "$Ziel\01_Fertig", "$Ziel\02_Pruefen", "$Ziel\03_Originale")
        $zielBuildVorher = Build-Von $Ziel
        Protokoll ('Testinstallation: ' + $zielBuildVorher)
        if ($Aktion -ne 'Rueckstellung' -and $Ausgangsbuilds -notcontains $zielBuildVorher) {
            throw ('Ausgangsstand "' + $zielBuildVorher + '" der Testinstallation ist nicht freigegeben: ' + ($Ausgangsbuilds -join ', '))
        }
        if ($Produktion) { Keine-offenen-Vorgaenge $Produktion }
        if ($Aktion -ne 'Rueckstellung') { Keine-offenen-Vorgaenge $Ziel }
        $laufend = @(Get-Process -Name python, pythonw, ollama, llama-server -ErrorAction SilentlyContinue)
        if ($laufend.Count -gt 0) {
            $namen = ($laufend | ForEach-Object { $_.ProcessName } | Sort-Object -Unique) -join ', '
            throw ('Diese Programme zuerst beenden (KI-Scan, Ollama): ' + $namen)
        }
    }

    if ($Aktion -eq 'Testdaten') {
        if ((Build-Von $Ziel) -ne $NeuerBuild) { throw ('In ' + $Ziel + ' ist nicht ' + $NeuerBuild + ' installiert. Zuerst -Aktion Testinstallation.') }
        Keine-Verknuepfung @($Ziel, "$Ziel\Programm", "$Ziel\01_Fertig")
        Keine-offenen-Vorgaenge $Ziel
        $laufend = @(Get-Process -Name python, pythonw -ErrorAction SilentlyContinue)
        if ($laufend.Count -gt 0) { throw 'KI-Scan zuerst beenden (laufende Python-Prozesse).' }
    }

    if ($Aktion -eq 'Messung') {
        if (-not $VergleichsZip) { $VergleichsZip = Join-Path $PSScriptRoot 'KI-Scan-V480-K22.zip' }
        if (-not (Test-Path -LiteralPath $VergleichsZip -PathType Leaf)) { throw ('Vergleichspaket fehlt: ' + $VergleichsZip) }
        $VergleichsZip = (Resolve-Path -LiteralPath $VergleichsZip).ProviderPath
        if ((Get-FileHash -LiteralPath $VergleichsZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $K22Pruefsumme) {
            throw 'Das Vergleichspaket ist nicht das gelieferte K22-Paket (Pruefsumme abweichend).'
        }
        if (-not (Test-Path -LiteralPath (Join-Path $Ziel 'Programm') -PathType Container)) {
            throw ('Keine Testinstallation in ' + $Ziel + ' (Kategorien, Einstellungen und Ollama werden von dort gelesen).')
        }
        $laufend = @(Get-Process -Name python, pythonw, ollama, llama-server -ErrorAction SilentlyContinue)
        if ($laufend.Count -gt 0) {
            $namen = ($laufend | ForEach-Object { $_.ProcessName } | Sort-Object -Unique) -join ', '
            throw ('Diese Programme zuerst beenden (KI-Scan, Ollama): ' + $namen)
        }
    }

    if ($Aktion -ne 'Vorabcheck') {
        $entpackt = Join-Path $Arbeitsordner $Kennung         # je Lauf ein neuer Ordner; nichts wird ueberschrieben
        Expand-Archive -LiteralPath $Zip -DestinationPath $entpackt
        Protokoll ('Entpackt nach: ' + $entpackt)
        $installer = Join-Path $entpackt 'Install_KI_Scan.py'
        $berichtordner = Split-Path -Parent $script:Log
        if ($Produktion -and (Test-Path -LiteralPath $Produktion)) {
            $datei = Join-Path $berichtordner ('inventar-produktion_' + $Kennung + '.json')
            Schritt 'Bestand der Produktion erfassen (nur lesen)' @($installer, '--inventar', $datei, '--ziel', $Produktion)
            $inventarVorher = $datei
        }
    }

    if ($Aktion -eq 'Pruefen') {
        $bericht = Join-Path $berichtordner ('Pruefung_' + $Kennung)
        Schritt 'Windows-Pruefung mit Testdaten (dauert laenger; kurz erscheinen Fenster)' @((Join-Path $entpackt 'Pruefskript.py'), '--ausgabe', $bericht) @(0, 4)
        if ($script:LetzterCode -eq 4) {
            $befund = 4
            $grund = 'Pflichtpruefungen offen; die Liste steht im Pruefbericht unter OFFENE PFLICHTPRUEFUNGEN.'
        }
        Protokoll ('Pruefbericht: ' + (Join-Path $bericht 'Pruefbericht_K23.txt'))
    }
    elseif ($Aktion -eq 'Testdaten') {
        $daten = Join-Path $Arbeitsordner ('Testdaten_' + $Kennung)
        Schritt 'Testdaten fuer die fachliche Abnahme erzeugen' @((Join-Path $entpackt 'Testdaten.py'), '--ausgabe', $daten, '--ins-archiv', $Ziel)
        Protokoll ('Testdaten: ' + $daten)
        Protokoll ('Vergleichsliste: ' + (Join-Path $daten 'Vergleichsliste_K23.txt'))
    }
    elseif ($Aktion -eq 'Messung') {
        $k22 = Join-Path $Arbeitsordner ($Kennung + '-K22')
        Expand-Archive -LiteralPath $VergleichsZip -DestinationPath $k22
        $bericht = Join-Path $berichtordner ('Messung_' + $Kennung)
        Schritt 'Messlauf K22 gegen K24 (echte lokale KI; mehrere Stunden)' @((Join-Path $entpackt 'Messlauf.py'), '--paket', $k22, '--paket', $entpackt, '--ausgabe', $bericht, '--installation', $Ziel) @(0, 1)
        if ($script:LetzterCode -eq 1) {
            if (-not (Test-Path -LiteralPath (Join-Path $bericht 'Messbericht_K23.txt'))) { throw 'Der Messlauf wurde nicht abgeschlossen.' }
            $befund = 5
            $grund = 'Die Zuordnung weicht von der Referenz oder zwischen den Paketen ab (Messbericht, Zeilen ABWEICHUNG).'
        }
        Protokoll ('Messbericht: ' + (Join-Path $bericht 'Messbericht_K23.txt'))
    }
    elseif ($schreibend) {
        [void][IO.Directory]::CreateDirectory($SicherungNach)
        $datei = Join-Path $berichtordner ('archivliste-test_' + $Kennung + '.json')
        Schritt 'Archivliste der Testinstallation (nur lesen)' @($installer, '--archivliste', $datei, '--ziel', $Ziel)
        $archivVorher = $datei
        if ($Aktion -eq 'Testinstallation') {
            Schritt 'Vorpruefung (aendert nichts)' @($installer, '--pruefen', '--ziel', $Ziel)
        }
        # Nach einem harten Abbruch sperrt die offene Installation jede Sicherung; zuerst deren eigener Ruecksprung.
        $unterbrochen = Test-Path -LiteralPath (Join-Path $Ziel 'Programm\installation.state.json')
        if (-not $unterbrochen) { Vollsicherung }
        if ($Aktion -eq 'Testinstallation') {
            $script:Veraendernd = $true
            Schritt 'Installation in der Testinstallation' @($installer, '--installieren', '--ziel', $Ziel)
            if ((Build-Von $Ziel) -ne $NeuerBuild) { throw ('Nach der Installation ist nicht ' + $NeuerBuild + ' installiert.') }
            Schritt 'Stand nach der Installation' @($installer, '--vorschau', '--ziel', $Ziel)
        }
        if ($Aktion -eq 'Rueckstellung' -and $unterbrochen) {
            Protokoll 'Unterbrochene Installation erkannt: wiederhergestellt wird der Stand vor der abgebrochenen Installation aus deren Sicherung.'
            $script:Veraendernd = $true
            Schritt 'Unterbrochene Installation zuruecksetzen' @($installer, '--zuruecksetzen', '--ziel', $Ziel)
        }
        elseif ($Aktion -eq 'Rueckstellung') {
            $script:Veraendernd = $true
            Schritt 'Zuruecksetzen auf den vorherigen Stand' @($installer, '--zuruecksetzen', '--letzte', '--ziel', $Ziel)
        }
        Protokoll 'KI-Scan wurde NICHT automatisch gestartet.'
    }
    else { Protokoll 'Vorabcheck bestanden. Es wurde nichts geaendert.' }
    $ergebnis = $befund
}
catch {
    $grund = $_.Exception.Message
    Protokoll ''
    Protokoll ('ABBRUCH: ' + $grund)
    if ($script:Veraendernd) { $ergebnis = 2 }
}
finally {
    # Kontrollen laufen auch nach einem Abbruch
    if ($archivVorher) {
        try { Schritt 'Archivvergleich der Testinstallation (keine PDF geaendert)' @($installer, '--archivvergleich', $archivVorher, '--ziel', $Ziel) }
        catch {
            Protokoll ('ABWEICHUNG: ' + $_.Exception.Message)
            if (@(0, 4, 5) -contains $ergebnis) { $ergebnis = 2; $grund = $_.Exception.Message }
        }
    }
    if ($inventarVorher) {
        try { Schritt 'Bestand der Produktion vergleichen (nur lesen)' @($installer, '--inventarvergleich', $inventarVorher, '--ziel', $Produktion) }
        catch {
            Protokoll ('ABWEICHUNG PRODUKTION: ' + $_.Exception.Message)
            $ergebnis = 3
            $grund = 'Der Bestand der Produktion weicht vom Stand vor dem Lauf ab.'
        }
    }

    $abschluss = New-Object 'System.Collections.Generic.List[string]'
    $abschluss.Add('=== Abschlussbericht KI-Scan K24 ===')
    $abschluss.Add('Aktion: ' + $Aktion)
    $abschluss.Add('Beginn: ' + $Beginn.ToString('yyyy-MM-dd HH:mm:ss') + ', Ende: ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
    if ($ergebnis -eq 0) { $abschluss.Add('Ergebnis: ERFOLGREICH') }
    elseif ($ergebnis -eq 4) { $abschluss.Add('Ergebnis: UNVOLLSTAENDIG - nicht freigabefaehig') }
    elseif ($ergebnis -eq 5) { $abschluss.Add('Ergebnis: ABWEICHUNG - Zuordnung nicht bestaetigt') }
    else { $abschluss.Add('Ergebnis: ABGEBROCHEN') }
    if ($grund) { $abschluss.Add('Grund: ' + $grund) }
    if ($ergebnis -eq 1) { $abschluss.Add('Es wurde keine Installation geaendert. Ursache beheben und denselben Befehl erneut ausfuehren.') }
    if ($ergebnis -eq 2) { $abschluss.Add('Installation oder Rueckstellung war bereits gestartet: Stand zuerst pruefen (INSTALLATION_V480.md). Bei unterbrochener Installation: -Aktion Rueckstellung.') }
    if ($ergebnis -eq 3) { $abschluss.Add('Nichts weiter ausfuehren und melden.') }
    if ($zielBuildVorher) { $abschluss.Add('Testinstallation vorher: ' + $zielBuildVorher + ', jetzt: ' + (Build-Von $Ziel)) }
    if ($script:Sicherung) { $abschluss.Add('Vollsicherung: ' + $script:Sicherung) }
    $abschluss.Add('Schritte:')
    foreach ($s in $script:Schritte) { $abschluss.Add('  ' + $s) }
    if ($script:Protokollprobleme.Count -gt 0) {
        $abschluss.Add('Hinweise zur Protokollierung (ohne Einfluss auf das Ergebnis):')
        foreach ($s in $script:Protokollprobleme) { $abschluss.Add('  ' + $s) }
    }
    $abschluss.Add('Exitcode: ' + $ergebnis)
    foreach ($z in $abschluss) { Protokoll $z }
    Protokoll ('Protokoll: ' + $script:Log)

    $berichtdatei = ''
    foreach ($ordner in @(Protokollorte)) {
        try {
            [void][IO.Directory]::CreateDirectory($ordner)
            $datei = [IO.Path]::Combine($ordner, ('Abschluss_{0}_{1}.txt' -f $Aktion, $Kennung))
            $inhalt = @($abschluss.ToArray()) + @('', '--- Vollstaendiger Verlauf ---') + @($script:Zeilen.ToArray())
            [IO.File]::WriteAllLines($datei, [string[]]$inhalt, (New-Object Text.UTF8Encoding($true)))
            $berichtdatei = $datei
            break
        }
        catch { Write-Host ('Abschlussbericht nicht speicherbar in ' + $ordner + ': ' + $_.Exception.Message) -ForegroundColor Yellow }
    }
    if ($null -ne $script:Writer) { try { $script:Writer.Dispose() } catch { } }
    if ($berichtdatei) { Write-Host ('Abschlussbericht: ' + $berichtdatei) }
    else { Write-Host 'Kein Abschlussbericht als Datei moeglich; die Zeilen oben sind der Bericht.' -ForegroundColor Yellow }
}
exit $ergebnis
