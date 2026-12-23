"""Offline regression tests for the opt-in active FTP transport."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from installer import device


class ActiveFTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1000.0
        self.waits = []
        self.active_ports = []
        self.passive_count = 0
        self.payload = b""
        self.start_patch(device, "PORT_LOG", Path(self.tmp.name) / "ports.json")
        self.start_patch(device.time, "time", side_effect=lambda: self.now)
        self.start_patch(device.time, "sleep", side_effect=self.advance)
        self.start_patch(device, "detail")
        self.start_patch(device, "transfer")
        self.env = patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.dev = device.Device.__new__(device.Device)
        self.dev.active = True
        self.dev._retrieve_active = self.active
        self.dev._retrieve_passive = self.passive

    def start_patch(self, target, name, *args, **kwargs):
        p = patch.object(target, name, *args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def advance(self, delay):
        self.waits.append(delay)
        self.now += delay

    def active(self, path, callback, port):
        self.active_ports.append((self.now, port))
        if self.payload:
            callback(self.payload)

    def passive(self, path, callback):
        self.passive_count += 1
        if self.payload:
            callback(self.payload)

    def receive(self, payload):
        self.payload = payload
        self.assertEqual(self.dev._receive("/test", len(payload)), payload)

    def test_explicit_active_47_transfers_with_empty_file(self):
        os.environ["WAA_FTP_CLIENT_ADDRESS"] = "192.168.2.10"
        for n in range(47):
            self.receive(b"" if n % 2 == 0 else b"small")
        self.assertEqual(self.passive_count, 0)
        self.assertEqual(len(self.active_ports), 47)
        self.assertEqual(self.waits, [120.0])
        seen = {}
        for now, port in self.active_ports:
            if port in seen:
                self.assertGreaterEqual(now - seen[port], device.PORT_COOLDOWN)
            seen[port] = now

    def test_default_small_and_empty_passive_and_exhaustion_fallback(self):
        self.receive(b"")
        self.receive(b"short")
        for _ in device.DATA_PORTS:
            self.receive(b"x" * (device.ACTIVE_MINIMUM + 1))
        self.receive(b"x" * (device.ACTIVE_MINIMUM + 1))
        self.assertEqual(self.passive_count, 3)
        self.assertEqual(len(self.active_ports), 32)
        self.assertFalse(self.waits)

    def test_explicit_probe_waits_if_ports_are_still_cooling_down(self):
        for _ in device.DATA_PORTS:
            self.assertIsNotNone(device.data_port())
        self.dev.ftp = Mock()
        self.dev.size = Mock(return_value=3)
        self.payload = b"abc"
        os.environ["WAA_FTP_CLIENT_ADDRESS"] = "192.168.2.10"
        self.assertTrue(self.dev._probe_active("192.168.2.1", "test"))
        self.dev.ftp.sendcmd.assert_not_called()
        self.assertEqual(self.dev.client, "192.168.2.10")
        self.assertEqual(self.waits, [120.0])
        self.assertEqual(self.active_ports, [(1120.0, device.DATA_PORTS[0])])

    def test_failed_active_probe_still_uses_passive(self):
        os.environ["WAA_FTP_CLIENT_ADDRESS"] = "192.168.2.10"
        self.dev.active = False
        self.receive(b"")
        self.receive(b"small")
        self.assertEqual(self.passive_count, 2)
        self.assertFalse(self.active_ports)

    def test_wait_uses_earliest_available_persisted_port(self):
        for _ in device.DATA_PORTS:
            self.assertIsNotNone(device.data_port())
            self.now += 1
        self.assertIsNone(device.data_port())
        self.assertEqual(device.data_port(wait=True), device.DATA_PORTS[0])
        self.assertEqual(self.waits, [88.0])

    def test_incomplete_transfer_still_fails(self):
        os.environ["WAA_FTP_CLIENT_ADDRESS"] = "192.168.2.10"
        with self.assertRaisesRegex(ValueError, "Incomplete file transfer"):
            self.dev._receive("/test", 1)


if __name__ == "__main__":
    unittest.main()
