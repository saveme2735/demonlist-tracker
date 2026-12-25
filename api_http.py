"""Use the WinHTTP downloader when built. Keep source-only Python downloads usable."""

import ctypes as ct
import http.client
import time
import weakref
from email.utils import parsedate_to_datetime
from pathlib import Path


class Response(ct.Structure):
    _fields_ = [
        ("status", ct.c_uint32),
        ("retry", ct.c_wchar * 64),
        ("reset", ct.c_wchar * 64),
        ("remaining", ct.c_wchar * 64),
        ("data", ct.c_void_p),
        ("size", ct.c_size_t),
    ]

    def getheader(self, name, default=None):
        return {"Retry-After": self.retry, "RateLimit-Reset": self.reset,
                "RateLimit-Remaining": self.remaining}.get(name) or default

    def read(self):
        return self.body


def load_native():
    path = Path(__file__).resolve().parent / "build" / "demonlist-http.dll"
    if not path.is_file():
        return None
    lib = ct.CDLL(str(path))
    lib.open_client.argtypes = [ct.c_wchar_p, ct.c_int, ct.POINTER(ct.c_void_p)]
    lib.open_client.restype = ct.c_uint32
    lib.close_client.argtypes = [ct.c_void_p]
    lib.close_client.restype = None
    lib.get_json.argtypes = [ct.c_void_p, ct.c_wchar_p, ct.POINTER(Response)]
    lib.get_json.restype = ct.c_uint32
    return lib


native = load_native()


class WinHTTP:
    def __init__(self, host, timeout):
        self.host = host
        self.timeout = timeout * 1000
        self.handle = ct.c_void_p()
        self.release = None

    def close(self):
        if self.release:
            self.release()
            self.release = None

    def get(self, path):
        if not self.release:
            error = native.open_client(self.host, self.timeout, ct.byref(self.handle))
            if error:
                raise ct.WinError(error)
            self.release = weakref.finalize(self, native.close_client, self.handle)
        result = Response()
        error = native.get_json(self.handle, path, ct.byref(result))
        if error:
            raise ct.WinError(error)
        result.body = ct.string_at(result.data, result.size)
        result.data = None
        return result


def connect(host, timeout):
    if native:
        return WinHTTP(host, timeout)
    return http.client.HTTPSConnection(host, timeout=timeout)


def fetch(conn, path, headers):
    if isinstance(conn, WinHTTP):
        return conn.get(path)
    conn.request("GET", path, headers=headers)
    return conn.getresponse()


def retry_after(value, default):
    if not value:
        return default
    if value.isdigit():
        return int(value) + 1
    try:
        return max(1, parsedate_to_datetime(value).timestamp() - time.time() + 1)
    except (TypeError, ValueError, OverflowError):
        return default
