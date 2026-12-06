"""Own the Windows process tree for a single import, including native encoders."""

import ctypes
from ctypes import wintypes as win
import time


class BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", win.DWORD),
        ("min_memory", ctypes.c_size_t),
        ("max_memory", ctypes.c_size_t),
        ("process_limit", win.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", win.DWORD),
        ("scheduling", win.DWORD),
    ]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", BasicLimits),
        ("io_counters", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class Accounting(ctypes.Structure):
    _fields_ = [
        ("times", ctypes.c_int64 * 4),
        ("page_faults", win.DWORD),
        ("total_processes", win.DWORD),
        ("active_processes", win.DWORD),
        ("terminated_processes", win.DWORD),
    ]


kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def _api(name, result, *args):
    fn = getattr(kernel, name)
    fn.restype = result
    fn.argtypes = args
    return fn


_create = _api("CreateJobObjectW", win.HANDLE, ctypes.c_void_p, win.LPCWSTR)
_set = _api(
    "SetInformationJobObject",
    win.BOOL,
    win.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    win.DWORD,
)
_assign = _api("AssignProcessToJobObject", win.BOOL, win.HANDLE, win.HANDLE)
_stop = _api("TerminateJobObject", win.BOOL, win.HANDLE, win.UINT)
_query = _api(
    "QueryInformationJobObject",
    win.BOOL,
    win.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    win.DWORD,
    ctypes.POINTER(win.DWORD),
)
_close = _api("CloseHandle", win.BOOL, win.HANDLE)


def _checked(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


class WindowsJob:
    def __enter__(self):
        self.handle = _checked(_create(None, None))
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        try:
            _checked(_set(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        except OSError:
            _close(self.handle)
            raise
        return self

    def assign(self, process):
        _checked(_assign(self.handle, int(process._handle)))

    def stop(self):
        _checked(_stop(self.handle, 1))
        # Termination is asynchronous. Let descendants release open scratch
        # files before the caller removes the job's staging directories.
        accounting = Accounting()
        deadline = time.monotonic() + 10
        while True:
            _checked(
                _query(
                    self.handle,
                    1,
                    ctypes.byref(accounting),
                    ctypes.sizeof(accounting),
                    None,
                )
            )
            if not accounting.active_processes:
                return
            if time.monotonic() >= deadline:
                raise RuntimeError("Timed out waiting for import processes to stop.")
            time.sleep(0.02)

    def __exit__(self, *exc):
        _close(self.handle)
