import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from supervisor import Node


class TestNode(unittest.TestCase):
    def test_retained_not_live(self):
        node = Node()
        node.observe("availability", b"online", True, 0)
        node.observe("health", b'{"radar_valid":true}', True, 0)
        node.observe("state", b'{"occupied":false,"moving":false}', True, 0)
        self.assertIn("waiting", node.status(1, 0))
        self.assertIn("silent", node.status(45, 0))

    def test_health_loss_and_recovery(self):
        node = Node()
        node.observe("state", b'{"occupied":true,"moving":false}', False, 1)
        node.observe("availability", b"online", False, 1)
        node.observe("health", b'{"radar_valid":true}', False, 1)
        self.assertEqual(node.status(2, 0), "healthy")
        node.observe("health", b'{"radar_valid":true}', False, 40)
        self.assertIn("stale", node.status(46, 0))
        node.observe("availability", b"offline", False, 46)
        node.observe("health", b'{"radar_valid":false}', False, 46)
        self.assertIn("radar invalid", node.status(47, 0))
        node.observe("state", b'{"occupied":false,"moving":true}', False, 48)
        self.assertIsNone(node.state_at)
        node.observe("state", b'{"occupied":false,"moving":false}', False, 48)
        node.observe("availability", b"online", False, 48)
        node.observe("health", b'{"radar_valid":true}', False, 48)
        self.assertEqual(node.status(48, 0), "healthy")
        self.assertIn("silent", node.status(93, 0))


if __name__ == "__main__":
    unittest.main()
