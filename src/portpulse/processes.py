"""Attribute socket inodes to PIDs through /proc/<pid>/fd.

Attribution is best effort: as an unprivileged user the kernel hides other
users' file descriptors, so some sockets end up with no PID.  Callers must be
able to tell "not attributed" apart from "attributed to nothing".
"""
from __future__ import annotations

import os
import pwd
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Set


@dataclass(frozen=True)
class ProcessOwner:
    pid: int
    name: str
    cmdline: str
    user: Optional[str]


@dataclass
class Attribution:
    owners: Dict[int, ProcessOwner]
    pids_scanned: int
    pids_unreadable: int
    truncated_cmdline: bool = False


def _read_text(path: str, limit: int = 4096) -> Optional[str]:
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit)
    except (OSError, PermissionError):
        return None
    return data.decode("utf-8", "replace")


def _uid_of(proc_root: str, pid: int) -> Optional[int]:
    status = _read_text(os.path.join(proc_root, str(pid), "status"))
    if not status:
        return None
    for line in status.splitlines():
        if line.startswith("Uid:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return int(parts[1])
                except ValueError:
                    return None
    return None


def _user_name(uid: Optional[int]) -> Optional[str]:
    if uid is None:
        return None
    try:
        return pwd.getpwuid(uid).pw_name
    except (KeyError, OverflowError):
        return str(uid)


def _process_owner(proc_root: str, pid: int) -> ProcessOwner:
    name = (_read_text(os.path.join(proc_root, str(pid), "comm")) or "").strip()
    raw_cmdline = _read_text(os.path.join(proc_root, str(pid), "cmdline")) or ""
    args = [part for part in raw_cmdline.split("\x00") if part]
    cmdline = " ".join(args[:3])
    uid = _uid_of(proc_root, pid)
    return ProcessOwner(
        pid=pid,
        name=name or "?",
        cmdline=cmdline[:160],
        user=_user_name(uid),
    )


def _iter_pids(proc_root: str) -> Iterable[int]:
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return
    for entry in entries:
        if entry.isdigit():
            yield int(entry)


def attribute(sockets: Iterable[object], proc_root: str = "/proc") -> Attribution:
    """Map socket inodes to processes.  Accepts objects exposing ``inode``."""
    wanted: Set[int] = {s.inode for s in sockets if getattr(s, "inode", None)}
    owners: Dict[int, ProcessOwner] = {}
    scanned = 0
    unreadable = 0
    if not wanted:
        return Attribution(owners=owners, pids_scanned=0, pids_unreadable=0)

    for pid in _iter_pids(proc_root):
        scanned += 1
        fd_dir = os.path.join(proc_root, str(pid), "fd")
        try:
            fds = os.listdir(fd_dir)
        except PermissionError:
            unreadable += 1
            continue
        except OSError:
            continue
        found = False
        for fd in fds:
            link = os.path.join(fd_dir, fd)
            try:
                target = os.readlink(link)
            except OSError:
                continue
            if not target.startswith("socket:["):
                continue
            try:
                inode = int(target[8:-1])
            except ValueError:
                continue
            if inode in wanted:
                owners.setdefault(inode, _process_owner(proc_root, pid))
                found = True
        if found:
            continue
    return Attribution(owners=owners, pids_scanned=scanned, pids_unreadable=unreadable)
