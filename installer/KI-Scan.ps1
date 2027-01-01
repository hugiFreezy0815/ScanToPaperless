<#
KI-Scan V4.8.0 K24 - Paket pruefen und Schritte ausfuehren (Windows PowerShell 5.1)

  -Aktion Vorabcheck        nur Pruefsumme und alle Vorbedingungen der Testinstallation (aendert nichts)
  -Aktion Pruefen           Pruefsumme, Entpacken, Windows-Pruefung mit eigenen Testdaten (aendert keine Installation)
  -Aktion Testinstallation  leeres Ziel: neue Installation (braucht -Archiv, zum Beispiel H:\DigitalDocuments);
                            vorhandenes V5: Vollsicherung, Rueckstellprobe, Update, Archivvergleich
  -Aktion Sicherung         nur Vollsicherung der Testinstallation mit Rueckstellprobe
  -Aktion Rueckstellung     Testinstallation sichern und auf den vorherigen Stand zuruecksetzen
  -Aktion Testdaten         synthetische Dokumente und Vergleichsliste fuer die fachliche Abnahme erzeugen;
                            legt eine Scan-PDF im Archiv der TESTINSTALLATION ab
  -Aktion Messung           elf synthetische Monatsabrechnungen mit der echten lokalen KI (kann Stunden dauern;
                            aendert keine Installation)

Versionen bis K23 werden nicht aktualisiert: V5 kommt in einen eigenen, neuen Ordner.

Jeder Lauf schreibt ein eigenes Protokoll und einen Abschlussbericht. Die Produktion wird nur gelesen; ihr
Bestand wird vor und nach jedem Lauf verglichen. Eine abweichende Pruefsumme kann nicht uebergangen werden.

Exitcode  0 = erfolgreich
          1 = abgebrochen, bevor eine Installation geaendert wurde (derselbe Befehl kann wiederholt werden)
          2 = abgebrochen, nachdem Installation oder Rueckstellung gestartet wurde (Stand zuerst pruefen)
          3 = Bestand der Produktion weicht ab (sofort melden, nichts weiter ausfuehren)
          4 = Pruefung UNVOLLSTAENDIG, nicht freigabefaehig (nichts fehlgeschlagen, aber Pflichtpruefungen offen)
          5 = Messung mit Abweichung (Zuordnung nicht bestaetigt, siehe Messbericht)

-Aktion Pruefen allein ergibt nie einen Freigabenachweis: Der Skripttest selbst (F05), Installation und Update (W11) und der
Rechnerneustart gehoeren nicht dazu und stehen im Pruefbericht als offen (Exitcode 4).
#>
[CmdletBinding()]
param(
    [ValidateSet('Vorabcheck', 'Pruefen', 'Testinstallation', 'Sicherung', 'Rueckstellung', 'Testdaten', 'Messung')]
    [string]$Aktion = 'Pruefen',
    [string]$Zip = '',
    [string]$Ziel = 'H:\KI-Scan-Test',
    [string]$Produktion = 'H:\KI-Scan',
    [string]$Archiv = '',
    [string]$Ollama = '',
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
$NeuerBuild = 'V480-K24-20261229'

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
    $datei = [IO.Path]::Combine($Basis, 'Programm', 'ki_scan_base.py')
    if (-not (Test-Path -LiteralPath $datei -PathType Leaf)) { return '' }
    $treffer = Select-String -LiteralPath $datei -Pattern "^BUILD = '([^']+)'" | Select-Object -First 1
    if ($null -eq $treffer) { return '' }
    return $treffer.Matches[0].Groups[1].Value
}

function Programmdateien([string]$Basis, [string]$Muster) {
    $ordner = Join-Path $Basis 'Programm'
    if (-not (Test-Path -LiteralPath $ordner -PathType Container)) { return 0 }
    return @(Get-ChildItem -LiteralPath $ordner -File -Filter $Muster).Count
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
$neu = $false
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
        if ((Programmdateien $Produktion 'ki_scan*.py') -eq 0) {
            throw ('In "' + $Produktion + '" ist kein KI-Scan installiert (anderer Ordner: -Produktion; ohne Produktion: -OhneProduktion).')
        }
        Protokoll ('Produktion: ' + $Produktion + ' (wird nur gelesen)')
    }
    elseif (-not $Produktion) { Protokoll 'Ohne Produktion (-OhneProduktion).' }
    else { Protokoll ('Keine Produktion unter ' + $Produktion + ' - Bestandsvergleich entfaellt.') }

    $pruefeInstallation = $schreibend -or $Aktion -eq 'Vorabcheck'
    if ($pruefeInstallation) {
        if ((Programmdateien $Ziel 'ki_scan_v4*.py') -gt 0) {
            throw ('In ' + $Ziel + ' ist eine aeltere Version (bis K23) installiert. Sie wird nicht aktualisiert. Fuer V5 mit -Ziel einen neuen Ordner angeben.')
        }
        $unterbrochen = Test-Path -LiteralPath (Join-Path $Ziel 'Programm\installation.state.json')
        $neu = (-not $unterbrochen) -and ((Programmdateien $Ziel 'ki_scan.py') -eq 0)
        if ($neu -and @('Vorabcheck', 'Testinstallation') -notcontains $Aktion) { throw ('Keine Testinstallation in ' + $Ziel + '.') }
        if ($neu -and -not $Archiv) {
            throw 'Eine neue Installation braucht -Archiv mit dem Ordner fuer die abgelegten Dokumente, zum Beispiel H:\DigitalDocuments.'
        }
        if ($Archiv) {
            $Archiv = Pfad $Archiv
            if ($Produktion -and ((Liegt-In $Archiv $Produktion) -or (Liegt-In $Produktion $Archiv))) {
                throw 'Der Archivordner darf nicht in der Produktion liegen.'
            }
        }
        Keine-Verknuepfung @($Ziel, "$Ziel\Programm", "$Ziel\01_Fertig", "$Ziel\02_Pruefen", "$Ziel\03_Originale")
        $zielBuildVorher = Build-Von $Ziel
        if ($neu) {
            if (-not $Ollama -and $Produktion) { $Ollama = Join-Path $Produktion 'Ollama' }
            Protokoll ('Neue Installation in ' + $Ziel + ', Archiv ' + $Archiv + ', KI-Modelle ' + $Ollama)
        }
        else {
            Protokoll ('Testinstallation: ' + $zielBuildVorher)
            if ($Archiv -or $Ollama) { Protokoll 'Hinweis: -Archiv und -Ollama gelten nur fuer eine neue Installation; es gelten die Einstellungen der Testinstallation.' }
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
        $bericht = Join-Path $berichtordner ('Messung_' + $Kennung)
        Schritt 'Messlauf (echte lokale KI; kann Stunden dauern)' @((Join-Path $entpackt 'Messlauf.py'), '--paket', $entpackt, '--ausgabe', $bericht, '--installation', $Ziel) @(0, 1)
        if ($script:LetzterCode -eq 1) {
            if (-not (Test-Path -LiteralPath (Join-Path $bericht 'Messbericht_K23.txt'))) { throw 'Der Messlauf wurde nicht abgeschlossen.' }
            $befund = 5
            $grund = 'Die Zuordnung weicht von der Referenz ab (Messbericht, Zeilen ABWEICHUNG).'
        }
        Protokoll ('Messbericht: ' + (Join-Path $bericht 'Messbericht_K23.txt'))
    }
    elseif ($schreibend) {
        [void][IO.Directory]::CreateDirectory($SicherungNach)
        $ordner = @()
        if ($neu) {
            $ordner = @('--archiv', $Archiv)
            if ($Ollama) { $ordner += @('--ollama', $Ollama) }
        }
        else {
            $datei = Join-Path $berichtordner ('archivliste-test_' + $Kennung + '.json')
            Schritt 'Archivliste der Testinstallation (nur lesen)' @($installer, '--archivliste', $datei, '--ziel', $Ziel)
            $archivVorher = $datei
        }
        if ($Aktion -eq 'Testinstallation') {
            Schritt 'Vorpruefung (aendert nichts)' (@($installer, '--pruefen', '--ziel', $Ziel) + $ordner)
        }
        # Nach einem harten Abbruch sperrt die offene Installation jede Sicherung; zuerst deren eigener Ruecksprung.
        if (-not $unterbrochen -and -not $neu) { Vollsicherung }
        if ($Aktion -eq 'Testinstallation') {
            $script:Veraendernd = $true
            Schritt 'Installation in der Testinstallation' (@($installer, '--installieren', '--ziel', $Ziel) + $ordner)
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
            Schritt 'Zuruecksetzen auf den vorherigen Stand' @($installer, '--zuruecksetzen', '--ziel', $Ziel)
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
    # Exitcode 6 des Installers: Zuruecksetzen abgelehnt, bevor etwas veraendert wurde
    if ($script:Veraendernd -and -not ($Aktion -eq 'Rueckstellung' -and $script:LetzterCode -eq 6)) { $ergebnis = 2 }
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
    if ($ergebnis -eq 2) { $abschluss.Add('Installation oder Rueckstellung war bereits gestartet: Stand zuerst pruefen. Bei unterbrochener Installation: -Aktion Rueckstellung.') }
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
