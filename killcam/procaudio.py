"""Per-app audio capture on Windows 10 2004+ / 11 (WASAPI process loopback).

Two uses:
  * INCLUDE mode on Discord's process tree  -> the "Voice chat" track (only your friends' voices)
  * EXCLUDE mode on Discord (or on Killcam)  -> the "Game" track without voice chat

Pure ctypes COM, no extra packages. Every failure raises, so the recorder can fall back to normal
speaker loopback.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes, POINTER, byref, c_void_p, c_uint32, c_uint64, c_int, c_long, Structure, Union

import numpy as np

INCLUDE, EXCLUDE = 0, 1
SR = 48000


class GUID(Structure):
    _fields_ = [("Data1", c_uint32), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, s: str):
        import uuid
        u = uuid.UUID(s)
        super().__init__(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


IID_IUnknown = GUID("00000000-0000-0000-C000-000000000046")
IID_IAgileObject = GUID("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90")
IID_Handler = GUID("41D949AB-9862-444A-80F6-C261334DA5EB")     # IActivateAudioInterfaceCompletionHandler
IID_IAudioClient = GUID("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
IID_IAudioCaptureClient = GUID("C8ADBD64-E71E-48a0-A4DE-185C395CD317")


class WAVEFORMATEX(Structure):
    _fields_ = [("wFormatTag", ctypes.c_ushort), ("nChannels", ctypes.c_ushort), ("nSamplesPerSec", c_uint32),
                ("nAvgBytesPerSec", c_uint32), ("nBlockAlign", ctypes.c_ushort), ("wBitsPerSample", ctypes.c_ushort),
                ("cbSize", ctypes.c_ushort)]


class LOOPBACK_PARAMS(Structure):
    _fields_ = [("TargetProcessId", c_uint32), ("ProcessLoopbackMode", c_int)]


class ACTIVATION_PARAMS(Structure):
    _fields_ = [("ActivationType", c_int), ("Loopback", LOOPBACK_PARAMS)]


class BLOB(Structure):
    _fields_ = [("cbSize", c_uint32), ("pBlobData", c_void_p)]


class _PVU(Union):
    _fields_ = [("blob", BLOB), ("pad", ctypes.c_byte * 16)]


class PROPVARIANT(Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("u", _PVU)]


def _vcall(obj, index, restype, *args, argtypes=()):
    """Call method #index of a COM interface pointer."""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])
    return fn(obj, *args)


def _check(hr, what):
    hr = hr & 0xFFFFFFFF
    if hr >= 0x80000000:
        raise OSError(f"{what} failed (0x{hr:08X})")


class _Handler:
    """Minimal agile COM object implementing IActivateAudioInterfaceCompletionHandler."""

    def __init__(self):
        self.done = threading.Event()
        self.op = None
        QI = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(GUID), POINTER(c_void_p))
        AR = ctypes.WINFUNCTYPE(c_uint32, c_void_p)
        AC = ctypes.WINFUNCTYPE(c_long, c_void_p, c_void_p)

        def qi(this, riid, ppv):
            r = riid.contents
            for g in (IID_IUnknown, IID_IAgileObject, IID_Handler):
                if bytes(r) == bytes(g):
                    ppv[0] = this
                    return 0
            ppv[0] = None
            return 0x80004002 - (1 << 32)              # E_NOINTERFACE

        def addref(this):
            return 1

        def completed(this, op):
            self.op = op
            self.done.set()
            return 0
        self._fns = (QI(qi), AR(addref), AR(addref), AC(completed))
        self._vtbl = (c_void_p * 4)(*[ctypes.cast(f, c_void_p) for f in self._fns])
        self._obj = (c_void_p * 1)(ctypes.addressof(self._vtbl))

    @property
    def ptr(self):
        return ctypes.addressof(self._obj)


def find_pids(names: list[str]) -> list[int]:
    """Root process ids of the given apps (e.g. the main Discord.exe, not its helpers)."""
    import psutil
    want = {n.strip().lower() for n in names if n.strip()}
    procs = {}
    for p in psutil.process_iter(["pid", "ppid", "name"]):
        n = (p.info["name"] or "").lower()
        if n in want:
            procs[p.info["pid"]] = p.info["ppid"]
    return [pid for pid, ppid in procs.items() if ppid not in procs]


class ProcessLoopback(threading.Thread):
    """Captures one process tree (INCLUDE) or everything except it (EXCLUDE) into an AudioTrack."""

    def __init__(self, track, pid: int, mode: int):
        super().__init__(daemon=True)
        self.track, self.pid, self.mode = track, int(pid), mode
        self.stop_ev = threading.Event()
        self.started_ok = threading.Event()
        self.error = ""
        track.sr = SR

    def run(self):
        ole = ctypes.windll.ole32
        ole.CoInitializeEx(None, 0)                    # MTA
        client = cap = None
        try:
            params = ACTIVATION_PARAMS(1, LOOPBACK_PARAMS(self.pid, self.mode))
            pv = PROPVARIANT(); pv.vt = 65                 # VT_BLOB
            pv.u.blob.cbSize = ctypes.sizeof(params)
            pv.u.blob.pBlobData = ctypes.cast(byref(params), c_void_p)
            h = _Handler()
            op = c_void_p()
            act = ctypes.windll.mmdevapi.ActivateAudioInterfaceAsync
            act.argtypes = [wintypes.LPCWSTR, POINTER(GUID), POINTER(PROPVARIANT), c_void_p, POINTER(c_void_p)]
            act.restype = c_long
            _check(act("VAD\\Process_Loopback", byref(IID_IAudioClient), byref(pv), h.ptr, byref(op)),
                   "ActivateAudioInterfaceAsync")
            if not h.done.wait(5):
                raise OSError("Audio activation timed out")
            hr_act, unk = c_long(), c_void_p()
            _check(_vcall(op, 3, c_long, byref(hr_act), byref(unk), argtypes=(POINTER(c_long), POINTER(c_void_p))),
                   "GetActivateResult")
            _check(hr_act.value, "Process loopback activation")
            client = unk
            fmt = WAVEFORMATEX(1, 2, SR, SR * 4, 4, 16, 0)
            flags = 0x00020000 | 0x80000000 | 0x08000000   # LOOPBACK | AUTOCONVERTPCM | SRC_DEFAULT_QUALITY
            _check(_vcall(client, 3, c_long, 0, flags, c_uint64(2_000_000), c_uint64(0), byref(fmt), None,
                          argtypes=(c_int, c_uint32, c_uint64, c_uint64, POINTER(WAVEFORMATEX), c_void_p)),
                   "IAudioClient.Initialize")
            cap = c_void_p()
            _check(_vcall(client, 14, c_long, byref(IID_IAudioCaptureClient), byref(cap),
                          argtypes=(POINTER(GUID), POINTER(c_void_p))), "GetService")
            _check(_vcall(client, 10, c_long), "IAudioClient.Start")
            self.started_ok.set()
            data, frames, fl = c_void_p(), c_uint32(), c_uint32()
            dp, qp = c_uint64(), c_uint64()
            nxt = c_uint32()
            while not self.stop_ev.is_set():
                time.sleep(0.01)
                while True:
                    _check(_vcall(cap, 5, c_long, byref(nxt), argtypes=(POINTER(c_uint32),)), "GetNextPacketSize")
                    if nxt.value == 0:
                        break
                    _check(_vcall(cap, 3, c_long, byref(data), byref(frames), byref(fl), byref(dp), byref(qp),
                                  argtypes=(POINTER(c_void_p), POINTER(c_uint32), POINTER(c_uint32),
                                            POINTER(c_uint64), POINTER(c_uint64))), "GetBuffer")
                    n = frames.value
                    if n:
                        if fl.value & 2 or not data.value:        # AUDCLNT_BUFFERFLAGS_SILENT
                            block = np.zeros((n, 2), np.int16)
                        else:
                            block = np.ctypeslib.as_array(ctypes.cast(data, POINTER(ctypes.c_int16)),
                                                          shape=(n * 2,)).reshape(n, 2).copy()
                        self.track.push(block)
                    _vcall(cap, 4, c_long, n, argtypes=(c_uint32,))
            _vcall(client, 11, c_long)                     # Stop
        except Exception as e:
            self.error = str(e)
        finally:
            for o in (cap, client):
                if o:
                    try:
                        _vcall(o, 2, c_uint32)             # Release
                    except Exception:
                        pass
            self.started_ok.set()
            ole.CoUninitialize()

    def wait_ready(self, timeout=6.0) -> bool:
        self.started_ok.wait(timeout)
        return not self.error and self.is_alive()

    def stop(self):
        self.stop_ev.set()
        self.join(2)


def supported() -> bool:
    if os.name != "nt":
        return False
    v = __import__("sys").getwindowsversion()
    return (v.major, v.build) >= (10, 19041)
