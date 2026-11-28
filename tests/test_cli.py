import contextlib
import io
import json
import os
import tempfile
import unittest

from proc_fixture import ipv6_hex, make_proc, socket_line

from portpulse import cli


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


class CliListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        make_proc(
            self.root,
            tcp=[
                socket_line(22, inode=1111),
                socket_line(8080, address_hex="0100007F", inode=2222),
                socket_line(9000, state="01", inode=5555),
            ],
            tcp6=[socket_line(443, address_hex=ipv6_hex("::1"), inode=4444)],
            udp=[socket_line(53, state="07", inode=3333)],
            processes=[
                {"pid": 42, "name": "sshd", "cmdline": ["/usr/sbin/sshd", "-D"], "inodes": [1111]},
                {"pid": 77, "name": "python3", "cmdline": ["python3", "-m", "http.server"], "inodes": [2222]},
                {"pid": 88, "name": "dnsmasq", "cmdline": ["dnsmasq", "--no-daemon"], "inodes": [3333]},
                {"pid": 99, "name": "caddy", "cmdline": ["caddy", "run"], "inodes": [4444]},
            ],
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_table_lists_listening_only(self):
        code, out, _ = run("list", "--proc-root", self.root)
        self.assertEqual(code, 0)
        self.assertIn("PROTO", out)
        self.assertIn("sshd", out)
        self.assertIn("dnsmasq", out)
        self.assertIn("caddy", out)
        self.assertNotIn("9000", out)
        self.assertIn("4 sockets", out)
        self.assertIn("tcp=3", out)
        self.assertIn("udp=1", out)

    def test_json_output(self):
        code, out, _ = run("list", "--proc-root", self.root, "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 4)
        ports = {item["port"] for item in payload["sockets"]}
        self.assertEqual(ports, {22, 53, 443, 8080})
        self.assertEqual(payload["unattributed"], 0)

    def test_port_filter(self):
        code, out, _ = run("list", "--proc-root", self.root, "--port", "8080", "--json")
        payload = json.loads(out)
        self.assertEqual([item["port"] for item in payload["sockets"]], [8080])

    def test_proto_filter(self):
        code, out, _ = run("list", "--proc-root", self.root, "--proto", "udp", "--json")
        payload = json.loads(out)
        self.assertEqual([item["proto"] for item in payload["sockets"]], ["udp"])

    def test_process_filter(self):
        code, out, _ = run("list", "--proc-root", self.root, "--process", "http", "--json")
        payload = json.loads(out)
        self.assertEqual([item["port"] for item in payload["sockets"]], [8080])

    def test_all_shows_established(self):
        code, out, _ = run("list", "--proc-root", self.root, "--all")
        self.assertIn("9000", out)
        self.assertIn("ESTABLISHED", out)

    def test_empty_result_message(self):
        code, out, _ = run("list", "--proc-root", self.root, "--port", "65000")
        self.assertEqual(code, 0)
        self.assertIn("no sockets matched", out)


class CliBaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.baseline = os.path.join(self.tmp.name, "baseline.json")
        self._write_host(extra=[])

    def tearDown(self):
        self.tmp.cleanup()

    def _write_host(self, extra):
        import shutil

        proc_root = os.path.join(self.root, "proc")
        if os.path.isdir(proc_root):
            shutil.rmtree(proc_root)
        processes = [
            {"pid": 42, "name": "sshd", "cmdline": ["/usr/sbin/sshd"], "inodes": [1111]},
        ]
        if extra:
            processes.append(
                {"pid": 77, "name": "python3", "cmdline": ["python3", "app.py"], "inodes": [2222]}
            )
        make_proc(proc_root, tcp=[socket_line(22, inode=1111)] + extra, processes=processes)
        self.proc_root = proc_root

    def test_write_then_check_is_clean(self):
        code, out, _ = run("baseline", "--proc-root", self.proc_root, "--write", self.baseline)
        self.assertEqual(code, 0)
        self.assertIn("baseline written: 1 socket", out)

        code, out, _ = run("check", "--proc-root", self.proc_root, "--baseline", self.baseline)
        self.assertEqual(code, 0)
        self.assertIn("baseline matches", out)

    def test_new_listener_is_unexpected(self):
        run("baseline", "--proc-root", self.proc_root, "--write", self.baseline)
        self._write_host(extra=[socket_line(8080, inode=2222)])
        code, out, _ = run("check", "--proc-root", self.proc_root, "--baseline", self.baseline)
        self.assertEqual(code, 4)
        self.assertIn("unexpected:", out)
        self.assertIn("8080", out)

    def test_missing_listener(self):
        run("baseline", "--proc-root", self.proc_root, "--write", self.baseline)
        make_proc(self.proc_root, tcp=[])
        code, out, _ = run("check", "--proc-root", self.proc_root, "--baseline", self.baseline)
        self.assertEqual(code, 4)
        self.assertIn("missing:", out)

    def test_owner_change(self):
        run("baseline", "--proc-root", self.proc_root, "--write", self.baseline)
        import shutil

        shutil.rmtree(self.proc_root)
        make_proc(
            self.proc_root,
            tcp=[socket_line(22, inode=1111)],
            processes=[{"pid": 43, "name": "dropbear", "cmdline": ["dropbear"], "inodes": [1111]}],
        )
        code, out, _ = run("check", "--proc-root", self.proc_root, "--baseline", self.baseline)
        self.assertEqual(code, 4)
        self.assertIn("changed:", out)
        self.assertIn("process", out)

    def test_check_json(self):
        run("baseline", "--proc-root", self.proc_root, "--write", self.baseline)
        self._write_host(extra=[socket_line(8080, inode=2222)])
        code, out, _ = run("check", "--proc-root", self.proc_root, "--baseline", self.baseline, "--json")
        self.assertEqual(code, 4)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["counts"]["unexpected"], 1)
        self.assertEqual(payload["baseline"], self.baseline)

    def test_missing_baseline_exit_2(self):
        code, _, err = run("check", "--proc-root", self.proc_root, "--baseline", self.baseline)
        self.assertEqual(code, 2)
        self.assertIn("baseline not found", err)

    def test_malformed_baseline_exit_2(self):
        with open(self.baseline, "w", encoding="utf-8") as handle:
            handle.write("[]")
        code, _, err = run("check", "--proc-root", self.proc_root, "--baseline", self.baseline)
        self.assertEqual(code, 2)
        self.assertIn("object", err)

    def test_proc_root_without_net_exit_2(self):
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty, exist_ok=True)
        code, _, err = run("list", "--proc-root", empty)
        self.assertEqual(code, 2)
        self.assertIn("no /proc/net", err)


class ConflictTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "proc")
        make_proc(
            self.root,
            tcp=[
                socket_line(8080, inode=1111),
                socket_line(8080, address_hex="0100007F", inode=2222),
            ],
            processes=[
                {"pid": 10, "name": "app-a", "cmdline": ["app-a"], "inodes": [1111]},
                {"pid": 11, "name": "app-b", "cmdline": ["app-b"], "inodes": [2222]},
            ],
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_reports_overlap_conflict(self):
        code, out, _ = run("list", "--proc-root", self.root)
        self.assertEqual(code, 0)
        self.assertIn("conflicts=1", out)
        self.assertIn("overlap", out)

    def test_check_exits_4_on_conflict(self):
        baseline = os.path.join(self.tmp.name, "b.json")
        run("baseline", "--proc-root", self.root, "--write", baseline)
        code, out, _ = run("check", "--proc-root", self.root, "--baseline", baseline)
        self.assertEqual(code, 4)
        self.assertIn("conflict:", out)

    def test_duplicate_same_address(self):
        make_proc(self.root, tcp=[socket_line(8080, inode=1), socket_line(8080, inode=2)])
        code, out, _ = run("list", "--proc-root", self.root, "--json")
        payload = json.loads(out)
        self.assertEqual(payload["conflicts"][0]["kind"], "duplicate")


class MiscTests(unittest.TestCase):
    def test_version_command(self):
        code, out, _ = run("version")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("portpulse "))

    def test_version_flag(self):
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
