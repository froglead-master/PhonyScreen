# The setup's smoke test on CI (.github/workflows/build.yml): a silent install, the installed exe starts, the
# PhonyScreen Tunnel service is there with its rights and refuses a bad request, then a silent uninstall
# removes everything. Run for the x64 and the Arm64 setup, one part per step of the job, in this order: now and then
# GitHub loses the runner in the middle of it and keeps no log, and then only the step's name says where
# (2026-12-19, docs/ROADMAP.md 10d).
param(
    [Parameter(Mandatory = $true)][string]$Setup,
    [Parameter(Mandatory = $true)][ValidateSet("install", "checklist", "checklist-setup", "window", "tray", "in-use", "damaged", "uninstall", "from-081", "from-newest", "winget")][string]$Part,
    [string]$Old,  # from-081, from-newest, winget: that version's published setup
    [string]$OldVersion  # from-newest, winget: which version it is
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
    # a setup an earlier update left there: the service removes it, as the window has no rights to (0.9.2)
    $left = New-Item -ItemType Directory "$app.setup"
    Set-Content "$left\PhonyScreen-Setup.exe" "not a program"; (Get-Item "$left\PhonyScreen-Setup.exe").LastWriteTime = (Get-Date).AddMinutes(-5)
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
    if (Test-Path $left) { throw "the setup of an earlier update is still there" }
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

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$ae = [System.Windows.Automation.AutomationElement]
Add-Type -Namespace W -Name B -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr SendMessageW(IntPtr w, uint m, IntPtr a, IntPtr b); [DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr w, uint m, IntPtr a, IntPtr b); [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr w);'
$old081 = @("/SILENT", "/SUPPRESSMSGBOXES", "/LAUNCH=1")  # what 0.8.1's updater passes (and /NORESTART)
$now = @("/SILENT", "/LAUNCH=1")  # what the updater passes since 0.8.2 (updater.SETUP_ARGS)
$newest = @("/SILENT", "/LAUNCH=1")  # what the newest release's updater passes (docs/RELEASING.md: moved with it)
function Setup-Windows($p) {  # the setup's windows: (window handle, everything it says, its UI element)
    $out = @()
    foreach ($s in Get-Process | Where-Object { $_.Name -like "PhonyScreen-Setup*" -or $_.Name -like "is-*" }) {
        $mine = [System.Windows.Automation.PropertyCondition]::new($ae::ProcessIdProperty, $s.Id)
        foreach ($w in $ae::RootElement.FindAll("Children", $mine)) {
            $said = ($w.FindAll("Descendants", [System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object { $_.Current.Name } | Where-Object { $_ } | Select-Object -Unique) -join " | "
            $out += , @([IntPtr]$w.Current.NativeWindowHandle, "$($w.Current.Name) | $said", $w)
        }
    }
    , $out
}
function Start-Setup([string]$log, [string[]]$switches) {
    $file = Join-Path $logs "$log.log"
    $p = Start-Process $Setup -ArgumentList ($switches + @("/NORESTART", "`"/LOG=$file`"")) -PassThru
    $null = $p.Handle  # (or PowerShell doesn't know its exit code)
    return $p
}
function Find-Dialog($wins, [string]$match) {  # a message of the setup's (#32770, its own window or inside the wizard's)
    $box = [System.Windows.Automation.PropertyCondition]::new($ae::ClassNameProperty, "#32770")
    foreach ($w in $wins) {
        foreach ($d in @($w[2]) + @($w[2].FindAll("Descendants", $box))) {
            if ($d.Current.ClassName -ne "#32770") { continue }
            $said = ($d.FindAll("Descendants", [System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object { $_.Current.Name } | Where-Object { $_ } | Select-Object -Unique) -join " | "
            if ($said -match $match) { return , @($d, $said) }
        }
    }
}
function Wait-InUse($p) {  # the setup's "in use" question, before it changed anything: the dialog
    for ($i = 0; $i -lt 240 -and -not $p.HasExited; $i++) {
        $d = Find-Dialog (Setup-Windows $p) "in use by another program"
        if ($d) { Write-Host "the setup asks: $($d[1])"; return $d[0] }
        Start-Sleep -Milliseconds 500
    }
    throw "no 'in use' question (the setup ended: $($p.HasExited))"
}
function Press($dialog, [int]$id, [string]$name) {  # a dialog's button, as a user would; the way that worked is logged
    $h = [IntPtr]$dialog.Current.NativeWindowHandle
    $buttons = @($dialog.FindAll("Descendants", [System.Windows.Automation.PropertyCondition]::new($ae::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)))
    $b = $buttons | Where-Object { $_.Current.Name -replace "&", "" -eq $name } | Select-Object -First 1
    $press = $null; $by = "nothing"
    if ($b -and $b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$press)) { $press.Invoke(); $by = "its invoke action" }
    elseif ($b -and $b.Current.NativeWindowHandle) { [void][W.B]::PostMessageW([IntPtr]$b.Current.NativeWindowHandle, 0xF5, [IntPtr]::Zero, [IntPtr]::Zero); $by = "a click on it" }  # BM_CLICK
    else {  # TDM_CLICK_BUTTON for a task dialog, WM_COMMAND for a plain message box
        [void][W.B]::PostMessageW($h, 0x466, [IntPtr]$id, [IntPtr]::Zero); [void][W.B]::PostMessageW($h, 0x111, [IntPtr]$id, [IntPtr]::Zero)
        $by = "the dialog's command"
    }
    Start-Sleep -Milliseconds 700
    if ($h -ne [IntPtr]::Zero -and [W.B]::IsWindow($h)) {
        $seen = ($buttons | ForEach-Object { "'$($_.Current.Name)' $($_.Current.ClassName) $($_.Current.NativeWindowHandle)" }) -join "; "
        Write-Host "  still there after $by (window $h, buttons: $seen)"
        if ($name -eq "OK") { [void][W.B]::PostMessageW($h, 0x10, [IntPtr]::Zero, [IntPtr]::Zero); $by = "$by, then closed" }  # WM_CLOSE: a plain OK box takes it as OK
    }
    Write-Host "pressed $name ($by)"
}
function Wait-Setup($p, [string]$log, [scriptblock]$watch) {  # until it ends; $watch looks at its windows meanwhile
    for ($i = 0; $i -lt 1200 -and -not $p.HasExited; $i++) { if ($watch) { & $watch (Setup-Windows $p) }; Start-Sleep -Milliseconds 100 }
    if (-not $p.HasExited) { $p.Kill(); throw "the setup didn't end ($log)" }
    $p.WaitForExit(); Show-Notable (Join-Path $logs "$log.log")
    return $p.ExitCode
}
function Open-Window {  # PhonyScreen's window, a paired iPhone made up in its settings
    Set-Content -Path (Join-Path $cfg "config.json") -Value '{"udid": "00000000-0000000000000000", "tips_shown": true}' -Encoding utf8
    Start-Process $exe | Out-Null
    for ($i = 0; $i -lt 120 -and -not (Get-Window); $i++) { Start-Sleep -Milliseconds 500 }
    if (-not (Get-Window)) { throw "PhonyScreen's window didn't open" }
    Start-Sleep -Seconds 3
}
function Get-Window { Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe -and $_.MainWindowTitle -eq "PhonyScreen" } }
function Assert-StartedAgain([string]$after) {  # PhonyScreen's window back, from the install folder; then closed
    for ($i = 0; $i -lt 120 -and -not (Get-Window); $i++) { Start-Sleep -Milliseconds 500 }
    if (-not (Get-Window)) { throw "PhonyScreen didn't start again after $after" }
    Write-Host "PhonyScreen started again after $after"
    Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | Stop-Process -Force
    Stop-Service PhonyScreenTunnel -ErrorAction SilentlyContinue  # (the window may have started it)
    Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | Stop-Process -Force
    for ($i = 0; $i -lt 40 -and (Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }); $i++) { Start-Sleep -Milliseconds 500 }
}
function Installed-Version { (Get-Content (Join-Path $app "_internal\phonyscreen-version.txt") -ErrorAction SilentlyContinue) -join "" }
# Cancel at the "in use" question: nothing changed, and the copy the setup closed starts again
function Test-CancelInUse([string]$log, [string[]]$switches) {
    $before = Installed-Version
    Open-Window
    $held = [IO.File]::Open((Join-Path $app "LICENSE"), "Open", "Read", "None")
    try {
        $p = Start-Setup $log $switches
        $dialog = Wait-InUse $p
        Assert-Whole "the 'in use' question showed (nothing may have changed yet)"
        Press $dialog 2 "Cancel"
        $told = @{ n = 0 }
        $code = Wait-Setup $p $log { param($wins)  # (messages shown: the setup then says so; OK)
            $d = Find-Dialog $wins "Nothing was changed"
            if ($d -and $d[1] -notmatch "in use by another program" -and $told.n -lt 3) {
                if (-not $told.n) { Write-Host "the setup says: $($d[1])" }
                $told.n++; Press $d[0] 1 "OK"
            }
        }
    } finally { $held.Dispose() }
    if ($code -eq 0) { throw "the setup says it installed after Cancel" }
    Write-Host "Cancel: exit code $code"
    Assert-Whole "Cancel"
    if ((Installed-Version) -ne $before) { throw "the version changed after Cancel: $(Installed-Version), was $before" }
    Assert-StartedAgain "Cancel"
}

if ($Part -eq "in-use") {
    # another program has one of our files open (CloseApplications=no: nobody closes it). The setup finds it before it
    # changes anything (2026-12-20: Inno's own question came after _internal was deleted; docs/ROADMAP.md 10f).
    # 1. Cancel, PhonyScreen open, run as the updater runs it (0.8.1's way, its messages suppressed, is in from-081)
    Test-CancelInUse "in-use-cancel" $now
    # 2. Try again, the program letting go ~3 s later: the setup's quiet tries (~4 s) wait for it without asking again,
    # then it installs; and no Cancel button while the files are being replaced
    $held = [IO.File]::Open((Join-Path $app "LICENSE"), "Open", "Read", "None")
    try {
        $p = Start-Setup "in-use-retry" $now
        $dialog = Wait-InUse $p
        $first = $dialog.Current.NativeWindowHandle
        Press $dialog 4 "Try again"  # (0.7 s of the 3)
        Start-Sleep -Milliseconds 2300
    } finally { $held.Dispose() }
    # a second question, for a file something else on the machine holds (2026-12-22: PhonyScreen.exe, 0.13 s after Try
    # again), is answered too; a third one isn't a lock of a moment
    $seen = @{ installing = 0; cancel = 0; asked = @($first) }
    $code = Wait-Setup $p "in-use-retry" { param($wins)
        $d = Find-Dialog $wins "in use by another program"
        if ($d -and $seen.asked -notcontains $d[0].Current.NativeWindowHandle) {
            Write-Host "the setup asks again: $($d[1])"
            if ($seen.asked.Count -ge 2) { $p.Kill(); throw "the setup asked a third time: $($d[1])" }
            $seen.asked += $d[0].Current.NativeWindowHandle
            Press $d[0] 4 "Try again"
        }
        foreach ($w in $wins) {
            if ($w[1] -notmatch "Installing|Extracting") { continue }
            $seen.installing++
            $c = $w[2].FindFirst("Descendants", [System.Windows.Automation.PropertyCondition]::new($ae::NameProperty, "Cancel"))
            if ($c -and $c.Current.IsEnabled -and -not $c.Current.IsOffscreen) { $seen.cancel++ }
        }
    }
    if ($code -ne 0) { throw "the setup failed after Try again: $code" }
    $log = @(Get-Content (Join-Path $logs "in-use-retry.log"))
    $asked = @($log | Select-String "In use by another program: .*\\LICENSE$").Count
    if ($asked -ne 1) { throw "asked $asked times about the file that was let go 3 s after Try again (once expected)" }
    $quiet = @($log | Select-String "In use, a quiet try").Count
    Write-Host "asked once about LICENSE; $quiet quiet tries in all (4 before the question, the rest after Try again)"
    Write-Host "while installing: seen $($seen.installing) times, a Cancel button to press $($seen.cancel) times"
    if (-not $seen.installing) { throw "never saw the setup installing" }
    if ($seen.cancel) { throw "a Cancel button while the files were being replaced" }
    Assert-Whole "Try again"
    Assert-StartedAgain "the update"  # (/LAUNCH=1)
    Write-Host "a file in use: asked before anything changed; Cancel kept the copy, Try again installed"
}

# an update from a published release (its setup, checked by its hash in the workflow), run the way that version's updater
# runs this setup, with its window open: this build installed, whole and started again
function Test-UpdateFrom([string]$version, [string]$log, [string[]]$switches, [switch]$cancelFirst) {
    if (-not $Old) { throw "-Old: $version's setup" }
    $p = Start-Process $Old -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$logs\$log-install.log`"" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "$version didn't install: $($p.ExitCode)" }
    if ((Installed-Version) -ne $version) { throw "not ${version}: '$(Installed-Version)'" }
    Assert-Whole "$version's setup"
    if ($cancelFirst) { Test-CancelInUse "$log-cancel" $switches }
    Open-Window
    $p = Start-Setup "$log-update" $switches
    $code = Wait-Setup $p "$log-update"
    if ($code -ne 0) { Get-Content "$logs\$log-update.log" -Tail 40; throw "the update from $version failed: $code" }
    $build = Join-Path $PWD "dist\PhonyScreen"
    $want = (Get-Content (Join-Path $build "_internal\phonyscreen-version.txt")) -join ""
    if ((Installed-Version) -ne $want) { throw "after the update: '$(Installed-Version)', not $want" }
    # (right after a release both have the same version: the exe says whether this build is really the one installed)
    if ((Get-FileHash $exe).Hash -ne (Get-FileHash (Join-Path $build "PhonyScreen.exe")).Hash) { throw "after the update from $version PhonyScreen.exe isn't this build's" }
    Assert-Whole "the update from $version"
    Assert-StartedAgain "the update from $version"
    Write-Host "the update from $version ok (now $want)"
    Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$logs\$log-uninstall.log`"" -Wait
    for ($i = 0; $i -lt 120 -and ((Test-Path $key) -or (Test-Path $app)); $i++) { Start-Sleep -Milliseconds 500 }
}
# 0.8.1 passes other arguments (its messages suppressed): a file in use + Cancel keeps it whole, too
if ($Part -eq "from-081") { Test-UpdateFrom "0.8.1" "from-081" $old081 -cancelFirst }
if ($Part -eq "from-newest") {
    if (-not $OldVersion) { throw "-OldVersion: the newest release's version" }
    Test-UpdateFrom $OldVersion "from-newest" $newest
}

if ($Part -eq "winget") {
    # the newest release upgraded by this setup the way "winget upgrade" runs it (0.9.2): with one of its files in use it
    # asks nobody, ends by itself with exit code 7 and leaves the old copy whole and working. The switches: winget-cli's
    # ManifestCommon.cpp, Inno's SilentWithProgress and Silent (Start-Setup adds /NORESTART and /LOG)
    $ways = @(
        @("winget-upgrade", @("/SP-", "/SILENT", "/SUPPRESSMSGBOXES"), $true),
        @("winget-upgrade-silent", @("/SP-", "/VERYSILENT", "/SUPPRESSMSGBOXES"), $false),
        @("silent-messages-on", @("/SILENT"), $false)  # a script that forgot /SUPPRESSMSGBOXES
    )
    $p = Start-Process $Old -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$logs\winget-install.log`"" -Wait -PassThru
    if ($p.ExitCode -ne 0 -or (Installed-Version) -ne $OldVersion) { throw "$OldVersion didn't install: $($p.ExitCode), '$(Installed-Version)'" }
    $was = (Get-FileHash $exe).Hash
    foreach ($way in $ways) {
        $log, $switches, $open = $way
        if ($open) { Open-Window }
        $held = [IO.File]::Open((Join-Path $app "LICENSE"), "Open", "Read", "None")
        $began = Get-Date
        try {
            $p = Start-Setup $log $switches
            $code = Wait-Setup $p $log { param($wins)
                $d = Find-Dialog $wins "."
                if ($d) { $p.Kill(); throw "a silent setup shows a message and waits: $($d[1])" }
            }
        } finally { $held.Dispose() }
        Write-Host "$log`: a file in use, exit code $code after $([int]((Get-Date) - $began).TotalSeconds) s"
        if ($code -ne 7) { throw "exit code $code, not 7" }
        Assert-Whole "$log with a file in use"
        if ((Installed-Version) -ne $OldVersion -or (Get-FileHash $exe).Hash -ne $was) { throw "$OldVersion isn't the installed one any more: '$(Installed-Version)'" }
        if ((Get-ItemProperty $key).DisplayVersion -ne $OldVersion) { throw "Windows lists $((Get-ItemProperty $key).DisplayVersion)" }
        if ($open) { Assert-StartedAgain "$log ended" }  # (it was open before)
        Start-Service PhonyScreenTunnel; Stop-Service PhonyScreenTunnel  # the connection's service still works
    }
    $code = Run-Setup "winget-upgrade-free" @("/SP-", "/SILENT", "/SUPPRESSMSGBOXES")
    if ($code -ne 0) { Get-Content "$logs\winget-upgrade-free.log" -Tail 40; throw "the upgrade with no file in use failed: $code" }
    $want = (Get-Content (Join-Path $PWD "dist\PhonyScreen\_internal\phonyscreen-version.txt")) -join ""
    if ((Installed-Version) -ne $want -or (Get-FileHash $exe).Hash -ne (Get-FileHash "dist\PhonyScreen\PhonyScreen.exe").Hash) { throw "after the upgrade: '$(Installed-Version)', not this build ($want)" }
    Assert-Whole "the upgrade"
    Write-Host "upgraded the way winget does it: $OldVersion -> $want"
    Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$logs\winget-uninstall.log`"" -Wait
    for ($i = 0; $i -lt 120 -and ((Test-Path $key) -or (Test-Path $app)); $i++) { Start-Sleep -Milliseconds 500 }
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
    # judged by the app's own rule (damaged.in_output), not a pattern of this script's: on 2026-12-21 this check
    # wanted the error at the line's very start while the app also takes it with its module path, so a change in
    # import order failed CI though the window would still have said "damaged"
    $judge = 'import sys; from phonyscreen import damaged; print(damaged.in_output(open(sys.argv[1], encoding="utf-8", errors="replace").read()))'
    $recognised = (python -c $judge dmg.err) -join ""
    if ($p.ExitCode -ne 1 -or $recognised -ne "True") { throw "the helper of a damaged copy: exit code $($p.ExitCode), recognised as damaged: $recognised" }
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
