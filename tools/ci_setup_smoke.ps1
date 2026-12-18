# The setup's smoke test on CI (.github/workflows/build.yml): a silent install, the installed exe starts, the
# PhonyScreen Tunnel service is there with its rights and refuses a bad request, then a silent uninstall
# removes everything. Run for the x64 and the Arm64 setup.
param([Parameter(Mandatory = $true)][string]$Setup)
$ErrorActionPreference = "Stop"
$p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=setup.log" -Wait -PassThru
if ($p.ExitCode -ne 0) { Get-Content setup.log -Tail 40; throw "silent install failed: $($p.ExitCode)" }
$app = Join-Path $env:ProgramFiles "PhonyScreen"
$key = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{9A76524A-39D4-4303-AE23-5E06A1A3694E}_is1"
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
Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
# the uninstaller runs on as a copy in TEMP: wait for it to finish
for ($i = 0; $i -lt 120 -and ((Test-Path $key) -or (Test-Path $app)); $i++) { Start-Sleep -Milliseconds 500 }
if (Test-Path $key) { throw "the uninstall entry is still there" }
if (Get-Service PhonyScreenTunnel -ErrorAction SilentlyContinue) { throw "the service is still there" }
if (Get-NetFirewallRule -DisplayName PhonyScreen -ErrorAction SilentlyContinue) { throw "the firewall rule is still there" }
if (Test-Path $app) { Get-ChildItem -Recurse $app | Select-Object -First 20; throw "the install folder is still there" }
Write-Host "install and uninstall ok"
