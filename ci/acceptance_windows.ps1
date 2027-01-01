<#
.SYNOPSIS
  K24 acceptance test under Windows PowerShell 5.1, using synthetic data only.
.DESCRIPTION
  Exercises the delivered control script KI-Scan.ps1 (finding F05) with a new installation and its updates, and the
  installer without the script (W11). Run it from a checkout of the repository.
  Exit code 0 = all cases passed, 1 = at least one case failed.
#>
param(
    [string]$WorkDirectory = 'C:\kitest',
    [string]$Python = 'C:\kitest\venv\Scripts\python.exe'
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$ciDirectory = $PSScriptRoot
$packageDirectory = Join-Path $WorkDirectory 'pkg'
$packageFiles = Join-Path $packageDirectory 'package'
$production = Join-Path $WorkDirectory 'prod\KI-Scan'
$testInstallation = Join-Path $WorkDirectory 'test\ScanToPaperless'
$archive = Join-Path $WorkDirectory 'test\DigitalDocuments'
$logDirectory = Join-Path $WorkDirectory 'prot'
$reportDirectory = Join-Path $WorkDirectory 'bericht'
[void][IO.Directory]::CreateDirectory($reportDirectory)
$script:Results = New-Object 'System.Collections.Generic.List[string]'
$script:Failures = 0
$targetBuild = 'V480-K24-20261229'
$olderBuild = 'V480-K24-20200101'      # see test_installations.py
$script:RunNumber = 0

function Add-Result([string]$Name, [bool]$Passed, [string]$Actual) {
    if ($Passed) { $line = 'PASSED  ' + $Name }
    else { $line = 'FAILED  ' + $Name + '  (actual: ' + $Actual + ')'; $script:Failures++ }
    $script:Results.Add($line)
    Write-Host ('=== ' + $line)
}

function Get-InstalledBuild([string]$Root) {
    $file = Join-Path $Root 'Programm\ki_scan_base.py'
    if (-not (Test-Path -LiteralPath $file)) { return 'not installed' }
    $t = Select-String -LiteralPath $file -Pattern "^BUILD = '([^']+)'" | Select-Object -First 1
    if ($null -eq $t) { return '' }
    return $t.Matches[0].Groups[1].Value
}

function Get-Snapshot([string]$Root, [string]$Filter = '*') {
    $lines = @(Get-ChildItem -LiteralPath $Root -Recurse -File -Filter $Filter -Force | Sort-Object FullName | ForEach-Object {
        $_.FullName.Substring($Root.Length) + ' ' + (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash })
    return ($lines -join "`n")
}

# All documents: filed ones in the separate archive, the others in the installation.
function Get-Documents {
    return (Get-Snapshot $archive '*.pdf') + "`n" + (Get-Snapshot $testInstallation '*.pdf')
}

# Runs a Python script of the ci folder and returns its exit code; the output goes to a file.
function Invoke-Python([string]$Name, [string[]]$Arguments) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $Python -B (Join-Path $ciDirectory $Arguments[0]) @($Arguments | Select-Object -Skip 1) 2>&1 | ForEach-Object { [string]$_ } | Out-File -LiteralPath (Join-Path $reportDirectory $Name) -Encoding utf8
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    return $code
}

function Get-CommonArguments([string]$Target) {
    return @('-Zip', (Join-Path $packageDirectory 'KI-Scan-V480-K24.zip'), '-Ziel', $Target, '-Produktion', $production,
             '-Python', $Python, '-Arbeitsordner', (Join-Path $WorkDirectory 'ks'),
             '-SicherungNach', (Join-Path $WorkDirectory 'sich'), '-Protokollordner', $logDirectory)
}

function Get-ScriptArguments([string]$Action, [string[]]$Extra) {
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $packageDirectory 'KI-Scan.ps1'), '-Aktion', $Action)
    return $arguments + $Extra
}

# One run of the delivered script in its own powershell.exe (5.1); output goes to a file.
function Invoke-Run([string]$Action, [string[]]$Extra = $null) {
    $script:RunNumber++
    if ($null -eq $Extra) { $Extra = Get-CommonArguments $testInstallation }
    $arguments = Get-ScriptArguments $Action $Extra
    $file = Join-Path $reportDirectory ('run-{0:00}-{1}.txt' -f $script:RunNumber, $Action)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & powershell.exe @arguments 2>&1 | ForEach-Object { [string]$_ } | Out-File -LiteralPath $file -Encoding utf8
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    Write-Host ('Run {0} {1}: exit code {2}' -f $script:RunNumber, $Action, $code)
    return New-Object PSObject -Property @{ Code = $code; File = $file; Text = [IO.File]::ReadAllText($file) }
}

# Background run, so that the test can interfere while it is running.
function Start-Run([string]$Action) {
    $script:RunNumber++
    $arguments = Get-ScriptArguments $Action (Get-CommonArguments $testInstallation)
    $commandLine = ($arguments | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $file = Join-Path $reportDirectory ('run-{0:00}-{1}.txt' -f $script:RunNumber, $Action)
    $process = Start-Process -FilePath 'powershell.exe' -ArgumentList $commandLine -PassThru -NoNewWindow -RedirectStandardOutput $file
    [void]$process.Handle       # otherwise ExitCode stays empty later
    return New-Object PSObject -Property @{ Process = $process; File = $file }
}

function Get-NewLogs([string]$Action, [string[]]$Known) {
    return @(Get-ChildItem -LiteralPath $logDirectory -Filter ('K24_' + $Action + '_*.log') | Where-Object { $Known -notcontains $_.FullName } | ForEach-Object { $_.FullName })
}

function Get-AllLogs {
    if (-not (Test-Path -LiteralPath $logDirectory)) { return @() }
    return @(Get-ChildItem -LiteralPath $logDirectory -File | ForEach-Object { $_.FullName })
}

function Wait-ForText([string]$File, [string]$Pattern, $Process, [int]$Seconds = 1800) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path -LiteralPath $File) {
            $stream = New-Object IO.FileStream($File, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
            $reader = New-Object IO.StreamReader($stream)
            $content = $reader.ReadToEnd()
            $reader.Dispose()
            if ($content -match $Pattern) { return $true }
        }
        if ($Process.HasExited) { return $false }
        Start-Sleep -Milliseconds 200
    }
    return $false
}

function Get-ChildPython {
    return @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like ('*' + $WorkDirectory + '*') })
}

# ---------------------------------------------------------------- Setup
Write-Host ('PowerShell ' + $PSVersionTable.PSVersion + ', ' + [Environment]::OSVersion.VersionString)
& $Python -B (Join-Path $ciDirectory 'build_packages.py') $packageDirectory
if ($LASTEXITCODE -ne 0) { throw 'Building the packages failed' }
& $Python -B (Join-Path $ciDirectory 'test_installations.py') 'old' $production
if ($LASTEXITCODE -ne 0) { throw 'Setting up the old production failed' }
[void][IO.Directory]::CreateDirectory($archive)
$productionBefore = Get-Snapshot $production
Add-Result 'T00 Windows PowerShell 5.1' ($PSVersionTable.PSVersion.Major -eq 5) ([string]$PSVersionTable.PSVersion)

# ---------------------------------------------------------------- T01/T02: two checks
foreach ($i in 1, 2) {
    $known = @(Get-AllLogs)
    $hashes = @($known | ForEach-Object { (Get-FileHash -LiteralPath $_).Hash }) -join ','
    $run = Invoke-Run 'Pruefen'
    $new = @(Get-AllLogs | Where-Object { $known -notcontains $_ })
    Add-Result "T0$i check no. $i ends with exit code 4 (incomplete)" ($run.Code -eq 4) ([string]$run.Code)
    $unchanged = (@($known | ForEach-Object { (Get-FileHash -LiteralPath $_).Hash }) -join ',') -eq $hashes
    Add-Result "T0$i own log and summary file, earlier ones unchanged" ((@($new | Where-Object { $_ -like '*K24_Pruefen_*.log' }).Count -eq 1) -and (@($new | Where-Object { $_ -like '*Abschluss_Pruefen_*.txt' }).Count -eq 1) -and $unchanged) ($new -join '; ')
    $match = [regex]::Match($run.Text, 'Pruefbericht: (.+Pruefbericht_K23\.txt)')
    if (-not $match.Success) {
        Add-Result "T0$i test report exists" $false 'not found'
        continue
    }
    $reportFile = $match.Groups[1].Value.Trim()
    Copy-Item -LiteralPath (Split-Path -Parent $reportFile) -Destination (Join-Path $reportDirectory "check-$i") -Recurse
    $lines = @(Get-Content -LiteralPath $reportFile -Encoding UTF8)
    $open = @()
    $inOpenBlock = $false
    foreach ($line in $lines) {
        if ($line -like 'OFFENE PFLICHTPRUEFUNGEN*') { $inOpenBlock = $true; continue }
        if ($inOpenBlock -and $line.Trim() -eq '') { $inOpenBlock = $false }
        if ($inOpenBlock) { $open += $line.Trim() }
    }
    $openIds = (@($open | ForEach-Object { ($_ -split ':')[0] }) -join ',')
    Add-Result "T0$i open are exactly K23-F05, W11, K22-W27" ($openIds -eq 'K23-F05,W11,K22-W27') ($open -join ' | ')
    Add-Result "T0$i no step failed, character test passed" ((-not ($lines -match '^\d_\S+: fehlgeschlagen')) -and ($lines -match '^7_Zeichen_PowerShell_CMD: bestanden')) (($lines -match '^\d_') -join ' | ')
    Add-Result "T0$i verdict is incomplete and not releasable" ([bool]($lines -match '^GESAMT: UNVOLLSTAENDIG - nicht freigabefaehig')) (($lines -match '^GESAMT') -join '')
}

# ---------------------------------------------------------------- T03: new installation; T04: update
$run = Invoke-Run 'Testinstallation'
Add-Result 'T03 new installation without an archive folder: exit code 1, nothing created' (($run.Code -eq 1) -and ($run.Text -match '-Archiv') -and (-not (Test-Path -LiteralPath $testInstallation))) ([string]$run.Code)
$run = Invoke-Run 'Testinstallation' ((Get-CommonArguments $testInstallation) + @('-Archiv', (Join-Path $production '01_Fertig')))
Add-Result 'T03 archive folder in production: exit code 1, nothing created' (($run.Code -eq 1) -and (-not (Test-Path -LiteralPath $testInstallation))) ([string]$run.Code)
$newArguments = (Get-CommonArguments $testInstallation) + @('-Archiv', $archive)
$run = Invoke-Run 'Vorabcheck' $newArguments
Add-Result 'T03 preliminary check of a new installation: exit code 0, nothing created' (($run.Code -eq 0) -and (-not (Test-Path -LiteralPath $testInstallation))) ([string]$run.Code)
$run = Invoke-Run 'Testinstallation' $newArguments
Add-Result 'T03 new installation: exit code 0, build K24' (($run.Code -eq 0) -and ((Get-InstalledBuild $testInstallation) -eq $targetBuild)) ('code ' + $run.Code + ', ' + (Get-InstalledBuild $testInstallation))
$codes = @()
foreach ($step in @(@('review', 'Maerz'), @('confirm', 'Maerz'), @('filed', 'April'))) {
    $codes += Invoke-Python ('document-' + $step[0] + '.txt') @('process_document.py', $testInstallation, $step[0], $step[1])
}
Add-Result 'T03 the installed program files two documents in the archive folder' ((($codes -join ',') -eq '0,0,0') -and (@(Get-ChildItem -LiteralPath $archive -Recurse -File -Filter '*.pdf').Count -eq 2)) ($codes -join ',')
$documentsBefore = Get-Documents
$run = Invoke-Run 'Rueckstellung'
Add-Result 'T03 reset of the only program: refused with exit code 1, program and documents unchanged' (($run.Code -eq 1) -and ($run.Text -match 'kein Programm') -and ($run.Text -match 'keine Installation geaendert') -and ((Get-InstalledBuild $testInstallation) -eq $targetBuild) -and ((Get-Documents) -eq $documentsBefore)) ('code ' + $run.Code + ', ' + (Get-InstalledBuild $testInstallation))

$code = Invoke-Python 'older-build.txt' @('test_installations.py', 'older-build', $testInstallation)
if (($code -ne 0) -or ((Get-InstalledBuild $testInstallation) -ne $olderBuild)) { throw 'Preparing the older build failed' }
$known = @(Get-AllLogs)
$run = Invoke-Run 'Testinstallation'
Add-Result 'T04 update of an older build: exit code 0, build K24, own log' (($run.Code -eq 0) -and ((Get-InstalledBuild $testInstallation) -eq $targetBuild) -and (@(Get-NewLogs 'Testinstallation' $known).Count -eq 1)) ('code ' + $run.Code + ', ' + (Get-InstalledBuild $testInstallation))
Add-Result 'T04 documents and production unchanged' (((Get-Documents) -eq $documentsBefore) -and ((Get-Snapshot $production) -eq $productionBefore)) 'difference'

# ---------------------------------------------------------------- T05: concurrent reader; T06: forced write lock
$known = @(Get-AllLogs)
$background = Start-Run 'Sicherung'
$readCount = 0
while (-not $background.Process.HasExited) {
    foreach ($logFile in @(Get-NewLogs 'Sicherung' $known)) {
        $stream = New-Object IO.FileStream($logFile, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        $reader = New-Object IO.StreamReader($stream)
        [void]$reader.ReadToEnd()
        Start-Sleep -Milliseconds 300
        $reader.Dispose()
        $readCount++
    }
    Start-Sleep -Milliseconds 100
}
$background.Process.WaitForExit()
Add-Result 'T05 log is read by another program during the run: exit code 0' (($background.Process.ExitCode -eq 0) -and ($readCount -gt 0)) ('code ' + $background.Process.ExitCode + ', reads ' + $readCount)

$known = @(Get-AllLogs)
$background = Start-Run 'Sicherung'
$lock = $null
while (($null -eq $lock) -and (-not $background.Process.HasExited)) {
    $new = @(Get-NewLogs 'Sicherung' $known)
    if ($new.Count -gt 0) {
        $lock = New-Object IO.FileStream($new[0], [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        $lock.Lock(0, [long]::MaxValue)
    }
    else { Start-Sleep -Milliseconds 20 }
}
$background.Process.WaitForExit()
if ($null -ne $lock) { $lock.Unlock(0, [long]::MaxValue); $lock.Dispose() }
$new = @(Get-NewLogs 'Sicherung' $known)
$summaries = @(Get-ChildItem -LiteralPath $logDirectory -Filter 'Abschluss_Sicherung_*.txt' | Where-Object { $known -notcontains $_.FullName })
$content = ''
if ($summaries.Count -eq 1) { $content = [IO.File]::ReadAllText($summaries[0].FullName) }
Add-Result 'T06 forced lock on the log file: run ends regularly with exit code 0' (($null -ne $lock) -and ($background.Process.ExitCode -eq 0)) ('code ' + $background.Process.ExitCode)
Add-Result 'T06 fallback file created, summary complete and names the write error' (($new.Count -ge 2) -and ($content -match 'Schreibfehler') -and ($content -match 'Exitcode: 0') -and ($content -match 'Rueckstellprobe')) ('files ' + $new.Count)

# ---------------------------------------------------------------- T07: unusable log folder
$notAFolder = Join-Path $WorkDirectory 'not-a-folder'
Set-Content -LiteralPath $notAFolder -Value 'x'
$arguments = Get-CommonArguments $testInstallation
$arguments[$arguments.Count - 1] = $notAFolder
$run = Invoke-Run 'Vorabcheck' $arguments
Add-Result 'T07 log folder cannot be created: fallback in TEMP, exit code 0' (($run.Code -eq 0) -and ($run.Text -match 'Datei nicht verfuegbar') -and ($run.Text -match 'KI-Scan-K24-Protokolle')) ([string]$run.Code)

# ---------------------------------------------------------------- T08: wrong checksum; T09: production as target
$tampered = Join-Path $WorkDirectory 'tampered'
[void][IO.Directory]::CreateDirectory($tampered)
Copy-Item (Join-Path $packageDirectory 'KI-Scan-V480-K24.zip*') $tampered
[IO.File]::AppendAllText((Join-Path $tampered 'KI-Scan-V480-K24.zip'), 'x')
$arguments = Get-CommonArguments $testInstallation
$arguments[1] = Join-Path $tampered 'KI-Scan-V480-K24.zip'
$programBefore = Get-Snapshot (Join-Path $testInstallation 'Programm') '*.py'
$run = Invoke-Run 'Testinstallation' $arguments
Add-Result 'T08 modified package: exit code 1, nothing changed' (($run.Code -eq 1) -and ((Get-Snapshot (Join-Path $testInstallation 'Programm') '*.py') -eq $programBefore)) ([string]$run.Code)
$run = Invoke-Run 'Testinstallation' (Get-CommonArguments $production)
Add-Result 'T09 production folder as target: exit code 1, production unchanged' (($run.Code -eq 1) -and ((Get-Snapshot $production) -eq $productionBefore)) ([string]$run.Code)

$oldTest = Join-Path $WorkDirectory 'old\KI-Scan-Test'
if ((Invoke-Python 'old-version.txt' @('test_installations.py', 'old', $oldTest)) -ne 0) { throw 'Setting up the old version failed' }
$oldBefore = Get-Snapshot $oldTest
$run = Invoke-Run 'Testinstallation' (Get-CommonArguments $oldTest)
Add-Result 'T09 old version as target: exit code 1, old version unchanged' (($run.Code -eq 1) -and ($run.Text -match 'aeltere Version') -and ((Get-Snapshot $oldTest) -eq $oldBefore)) ([string]$run.Code)

# ---------------------------------------------------------------- T10: rollback; T11: hard abort while staging
$run = Invoke-Run 'Rueckstellung'
Add-Result 'T10 rollback: exit code 0, older build, archive unchanged' (($run.Code -eq 0) -and ((Get-InstalledBuild $testInstallation) -eq $olderBuild) -and ((Get-Documents) -eq $documentsBefore)) ('code ' + $run.Code + ', ' + (Get-InstalledBuild $testInstallation))

$background = Start-Run 'Testinstallation'
$staging = Join-Path $testInstallation 'Programm\.staging-v480'
while ((-not (Test-Path -LiteralPath $staging)) -and (-not $background.Process.HasExited)) { Start-Sleep -Milliseconds 500 }
$reached = Test-Path -LiteralPath $staging
Start-Sleep -Seconds 20
foreach ($attempt in 1..3) {
    foreach ($process in Get-ChildPython) { Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
}
$background.Process.WaitForExit()
Add-Result 'T11 installation killed during its tests: exit code 2' ($reached -and ($background.Process.ExitCode -eq 2)) ('reached ' + $reached + ', code ' + $background.Process.ExitCode)
Add-Result 'T11 previous build and archive preserved' (((Get-InstalledBuild $testInstallation) -eq $olderBuild) -and ((Get-Documents) -eq $documentsBefore)) (Get-InstalledBuild $testInstallation)
Start-Sleep -Seconds 3
$run = Invoke-Run 'Testinstallation'
Add-Result 'T11 next call detects the open operation: exit code 1 and points to rollback' (($run.Code -eq 1) -and ($run.Text -match 'Aktion Rueckstellung')) ([string]$run.Code)
$run = Invoke-Run 'Rueckstellung'
Add-Result 'T11 rollback after the abort: exit code 0, older build' (($run.Code -eq 0) -and ((Get-InstalledBuild $testInstallation) -eq $olderBuild)) ('code ' + $run.Code + ', ' + (Get-InstalledBuild $testInstallation))

# ---------------------------------------------------------------- T12: hard abort in the middle of the switch
$env:KI_SCAN_INSTALL_FEHLER = 'umschaltung:exit'
$code = Invoke-Python 'abort-during-switch.txt' @('install_step.py', $packageFiles, 'install', $testInstallation)
Remove-Item Env:KI_SCAN_INSTALL_FEHLER
$stateFile = Join-Path $testInstallation 'Programm\installation.state.json'
Add-Result 'T12 abort in the middle of the switch produced' (($code -eq 9) -and (Test-Path -LiteralPath $stateFile)) ([string]$code)
$run = Invoke-Run 'Rueckstellung'
Add-Result 'T12 rollback restores the older build: exit code 0' (($run.Code -eq 0) -and ((Get-InstalledBuild $testInstallation) -eq $olderBuild) -and (-not (Test-Path -LiteralPath $stateFile))) ('code ' + $run.Code + ', ' + (Get-InstalledBuild $testInstallation))
$run = Invoke-Run 'Testinstallation'
Add-Result 'T12 repetition succeeds: exit code 0, build K24, archive unchanged' (($run.Code -eq 0) -and ((Get-InstalledBuild $testInstallation) -eq $targetBuild) -and ((Get-Documents) -eq $documentsBefore)) ('code ' + $run.Code + ', ' + (Get-InstalledBuild $testInstallation))

# ---------------------------------------------------------------- T13: production changes during a run
$foreignFile = Join-Path $production '01_Fertig\foreign.txt'
$background = Start-Run 'Sicherung'
$reached = Wait-ForText $background.File 'Vollsicherung der Testinstallation' $background.Process
Set-Content -LiteralPath $foreignFile -Value 'created during the run'
$background.Process.WaitForExit()
Remove-Item -LiteralPath $foreignFile
Add-Result 'T13 change in production is reported: exit code 3' ($reached -and ($background.Process.ExitCode -eq 3)) ('code ' + $background.Process.ExitCode)
Add-Result 'T13 production back in its initial state' ((Get-Snapshot $production) -eq $productionBefore) 'difference'

# ---------------------------------------------------------------- W11: the installer without the control script
$code = Invoke-Python 'new-installation.txt' @('new_installation.py', $packageFiles, (Join-Path $WorkDirectory 'new'), 'full')
Add-Result 'W11 new installation, documents, update, rollback, backup' ($code -eq 0) ((Get-Content -LiteralPath (Join-Path $reportDirectory 'new-installation.txt') -Tail 6) -join ' | ')

# ---------------------------------------------------------------- Report
if ($script:Failures -eq 0) { $verdict = 'F05 and W11: all cases passed. K22-W27 (restart of the computer) stays open: overall result remains INCOMPLETE.' }
else { $verdict = "$($script:Failures) case(s) FAILED." }
$report = @('KI-Scan K24 - Windows acceptance test, ' + (Get-Date -Format 'yyyy-MM-dd HH:mm'),
            'PowerShell ' + $PSVersionTable.PSVersion + ', ' + [Environment]::OSVersion.VersionString, '') + @($script:Results.ToArray()) + @('', $verdict)
[IO.File]::WriteAllLines((Join-Path $reportDirectory 'acceptance_report.txt'), [string[]]$report, (New-Object Text.UTF8Encoding($true)))
$report | ForEach-Object { Write-Host $_ }
if ($script:Failures -gt 0) { exit 1 }
exit 0
