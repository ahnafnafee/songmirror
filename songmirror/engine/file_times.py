"""Set file times only through an already verified open file.

POSIX platforms with ``futimens`` use ``os.utime(fd)``. Native Windows exposes
neither descriptor-based nor no-follow ``os.utime``, so it uses ``SetFileTime``
on the handle behind the same descriptor. There is no path-based fallback.
"""

import os
import stat

_WINDOWS = os.name == "nt"
# 100-nanosecond intervals between 1601-01-01 and 1970-01-01 (UTC).
_FILETIME_EPOCH = 116_444_736_000_000_000
_FILETIME_MAX = 0x7FFF_FFFF_FFFF_FFFF


class TimestampUnavailable(OSError):
    """The platform cannot set times through an open file."""


def _descriptor_utime():
    return os.utime in os.supports_fd


def supported():
    return _descriptor_utime() or _WINDOWS


def representable(stamp_ns):
    """Return the time the file system will actually store for ``stamp_ns``."""
    if not _descriptor_utime() and _WINDOWS:
        return stamp_ns - stamp_ns % 100
    return stamp_ns


def _filetime(stamp_ns):
    ticks = stamp_ns // 100 + _FILETIME_EPOCH
    if not 0 < ticks <= _FILETIME_MAX:
        raise ValueError("Timestamp is outside the Windows file time range")
    return ticks


def _windows_set_times(handle, atime_ns, mtime_ns):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.SetFileTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                   ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME)]
    kernel.SetFileTime.restype = wintypes.BOOL

    def pack(stamp):
        ticks = _filetime(stamp)
        return wintypes.FILETIME(ticks & 0xFFFF_FFFF, ticks >> 32)

    access, write = pack(atime_ns), pack(mtime_ns)
    # A null creation time leaves it unchanged.
    if not kernel.SetFileTime(handle, None, ctypes.byref(access), ctypes.byref(write)):
        raise ctypes.WinError(ctypes.get_last_error())


def _os_handle(fd):
    import msvcrt

    return msvcrt.get_osfhandle(fd)


def set_times(fd, atime_ns, mtime_ns):
    """Set access and modification times on the file open as ``fd``."""
    if _descriptor_utime():
        os.utime(fd, ns=(atime_ns, mtime_ns))
    elif _WINDOWS:
        _windows_set_times(_os_handle(fd), atime_ns, mtime_ns)
    else:
        raise TimestampUnavailable("Descriptor timestamps are unavailable on this platform")


def _windows_open_attributes(path):
    """Open attribute access only, without following a final reparse point."""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    read_attributes, write_attributes = 0x0080, 0x0100
    share_read_write = 0x1 | 0x2  # No delete sharing: the name cannot move while open.
    open_existing, open_reparse_point = 3, 0x0020_0000
    handle = kernel.CreateFileW(str(path), read_attributes | write_attributes, share_read_write, None,
                                open_existing, open_reparse_point, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def open_for_times(path):
    """Open an existing file for timestamp changes without data access.

    A final symlink or reparse point is never followed. The caller must verify
    the identity and type from ``os.fstat`` before ``set_times``, then close
    the returned descriptor.
    """
    if _descriptor_utime():
        if not hasattr(os, "O_NOFOLLOW"):
            raise TimestampUnavailable("No-follow open is unavailable on this platform")
        # Non-blocking only matters if a special file replaced the path.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    elif _WINDOWS:
        fd = _windows_open_attributes(path)
    else:
        raise TimestampUnavailable("Descriptor timestamps are unavailable on this platform")
    return fd


def is_plain_file(info):
    """Return whether ``os.fstat`` describes a regular, non-reparse file."""
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISREG(info.st_mode) and not reparse


def handle_ctime_ns(info):
    """Return an ``os.fstat`` result's ctime with the meaning path ``lstat`` gives it.

    POSIX reports the inode change time from both calls. Windows CPython 3.12+
    path ``lstat`` reports the creation time as its deprecated ``st_ctime``, while
    ``fstat`` reports the NTFS change time there and the creation time as
    ``st_birthtime``. Return ``None`` when that time is unavailable.
    """
    if _WINDOWS:
        return getattr(info, "st_birthtime_ns", None)
    return info.st_ctime_ns


def path_ctime_established(info):
    """Whether a path ``lstat`` result's ``st_ctime_ns`` has the meaning saved facts rely on.

    On Windows that is the creation time. If CPython reports the change time
    there instead, as its deprecation notice anticipates, callers must fail closed.
    """
    if not _WINDOWS:
        return True
    birth = getattr(info, "st_birthtime_ns", None)
    return birth is not None and info.st_ctime_ns == birth
