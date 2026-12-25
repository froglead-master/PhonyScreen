# Only on the test build's branch (never merged): the packaged second start, a zip copy's update and the way back, on GitHub's machine.
param([Parameter(Mandatory = $true)][string]$Setup, [Parameter(Mandatory = $true)][string]$Old, [Parameter(Mandatory = $true)][string]$OldVersion)
$ErrorActionPreference = "Stop"
$app = Join-Path $env:ProgramFiles "PhonyScreen"; $exe = Join-Path $app "PhonyScreen.exe"
$cfg = Join-Path $env:APPDATA "PhonyScreen"; $log = Join-Path $cfg "phonyscreen.log"
$logs = Join-Path $PWD "setup-logs"; New-Item -ItemType Directory -Force $logs, $cfg | Out-Null
$env:PHONYSCREEN_NO_ANCS = "1"; $env:PHONYSCREEN_NO_HELLO_CHECK = "1"
Add-Type -Namespace N -Name T -MemberDefinition '[DllImport("ntdll.dll")] public static extern int NtSuspendProcess(IntPtr h);'
function Setup([string]$file, [string]$name) {
    $p = Start-Process $file -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$logs\$name.log`"" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "$name failed: $($p.ExitCode)" }
}
function Version { (Get-Content "$app\_internal\phonyscreen-version.txt") -join "" }
function Windows([string]$path = $exe) { @(Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $path -and $_.MainWindowTitle -eq "PhonyScreen" }) }
function Wait-For([scriptblock]$what, [int]$seconds, [string]$name) {
    for ($i = 0; $i -lt $seconds * 5; $i++) { $v = & $what; if ($v) { return $v }; Start-Sleep -Milliseconds 200 }
    Get-Content $log -Tail 40 | ForEach-Object { Write-Host "  | $_" }
    throw "not within $seconds s: $name"
}
function Lines { @(Get-Content $log -Encoding utf8 -ErrorAction SilentlyContinue) }
function Start-And-Read([string]$what, [string[]]$more, [string]$want) {  # one more start, and what it says in the log
    $t = Get-Date
    if ($more) { Start-Process $exe -ArgumentList $more } else { Start-Process $exe }
    $all = Wait-For { $l = @(Lines | Select-String "second start: (no|a) new window"); if ($l.Count -gt $script:seen) { , $l } } 60 "$what in the log"
    $script:seen = $all.Count
    $said = ($all[-1].Line -split "second start: ", 2)[1]
    Write-Host ("{0}: {1} ({2:n1} s)" -f $what, $said, ((Get-Date) - $t).TotalSeconds)
    if ($said -notmatch $want) { throw "$what`: expected '$want'" }
}
$script:seen = @(Lines | Select-String "second start: (no|a) new window").Count
# a paired iPhone made up, only over the cable: the window waits for it ("Plug in your iPhone"), which is no failure
Set-Content "$cfg\config.json" '{"udid": "00000000-0000000000000000", "tips_shown": true, "settings": {"usb_only": true, "auto_update": false}}' -Encoding utf8

Write-Host "--- the installed test build"
Setup $Setup "test-build"
if (-not (Test-Path "$app\just-installed")) { throw "the setup left no mark" }
Start-And-Read "the start right after setup" @() "a new window \(just installed"
$first = (Wait-For { Windows } 60 "the window")[0].Id
if (-not (Lines | Select-String "==== PhonyScreen $(Version) \[")) { throw "the log doesn't name the test build" }
Remove-Item "$app\just-installed"  # (as if two minutes had passed)
Start-Sleep 5
Start-And-Read "started again" @() "no new window \((in front|on screen)"
Start-And-Read "started with Windows" @("--login") "no new window \(started with Windows"
Start-Sleep 2
if ((Windows).Count -ne 1 -or (Windows)[0].Id -ne $first) { throw "it isn't the same window any more" }
Wait-For { Lines | Select-String "\[$first\].*shortcut Win \+ Shift \+ I: ours" } 10 "the first window's shortcut" | Out-Null
Write-Host "--- a hanging copy"
[void][N.T]::NtSuspendProcess((Get-Process -Id $first).Handle)
Start-And-Read "started while it hangs" @() "a new window \(it doesn't answer"
$second = (Wait-For { Windows | Where-Object { $_.Id -ne $first } } 60 "the new window")[0].Id
Wait-For { -not (Get-Process -Id $first -ErrorAction SilentlyContinue) } 30 "the hanging copy's end" | Out-Null
Wait-For { Lines | Select-String "\[$second\].*shortcut Win \+ Shift \+ I: ours" } 20 "the shortcut after it" | Out-Null
Wait-For { Lines | Select-String "\[$second\].*shortcut Win \+ Shift \+ K: ours" } 20 "the cards' shortcut after it" | Out-Null

Write-Host "--- another folder's copy takes over, then updates itself the zip way"
$zip = "C:\try\PhonyScreen"; New-Item -ItemType Directory -Force C:\try | Out-Null
Copy-Item dist\PhonyScreen $zip -Recurse; Copy-Item dist\PhonyScreen C:\try\staged -Recurse
$exe = "$zip\PhonyScreen.exe"
Start-And-Read "a zip copy" @() "a new window \(the open one runs from another folder"
$third = (Wait-For { Windows $exe } 60 "the zip copy's window")[0].Id
Wait-For { Lines | Select-String "\[$second\].*second start: asked to close" } 10 "the question to close" | Out-Null
Wait-For { -not (Get-Process -Id $second -ErrorAction SilentlyContinue) } 30 "the other copy's end" | Out-Null
$v = (Get-Content "$zip\_internal\phonyscreen-version.txt") -join ""
$helper = Start-Process C:\try\staged\PhonyScreen.exe -PassThru -ArgumentList "--apply-update", "--install", $zip, "--pid", $third, "--version", $v, "--previous", "0.0.1", "--args", "[]"
$null = $helper.Handle; Start-Sleep 4
[void](Get-Process -Id $third).CloseMainWindow()
Wait-For { $helper.HasExited } 150 "the update helper's end" | Out-Null
if ($helper.ExitCode -ne 0) { Get-Content $log -Tail 40; throw "the zip copy's update: exit code $($helper.ExitCode)" }
if (-not (Lines | Select-String "a new window \(started by the updater\)")) { throw "the updater's start asked" }
if (Lines | Select-String "rolling back") { throw "rolled back" }
Write-Host "the zip copy's update: done, not rolled back; $((Wait-For { Windows $exe } 10 "the updated window").Count) window"
(Windows $exe) | ForEach-Object { [void]$_.CloseMainWindow() }
Wait-For { -not (Get-Process PhonyScreen -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "C:\try\*" }) } 40 "the zip copy's end" | Out-Null
$exe = Join-Path $app "PhonyScreen.exe"

Write-Host "--- back to the published $OldVersion, with the test build open"
Start-Process $exe
Wait-For { Windows } 60 "the test build's window" | Out-Null
Start-Sleep 3
$before = (Get-Content "$cfg\config.json" -Raw | ConvertFrom-Json).settings.usb_only
Setup $Old "back"
if ((Version) -ne $OldVersion) { throw "after going back: $(Version)" }
$n = (python -c 'import sys; from pathlib import Path; from phonyscreen import damaged; print(len(damaged.missing_files(Path(sys.argv[1]))))' $app) -join ""
if ($n -ne "0") { throw "files missing or changed after going back: $n" }
$shown = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{9A76524A-39D4-4303-AE23-5E06A1A3694E}_is1").DisplayVersion
if ($shown -ne $OldVersion) { throw "Windows still shows $shown" }
Start-Process $exe
Wait-For { Windows } 60 "$OldVersion's window" | Out-Null
$c = Get-Content "$cfg\config.json" -Raw | ConvertFrom-Json
if ($c.settings.usb_only -ne $before -or $c.udid -ne "00000000-0000000000000000") { throw "the settings changed" }
Write-Host "back on ${OldVersion}: whole, its window opens, the settings are kept"

Write-Host "--- and the test build again, then uninstalled"
Setup $Setup "test-build-again"
Start-Process $exe; Wait-For { Windows } 60 "the window" | Out-Null
Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
Wait-For { -not (Test-Path $app) } 60 "the install folder gone" | Out-Null
if (Lines | Select-String "Traceback") { Lines | Select-String "Traceback" -Context 0, 12 | Select-Object -First 3 | Out-String | Write-Host; throw "an error in the log" }
Copy-Item $log "$logs\phonyscreen-test-build.log"
Write-Host "all of it ok"
