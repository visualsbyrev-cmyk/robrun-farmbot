"""Which Claude is calling.

Every Claude Code session is its own process (claude.exe, or node.exe for npm installs). Its MCP
connection comes from that process; a helper script it runs from its shell (python wp.py ...) is a
child of it. So: map the HTTP client's TCP port to the process that owns the connection, then walk
up the parent chain to the nearest Claude process. That process is the caller's identity, and it
survives MCP reconnects and per-call scripts.

Pure ctypes (no psutil). Safe to call from any thread.
"""
from __future__ import annotations

import ctypes
import socket
import threading
import time
from ctypes import wintypes

AGENT_EXES = {"claude.exe", "node.exe", "bun.exe"}

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_iphlp = ctypes.WinDLL("iphlpapi")

_lock = threading.Lock()
_port_cache: dict[tuple[int, int], tuple[int, float]] = {}   # (client port, server port) -> (pid, t)
_PORT_TTL = 20.0


# ------------------------------------------------------------------ TCP table
class _ROW(ctypes.Structure):
    _fields_ = [("state", wintypes.DWORD), ("laddr", wintypes.DWORD), ("lport", wintypes.DWORD),
                ("raddr", wintypes.DWORD), ("rport", wintypes.DWORD), ("pid", wintypes.DWORD)]


def _tcp_rows() -> list[tuple[int, int, int]]:
    """(local port, remote port, owning pid) for every IPv4 TCP connection."""
    size = wintypes.DWORD(0)
    fn = _iphlp.GetExtendedTcpTable
    fn(None, ctypes.byref(size), False, socket.AF_INET, 5, 0)  # TCP_TABLE_OWNER_PID_ALL
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(ctypes.sizeof(buf))
        if fn(buf, ctypes.byref(size), False, socket.AF_INET, 5, 0) == 0:
            n = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
            rows = ctypes.cast(ctypes.addressof(buf) + 4, ctypes.POINTER(_ROW * n)).contents
            return [(socket.ntohs(r.lport & 0xFFFF), socket.ntohs(r.rport & 0xFFFF), r.pid) for r in rows]
    return []


def client_pid(client_port: int, server_port: int) -> int:
    """The process on the client end of a localhost connection to us, 0 if unknown."""
    key = (client_port, server_port)
    now = time.time()
    with _lock:
        hit = _port_cache.get(key)
        if hit and now - hit[1] < _PORT_TTL:
            return hit[0]
    pid = 0
    try:
        for lport, rport, owner in _tcp_rows():
            if lport == client_port and rport == server_port:
                pid = owner
                break
    except Exception:
        pid = 0
    with _lock:
        if len(_port_cache) > 512:
            _port_cache.clear()
        _port_cache[key] = (pid, now)
    return pid


# --------------------------------------------------------------- process table
class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
_k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]


def processes() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, exe name lowercased)."""
    out: dict[int, tuple[int, str]] = {}
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return out
    try:
        pe = _PE32()
        pe.dwSize = ctypes.sizeof(_PE32)
        ok = _k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            out[pe.th32ProcessID] = (pe.th32ParentProcessID, pe.szExeFile.lower())
            ok = _k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        _k32.CloseHandle(snap)
    return out


def start_time(pid: int) -> int:
    """Process creation time (FILETIME ticks), 0 if the process is gone. Guards against pid reuse."""
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0
    try:
        c, e, k, u = (wintypes.FILETIME() for _ in range(4))
        if not _k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return 0
        return (c.dwHighDateTime << 32) | c.dwLowDateTime
    finally:
        _k32.CloseHandle(h)


def alive(pid: int, started: int) -> bool:
    h = _k32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED
    if not h:
        return False
    try:
        if _k32.WaitForSingleObject(h, 0) != 0x102:  # not WAIT_TIMEOUT -> exited
            return False
    finally:
        _k32.CloseHandle(h)
    return not started or start_time(pid) == started


_agent_cache: dict[int, tuple[tuple[int, int, str] | None, float]] = {}
_AGENT_TTL = 60.0


def agent_of(pid: int) -> tuple[int, int, str] | None:
    """Nearest Claude process at or above `pid`: (pid, start time, exe), or None. Cached a minute."""
    if not pid:
        return None
    now = time.time()
    with _lock:
        hit = _agent_cache.get(pid)
        if hit and now - hit[1] < _AGENT_TTL:
            return hit[0]
    res = _walk(pid)
    with _lock:
        if len(_agent_cache) > 512:
            _agent_cache.clear()
        _agent_cache[pid] = (res, now)
    return res


def _walk(pid: int) -> tuple[int, int, str] | None:
    table = processes()
    seen = set()
    cur = pid
    for _ in range(16):
        if not cur or cur in seen or cur not in table:
            break
        seen.add(cur)
        parent, exe = table[cur]
        if exe in AGENT_EXES:
            return cur, start_time(cur), exe
        cur = parent
    # The chain broke: shells that `exec` a command (Git Bash `timeout ...`) exit and orphan it.
    # Claude Code puts CLAUDE_PID in every shell it runs, and children inherit it.
    try:
        cp = int(env_var(pid, "CLAUDE_PID") or 0)
    except ValueError:
        cp = 0
    if cp and cp in table and table[cp][1] in AGENT_EXES:
        return cp, start_time(cp), table[cp][1]
    return None


# ------------------------------------------------------------ process environment
class _PBI(ctypes.Structure):
    _fields_ = [("ExitStatus", ctypes.c_long), ("PebBaseAddress", ctypes.c_void_p),
                ("AffinityMask", ctypes.c_size_t), ("BasePriority", ctypes.c_long),
                ("UniqueProcessId", ctypes.c_size_t), ("InheritedFromUniqueProcessId", ctypes.c_size_t)]


_ntdll = ctypes.WinDLL("ntdll")
_k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t)]
_k32.IsWow64Process.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]


def env_var(pid: int, name: str) -> str | None:
    """Read one environment variable of another (64-bit, same-user) process, None if unavailable."""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return None
    h = _k32.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
    if not h:
        return None
    try:
        wow = wintypes.BOOL(False)
        if _k32.IsWow64Process(h, ctypes.byref(wow)) and wow.value:
            return None  # 32-bit process: different PEB layout

        def read(addr, n):
            buf = ctypes.create_string_buffer(n)
            got = ctypes.c_size_t(0)
            if not _k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)):
                return b""
            return buf.raw[:got.value]

        pbi = _PBI()
        if _ntdll.NtQueryInformationProcess(h, 0, ctypes.byref(pbi), ctypes.sizeof(pbi), None) != 0:
            return None
        params = int.from_bytes(read(pbi.PebBaseAddress + 0x20, 8) or b"\0" * 8, "little")
        if not params:
            return None
        env_addr = int.from_bytes(read(params + 0x80, 8) or b"\0" * 8, "little")
        size = int.from_bytes(read(params + 0x3F0, 8) or b"\0" * 8, "little")
        if not env_addr:
            return None
        if not 0 < size <= 1 << 20:
            size = 64 << 10
        raw = b""
        while not raw and size >= 4096:  # a block near the end of a page: retry smaller
            raw = read(env_addr, size)
            size //= 2
        text = raw.decode("utf-16-le", "ignore")
        key = name.lower() + "="
        for item in text.split("\0"):
            if item.lower().startswith(key):
                return item[len(key):]
        return None
    except Exception:
        return None
    finally:
        _k32.CloseHandle(h)
