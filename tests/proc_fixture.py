"""Shared fixtures: build a fake procfs tree for tests."""
from __future__ import annotations

import os
from typing import Iterable, List, Optional


def ipv4_hex(address: str) -> str:
    return "".join("%02X" % int(part) for part in reversed(address.split(".")))


def ipv6_hex(address: str) -> str:
    import ipaddress

    packed = ipaddress.IPv6Address(address).packed
    words = [packed[i : i + 4][::-1] for i in range(0, 16, 4)]
    return b"".join(words).hex().upper()


def socket_line(
    port: int,
    address_hex: str = "00000000",
    state: str = "0A",
    uid: int = 0,
    inode: int = 1000,
) -> str:
    return (
        "   0: %s:%04X 00000000:0000 %s 00000000:00000000 00:00000000 "
        "00000000 %5d        0 %d 1 0000000000000000 100 0 0 10 0"
        % (address_hex, port, state, uid, inode)
    )


HEADER = (
    "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when "
    "retrnsmt   uid  timeout inode\n"
)


def make_proc(
    root: str,
    tcp: Iterable[str] = (),
    tcp6: Iterable[str] = (),
    udp: Iterable[str] = (),
    udp6: Iterable[str] = (),
    processes: Optional[Iterable[dict]] = None,
) -> str:
    net = os.path.join(root, "net")
    os.makedirs(net, exist_ok=True)
    tables = {"tcp": list(tcp), "tcp6": list(tcp6), "udp": list(udp), "udp6": list(udp6)}
    for name, lines in tables.items():
        with open(os.path.join(net, name), "w", encoding="ascii") as handle:
            handle.write(HEADER)
            for line in lines:
                handle.write(line + "\n")

    for process in processes or []:
        pid_dir = os.path.join(root, str(process["pid"]))
        os.makedirs(os.path.join(pid_dir, "fd"), exist_ok=True)
        with open(os.path.join(pid_dir, "comm"), "w", encoding="ascii") as handle:
            handle.write(process.get("name", "proc") + "\n")
        cmdline = process.get("cmdline", [process.get("name", "proc")])
        with open(os.path.join(pid_dir, "cmdline"), "wb") as handle:
            handle.write(b"\x00".join(part.encode() for part in cmdline) + b"\x00")
        with open(os.path.join(pid_dir, "status"), "w", encoding="ascii") as handle:
            handle.write("Name:\t%s\nUid:\t%d\t%d\t%d\t%d\n" % (
                process.get("name", "proc"),
                process.get("uid", 0),
                process.get("uid", 0),
                process.get("uid", 0),
                process.get("uid", 0),
            ))
        for index, inode in enumerate(process.get("inodes", [])):
            os.symlink("socket:[%d]" % inode, os.path.join(pid_dir, "fd", str(index + 3)))

    return root
