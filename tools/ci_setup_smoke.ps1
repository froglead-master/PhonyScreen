# The setup's smoke test on CI (.github/workflows/build.yml): a silent install, the installed exe starts, the
# PhonyScreen Tunnel service is there with its rights and refuses a bad request, then a silent uninstall
# removes everything. Run for the x64 and the Arm64 setup, one part per step of the job, in this order: now and then
# GitHub loses the runner in the middle of it and keeps no log, and then only the step's name says where
# (2026-12-19, docs/ROADMAP.md 10d).
param(
    [Parameter(Mandatory = $true)][string]$Setup,
    [Parameter(Mandatory = $true)][ValidateSet("install", "checklist", "checklist-setup", "window", "tray", "in-use", "damaged", "uninstall")][string]$Part
)
$ErrorActionPreference = "Stop"
$app = Join-Path $env:ProgramFiles "PhonyScreen"
$key = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{9A76524A-39D4-4303-AE23-5E06A1A3694E}_is1"
$exe = Join-Path $app "PhonyScreen.exe"
# every setup and uninstall writes its log here; the job keeps the folder as an artifact (2026-12-20: what the setup did
# when GitHub lost a machine was never on record). The lines about closing programs and files in use show in the step too.
$logs = Join-Path $PWD "setup-logs"
New-Item -ItemType Directory -Force $logs | Out-Null
function Run-Setup([string]$log, [string[]]$more = @("/VERYSILENT", "/SUPPRESSMSGBOXES")) {
    $file = Join-Path $logs "$log.log"
    $p = Start-Process $Setup -ArgumentList ($more + @("/NORESTART", "`"/LOG=$file`"")) -Wait -PassThru
    Show-Notable $file
    return $p.ExitCode
}
function Show-Notable([string]$file) {
    Get-Content $file | Select-String "RestartManager|using our files|using one of our files|in use|DeleteFile|Shutting down" | ForEach-Object { Write-Host "  log: $($_.Line)" }
}
function Assert-Whole([string]$after) {  # the installed files are exactly the build's own list
    $n = (python -c 'import sys; from pathlib import Path; from phonyscreen import damaged; print(len(damaged.missing_files(Path(sys.argv[1]))))' $app) -join ""
    if ($n -ne "0") { throw "files missing or changed after $after`: $n" }
}

if ($Part -eq "install") {
    $code = Run-Setup "install"
    if ($code -ne 0) { Get-Content "$logs\install.log" -Tail 40; throw "silent install failed: $code" }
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
    $code = Run-Setup "over-service-running"
    if ($code -ne 0) { Get-Content "$logs\over-service-running.log" -Tail 40; throw "the setup over the installed copy failed: $code" }
    Assert-Whole "the setup over a running service"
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
function Test-SetupWithOpen([string]$what, [string]$title, [string[]]$launchArgs, [bool]$paired, [string]$log, [switch]$hide) {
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
    if ($hide) {  # in the tray: it runs on with its window hidden
        Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr w, int c); [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr w);'
        $w = (& $open | Select-Object -First 1).MainWindowHandle
        [void][W.U]::ShowWindow($w, 0); Start-Sleep -Seconds 1
        if ([W.U]::IsWindowVisible($w)) { throw "the window didn't hide" }
    }
    $code = Run-Setup $log
    if ($code -ne 0) { Get-Content "$logs\$log.log" -Tail 40; throw "the setup with $what open failed: $code" }
    $left = Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }
    if ($left) { throw "PhonyScreen still runs from the install folder after the setup with $what open: $($left.Id)" }
    Assert-Whole "the setup with $what open"
    Write-Host "setup with $what open ok"
}
if ($Part -eq "checklist") { Test-SetupWithOpen "the first-run setup checklist" "PhonyScreen setup" @() $false "over-checklist" }
if ($Part -eq "checklist-setup") { Test-SetupWithOpen "the setup checklist started as 'setup'" "PhonyScreen setup" @("setup") $false "over-checklist-setup" }
if ($Part -eq "window") { Test-SetupWithOpen "PhonyScreen's window" "PhonyScreen" @() $true "over-window" }
if ($Part -eq "tray") { Test-SetupWithOpen "PhonyScreen hidden in the tray" "PhonyScreen" @() $true "over-tray" -hide }

if ($Part -eq "in-use") {
    # another program has one of our files open (CloseApplications=no: nobody closes it). Silent with its messages
    # suppressed, the setup must fail and say so in its exit code; as an update runs it, its message asks to try again
    $held = [IO.File]::Open((Join-Path $app "LICENSE"), "Open", "Read", "None")
    try {
        $code = Run-Setup "in-use-suppressed"
        if ($code -eq 0) { throw "the setup says it worked with a file in use" }
        Write-Host "in use, messages suppressed: exit code $code"
        $file = Join-Path $logs "in-use-retry.log"
        $p = Start-Process $Setup -ArgumentList "/SILENT", "/NORESTART", "`"/LOG=$file`"" -PassThru
        $null = $p.Handle
        Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
        $ae = [System.Windows.Automation.AutomationElement]; $again = $null; $said = ""; $dialog = [IntPtr]::Zero
        for ($i = 0; $i -lt 240 -and -not $again -and -not $p.HasExited; $i++) {
            Start-Sleep -Milliseconds 500
            foreach ($s in Get-Process | Where-Object { $_.Name -like "PhonyScreen-Setup*" }) {
                $mine = [System.Windows.Automation.PropertyCondition]::new($ae::ProcessIdProperty, $s.Id)
                foreach ($w in $ae::RootElement.FindAll("Children", $mine)) {
                    $all = $w.FindAll("Descendants", [System.Windows.Automation.Condition]::TrueCondition)
                    $b = @($all | Where-Object { $_.Current.Name -match "^(&?Try again|&?Retry)" })
                    if ($b) { $again = $b; $dialog = [IntPtr]$w.Current.NativeWindowHandle; $said = ($all | ForEach-Object { $_.Current.Name } | Where-Object { $_ } | Select-Object -Unique) -join " | " }
                }
            }
        }
        if (-not $again) { throw "no 'Try again' message with a file in use (the setup ended: $($p.HasExited))" }
        Write-Host "the setup asks: $said"
    } finally { $held.Dispose() }
    Write-Host "Try again is: $(($again | ForEach-Object { "$($_.Current.ControlType.ProgrammaticName) $($_.Current.ClassName) window $($_.Current.NativeWindowHandle)" }) -join '; ')"
    Add-Type -Namespace W -Name B -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr SendMessageW(IntPtr w, uint m, IntPtr a, IntPtr b); [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr w);'
    $press = $null; $by = $null
    foreach ($b in $again) { if (-not $by -and $b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$press)) { $press.Invoke(); $by = "its invoke action" } }
    foreach ($b in $again) { if (-not $by -and $b.Current.NativeWindowHandle) { [void][W.B]::SendMessageW([IntPtr]$b.Current.NativeWindowHandle, 0xF5, [IntPtr]::Zero, [IntPtr]::Zero); $by = "a click" } }  # BM_CLICK
    Start-Sleep -Seconds 2
    if ($dialog -ne [IntPtr]::Zero -and [W.B]::IsWindow($dialog) -and -not $p.HasExited) {  # still there: through the dialog (TDM_CLICK_BUTTON, IDRETRY)
        [void][W.B]::SendMessageW($dialog, 0x466, [IntPtr]4, [IntPtr]::Zero); $by = "$by, then the dialog's own command"
    }
    Write-Host "pressed by $by"
    if (-not $p.WaitForExit(120000)) { $p.Kill(); throw "the setup didn't finish after Try again" }
    Show-Notable $file
    if ($p.ExitCode -ne 0) { throw "the setup failed after Try again: $($p.ExitCode)" }
    Assert-Whole "Try again"
    Write-Host "a file in use: asked, tried again, installed ok"
}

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
    Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$logs\uninstall.log`"" -Wait
    # the uninstaller runs on as a copy in TEMP: wait for it to finish
    for ($i = 0; $i -lt 120 -and ((Test-Path $key) -or (Test-Path $app)); $i++) { Start-Sleep -Milliseconds 500 }
    if (Test-Path $key) { throw "the uninstall entry is still there" }
    if (Get-Service PhonyScreenTunnel -ErrorAction SilentlyContinue) { throw "the service is still there" }
    if (Get-NetFirewallRule -DisplayName PhonyScreen -ErrorAction SilentlyContinue) { throw "the firewall rule is still there" }
    if (Test-Path $app) { Get-ChildItem -Recurse $app | Select-Object -First 20; throw "the install folder is still there" }
    Write-Host "install and uninstall ok"
}
