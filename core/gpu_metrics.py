"""Read Windows GPU utilisation from the OS's GPU Engine counters."""
import ctypes
from ctypes import wintypes
import math
import re
import sys
from threading import Lock
import time


_PDH_MORE_DATA = 0x800007D2
_PDH_FMT_DOUBLE = 0x00000200
_VALID_DATA = {0, 1}
_ENGINE = re.compile(r"^pid_\d+_(luid_.+?_phys_\d+_eng_\d+)_engtype_", re.IGNORECASE)
_HANDLE = ctypes.c_void_p
_DWORD_PTR = ctypes.POINTER(wintypes.DWORD)


class _CounterValue(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("value", ctypes.c_double)]


class _CounterItem(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("counter", _CounterValue)]


class _GpuQuery:
    def __init__(self):
        self.api = ctypes.WinDLL("pdh")
        self.api.PdhOpenQueryW.argtypes = (
            wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(_HANDLE)
        )
        self.api.PdhAddEnglishCounterW.argtypes = (
            _HANDLE, wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(_HANDLE)
        )
        self.api.PdhCollectQueryData.argtypes = (_HANDLE,)
        self.api.PdhGetFormattedCounterArrayW.argtypes = (
            _HANDLE, wintypes.DWORD, _DWORD_PTR, _DWORD_PTR, ctypes.c_void_p
        )
        self.api.PdhCloseQuery.argtypes = (_HANDLE,)
        self.query, self.counter = _HANDLE(), _HANDLE()
        self._check(self.api.PdhOpenQueryW(None, 0, ctypes.byref(self.query)))
        try:
            self._check(self.api.PdhAddEnglishCounterW(
                self.query, r"\GPU Engine(*)\Utilization Percentage", 0,
                ctypes.byref(self.counter),
            ))
            self._check(self.api.PdhCollectQueryData(self.query))
        except OSError:
            self.close()
            raise

    @staticmethod
    def _check(status):
        if status:
            raise OSError(f"PDH error 0x{status & 0xffffffff:08x}")

    def close(self):
        if self.query:
            self.api.PdhCloseQuery(self.query)
            self.query = _HANDLE()

    def read(self):
        self._check(self.api.PdhCollectQueryData(self.query))
        size, count = wintypes.DWORD(), wintypes.DWORD()
        buffer = None
        # Process instances can change between sizing and reading the array.
        for _ in range(3):
            status = self.api.PdhGetFormattedCounterArrayW(
                self.counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buffer
            )
            if status == 0:
                if not count.value:
                    return -1.0
                items = ctypes.cast(buffer, ctypes.POINTER(_CounterItem))
                return _busiest_engine(
                    (items[i].name, items[i].counter.value)
                    for i in range(count.value)
                    if items[i].counter.status in _VALID_DATA
                )
            if status & 0xffffffff != _PDH_MORE_DATA or not size.value:
                self._check(status)
            buffer = ctypes.create_string_buffer(size.value)
        return -1.0


def _busiest_engine(samples):
    totals = {}
    for name, utilization in samples:
        engine = _ENGINE.match(name or "")
        if engine and math.isfinite(utilization) and utilization >= 0:
            key = engine.group(1).lower()
            totals[key] = totals.get(key, 0.0) + utilization
    # Sum processes on the same engine, then use the busiest engine. Adding
    # separate engines together would double-count overlapping GPU workloads.
    return min(100.0, max(totals.values())) if totals else -1.0


_lock = Lock()
_query = None
_next_sample = 0.0
_latest = -1.0


def windows_gpu_percent():
    """Return the busiest GPU engine percentage, or -1 if unsupported."""
    if sys.platform != "win32":
        return -1.0
    global _query, _next_sample, _latest
    with _lock:
        now = time.monotonic()
        if now < _next_sample:
            return _latest
        try:
            if _query is None:
                _query = _GpuQuery()
                time.sleep(.25)  # rate counters need two samples
            _latest = _query.read()
            _next_sample = time.monotonic() + .25
        except OSError:
            if _query is not None:
                _query.close()
                _query = None
            _latest = -1.0
            _next_sample = time.monotonic() + 15
        return _latest
