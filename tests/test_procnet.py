import os
import tempfile
import unittest

from proc_fixture import ipv4_hex, ipv6_hex, make_proc, socket_line

from portpulse import procnet


class AddressDecodeTests(unittest.TestCase):
    def test_ipv4_wildcard_and_loopback(self):
        self.assertEqual(procnet.decode_ipv4("00000000"), "0.0.0.0")
        self.assertEqual(procnet.decode_ipv4("0100007F"), "127.0.0.1")

    def test_ipv4_real_address(self):
        self.assertEqual(procnet.decode_ipv4(ipv4_hex("192.168.1.20")), "192.168.1.20")

    def test_ipv6_loopback_and_wildcard(self):
        self.assertEqual(procnet.decode_ipv6(ipv6_hex("::1")), "::1")
        self.assertEqual(procnet.decode_ipv6(ipv6_hex("::")), "::")

    def test_ipv6_mapped_ipv4(self):
        self.assertEqual(procnet.decode_ipv6(ipv6_hex("::ffff:127.0.0.1")), "127.0.0.1")

    def test_bad_lengths(self):
        with self.assertRaises(ValueError):
            procnet.decode_ipv4("00")
        with self.assertRaises(ValueError):
            procnet.decode_ipv6("00")


class ParseLineTests(unittest.TestCase):
    def test_listen_line(self):
        socket = procnet.parse_line(socket_line(22, inode=4242, uid=0), "tcp")
        self.assertIsNotNone(socket)
        self.assertEqual(socket.port, 22)
        self.assertEqual(socket.address, "0.0.0.0")
        self.assertEqual(socket.state, "LISTEN")
        self.assertEqual(socket.inode, 4242)
        self.assertEqual(socket.uid, 0)

    def test_header_is_ignored(self):
        self.assertIsNone(procnet.parse_line("  sl  local_address rem_address", "tcp"))

    def test_truncated_line(self):
        self.assertIsNone(procnet.parse_line("  0: 00000000:0016 00000000:0000 0A", "tcp"))

    def test_unknown_state(self):
        self.assertIsNone(procnet.parse_line(socket_line(80, state="FF"), "tcp"))

    def test_inode_zero_becomes_none(self):
        socket = procnet.parse_line(socket_line(80, inode=0), "tcp")
        self.assertIsNotNone(socket)
        self.assertIsNone(socket.inode)

    def test_bad_hex_is_skipped(self):
        self.assertIsNone(procnet.parse_line(socket_line(80, address_hex="ZZZZZZZZ"), "tcp"))


class ReadTableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_table_returns_empty(self):
        self.assertEqual(procnet.read_table(os.path.join(self.root, "nope"), "tcp"), [])

    def test_reads_body_and_skips_garbage(self):
        make_proc(
            self.root,
            tcp=[socket_line(22, inode=1), "garbage line", socket_line(80, inode=2, state="01")],
        )
        sockets = procnet.read_sockets(self.root)
        self.assertEqual([socket.port for socket in sockets], [22, 80])
        self.assertEqual(len(procnet.listening(sockets)), 1)

    def test_missing_proc_net_raises(self):
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        with self.assertRaises(procnet.ProcNetError):
            procnet.read_sockets(empty)

    def test_udp_bound_state_counts_as_listening(self):
        make_proc(self.root, udp=[socket_line(53, state="07", inode=9)])
        sockets = procnet.read_sockets(self.root)
        self.assertEqual(len(procnet.listening(sockets)), 1)
        self.assertEqual(sockets[0].proto, "udp")

    def test_udp_unbound_state_not_listening(self):
        make_proc(self.root, udp=[socket_line(53, state="01", inode=9)])
        self.assertEqual(procnet.listening(procnet.read_sockets(self.root)), [])


if __name__ == "__main__":
    unittest.main()
