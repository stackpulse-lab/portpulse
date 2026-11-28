import json
import os
import tempfile
import unittest

from portpulse.baseline import (
    BaselineError,
    build_manifest,
    compare,
    load_manifest,
    write_manifest,
)
from portpulse.sockets import PortEntry


def entry(port, address="0.0.0.0", proto="tcp", process="sshd", user="root", pid=10, inode=None):
    return PortEntry(
        proto=proto,
        address=address,
        port=port,
        state="LISTEN",
        inode=inode or port,
        pid=pid,
        process=process,
        user=user,
        cmdline="/usr/sbin/" + process,
    )


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "baseline.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_is_sorted_and_has_version(self):
        manifest = build_manifest(
            [entry(8080), entry(22, proto="tcp"), entry(53, proto="udp", process="dnsmasq")],
            host="demo",
            generated_at="2026-11-29T06:00:00+08:00",
        )
        self.assertEqual(manifest["version"], 1)
        self.assertEqual([item["port"] for item in manifest["ports"]], [22, 53, 8080])

    def test_write_and_load_roundtrip(self):
        write_manifest(self.path, [entry(22)], "demo", "2026-11-29T06:00:00+08:00")
        loaded = load_manifest(self.path)
        self.assertEqual(loaded["host"], "demo")
        self.assertEqual(loaded["ports"][0]["process"], "sshd")

    def test_missing_file(self):
        with self.assertRaises(BaselineError):
            load_manifest(self.path)

    def test_bad_json(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(BaselineError):
            load_manifest(self.path)

    def test_unsupported_version(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump({"version": 99, "ports": []}, handle)
        with self.assertRaises(BaselineError):
            load_manifest(self.path)

    def test_ports_must_be_list(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "ports": {}}, handle)
        with self.assertRaises(BaselineError):
            load_manifest(self.path)

    def test_port_range_validated(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "ports": [{"proto": "tcp", "address": "0.0.0.0", "port": 70000}]}, handle)
        with self.assertRaises(BaselineError):
            load_manifest(self.path)

    def test_write_to_bad_directory(self):
        with self.assertRaises(BaselineError):
            write_manifest(os.path.join(self.path, "sub", "x.json"), [], "demo", "now")


class CompareTests(unittest.TestCase):
    def manifest(self, *ports):
        return build_manifest(list(ports), "demo", "2026-11-29T06:00:00+08:00")

    def test_clean_match(self):
        report = compare(self.manifest(entry(22), entry(8080)), [entry(8080), entry(22)])
        self.assertFalse(report.drifted)
        self.assertEqual(report.counts()["missing"], 0)

    def test_missing_and_unexpected(self):
        report = compare(self.manifest(entry(22), entry(3306, process="mysqld")), [entry(22), entry(9000)])
        self.assertTrue(report.drifted)
        self.assertEqual([item["port"] for item in report.missing], [3306])
        self.assertEqual([item["port"] for item in report.unexpected], [9000])

    def test_changed_owner(self):
        report = compare(self.manifest(entry(8080, process="nginx")), [entry(8080, process="python3")])
        self.assertTrue(report.drifted)
        self.assertEqual(len(report.changed), 1)
        self.assertEqual(report.changed[0].fields, ("process",))

    def test_unknown_owner_does_not_fake_drift(self):
        report = compare(self.manifest(entry(8080, process="-", user="-")), [entry(8080, process="nginx")])
        self.assertFalse(report.drifted)

    def test_conflicts_are_included(self):
        report = compare(self.manifest(entry(8080)), [entry(8080)], conflicts=["fake"])
        self.assertTrue(report.drifted)
        self.assertEqual(report.to_dict()["conflicts"], ["fake"])

    def test_protocol_change_is_missing_plus_unexpected(self):
        report = compare(self.manifest(entry(53, proto="udp", process="dnsmasq")), [entry(53, proto="tcp")])
        self.assertEqual(len(report.missing), 1)
        self.assertEqual(len(report.unexpected), 1)


if __name__ == "__main__":
    unittest.main()
