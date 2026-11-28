"""Port baseline manifests and drift comparison.

A baseline records the listening sockets we expect on a host.  Comparing a
live snapshot against it answers three questions: what disappeared, what is
new, and what changed owner -- without touching the host.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .sockets import PortEntry

MANIFEST_VERSION = 1
UNKNOWN_OWNERS = ("", "-", "?", "None")


class BaselineError(Exception):
    """Raised for unreadable or malformed baseline files."""


@dataclass(frozen=True)
class Change:
    expected: Dict[str, object]
    current: Dict[str, object]
    fields: Tuple[str, ...]

    def to_dict(self) -> Dict[str, object]:
        return {
            "proto": self.current.get("proto"),
            "address": self.current.get("address"),
            "port": self.current.get("port"),
            "fields": list(self.fields),
            "before": {"process": self.expected.get("process"), "user": self.expected.get("user")},
            "after": {"process": self.current.get("process"), "user": self.current.get("user")},
        }


@dataclass
class DriftReport:
    missing: List[Dict[str, object]] = field(default_factory=list)
    unexpected: List[Dict[str, object]] = field(default_factory=list)
    changed: List[Change] = field(default_factory=list)
    conflicts: List[object] = field(default_factory=list)
    expected_count: int = 0
    current_count: int = 0

    @property
    def drifted(self) -> bool:
        return bool(self.missing or self.unexpected or self.changed or self.conflicts)

    def counts(self) -> Dict[str, int]:
        return {
            "expected": self.expected_count,
            "current": self.current_count,
            "missing": len(self.missing),
            "unexpected": len(self.unexpected),
            "changed": len(self.changed),
            "conflicts": len(self.conflicts),
        }

    def to_dict(self) -> Dict[str, object]:
        return {
            "ok": not self.drifted,
            "counts": self.counts(),
            "missing": self.missing,
            "unexpected": self.unexpected,
            "changed": [change.to_dict() for change in self.changed],
            "conflicts": [
                conflict.to_dict() if hasattr(conflict, "to_dict") else conflict
                for conflict in self.conflicts
            ],
        }


def build_manifest(entries: Sequence[PortEntry], host: str, generated_at: str) -> Dict[str, object]:
    ports = [
        {
            "proto": entry.proto,
            "address": entry.address,
            "port": entry.port,
            "process": entry.process or "-",
            "user": entry.user or "-",
        }
        for entry in entries
    ]
    ports.sort(key=lambda item: (item["port"], item["proto"], item["address"]))
    return {
        "version": MANIFEST_VERSION,
        "host": host,
        "generated_at": generated_at,
        "ports": ports,
    }


def write_manifest(
    path: str, entries: Sequence[PortEntry], host: str, generated_at: str
) -> Dict[str, object]:
    manifest = build_manifest(entries, host, generated_at)
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
    except OSError as exc:
        raise BaselineError("cannot write %s: %s" % (path, exc)) from exc
    return manifest


def load_manifest(path: str) -> Dict[str, object]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise BaselineError("baseline not found: %s" % path) from exc
    except (OSError, ValueError) as exc:
        raise BaselineError("cannot read %s: %s" % (path, exc)) from exc

    if not isinstance(data, dict):
        raise BaselineError("baseline root must be an object")
    version = data.get("version", MANIFEST_VERSION)
    if version != MANIFEST_VERSION:
        raise BaselineError("unsupported baseline version: %r" % (version,))
    ports = data.get("ports")
    if not isinstance(ports, list):
        raise BaselineError("baseline.ports must be a list")
    for index, item in enumerate(ports):
        if not isinstance(item, dict):
            raise BaselineError("baseline.ports[%d] must be an object" % index)
        for key in ("proto", "address", "port"):
            if key not in item:
                raise BaselineError("baseline.ports[%d] missing %r" % (index, key))
        if not isinstance(item["port"], int) or not 0 <= item["port"] <= 65535:
            raise BaselineError("baseline.ports[%d].port must be 0-65535" % index)
        if not isinstance(item["proto"], str) or not isinstance(item["address"], str):
            raise BaselineError("baseline.ports[%d] proto/address must be strings" % index)
    return data


def _normalise(entry: Dict[str, object]) -> Dict[str, object]:
    return {
        "proto": entry.get("proto"),
        "address": entry.get("address"),
        "port": entry.get("port"),
        "process": entry.get("process") or "-",
        "user": entry.get("user") or "-",
    }


def _key(entry: Dict[str, object]) -> Tuple[object, object, object]:
    return (entry.get("proto"), entry.get("address"), entry.get("port"))


def _index(entries: Iterable[Dict[str, object]]) -> Dict[Tuple[object, object, object], Dict[str, object]]:
    indexed: Dict[Tuple[object, object, object], Dict[str, object]] = {}
    for entry in entries:
        indexed.setdefault(_key(entry), _normalise(entry))
    return indexed


def _known_owner(value: object) -> bool:
    text = str(value if value is not None else "").strip()
    return text not in UNKNOWN_OWNERS


def compare(
    manifest: Dict[str, object],
    current: Sequence[PortEntry],
    conflicts: Optional[Sequence[object]] = None,
) -> DriftReport:
    expected_ports = _index(manifest.get("ports", []))  # type: ignore[arg-type]
    current_ports = _index(entry.to_dict() for entry in current)

    missing = [expected_ports[key] for key in expected_ports.keys() - current_ports.keys()]
    unexpected = [current_ports[key] for key in current_ports.keys() - expected_ports.keys()]

    changed = []
    for key in expected_ports.keys() & current_ports.keys():
        before = expected_ports[key]
        after = current_ports[key]
        fields = []
        for field_name in ("process", "user"):
            if (
                _known_owner(before.get(field_name))
                and _known_owner(after.get(field_name))
                and before.get(field_name) != after.get(field_name)
            ):
                fields.append(field_name)
        if fields:
            changed.append(Change(expected=before, current=after, fields=tuple(fields)))

    def order(item: Dict[str, object]) -> Tuple[int, str, str]:
        return (int(item.get("port", 0)), str(item.get("proto", "")), str(item.get("address", "")))

    return DriftReport(
        missing=sorted(missing, key=order),
        unexpected=sorted(unexpected, key=order),
        changed=sorted(changed, key=lambda change: order(change.current)),
        conflicts=list(conflicts or []),
        expected_count=len(manifest.get("ports", [])),  # type: ignore[arg-type]
        current_count=len(current),
    )
