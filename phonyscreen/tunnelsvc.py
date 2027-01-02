"""PhonyScreen Tunnel: the Windows service that makes the connection to the iPhone (v0.4).

Only the tunnel needs administrator rights: it creates a network adapter (Wintun) through which the
window reaches the phone's services. So the installed copy runs the window as the signed-in user and
leaves this one step to a small service (owner 2026-12-11: no in-app Python network stack, which
would put the frame rate at risk; docs/ROADMAP.md "Window without admin").

The service does nothing but start one of two pymobiledevice3 helpers, with fixed arguments:

- ``{"op": "usb", "udid": "00008150-..."}``: ``lockdown start-tunnel --udid UDID --script-mode`` (USB; the
  UDID must look like one; without it, the only USB device). Until 0.5 this was ``remote tunneld``, whose
  web server on 127.0.0.1:49151 let local programs and web pages reach the phone: no helper listens on a
  port now;
- ``{"op": "wifi", "ip": "192.168.1.20"}``: ``lockdown start-tunnel --mobdev2-host IP --script-mode``
  (the IP must be a private or link-local address).

Everything else (finding the phone, the disk image, reconnecting, video, input) stays in the window.

The window talks to it over a named pipe that only the SYSTEM account, administrators and users signed
in at this PC can open, and never from another computer. One pipe connection per helper: the window
sends one request line, the service answers ``{"pid": n}`` (or ``{"error": text}``), then streams the
helper's output (``{"s": "out" | "err", "l": line}``), a heartbeat every second (``{"t": 1}``) and
finally ``{"exit": code}``. When the window closes its end (or ends, or crashes), the next write
fails and the service ends the helper: the connection never outlives the window. The service never
reads after the request, so a blocking read can't stall its writes on the same handle.

The service starts on demand (the installer lets signed-in users start it) and stops by itself
``IDLE_SECONDS`` after its last client. Before trusting the pipe, the window checks that the process
at the other end is the service (``GetNamedPipeServerProcessId`` against the service's own pid), so
another program can't pose as it.

``PhonyScreen.exe tunnel-service`` is the service's own command line (the Service Control Manager
starts it); ``tunnel-service install`` / ``remove`` are for the installer (admin).
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import logging
import queue
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

SERVICE_NAME = "PhonyScreenTunnel"
DISPLAY_NAME = "PhonyScreen Tunnel"
DESCRIPTION = "Makes the connection to the iPhone for PhonyScreen, so its window runs without administrator rights."
PIPE_NAME = r"\\.\pipe\PhonyScreen.Tunnel"
# SYSTEM and administrators: all; interactive users (signed in at this PC): read and write
PIPE_SDDL = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)"
# Windows' default for a service, plus "start" (RP) for interactive users: the window starts it on demand
SERVICE_SDDL = ("D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
                "(A;;CCLCSWRPLOCRRC;;;IU)(A;;CCLCSWLOCRRC;;;SU)")
# An iPhone's UDID: 8 + 16 hex digits with a dash (2018 and later), or 40 hex digits (older)
UDID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}|[0-9A-Fa-f]{40}")
IDLE_SECONDS = 15.0  # the service stops this long after its last client went
HEARTBEAT = 1.0  # a write at least this often, so a closed client is noticed
START_TIMEOUT = 15.0  # the window waits this long for the service and its pipe


class TunnelServiceError(RuntimeError):
    """The service couldn't be reached or refused the request (shown to the user as is)."""


# -- what may be asked --------------------------------------------------------------------------------
def helper_args(request: Any) -> list[str]:
    """The pymobiledevice3 arguments for a request; ``ValueError`` for anything else. The only inputs
    that reach a command line are a UDID (matched in full by ``UDID_RE``) and an IP address (parsed
    and printed back by ``ipaddress``)."""
    if not isinstance(request, dict):
        raise ValueError("not a request")
    op = request.get("op")
    if op == "usb":
        udid = request.get("udid")
        if udid is None:
            return ["lockdown", "start-tunnel", "--script-mode"]
        if not isinstance(udid, str) or not UDID_RE.fullmatch(udid):
            raise ValueError("not a UDID")
        return ["lockdown", "start-tunnel", "--udid", udid, "--script-mode"]
    if op == "wifi":
        ip = ipaddress.ip_address(str(request.get("ip", "")))
        if not (ip.is_private or ip.is_link_local) or ip.is_loopback or ip.is_multicast or ip.is_unspecified:
            raise ValueError(f"not an address on this network: {ip}")
        return ["lockdown", "start-tunnel", "--mobdev2-host", str(ip), "--script-mode"]
    raise ValueError(f"unknown request: {op!r}")


def op_for(args: list[str]) -> Optional[dict]:
    """The service request for a helper the launcher wants to start (None: not one the service runs)."""
    if args == ["lockdown", "start-tunnel", "--script-mode"]:
        return {"op": "usb"}
    if args[:3] == ["lockdown", "start-tunnel", "--udid"] and len(args) > 3:
        return {"op": "usb", "udid": args[3]}
    if args[:3] == ["lockdown", "start-tunnel", "--mobdev2-host"] and len(args) > 3:
        return {"op": "wifi", "ip": args[3]}
    return None


# -- Win32 ----------------------------------------------------------------------------------------------
def _win() -> Any:
    """kernel32 / advapi32 with full prototypes (a private WinDLL: never the shared ctypes.windll)."""
    import ctypes
    from ctypes import wintypes

    if "_w" in _WIN:
        return _WIN["_w"]

    class W:
        pass

    w = W()
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    H, D, B, P = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p

    class SECURITY_ATTRIBUTES(ctypes.Structure):  # noqa: N801
        _fields_ = [("nLength", D), ("lpSecurityDescriptor", P), ("bInheritHandle", B)]

    class SERVICE_STATUS(ctypes.Structure):  # noqa: N801
        _fields_ = [("dwServiceType", D), ("dwCurrentState", D), ("dwControlsAccepted", D),
                    ("dwWin32ExitCode", D), ("dwServiceSpecificExitCode", D), ("dwCheckPoint", D),
                    ("dwWaitHint", D)]

    class SERVICE_STATUS_PROCESS(ctypes.Structure):  # noqa: N801
        _fields_ = [("dwServiceType", D), ("dwCurrentState", D), ("dwControlsAccepted", D),
                    ("dwWin32ExitCode", D), ("dwServiceSpecificExitCode", D), ("dwCheckPoint", D),
                    ("dwWaitHint", D), ("dwProcessId", D), ("dwServiceFlags", D)]

    w.SA, w.STATUS, w.STATUS_PROCESS = SECURITY_ATTRIBUTES, SERVICE_STATUS, SERVICE_STATUS_PROCESS
    w.SERVICE_MAIN = ctypes.WINFUNCTYPE(None, D, ctypes.POINTER(wintypes.LPWSTR))
    w.HANDLER_EX = ctypes.WINFUNCTYPE(D, D, D, P, P)

    class SERVICE_TABLE_ENTRYW(ctypes.Structure):  # noqa: N801
        _fields_ = [("lpServiceName", wintypes.LPWSTR), ("lpServiceProc", w.SERVICE_MAIN)]

    w.TABLE = SERVICE_TABLE_ENTRYW

    def proto(dll: Any, name: str, res: Any, *args: Any) -> None:
        f = getattr(dll, name)
        f.restype, f.argtypes = res, list(args)
        setattr(w, name, f)

    proto(k32, "CreateNamedPipeW", H, wintypes.LPCWSTR, D, D, D, D, D, D, ctypes.POINTER(SECURITY_ATTRIBUTES))
    proto(k32, "ConnectNamedPipe", B, H, P)
    proto(k32, "DisconnectNamedPipe", B, H)
    proto(k32, "WriteFile", B, H, P, D, ctypes.POINTER(D), P)
    proto(k32, "ReadFile", B, H, P, D, ctypes.POINTER(D), P)
    proto(k32, "FlushFileBuffers", B, H)
    proto(k32, "CloseHandle", B, H)
    proto(k32, "LocalFree", P, P)
    proto(k32, "GetNamedPipeServerProcessId", B, H, ctypes.POINTER(D))
    proto(adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW", B, wintypes.LPCWSTR, D,
          ctypes.POINTER(P), ctypes.POINTER(D))
    proto(adv, "OpenSCManagerW", H, wintypes.LPCWSTR, wintypes.LPCWSTR, D)
    proto(adv, "OpenServiceW", H, H, wintypes.LPCWSTR, D)
    proto(adv, "CreateServiceW", H, H, wintypes.LPCWSTR, wintypes.LPCWSTR, D, D, D, D, wintypes.LPCWSTR,
          wintypes.LPCWSTR, P, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR)
    proto(adv, "ChangeServiceConfigW", B, H, D, D, D, wintypes.LPCWSTR, wintypes.LPCWSTR, P, wintypes.LPCWSTR,
          wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR)
    proto(adv, "ChangeServiceConfig2W", B, H, D, P)
    proto(adv, "DeleteService", B, H)
    proto(adv, "StartServiceW", B, H, D, P)
    proto(adv, "ControlService", B, H, D, ctypes.POINTER(SERVICE_STATUS))
    proto(adv, "QueryServiceStatusEx", B, H, ctypes.c_int, P, D, ctypes.POINTER(D))
    proto(adv, "SetServiceObjectSecurity", B, H, D, P)
    proto(adv, "CloseServiceHandle", B, H)
    proto(adv, "StartServiceCtrlDispatcherW", B, ctypes.POINTER(SERVICE_TABLE_ENTRYW))
    proto(adv, "RegisterServiceCtrlHandlerExW", P, wintypes.LPCWSTR, w.HANDLER_EX, P)
    proto(adv, "SetServiceStatus", B, P, ctypes.POINTER(SERVICE_STATUS))
    _WIN["_w"] = w
    return w


_WIN: dict[str, Any] = {}
INVALID_HANDLE = (1 << 64) - 1 if sys.maxsize > 2 ** 32 else (1 << 32) - 1
ERROR_PIPE_CONNECTED = 535
SC_MANAGER_CONNECT, SC_MANAGER_CREATE_SERVICE = 0x0001, 0x0002
SERVICE_QUERY_STATUS, SERVICE_START, SERVICE_STOP, DELETE, WRITE_DAC = 0x0004, 0x0010, 0x0020, 0x10000, 0x40000
SERVICE_RUNNING, SERVICE_STOPPED, SERVICE_START_PENDING, SERVICE_STOP_PENDING = 4, 1, 2, 3
SERVICE_WIN32_OWN_PROCESS, SERVICE_DEMAND_START, SERVICE_ERROR_NORMAL = 0x10, 3, 1
DACL_SECURITY_INFORMATION = 0x4
SERVICE_CHANGE_CONFIG = 0x0002
ERROR_SERVICE_DOES_NOT_EXIST, ERROR_SERVICE_MARKED_FOR_DELETE = 1060, 1072
# a service deleted while something still holds it (its own process still stopping, the old window, the Services
# console) is only "marked for deletion" until the last handle closes: creating it again fails with 1072 until
# then (the 0.8.0 hand pass: the setup stopped with "The specified service has been marked for deletion")
DELETE_WAIT = 20.0  # s


def _security_descriptor(sddl: str) -> Any:
    import ctypes
    from ctypes import wintypes

    w = _win()
    sd = ctypes.c_void_p()
    size = wintypes.DWORD()
    if not w.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    return sd


# -- the service's side: one pipe, a helper per client -----------------------------------------------------
class PipeConnection:
    """One client's end on the service's side: writes only (see the module's notes), plus the request."""

    def __init__(self, handle: int) -> None:
        self.handle = handle
        self.lock = threading.Lock()
        self.closed = False

    def read_request(self, limit: int = 4096, timeout: float = 5.0) -> Any:
        """The first line: the request (a client that sends nothing in ``timeout`` is dropped)."""
        import ctypes
        from ctypes import wintypes

        w = _win()
        data = b""
        buf = ctypes.create_string_buffer(512)
        got = wintypes.DWORD()
        end = time.monotonic() + timeout
        while b"\n" not in data and len(data) < limit and time.monotonic() < end:
            if not w.ReadFile(self.handle, buf, len(buf), ctypes.byref(got), None) or not got.value:
                break
            data += buf.raw[:got.value]
        line = data.split(b"\n", 1)[0]
        return json.loads(line.decode("utf-8")) if line else None

    def send(self, obj: dict) -> bool:
        import ctypes
        from ctypes import wintypes

        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self.lock:
            if self.closed:
                return False
            done = wintypes.DWORD()
            if not _win().WriteFile(self.handle, data, len(data), ctypes.byref(done), None) or done.value != len(data):
                self.closed = True
                return False
            return True

    def close(self) -> None:
        with self.lock:
            self.closed = True
            w = _win()
            with contextlib.suppress(Exception):
                w.FlushFileBuffers(self.handle)
                w.DisconnectNamedPipe(self.handle)
                w.CloseHandle(self.handle)


def run_helper(conn: PipeConnection, args: list[str], command: Callable[[list[str]], list[str]],
               job: Optional[Any] = None, standby: Optional[Any] = None) -> int:
    """Start the helper (``standby``'s waiting one when there is one: already loaded), stream its output to the
    client until it ends or the client goes; returns its code."""
    proc = standby.take(args) if standby is not None else None
    if proc is None:
        try:
            proc = subprocess.Popen(command(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                    creationflags=0x08000000 if sys.platform == "win32" else 0)
        except OSError as e:
            conn.send({"error": f"couldn't start the tunnel helper: {e}"})
            return -1
        if job is not None:
            job.add(proc)
    logger.info("helper %d started: %s", proc.pid, " ".join(args[:2]))
    conn.send({"pid": proc.pid})
    lines: queue.Queue = queue.Queue()

    def pump(stream: Any, name: str) -> None:
        with contextlib.suppress(Exception):
            for raw in iter(stream.readline, ""):
                lines.put({"s": name, "l": raw.rstrip("\r\n")})
        lines.put(None)

    for stream, name in ((proc.stdout, "out"), (proc.stderr, "err")):
        threading.Thread(target=pump, args=(stream, name), daemon=True, name=f"helper-{name}").start()
    open_streams = 2
    last = time.monotonic()
    while True:
        try:
            item = lines.get(timeout=0.2)
        except queue.Empty:
            item = False
        if item is None:
            open_streams -= 1
        elif item:
            if not conn.send(item):
                break
            last = time.monotonic()
        if open_streams == 0 and proc.poll() is not None:
            break
        if time.monotonic() - last >= HEARTBEAT:
            if not conn.send({"t": 1}):
                break  # the window closed its end: stop the helper
            last = time.monotonic()
    if proc.poll() is None:
        logger.info("helper %d: the window went, stopping it", proc.pid)
        with contextlib.suppress(Exception):
            proc.terminate()
            proc.wait(timeout=5)
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
    code = proc.wait()
    logger.info("helper %d ended (code %s)", proc.pid, code)
    conn.send({"exit": code})
    return code


class PipeServer:
    """The pipe and its clients (each on a thread of its own). ``serve`` returns when ``stop`` is set, or
    ``idle`` seconds after the last client went (None: never)."""

    def __init__(self, command: Callable[[list[str]], list[str]], name: str = PIPE_NAME, sddl: str = PIPE_SDDL,
                 idle: Optional[float] = IDLE_SECONDS, job: Optional[Any] = None,
                 wait_command: Optional[Callable[[], list[str]]] = None) -> None:
        self.command, self.name, self.sddl, self.idle, self.job = command, name, sddl, idle, job
        # a helper loaded ahead of time (standby.py): the window starts the service as it starts looking for the
        # iPhone, so its tunnel request finds one ready (v0.7 R6, ~2 s less to "Tunnel up")
        self.standby: Optional[Any] = None
        if wait_command is not None:
            from phonyscreen.standby import Standby

            self.standby = Standby(wait_command, job)
        self.active = 0
        self.lock = threading.Lock()
        self.last_client = time.monotonic()
        self.stop = threading.Event()
        self.ready = threading.Event()

    def _create(self, first: bool) -> int:
        import ctypes

        w = _win()
        sa = w.SA()
        sa.nLength = ctypes.sizeof(sa)
        sd = _security_descriptor(self.sddl)
        sa.lpSecurityDescriptor = sd
        sa.bInheritHandle = False
        # duplex, byte mode, never from another computer; the first one may not exist already (squatting)
        mode = 0x3 | (0x00080000 if first else 0)  # PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE
        pipe_type = 0x0 | 0x0 | 0x0 | 0x8  # BYTE | READMODE_BYTE | WAIT | PIPE_REJECT_REMOTE_CLIENTS
        h = w.CreateNamedPipeW(self.name, mode, pipe_type, 255, 65536, 4096, 0, ctypes.byref(sa))
        w.LocalFree(sd)
        if not h or h == INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        return h

    def _client(self, handle: int) -> None:
        conn = PipeConnection(handle)
        try:
            try:
                args = helper_args(conn.read_request())
            except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as e:
                logger.warning("refused a request: %s", e)
                conn.send({"error": f"refused: {e}"})
                return
            run_helper(conn, args, self.command, self.job, self.standby)
        except Exception:  # noqa: BLE001 - one client's trouble never ends the service
            logger.exception("a client failed")
        finally:
            conn.close()
            with self.lock:
                self.active -= 1
                self.last_client = time.monotonic()

    def serve(self) -> None:
        w = _win()
        first = True
        if self.standby is not None:
            self.standby.warm()
        try:
            self._serve(w, first)
        finally:
            if self.standby is not None:
                self.standby.close()

    def _serve(self, w: Any, first: bool) -> None:
        import ctypes

        while not self.stop.is_set():
            h = self._create(first)
            first = False
            self.ready.set()
            # ConnectNamedPipe blocks; a watcher pokes the pipe (a connect of our own) to stop or idle out
            poke = threading.Event()

            def watch() -> None:
                while not poke.is_set():
                    with self.lock:
                        idle = self.active == 0 and self.idle is not None and \
                            time.monotonic() - self.last_client > self.idle
                    if self.stop.is_set() or idle:
                        if idle:
                            logger.info("no client for %.0f s: stopping", self.idle)
                        self.stop.set()
                        with contextlib.suppress(OSError):
                            open(self.name, "r+b", buffering=0).close()
                        return
                    poke.wait(0.5)

            watcher = threading.Thread(target=watch, daemon=True, name="pipe-watch")
            watcher.start()
            ok = w.ConnectNamedPipe(h, None) or ctypes.get_last_error() == ERROR_PIPE_CONNECTED
            poke.set()
            if self.stop.is_set() or not ok:
                w.CloseHandle(h)
                continue
            with self.lock:
                self.active += 1
            threading.Thread(target=self._client, args=(h,), daemon=True, name="pipe-client").start()


# -- the window's side ----------------------------------------------------------------------------------
class _Lines:
    """A text stream for ``launcher._pump_output``: ``readline`` blocks for the next line, "" at the end."""

    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue()

    def put(self, line: Optional[str]) -> None:
        self.q.put(line)

    def readline(self) -> str:
        line = self.q.get()
        return "" if line is None else line + "\n"


class ServiceHelper:
    """A tunnel helper started by the service, with the part of ``subprocess.Popen`` the launcher uses
    (``pid``, ``stdout``, ``stderr``, ``poll``, ``wait``, ``terminate``, ``kill``, ``returncode``).
    Ending it closes the pipe; the service then ends the helper."""

    def __init__(self, request: dict, name: str = PIPE_NAME, verify: bool = True,
                 timeout: float = START_TIMEOUT) -> None:  # noqa: D107
        helper_args(request)  # refuse here what the service would refuse
        self.returncode: Optional[int] = None
        self.stdout, self.stderr = _Lines(), _Lines()
        self._done = threading.Event()
        self._file = _connect(name, verify, timeout)
        self._file.write((json.dumps(request) + "\n").encode("utf-8"))
        self._buf = b""
        first = self._read_message()
        if first is None or "pid" not in first:
            self._file.close()
            why = (first or {}).get("error") or "no answer"
            raise TunnelServiceError(f"the PhonyScreen Tunnel service didn't start the connection: {why}")
        self.pid = int(first["pid"])
        threading.Thread(target=self._read_rest, daemon=True, name="tunnel-service").start()

    def _read_message(self) -> Optional[dict]:
        while b"\n" not in self._buf:
            try:
                chunk = self._file.read(4096)
            except (OSError, ValueError):  # ValueError: we closed it (terminate)
                chunk = b""
            if not chunk:
                return None
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return msg if isinstance(msg, dict) else {}

    def _read_rest(self) -> None:
        code: Optional[int] = None
        try:
            while True:
                msg = self._read_message()
                if msg is None:
                    break
                if "l" in msg:
                    (self.stderr if msg.get("s") == "err" else self.stdout).put(str(msg["l"]))
                elif "exit" in msg:
                    code = int(msg["exit"])
        finally:
            self.returncode = code if code is not None else (self.returncode if self.returncode is not None else -1)
            self.stdout.put(None)
            self.stderr.put(None)
            with contextlib.suppress(Exception):
                self._file.close()
            self._done.set()

    def poll(self) -> Optional[int]:
        return self.returncode if self._done.is_set() else None

    def wait(self, timeout: Optional[float] = None) -> int:
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("tunnel helper", timeout or 0)
        return int(self.returncode if self.returncode is not None else -1)

    def terminate(self) -> None:
        with contextlib.suppress(Exception):
            self._file.close()  # the service notices at its next write (within a second) and ends the helper
        if self.returncode is None:
            self.returncode = -1

    kill = terminate


def _connect(name: str, verify: bool, timeout: float) -> Any:
    """Open the pipe (starting the service if needed) and check the service is at the other end."""
    end = time.monotonic() + timeout
    started = False
    last: Optional[Exception] = None
    while True:
        try:
            f = open(name, "r+b", buffering=0)
        except OSError as e:  # not there (service stopped), or busy for a moment
            last = e
            if verify and not started:
                start_service()
                started = True
            if time.monotonic() > end:
                raise TunnelServiceError(f"couldn't reach the PhonyScreen Tunnel service ({last})") from e
            time.sleep(0.2)
            continue
        if verify:
            server, service = pipe_server_pid(f), service_pid()
            if not server or server != service:
                f.close()
                raise TunnelServiceError("something else answered in place of the PhonyScreen Tunnel service "
                                         f"(pid {server}, service {service})")
        return f


def pipe_server_pid(f: Any) -> Optional[int]:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    pid = wintypes.DWORD()
    if _win().GetNamedPipeServerProcessId(msvcrt.get_osfhandle(f.fileno()), ctypes.byref(pid)):
        return int(pid.value)
    return None


# -- the Service Control Manager ----------------------------------------------------------------------------
@contextlib.contextmanager
def _service(access: int, manager_access: int = SC_MANAGER_CONNECT) -> Any:
    import ctypes

    w = _win()
    scm = w.OpenSCManagerW(None, None, manager_access)
    if not scm:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        svc = w.OpenServiceW(scm, SERVICE_NAME, access)
        if not svc:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield svc
        finally:
            w.CloseServiceHandle(svc)
    finally:
        w.CloseServiceHandle(scm)


def _status(svc: Any) -> Any:
    import ctypes
    from ctypes import wintypes

    w = _win()
    st = w.STATUS_PROCESS()
    need = wintypes.DWORD()
    if not w.QueryServiceStatusEx(svc, 0, ctypes.byref(st), ctypes.sizeof(st), ctypes.byref(need)):
        raise ctypes.WinError(ctypes.get_last_error())
    return st


def installed() -> bool:
    """Is the service there and may this user start it? (The window then needs no admin rights.)"""
    if sys.platform != "win32":
        return False
    try:
        with _service(SERVICE_QUERY_STATUS | SERVICE_START):
            return True
    except OSError:
        return False


def service_pid() -> Optional[int]:
    try:
        with _service(SERVICE_QUERY_STATUS) as svc:
            st = _status(svc)
            return int(st.dwProcessId) if st.dwCurrentState == SERVICE_RUNNING else None
    except OSError:
        return None


def start_service(timeout: float = START_TIMEOUT) -> None:
    """Start it if it isn't running, and wait until it is."""
    import ctypes

    w = _win()
    with _service(SERVICE_QUERY_STATUS | SERVICE_START) as svc:
        end = time.monotonic() + timeout
        while True:
            state = _status(svc).dwCurrentState
            if state == SERVICE_RUNNING:
                return
            if state == SERVICE_STOPPED:
                if not w.StartServiceW(svc, 0, None) and ctypes.get_last_error() != 1056:  # already running
                    raise ctypes.WinError(ctypes.get_last_error())
                logger.info("started the %s service", DISPLAY_NAME)
            if time.monotonic() > end:
                raise TunnelServiceError(f"the {DISPLAY_NAME} service didn't start")
            time.sleep(0.2)


def service_command() -> str:
    """The service's command line: this exe (an installed copy) with ``tunnel-service``."""
    return subprocess.list2cmdline([sys.executable, "tunnel-service"])


def _configure(w: Any, svc: Any) -> None:
    """Its description, and who may start it (signed-in users) and query it."""
    import ctypes

    desc = ctypes.create_unicode_buffer(DESCRIPTION)
    pdesc = ctypes.c_void_p(ctypes.addressof(desc))
    w.ChangeServiceConfig2W(svc, 1, ctypes.byref(pdesc))  # SERVICE_CONFIG_DESCRIPTION
    sd = _security_descriptor(SERVICE_SDDL)
    ok = w.SetServiceObjectSecurity(svc, DACL_SECURITY_INFORMATION, sd)
    w.LocalFree(sd)
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


def install() -> None:
    """Create the service, or update it in place (admin): on demand, LocalSystem, startable by signed-in users.
    Never deleted first (a deletion only completes once every handle to the service is closed, so deleting and
    creating at once could fail with 1072); an earlier removal still pending is waited out (``DELETE_WAIT``)."""
    import ctypes

    w = _win()
    if not getattr(sys, "frozen", False):
        raise RuntimeError("only the packaged PhonyScreen.exe installs the service")
    stop()
    access = SERVICE_QUERY_STATUS | SERVICE_START | WRITE_DAC | SERVICE_CHANGE_CONFIG
    scm = w.OpenSCManagerW(None, None, SC_MANAGER_CONNECT | SC_MANAGER_CREATE_SERVICE)
    if not scm:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        svc = w.OpenServiceW(scm, SERVICE_NAME, access)
        if svc:  # there already: this copy's command line and settings, in place
            try:
                if w.ChangeServiceConfigW(svc, SERVICE_WIN32_OWN_PROCESS, SERVICE_DEMAND_START, SERVICE_ERROR_NORMAL,
                                          service_command(), None, None, None, None, None, DISPLAY_NAME):
                    _configure(w, svc)
                    logger.info("updated the %s service: %s", DISPLAY_NAME, service_command())
                    return
                err = ctypes.get_last_error()
                if err != ERROR_SERVICE_MARKED_FOR_DELETE:
                    raise ctypes.WinError(err)
            finally:
                w.CloseServiceHandle(svc)
        end = time.monotonic() + DELETE_WAIT
        while True:
            svc = w.CreateServiceW(scm, SERVICE_NAME, DISPLAY_NAME, access, SERVICE_WIN32_OWN_PROCESS,
                                   SERVICE_DEMAND_START, SERVICE_ERROR_NORMAL, service_command(), None, None, None,
                                   None, None)
            if svc:
                break
            err = ctypes.get_last_error()
            if err != ERROR_SERVICE_MARKED_FOR_DELETE:
                raise ctypes.WinError(err)
            if time.monotonic() >= end:
                raise TunnelServiceError(
                    f"Windows is still removing the old {DISPLAY_NAME} service. Close PhonyScreen and the Services "
                    "window if it's open, or restart Windows, then run the setup again.")
            time.sleep(0.5)  # (an earlier removal still pending: it completes once its last handle closes)
        try:
            _configure(w, svc)
        finally:
            w.CloseServiceHandle(svc)
    finally:
        w.CloseServiceHandle(scm)
    logger.info("installed the %s service: %s", DISPLAY_NAME, service_command())


def stop(timeout: float = 10.0) -> None:
    """Stop it if it runs (admin: updates and the uninstaller)."""
    import ctypes

    w = _win()
    try:
        with _service(SERVICE_QUERY_STATUS | SERVICE_STOP) as svc:
            st = w.STATUS()
            w.ControlService(svc, 1, ctypes.byref(st))  # SERVICE_CONTROL_STOP
            end = time.monotonic() + timeout
            while _status(svc).dwCurrentState != SERVICE_STOPPED and time.monotonic() < end:
                time.sleep(0.2)
    except OSError:
        pass


def remove() -> None:
    """Stop and delete it (admin); nothing if it isn't there."""
    stop()
    with contextlib.suppress(OSError):
        with _service(DELETE) as svc:
            _win().DeleteService(svc)
            logger.info("removed the %s service", DISPLAY_NAME)


# -- the service process ------------------------------------------------------------------------------------
def run_as_service(command: Callable[[list[str]], list[str]],
                   wait_command: Optional[Callable[[], list[str]]] = None) -> int:
    """``PhonyScreen.exe tunnel-service``: hand this process to the Service Control Manager."""
    import ctypes

    w = _win()
    state: dict[str, Any] = {}

    def report(current: int, accept: int = 0, wait_hint: int = 0) -> None:
        st = w.STATUS()
        st.dwServiceType = SERVICE_WIN32_OWN_PROCESS
        st.dwCurrentState = current
        st.dwControlsAccepted = accept
        st.dwWaitHint = wait_hint
        w.SetServiceStatus(state["handle"], ctypes.byref(st))

    def handler(control: int, _event: int, _data: Any, _ctx: Any) -> int:
        if control in (1, 5):  # STOP, SHUTDOWN
            report(SERVICE_STOP_PENDING, wait_hint=10000)
            server = state.get("server")
            if server is not None:
                server.stop.set()
        return 0

    def tidy() -> None:
        """The setup an update downloaded: only administrators can delete it, and the window has no such rights."""
        from phonyscreen import install as install_mod

        while not install_mod.remove_setup_dir(install_mod.SETUP_KEPT):
            time.sleep(30.0)

    def main(_argc: int, _argv: Any) -> None:
        state["handle"] = w.RegisterServiceCtrlHandlerExW(SERVICE_NAME, state["handler"], None)
        report(SERVICE_RUNNING, accept=0x1 | 0x4)  # STOP | SHUTDOWN
        try:
            from phonyscreen.instances import KillOnCloseJob

            threading.Thread(target=tidy, name="tidy", daemon=True).start()
            server = state["server"] = PipeServer(command, job=KillOnCloseJob(), wait_command=wait_command)
            server.serve()
        except Exception:  # noqa: BLE001
            logger.exception("the tunnel service failed")
        report(SERVICE_STOPPED)

    state["handler"] = w.HANDLER_EX(handler)  # kept referenced for as long as the dispatcher runs
    state["main"] = w.SERVICE_MAIN(main)
    table = (w.TABLE * 2)()
    table[0].lpServiceName = SERVICE_NAME
    table[0].lpServiceProc = state["main"]
    if not w.StartServiceCtrlDispatcherW(table):
        err = ctypes.get_last_error()
        if err == 1063:  # ERROR_FAILED_SERVICE_CONTROLLER_CONNECT: started by hand, not by Windows
            print("This is the PhonyScreen Tunnel service; Windows starts it when PhonyScreen needs it.")
            return 1
        raise ctypes.WinError(err)
    return 0


def main(argv: list[str], command: Callable[[list[str]], list[str]],
         wait_command: Optional[Callable[[], list[str]]] = None) -> int:
    """``PhonyScreen.exe tunnel-service [install | remove]``."""
    if argv[:1] == ["install"]:
        install()
        return 0
    if argv[:1] == ["remove"]:
        remove()
        return 0
    return run_as_service(command, wait_command)


__all__ = ["ServiceHelper", "TunnelServiceError", "helper_args", "install", "installed", "op_for", "remove",
           "run_as_service", "service_pid", "start_service", "stop", "PipeServer"]
