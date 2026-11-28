import os
import tempfile
import unittest
from unittest import mock

from proc_fixture import make_proc, socket_line

from portpulse import procnet
from portpulse.processes import attribute


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        make_proc(
            self.root,
            tcp=[socket_line(22, inode=1111), socket_line(8080, inode=2222)],
            processes=[
                {"pid": 42, "name": "sshd", "cmdline": ["/usr/sbin/sshd", "-D"], "uid": 0, "inodes": [1111]},
                {"pid": 77, "name": "python3", "cmdline": ["python3", "app.py", "--debug"], "uid": 1000, "inodes": [2222]},
            ],
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_maps_inode_to_process(self):
        sockets = procnet.read_sockets(self.root)
        result = attribute(sockets, proc_root=self.root)
        self.assertEqual(result.owners[1111].pid, 42)
        self.assertEqual(result.owners[1111].name, "sshd")
        self.assertEqual(result.owners[1111].cmdline, "/usr/sbin/sshd -D")
        self.assertEqual(result.owners[2222].name, "python3")
        self.assertEqual(result.owners[2222].cmdline, "python3 app.py --debug")
        self.assertEqual(result.pids_scanned, 2)
        self.assertEqual(result.pids_unreadable, 0)

    def test_user_name_is_resolved(self):
        sockets = procnet.read_sockets(self.root)
        result = attribute(sockets, proc_root=self.root)
        # uid 0 is root on every POSIX host that can run this tool.
        self.assertEqual(result.owners[1111].user, "root")

    def test_permission_error_is_counted_not_fatal(self):
        sockets = procnet.read_sockets(self.root)
        real_listdir = os.listdir

        def fake_listdir(path):
            if path.endswith(os.path.join("42", "fd")):
                raise PermissionError(13, "denied", path)
            return real_listdir(path)

        with mock.patch("portpulse.processes.os.listdir", side_effect=fake_listdir):
            result = attribute(sockets, proc_root=self.root)
        self.assertEqual(result.pids_unreadable, 1)
        self.assertNotIn(1111, result.owners)
        self.assertIn(2222, result.owners)

    def test_no_inodes_short_circuits(self):
        make_proc(self.root, tcp=[])
        result = attribute([], proc_root=self.root)
        self.assertEqual(result.owners, {})
        self.assertEqual(result.pids_scanned, 0)

    def test_foreign_socket_target_is_ignored(self):
        fd_dir = os.path.join(self.root, "77", "fd")
        os.symlink("/dev/null", os.path.join(fd_dir, "9"))
        sockets = procnet.read_sockets(self.root)
        result = attribute(sockets, proc_root=self.root)
        self.assertNotIn(9999, result.owners)


if __name__ == "__main__":
    unittest.main()
