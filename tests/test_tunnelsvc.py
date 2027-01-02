"""The PhonyScreen Tunnel service (v0.4, tunnelsvc.py): what it accepts, and its pipe end to end with a
fake helper in place of pymobiledevice3 (no admin rights, no service installed)."""

import subprocess
import sys
import threading
import time

import pytest

from phonyscreen import launcher, tunnelsvc

windows = pytest.mark.skipif(sys.platform != "win32", reason="named pipes: Windows")

FAKE_WIFI = ("import sys, time\nprint('fd00::1 54321', flush=True)\n"
             "for i in range(300):\n    print('tick', i, file=sys.stderr, flush=True); time.sleep(0.1)\n")


UDID = "00008150-001A2B3C4D5E6F70"


def test_only_two_requests_with_fixed_arguments():
    assert tunnelsvc.helper_args({"op": "usb"}) == ["lockdown", "start-tunnel", "--script-mode"]
    assert tunnelsvc.helper_args({"op": "usb", "udid": UDID}) == [
        "lockdown", "start-tunnel", "--udid", UDID, "--script-mode"]
    assert tunnelsvc.helper_args({"op": "usb", "udid": "a" * 40})[3] == "a" * 40
    assert tunnelsvc.helper_args({"op": "wifi", "ip": "192.168.50.115"}) == [
        "lockdown", "start-tunnel", "--mobdev2-host", "192.168.50.115", "--script-mode"]
    assert tunnelsvc.helper_args({"op": "wifi", "ip": "fe80::1"})[3] == "fe80::1"
    for bad in ({"op": "wifi", "ip": "8.8.8.8"}, {"op": "wifi", "ip": "127.0.0.1"},
                {"op": "wifi", "ip": "192.168.1.2 --rsd x"}, {"op": "wifi", "ip": "0.0.0.0"},
                {"op": "wifi", "ip": "224.0.0.1"}, {"op": "wifi"}, {"op": "run", "cmd": "calc"}, ["usb"], None,
                {"op": "usb", "udid": UDID + " --rsd x"}, {"op": "usb", "udid": "--mobdev2-host"},
                {"op": "usb", "udid": "-" * 25}, {"op": "usb", "udid": UDID + "\n"}, {"op": "usb", "udid": 5}):
        with pytest.raises(ValueError):
            tunnelsvc.helper_args(bad)


def test_the_launcher_hands_only_tunnel_helpers_to_the_service():
    assert tunnelsvc.op_for(launcher.usb_tunnel_args(UDID)) == {"op": "usb", "udid": UDID}
    assert tunnelsvc.op_for(launcher.usb_tunnel_args(None)) == {"op": "usb"}
    for udid in (UDID, None):  # what the service runs is exactly what the launcher asked for
        assert tunnelsvc.helper_args(tunnelsvc.op_for(launcher.usb_tunnel_args(udid))) == launcher.usb_tunnel_args(udid)
    assert tunnelsvc.op_for(["remote", "tunneld", "--no-wifi", "--no-mobdev2"]) is None  # never again (GHSA-5f6h-vhx8-crr5)
    assert tunnelsvc.op_for(["lockdown", "start-tunnel", "--mobdev2-host", "10.0.0.5", "--script-mode"]) == {
        "op": "wifi", "ip": "10.0.0.5"}
    assert tunnelsvc.op_for(["mounter", "auto-mount"]) is None  # no admin needed: the window runs it


def test_launcher_uses_the_service_when_not_elevated(monkeypatch):
    made = []

    class Fake:
        def __init__(self, request):
            made.append(request)

    monkeypatch.setattr(tunnelsvc, "ServiceHelper", Fake)
    monkeypatch.setattr(launcher, "USE_SERVICE", True)
    proc = launcher._helper(["lockdown", "start-tunnel", "--mobdev2-host", "192.168.1.9", "--script-mode"], None, True)
    assert isinstance(proc, Fake) and made == [{"op": "wifi", "ip": "192.168.1.9"}]


@pytest.fixture
def server():
    name = f"{tunnelsvc.PIPE_NAME}.test{time.monotonic_ns()}"

    def command(args):
        if "--mobdev2-host" in args:
            return [sys.executable, "-c", FAKE_WIFI]
        return [sys.executable, "-c", "print('usb up')"]

    srv = tunnelsvc.PipeServer(command, name=name, idle=2.0)
    t = threading.Thread(target=srv.serve, daemon=True)
    t.start()
    assert srv.ready.wait(5)
    yield name, srv, t
    srv.stop.set()
    t.join(5)


def _alive(pid):
    return str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout


@windows
def test_the_helper_runs_while_the_window_holds_the_pipe_and_ends_with_it(server):
    name, _srv, _t = server
    h = tunnelsvc.ServiceHelper({"op": "wifi", "ip": "192.168.50.115"}, name=name, verify=False)
    assert h.stdout.readline().strip() == "fd00::1 54321"  # what start_wifi_tunnel waits for
    assert h.stderr.readline().startswith("tick")
    assert h.poll() is None and _alive(h.pid)
    h.terminate()  # the window closes its end (or ends, or crashes)
    for _ in range(50):
        if not _alive(h.pid):
            break
        time.sleep(0.1)
    assert not _alive(h.pid)  # the service noticed within its heartbeat and ended the helper


@windows
def test_a_helper_that_ends_reports_its_code_and_the_service_idles_out(server):
    name, srv, t = server
    h = tunnelsvc.ServiceHelper({"op": "usb"}, name=name, verify=False)
    assert h.stdout.readline().strip() == "usb up"
    assert h.wait(5) == 0 and h.stdout.readline() == ""
    t.join(8)
    assert not t.is_alive()  # no client for longer than ``idle``: stopped by itself


@windows
def test_the_service_refuses_anything_else(server):
    name, _srv, _t = server
    with open(name, "r+b", buffering=0) as f:
        f.write(b'{"op": "run", "cmd": "calc"}\n')
        assert b"refused" in f.read(300)
    with pytest.raises(ValueError):  # the window doesn't even ask
        tunnelsvc.ServiceHelper({"op": "wifi", "ip": "8.8.8.8"}, name=name, verify=False)


@windows
def test_no_service_means_the_launcher_elevates_as_before():
    assert tunnelsvc.installed() in (True, False)  # answers without admin rights, never raises
    if not tunnelsvc.installed():
        assert tunnelsvc.service_pid() is None


def test_a_new_launch_never_closes_the_service_or_its_helper():
    from phonyscreen import instances

    exe = r"C:\Program Files\PhonyScreen\PhonyScreen.exe"
    procs = [{"pid": 10, "ppid": 1, "name": "PhonyScreen.exe", "cmd": f'"{exe}" tunnel-service'},
             {"pid": 11, "ppid": 10, "name": "PhonyScreen.exe", "cmd": f'"{exe}" pmd3 lockdown start-tunnel --udid {UDID} --script-mode'},
             {"pid": 20, "ppid": 1, "name": "PhonyScreen.exe", "cmd": f'"{exe}"'}]  # the new window
    viewers, helpers = instances.classify(procs, 20, {1, 10, 11, 20}, (exe.lower(),))
    assert viewers == [] and helpers == []


def test_the_setup_installs_and_removes_the_service_and_starts_the_app_as_the_user():
    from pathlib import Path

    iss = (Path(__file__).resolve().parent.parent / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")
    assert 'Parameters: "tunnel-service install"' in iss and 'Parameters: "tunnel-service remove"' in iss
    assert "stop PhonyScreenTunnel" in iss  # before the files change
    launches = [ln for ln in iss.splitlines() if ln.startswith(r'Filename: "{app}\PhonyScreen.exe"') and "Parameters" not in ln]
    assert launches and all("runasoriginaluser" in ln for ln in launches)  # never the setup's admin rights
    # a silent install (update, zip copy installing itself) was started by an elevated PhonyScreen: its "original
    # user" is elevated too, so it starts the app through Explorer (2026-12-11: the updated 0.4.0 ran as admin)
    silent = [ln for ln in iss.splitlines() if "Check: LaunchAfterSilentInstall" in ln]
    assert len(silent) == 1 and silent[0].startswith(r'Filename: "{win}\explorer.exe"') and "PhonyScreen.exe" in silent[0]


# -- installing it: never delete-then-create (0.8.0's hand pass: "The specified service has been marked for
# deletion", the setup stopped) ---------------------------------------------------------------------------------
class FakeSCM:
    """The Service Control Manager as install() uses it; ``exists``: the service is there, ``marked``: how many more
    times creating it fails with 1072 (a deletion still pending), ``change_marked``: updating it fails with 1072."""

    def __init__(self, exists=False, marked=0, change_marked=False):
        import ctypes

        self.ctypes, self.calls = ctypes, []
        self.exists, self.marked, self.change_marked = exists, marked, change_marked

    def _fail(self, err):
        self.ctypes.set_last_error(err)
        return 0

    def OpenSCManagerW(self, *a):
        return 1

    def OpenServiceW(self, scm, name, access):
        self.calls.append("open")
        return 2 if self.exists else self._fail(tunnelsvc.ERROR_SERVICE_DOES_NOT_EXIST)

    def ChangeServiceConfigW(self, svc, *a):
        self.calls.append(("change", a[3]))
        return self._fail(tunnelsvc.ERROR_SERVICE_MARKED_FOR_DELETE) if self.change_marked else 1

    def CreateServiceW(self, *a):
        self.calls.append("create")
        if self.marked:
            self.marked -= 1
            return self._fail(tunnelsvc.ERROR_SERVICE_MARKED_FOR_DELETE)
        return 3

    def DeleteService(self, svc):
        self.calls.append("delete")
        return 1

    def ChangeServiceConfig2W(self, *a):
        self.calls.append("describe")
        return 1

    def SetServiceObjectSecurity(self, *a):
        self.calls.append("secure")
        return 1

    def LocalFree(self, *a):
        return 0

    def CloseServiceHandle(self, h):
        return 1


@pytest.fixture
def fake_scm(monkeypatch):
    def make(**kw):
        scm = FakeSCM(**kw)
        monkeypatch.setattr(tunnelsvc, "_win", lambda: scm)
        monkeypatch.setattr(tunnelsvc, "stop", lambda *a, **k: scm.calls.append("stop"))
        monkeypatch.setattr(tunnelsvc, "_security_descriptor", lambda sddl: 0)
        monkeypatch.setattr(tunnelsvc.sys, "frozen", True, raising=False)
        monkeypatch.setattr(tunnelsvc.time, "sleep", lambda s: None)
        return scm
    return make


def test_install_updates_an_existing_service_in_place(fake_scm):
    scm = fake_scm(exists=True)
    tunnelsvc.install()
    assert "delete" not in scm.calls and "create" not in scm.calls  # (deleting it first is what failed)
    assert ("change", tunnelsvc.service_command()) in scm.calls  # this copy's command line
    assert "describe" in scm.calls and "secure" in scm.calls


def test_install_creates_it_when_there_is_none(fake_scm):
    scm = fake_scm(exists=False)
    tunnelsvc.install()
    assert scm.calls.count("create") == 1 and "secure" in scm.calls and "delete" not in scm.calls


def test_install_waits_out_a_removal_still_pending(fake_scm):
    scm = fake_scm(exists=True, change_marked=True, marked=3)  # (an earlier removal: done after a moment)
    tunnelsvc.install()
    assert scm.calls.count("create") == 4 and "secure" in scm.calls


def test_install_gives_up_clearly_when_the_removal_never_completes(fake_scm, monkeypatch):
    scm = fake_scm(exists=False, marked=10 ** 6)
    clock = {"t": 0.0}

    def monotonic():
        clock["t"] += 1.0
        return clock["t"]

    monkeypatch.setattr(tunnelsvc.time, "monotonic", monotonic)
    with pytest.raises(tunnelsvc.TunnelServiceError, match="still removing the old"):
        tunnelsvc.install()
    assert 1 < scm.calls.count("create") <= tunnelsvc.DELETE_WAIT + 2


def test_the_setup_closes_a_running_phonyscreen_and_waits_until_it_is_gone():
    """0.8.0's hand pass: run by hand with PhonyScreen open, the setup stopped with "DeleteFile failed; code 5. Access
    is denied." on PhonyScreen.exe (nothing had closed it)."""
    from pathlib import Path

    iss = (Path(__file__).resolve().parent.parent / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")
    prep = iss[iss.index("function CloseOurs"):iss.index("procedure CurUninstallStepChanged")]  # (and PrepareToInstall)
    assert "Exec(Exe, 'close --setup'" in prep and "CheckForMutexes(ViewerMutex) or (RunningFromApp > 0)" in prep  # closed as the uninstaller does
    assert "RunningFromApp > 0" in prep  # then waited for: the window, the service and its helpers
    assert "Sleep(3000)" not in prep  # (no fixed wait for the service any more)
    assert "WHERE ExecutablePath" in iss[iss.index("function RunningFromApp"):]
    smoke = (Path(__file__).resolve().parent.parent / "tools" / "ci_setup_smoke.ps1").read_text(encoding="utf-8")
    assert "update over the installed copy ok" in smoke
    assert smoke.count("Test-SetupWithOpen \"") == 4  # the first-run checklist, the "setup" one, the window, the tray
    assert '@("setup") $false' in smoke and '"PhonyScreen" @() $true' in smoke


def test_the_setup_never_lets_windows_close_other_programs():
    """2026-12-20: Windows' Restart Manager, asked by the setup, sends Ctrl+C to a whole console and stops services that
    aren't ours. The setup closes PhonyScreen and its service itself."""
    from pathlib import Path

    iss = (Path(__file__).resolve().parent.parent / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")
    lines = [line.strip() for line in iss.splitlines() if not line.lstrip().startswith(";")]
    assert "CloseApplications=no" in lines
    assert not any(line.startswith(("CloseApplications=yes", "CloseApplications=force", "RestartApplications")) for line in lines)


def test_the_setup_checks_for_files_in_use_before_it_changes_anything():
    """2026-12-20 (docs/ROADMAP.md 10f): [InstallDelete] removed _internal before the setup met a file in use, and
    nothing puts deleted files back. The check comes first; Cancel changes nothing and starts the closed copy again;
    Try again closes ours again first; no Cancel once files are being replaced."""
    from pathlib import Path

    iss = (Path(__file__).resolve().parent.parent / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")
    lines = [line.strip() for line in iss.splitlines() if not line.lstrip().startswith(";")]
    assert "AllowCancelDuringInstall=no" in lines
    prep = iss[iss.index("function PrepareToInstall"):iss.index("procedure CurUninstallStepChanged")]
    assert prep.index("CloseOurs(True)") < prep.index("FirstInUse(") < prep.index("TaskDialogMsgBox(")
    assert "['Try again', 'Cancel']" in prep and "StartAgain(Exe)" in prep and "CloseOurs(False)" in prep
    assert "$40010000" in iss[iss.index("function FirstInUse"):]  # opened for writing and deleting: fails where deleting would
    smoke = (Path(__file__).resolve().parent.parent / "tools" / "ci_setup_smoke.ps1").read_text(encoding="utf-8")
    assert 'Test-CancelInUse "in-use-cancel"' in smoke and 'Test-CancelInUse "$log-cancel" $switches' in smoke
    assert 'Test-UpdateFrom "0.8.1" "from-081" $old081 -cancelFirst' in smoke
    assert 'Press $dialog 4 "Try again"' in smoke and "a Cancel button while the files were being replaced" in smoke


def test_the_setup_tries_quietly_after_try_again_too():
    """2026-12-22, CI: PhonyScreen.exe was locked 0.13 s after "Try again", and the setup asked again at once. After
    each Try again it now starts its quiet tries over."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    iss = (root / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")
    prep = iss[iss.index("function PrepareToInstall"):iss.index("procedure CurUninstallStepChanged")]
    after = prep[prep.index("CloseOurs(False)"):]
    assert "I := 0;" in after and "I := 4" not in prep and "Sleep(1000)" in prep
    # CI lets the file go ~3 s after Try again and wants one question about it; another file's is answered once
    smoke = (root / "tools" / "ci_setup_smoke.ps1").read_text(encoding="utf-8")
    assert "if ($asked -ne 1) { throw" in smoke and "the setup asked a third time" in smoke
    assert 'Press $d[0] 4 "Try again"' in smoke


def test_a_silent_setup_never_asks():
    """0.9.2: "winget upgrade" runs the setup where nobody may see a question. Only PhonyScreen's own updater (/LAUNCH=1)
    and a setup run by hand ask; any other silent one ends after its quiet tries, with nothing changed."""
    from pathlib import Path

    from phonyscreen import damaged

    root = Path(__file__).resolve().parent.parent
    iss = (root / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")
    assert "Result := WizardSilent and not LaunchAfterSilentInstall;" in iss
    prep = iss[iss.index("function PrepareToInstall"):iss.index("procedure CurUninstallStepChanged")]
    quiet = prep.index("if NobodyToAsk then\n      begin")
    assert quiet < prep.index("TaskDialogMsgBox(") and "Exit;" in prep[quiet:prep.index("TaskDialogMsgBox(")]
    assert prep.count("Result := CantInstall(") == 3  # (its own message would wait for OK)
    assert "'close --setup', '', SW_HIDE, ewNoWait" in iss and "close" in damaged.HELPERS  # no unseen message holds it
    build = (root / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    assert build.count("-Part winget -Old .\\old-newest.exe") == 2


def test_a_file_in_use_asks_to_try_again_also_in_an_update():
    """An update runs the setup without a wizard; with its messages suppressed, a file in use ended it without a word."""
    from phonyscreen import updater

    assert "/SILENT" in updater.SETUP_ARGS and "/SUPPRESSMSGBOXES" not in updater.SETUP_ARGS


def test_ci_keeps_every_setup_log():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    smoke = (root / "tools" / "ci_setup_smoke.ps1").read_text(encoding="utf-8")
    starts = [line for line in smoke.splitlines()
              if any(k in line for k in ("Start-Process $Setup", "Start-Process $Old", "unins000.exe"))]
    assert len(starts) >= 5 and all("/LOG=" in line for line in starts), starts
    build = (root / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    for arch in ("x64", "arm64"):
        assert f"name: setup-logs-{arch}" in build
    for part in ("tray", "in-use", "from-081", "from-newest"):
        assert build.count(f"-Part {part}") == 2 and f'$Part -eq "{part}"' in smoke
