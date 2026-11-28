"""Parse Linux /proc/net/{tcp,tcp6,udp,udp6} socket tables.

The kernel prints addresses as little-endian hex words.  Everything here is
read-only; callers can point ``proc_root`` at a fixture directory in tests.
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

# Kernel socket states (include/net/tcp_states.h); 0D is used by newer kernels.
STATE_NAMES = {
    "01": "ESTABLISHED",
    "02": "SYN_SENT",
    "03": "SYN_RECV",
    "04": "FIN_WAIT1",
    "05": "FIN_WAIT2",
    "06": "TIME_WAIT",
    "07": "CLOSE",
    "08": "CLOSE_WAIT",
    "09": "LAST_ACK",
    "0A": "LISTEN",
    "0B": "CLOSING",
    "0C": "NEW_SYN_RECV",
    "0D": "NEW_SYN_RECV",
}

# UDP has no listen state; an unconnected bound socket is reported as 07.
UDP_BOUND_STATE = "UNCONN"

PROTO_FILES = (
    ("tcp", "tcp"),
    ("tcp6", "tcp"),
    ("udp", "udp"),
    ("udp6", "udp"),
)


class ProcNetError(Exception):
    """Raised when the socket table cannot be read."""


@dataclass(frozen=True)
class RawSocket:
    proto: str
    address: str
    port: int
    state: str
    inode: Optional[int]
    uid: Optional[int]


def decode_ipv4(hex8: str) -> str:
    if len(hex8) != 8:
        raise ValueError("IPv4 address must be 8 hex characters")
    raw = bytes.fromhex(hex8)
    return str(ipaddress.IPv4Address(raw[::-1]))


def decode_ipv6(hex32: str) -> str:
    if len(hex32) != 32:
        raise ValueError("IPv6 address must be 32 hex characters")
    raw = bytes.fromhex(hex32)
    words = [raw[i : i + 4][::-1] for i in range(0, 16, 4)]
    addr = ipaddress.IPv6Address(b"".join(words))
    mapped = addr.ipv4_mapped
    if mapped is not None:
        return str(mapped)
    return str(addr)


def _decode_address(hex_part: str) -> str:
    if len(hex_part) == 8:
        return decode_ipv4(hex_part)
    return decode_ipv6(hex_part)


def parse_line(line: str, proto: str) -> Optional[RawSocket]:
    """Parse one body line, returning ``None`` for headers or corrupt lines."""
    fields = line.split()
    if len(fields) < 10:
        return None
    if fields[0] in ("sl", "local_address"):
        return None
    local = fields[1]
    if ":" not in local:
        return None
    addr_hex, port_hex = local.rsplit(":", 1)
    try:
        address = _decode_address(addr_hex.upper())
        port = int(port_hex, 16)
        state = fields[3].upper()
        uid = int(fields[7])
        inode = int(fields[9])
    except (ValueError, IndexError):
        return None
    if not 0 <= port <= 65535:
        return None
    if state not in STATE_NAMES:
        return None
    display_state = STATE_NAMES[state]
    if proto == "udp" and state == "07":
        # ss(8) calls unconnected UDP sockets UNCONN; "CLOSE" would be misleading.
        display_state = UDP_BOUND_STATE
    return RawSocket(
        proto=proto,
        address=address,
        port=port,
        state=display_state,
        inode=inode or None,
        uid=uid,
    )


def read_table(path: str, proto: str) -> List[RawSocket]:
    sockets: List[RawSocket] = []
    try:
        with open(path, "r", encoding="ascii", errors="replace") as handle:
            next(handle, None)  # header
            for line in handle:
                parsed = parse_line(line, proto)
                if parsed is not None:
                    sockets.append(parsed)
    except FileNotFoundError:
        # IPv6 tables are absent when the kernel module is not loaded.
        return []
    except OSError as exc:
        raise ProcNetError("cannot read %s: %s" % (path, exc)) from exc
    return sockets


def read_sockets(proc_root: str = "/proc") -> List[RawSocket]:
    net_dir = os.path.join(proc_root, "net")
    if not os.path.isdir(net_dir):
        raise ProcNetError("no /proc/net directory under %s" % proc_root)
    result: List[RawSocket] = []
    for filename, proto in PROTO_FILES:
        result.extend(read_table(os.path.join(net_dir, filename), proto))
    return result


def is_listening(socket: RawSocket) -> bool:
    if socket.proto == "udp":
        return socket.state == UDP_BOUND_STATE
    return socket.state == "LISTEN"


def listening(sockets: Iterable[RawSocket]) -> List[RawSocket]:
    return [socket for socket in sockets if is_listening(socket)]
