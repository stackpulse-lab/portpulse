"""Snapshot model: merge /proc/net socket tables with process attribution."""
from __future__ import annotations

import socket
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import procnet
from .processes import Attribution, attribute

WILDCARD_ADDRESSES = ("0.0.0.0", "::")


@dataclass(frozen=True)
class PortEntry:
    proto: str
    address: str
    port: int
    state: str
    inode: Optional[int]
    pid: Optional[int]
    process: Optional[str]
    user: Optional[str]
    cmdline: str = ""

    @property
    def key(self) -> Tuple[str, str, int]:
        return (self.proto, self.address, self.port)

    def to_dict(self) -> Dict[str, object]:
        return {
            "proto": self.proto,
            "address": self.address,
            "port": self.port,
            "state": self.state,
            "pid": self.pid,
            "process": self.process or "-",
            "user": self.user or "-",
            "cmdline": self.cmdline,
        }


@dataclass(frozen=True)
class Conflict:
    proto: str
    port: int
    kind: str  # "duplicate" | "overlap"
    owners: Tuple[PortEntry, ...]

    def to_dict(self) -> Dict[str, object]:
        return {
            "proto": self.proto,
            "port": self.port,
            "kind": self.kind,
            "owners": [entry.to_dict() for entry in self.owners],
        }

    def describe(self) -> str:
        who = ", ".join(
            "%s pid=%s" % (entry.address, entry.pid if entry.pid else "?")
            for entry in self.owners
        )
        return "%s/%d %s: %s" % (self.proto, self.port, self.kind, who)


@dataclass
class Snapshot:
    host: str
    taken_at: str
    entries: List[PortEntry]
    pids_scanned: int = 0
    pids_unreadable: int = 0
    conflicts: List[Conflict] = field(default_factory=list)

    @property
    def unattributed(self) -> int:
        return sum(1 for entry in self.entries if not entry.pid)

    def to_dict(self) -> Dict[str, object]:
        return {
            "ok": True,
            "host": self.host,
            "taken_at": self.taken_at,
            "count": len(self.entries),
            "unattributed": self.unattributed,
            "pids_scanned": self.pids_scanned,
            "pids_unreadable": self.pids_unreadable,
            "conflicts": [conflict.to_dict() for conflict in self.conflicts],
            "sockets": [entry.to_dict() for entry in self.entries],
        }


def detect_conflicts(entries: Sequence[PortEntry]) -> List[Conflict]:
    """Find sockets that fight over the same (proto, port).

    Exact duplicate addresses always conflict; a wildcard address conflicts
    with any more specific address on the same port because binding both is
    order-dependent and usually hides the specific listener.
    """
    grouped: Dict[Tuple[str, int], List[PortEntry]] = {}
    for entry in entries:
        grouped.setdefault((entry.proto, entry.port), []).append(entry)

    conflicts: List[Conflict] = []
    for (proto, port), group in sorted(grouped.items(), key=lambda item: (item[0][0], item[0][1])):
        if len(group) < 2:
            continue
        seen: Dict[str, PortEntry] = {}
        for entry in group:
            other = seen.get(entry.address)
            if other is not None and other.inode != entry.inode:
                conflicts.append(
                    Conflict(proto=proto, port=port, kind="duplicate", owners=(other, entry))
                )
            seen.setdefault(entry.address, entry)
        wildcards = [entry for entry in group if entry.address in WILDCARD_ADDRESSES]
        if wildcards:
            specific = [entry for entry in group if entry.address not in WILDCARD_ADDRESSES]
            for wildcard in wildcards:
                for entry in specific:
                    conflicts.append(
                        Conflict(proto=proto, port=port, kind="overlap", owners=(wildcard, entry))
                    )
    conflicts.sort(key=lambda conflict: (conflict.proto, conflict.port, conflict.kind))
    return conflicts


def build_snapshot(
    proc_root: str = "/proc",
    include_all: bool = False,
    hostname: Optional[str] = None,
) -> Snapshot:
    raw = procnet.read_sockets(proc_root)
    if not include_all:
        raw = procnet.listening(raw)
    attribution: Attribution = attribute(raw, proc_root=proc_root)
    entries: List[PortEntry] = []
    for item in raw:
        owner = attribution.owners.get(item.inode) if item.inode else None
        entries.append(
            PortEntry(
                proto=item.proto,
                address=item.address,
                port=item.port,
                state=item.state,
                inode=item.inode,
                pid=owner.pid if owner else None,
                process=owner.name if owner else None,
                user=owner.user if owner else None,
                cmdline=owner.cmdline if owner else "",
            )
        )
    entries.sort(key=lambda entry: (entry.port, entry.proto, entry.address))
    return Snapshot(
        host=hostname or _hostname(),
        taken_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        entries=entries,
        pids_scanned=attribution.pids_scanned,
        pids_unreadable=attribution.pids_unreadable,
        conflicts=detect_conflicts(entries),
    )


def _hostname() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return "unknown"


def filter_entries(
    entries: Iterable[PortEntry],
    proto: Optional[str] = None,
    ports: Optional[Sequence[int]] = None,
    process: Optional[str] = None,
) -> List[PortEntry]:
    selected = list(entries)
    if proto:
        selected = [entry for entry in selected if entry.proto == proto]
    if ports:
        wanted = set(ports)
        selected = [entry for entry in selected if entry.port in wanted]
    if process:
        needle = process.lower()
        selected = [
            entry
            for entry in selected
            if needle in (entry.process or "").lower() or needle in entry.cmdline.lower()
        ]
    return selected
