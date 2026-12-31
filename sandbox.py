"""Seccomp filter for submitted programs (Linux x86_64 and aarch64): no network, no signalling or tracing other processes."""
import ctypes
import errno
import os
import platform
import sys

_ARCHES = {
    "x86_64": (0xC000003E, (41, 101, 62, 200, 129, 297, 310, 311, 424, 425, 438), 234),
    "aarch64": (0xC00000B7, (198, 117, 129, 130, 138, 240, 270, 271, 424, 425, 438), 131),
}
_ARCH = _ARCHES.get(platform.machine())
SUPPORTED = sys.platform.startswith("linux") and _ARCH is not None
_X32_BIT = 0x40000000
_LOAD, _JEQ, _JGE, _RET = 0x20, 0x15, 0x35, 0x06
_ALLOW, _DENY = 0x7FFF0000, 0x00050000 | errno.EPERM


class _Insn(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint32)]


class _Prog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_Insn))]


_libc = ctypes.CDLL(None, use_errno=True) if SUPPORTED else None


def apply() -> None:
    """Call in the child between fork and exec. Raises if the filter cannot be installed."""
    audit_arch, blocked, tgkill = _ARCH
    insns = [
        (_LOAD, 0, 0, 4),
        (_JEQ, 1, 0, audit_arch),
        (_RET, 0, 0, _DENY),
        (_LOAD, 0, 0, 0),
        (_JGE, 0, 1, _X32_BIT),
        (_RET, 0, 0, _DENY),
    ]
    for nr in blocked:
        insns += [(_JEQ, 0, 1, nr), (_RET, 0, 0, _DENY)]
    insns += [
        (_JEQ, 0, 3, tgkill),
        (_LOAD, 0, 0, 16),
        (_JEQ, 1, 0, os.getpid()),
        (_RET, 0, 0, _DENY),
        (_RET, 0, 0, _ALLOW),
    ]
    array = (_Insn * len(insns))(*[_Insn(*i) for i in insns])
    prog = _Prog(len(insns), array)
    if _libc.prctl(38, 1, 0, 0, 0) != 0 or _libc.prctl(22, 2, ctypes.byref(prog), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "could not install the seccomp filter")
