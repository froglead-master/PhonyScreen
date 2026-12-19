# The setup's smoke test on CI (.github/workflows/build.yml): a silent install, the installed exe starts, the
# PhonyScreen Tunnel service is there with its rights and refuses a bad request, then a silent uninstall
# removes everything. Run for the x64 and the Arm64 setup, one part per step of the job, in this order: now and then
# GitHub loses the runner in the middle of it and keeps no log, and then only the step's name says where
# (2026-12-19, docs/ROADMAP.md 10d).
param(
    [Parameter(Mandatory = $true)][string]$Setup,
    [Parameter(Mandatory = $true)][ValidateSet("install", "checklist", "checklist-setup", "window", "damaged", "uninstall")][string]$Part
)
$ErrorActionPreference = "Stop"
$app = Join-Path $env:ProgramFiles "PhonyScreen"
$key = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{9A76524A-39D4-4303-AE23-5E06A1A3694E}_is1"
$exe = Join-Path $app "PhonyScreen.exe"

if ($Part -eq "install") {
    $p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=setup.log" -Wait -PassThru
    if ($p.ExitCode -ne 0) { Get-Content setup.log -Tail 40; throw "silent install failed: $($p.ExitCode)" }
    $loc = (Get-ItemProperty $key).InstallLocation
    Write-Host "installed into $loc, version $((Get-ItemProperty $key).DisplayVersion)"
    if ($loc.TrimEnd('\') -ne $app) { throw "InstallLocation is $loc, expected $app" }
    $p = Start-Process "$app\PhonyScreen.exe" -ArgumentList "--version" -Wait -PassThru -NoNewWindow -RedirectStandardOutput ver.txt
    Get-Content ver.txt
    if ($p.ExitCode -ne 0) { throw "the installed exe didn't start" }
    if (-not (Test-Path (Join-Path ([Environment]::GetFolderPath('CommonPrograms')) "PhonyScreen.lnk"))) { throw "no Start-menu shortcut" }
    # the PhonyScreen Tunnel service (phonyscreen/tunnelsvc.py): there, startable by signed-in users,
    # its pipe answers and refuses anything but a tunnel request, and it stops by itself when idle
    $svc = Get-Service PhonyScreenTunnel -ErrorAction Stop
    Write-Host "service: $($svc.DisplayName), $($svc.StartType), $($svc.Status)"
    $sd = (& sc.exe sdshow PhonyScreenTunnel) -join ""
    if ($sd -notmatch "\(A;;[A-Z]*RP[A-Z]*;;;IU\)") { throw "signed-in users can't start the service: $sd" }
    if (-not (Get-NetFirewallRule -DisplayName PhonyScreen -ErrorAction SilentlyContinue)) { throw "no firewall rule" }
    Start-Service PhonyScreenTunnel
    $pipe = New-Object System.IO.Pipes.NamedPipeClientStream(".", "PhonyScreen.Tunnel", [System.IO.Pipes.PipeDirection]::InOut)
    $pipe.Connect(10000)
    $w = New-Object System.IO.StreamWriter($pipe); $w.AutoFlush = $true
    $r = New-Object System.IO.StreamReader($pipe)
    $w.WriteLine('{"op": "run", "cmd": "calc"}')
    $answer = $r.ReadLine()
    $pipe.Dispose()
    Write-Host "service answered: $answer"
    if ($answer -notmatch "refused") { throw "the service didn't refuse a bad request: $answer" }
    for ($i = 0; $i -lt 60 -and (Get-Service PhonyScreenTunnel).Status -ne "Stopped"; $i++) { Start-Sleep -Milliseconds 500 }
    if ((Get-Service PhonyScreenTunnel).Status -ne "Stopped") { throw "the service didn't stop by itself when idle" }
    # an update: the same setup again over the installed copy, the service running (0.8.0's first hand pass stopped
    # with "The specified service has been marked for deletion": the service was deleted and created again at once)
    Start-Service PhonyScreenTunnel
    $p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=setup2.log" -Wait -PassThru
    if ($p.ExitCode -ne 0) { Get-Content setup2.log -Tail 40; throw "the setup over the installed copy failed: $($p.ExitCode)" }
    $qc = (& sc.exe qc PhonyScreenTunnel) -join "`n"
    if ($qc -notmatch "PhonyScreen\.exe.? tunnel-service") { throw "the service isn't set up after the update: $qc" }
    $sd = (& sc.exe sdshow PhonyScreenTunnel) -join ""
    if ($sd -notmatch "\(A;;[A-Z]*RP[A-Z]*;;;IU\)") { throw "after the update signed-in users can't start the service: $sd" }
    Write-Host "update over the installed copy ok"
    exit 0
}

$env:PHONYSCREEN_TEST_NO_PHONE = "1"  # (never looks for an iPhone)
$env:PHONYSCREEN_NO_ANCS = "1"
$env:PHONYSCREEN_NO_HELLO_CHECK = "1"
$env:PHONYSCREEN_NO_STANDBY = "1"
# the setup again with PhonyScreen open (0.8.0's hand pass: "DeleteFile failed; code 5. Access is denied." on
# PhonyScreen.exe while it ran): the setup closes it itself ("close --setup", as the uninstaller does) and waits
# until nothing runs from the install folder. Three ways it can be open: the first-run setup checklist (no paired
# iPhone), the checklist started as "setup" (Open setup), and PhonyScreen's window.
$cfg = Join-Path $env:APPDATA "PhonyScreen"
New-Item -ItemType Directory -Force $cfg | Out-Null
function Test-SetupWithOpen([string]$what, [string]$title, [string[]]$launchArgs, [bool]$paired, [string]$log) {
    if ($paired) {  # a paired iPhone in its settings (made up): the window opens, not the checklist
        Set-Content -Path (Join-Path $cfg "config.json") -Value '{"udid": "00000000-0000000000000000", "tips_shown": true}' -Encoding utf8
    } else {
        Remove-Item (Join-Path $cfg "config.json") -ErrorAction SilentlyContinue
    }
    if ($launchArgs) { Start-Process $exe -ArgumentList $launchArgs | Out-Null } else { Start-Process $exe | Out-Null }
    $open = { Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe -and $_.MainWindowTitle -eq $title } }
    for ($i = 0; $i -lt 120 -and -not (& $open); $i++) { Start-Sleep -Milliseconds 500 }
    if (-not (& $open)) { throw "$what didn't open (no '$title' window)" }
    Start-Sleep -Seconds 3
    Write-Host "open: $what ('$title')"
    $p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$log" -Wait -PassThru
    if ($p.ExitCode -ne 0) { Get-Content $log -Tail 40; throw "the setup with $what open failed: $($p.ExitCode)" }
    $left = Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }
    if ($left) { throw "PhonyScreen still runs from the install folder after the setup with $what open: $($left.Id)" }
    Write-Host "setup with $what open ok"
}
if ($Part -eq "checklist") { Test-SetupWithOpen "the first-run setup checklist" "PhonyScreen setup" @() $false "setup3.log" }
if ($Part -eq "checklist-setup") { Test-SetupWithOpen "the setup checklist started as 'setup'" "PhonyScreen setup" @("setup") $false "setup4.log" }
if ($Part -eq "window") { Test-SetupWithOpen "PhonyScreen's window" "PhonyScreen" @() $true "setup5.log" }

if ($Part -eq "damaged") {
    # the installed copy matches the build's file list, and a helper of a damaged copy prints its error and ends
    # (v0.8.1; until then PyInstaller's message box, which nobody sees, held it: "Couldn't connect" blamed Wi-Fi)
    $missing = 'import sys; from pathlib import Path; from phonyscreen import damaged; print(len(damaged.missing_files(Path(sys.argv[1]))))'
    $n = (python -c $missing $app) -join ""
    if ($n -ne "0") { throw "the installed copy doesn't match the build's file list: $n" }
    $meta = (Get-ChildItem "$app\_internal" -Directory -Filter "pyimg4-*.dist-info")[0].FullName
    Move-Item $meta "$env:TEMP\pyimg4.away"
    $p = Start-Process $exe -ArgumentList "pmd3", "lockdown", "start-tunnel", "--help" -PassThru -NoNewWindow -RedirectStandardOutput dmg.out -RedirectStandardError dmg.err
    $null = $p.Handle  # (or PowerShell doesn't know its exit code)
    if (-not $p.WaitForExit(60000)) { $p.Kill(); throw "the helper of a damaged copy doesn't end" }
    Get-Content dmg.err -Tail 3
    if ($p.ExitCode -ne 1 -or (Get-Content dmg.err -Raw) -notmatch "(?m)^PackageNotFoundError: ") { throw "the helper of a damaged copy: exit code $($p.ExitCode)" }
    $n = (python -c $missing $app) -join ""
    if ([int]$n -lt 1) { throw "the missing files weren't noticed" }
    Move-Item "$env:TEMP\pyimg4.away" $meta
    Write-Host "damaged copy ok"
}

if ($Part -eq "uninstall") {
    Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
    # the uninstaller runs on as a copy in TEMP: wait for it to finish
    for ($i = 0; $i -lt 120 -and ((Test-Path $key) -or (Test-Path $app)); $i++) { Start-Sleep -Milliseconds 500 }
    if (Test-Path $key) { throw "the uninstall entry is still there" }
    if (Get-Service PhonyScreenTunnel -ErrorAction SilentlyContinue) { throw "the service is still there" }
    if (Get-NetFirewallRule -DisplayName PhonyScreen -ErrorAction SilentlyContinue) { throw "the firewall rule is still there" }
    if (Test-Path $app) { Get-ChildItem -Recurse $app | Select-Object -First 20; throw "the install folder is still there" }
    Write-Host "install and uninstall ok"
}
