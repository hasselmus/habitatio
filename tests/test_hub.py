import json
import socket
import tempfile
import unittest
from pathlib import Path

from habitatio.hub.__main__ import WebConfig, load_config
from habitatio.hub.matter import Nodes
from habitatio.hub.plan import Plan, load_plan
from habitatio.hub.store import MOVING, STILL, VACANT, Store, timeline, totals
from habitatio.hub.tuning import suggest
from habitatio.hub.web import Web, WebError


def settings(**changes):
    values = {"vacancy_delay": "5", "max_still_gate": "8", "max_move_gate": "8"}
    for gate in range(9):
        values[f"gate_{gate}_move_threshold"] = "50"
        values[f"gate_{gate}_still_threshold"] = "40"
    return values | changes


def rows(gate_4, moving=0):
    """One reading per second, with the given still signals in gate 4."""
    return [
        (float(t), bytes([moving] * 9), bytes([0, 0, 5, 5, signal, 5, 5, 5, 5]))
        for t, signal in enumerate(gate_4)
    ]


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "hub.db"
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.close())

    def state(self, now, occupied, moving, retained=False, name="radar1"):
        body = json.dumps({"occupied": occupied, "moving": moving}).encode()
        self.store.observe(f"presence/{name}/state", body, retained, now)

    def availability(self, now, value, name="radar1"):
        self.store.observe(f"presence/{name}/availability", value, True, now)

    def test_heartbeats_grow_a_span_and_changes_start_one(self):
        for now in (100, 115, 130):
            self.state(now, False, False)
        self.state(140, True, True)
        self.store.flush()
        self.state(155, True, True)
        self.assertEqual(
            self.store.spans("radar1", 0, 1000),
            [(VACANT, 100, 140), (MOVING, 140, 155)],
        )

    def test_silence_and_offline_leave_gaps(self):
        self.state(100, True, False)
        self.state(115, True, False)
        self.state(200, True, False)  # Silent for too long.
        self.state(215, True, False)
        self.availability(216, b"offline")
        self.state(220, True, False)
        self.state(230, True, False)
        self.assertEqual(
            self.store.spans("radar1", 0, 1000),
            [(STILL, 100, 115), (STILL, 200, 215), (STILL, 220, 230)],
        )

    def test_flicker_counts_as_movement(self):
        for flush in (False, True):
            name = f"pi{flush}".lower()
            self.state(100, True, True, name=name)
            for now in range(101, 110):
                self.state(now, True, now % 2 == 0, name=name)
                if flush:
                    self.store.flush()
            self.state(112, True, True, name=name)
            self.assertEqual(
                self.store.spans(name, 0, 1000),
                [(MOVING, 100, 109), (STILL, 109, 112)],
            )

    def test_live_needs_an_online_sensor_and_a_fresh_report(self):
        self.state(100, True, False, retained=True)
        self.assertEqual(self.store.live(101), {})
        self.state(100, True, False)
        self.assertIsNone(self.store.live(101)["radar1"]["state"])
        self.availability(101, b"online")
        self.assertEqual(self.store.live(102)["radar1"]["state"], STILL)
        self.assertIsNone(self.store.live(146)["radar1"]["state"])

    def test_a_silent_sensor_can_be_removed_for_good(self):
        self.availability(100, b"offline", name="old")
        self.store.observe("habitatio/old/number/vacancy_delay/state", b"5", True, 100)
        self.state(100, True, True, name="used")
        self.state(110, True, True, name="used")
        self.store.measure("used", "empty", 100, 110)
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.live(200)["used"]["seen"], 110)
        self.assertFalse(self.store.live(200)["used"]["removable"])
        self.assertTrue(self.store.live(4000)["used"]["removable"])
        self.assertTrue(self.store.live(4000)["old"]["removable"])
        for name in ("old", "used"):
            self.store.remove(name)
        # The broker confirms cleared messages with empty ones.
        self.store.observe("habitatio/old/number/vacancy_delay/state", b"", False, 1)
        self.availability(4000, b"", name="old")
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.live(4000), {})
        self.state(5000, True, True, name="used")
        self.assertEqual(self.store.spans("used", 0, 9000), [])
        self.assertIsNone(self.store.measurement("used", "empty"))

    def test_malformed_messages_are_ignored(self):
        for topic, payload in (
            ("presence/radar1/state", b"\xff"),
            ("presence/radar1/state", b"[]"),
            ("presence/radar1/state", b'{"occupied":false,"moving":true}'),
            ("presence/radar1/state", b'{"occupied":1,"moving":0}'),
            ("presence/Bad Name/availability", b"online"),
            ("habitatio/radar1/radar", b"{}"),
            ("habitatio/radar1", b"x"),
        ):
            self.store.observe(topic, payload, False, 1)
        self.assertEqual(self.store.sensors, {})

    def test_details_settings_and_pruning_survive_a_restart(self):
        body = {
            "moving": True, "moving_cm": 310, "moving_signal": 62,
            "still": False, "still_cm": 0, "still_signal": 0, "detection_cm": 310,
            "moving_gates": list(range(9)), "still_gates": [0, 0, *range(7)],
        }  # fmt: skip
        for now in (100, 200):
            self.store.observe(
                "habitatio/radar1/radar", json.dumps(body).encode(), False, now
            )
        self.store.observe(
            "habitatio/radar1/number/vacancy_delay/state", b"5", True, 100
        )
        self.store.measure("radar1", "empty", 90, 210)
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.settings("radar1"), {"vacancy_delay": "5"})
        window = self.store.measurement("radar1", "empty")
        self.assertEqual(window, (90, 210))
        self.assertEqual(len(self.store.gates("radar1", *window)), 2)
        self.store.prune(150)
        self.assertEqual(
            self.store.gates("radar1", *window),
            [(200, bytes(range(9)), bytes([0, 0, *range(7)]))],
        )


class MeasurableTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.store.observe(
            "habitatio/radar3/number/gate_2_still_threshold/state", b"40", True, 9000
        )

    def reading(self, now, **gates):
        names = ("moving_cm", "moving_signal", "still_cm", "still_signal")
        body = {"moving": False, "still": False, **dict.fromkeys(names, 0), **gates}
        self.store.observe(
            "habitatio/radar3/radar", json.dumps(body).encode(), False, now
        )

    def test_old_names_are_not_offered(self):
        self.assertFalse(self.store.live(9000)["radar3"]["tunable"])
        self.store.observe(
            "presence/radar3/state", b'{"occupied":false,"moving":false}', False, 9000
        )
        self.assertTrue(self.store.live(9000)["radar3"]["tunable"])

    def test_measuring_needs_current_gate_details(self):
        self.assertIn("not sending", self.store.obstacle("radar3", 9000))
        self.reading(9000)
        self.assertIn("RX pin", self.store.obstacle("radar3", 9001))
        self.reading(9001, moving_gates=[0] * 9, still_gates=[0] * 9)
        self.assertIsNone(self.store.obstacle("radar3", 9002))
        self.assertIn("not sending", self.store.obstacle("radar3", 9010))

    def test_the_page_refuses_to_measure_nothing(self):
        web = Web(WebConfig(host="127.0.0.1", port=0, username="u", password="p"),
                  {}, {}, self.store, None, None)  # fmt: skip
        self.addCleanup(web.server.server_close)
        with self.assertRaisesRegex(ValueError, "not sending"):
            web.post("/api/measure", {"sensor": "radar3", "kind": "empty"})
        self.assertIsNone(self.store.measurement("radar3", "empty"))


class TimelineTests(unittest.TestCase):
    def test_short_visits_stay_visible_and_gaps_stay_open(self):
        spans = [(VACANT, 0, 41), (MOVING, 41, 42), (VACANT, 42, 50), (STILL, 80, 99)]
        self.assertEqual(
            timeline(spans, 0, 100, 10),
            [[VACANT, 0, 40], [MOVING, 40, 50], [VACANT, 50, 60], [STILL, 80, 100]],
        )
        self.assertEqual(totals(spans), [49, 19, 1])


class TuningTests(unittest.TestCase):
    def test_lowers_only_the_gate_where_the_person_shows(self):
        result = suggest(rows([12] * 120), rows([25, 14, 30] * 40), settings())
        self.assertEqual(result["changes"], {"gate_4_still_threshold": [40, 16]})
        self.assertEqual(result["before"]["gap"], 119)
        self.assertEqual(result["after"], {"false": 0, "gap": 2})
        self.assertTrue(result["enough"])

    def test_lengthens_the_delay_to_bridge_gaps(self):
        still = rows(([30] + [5] * 19) * 6)
        result = suggest(rows([10] * 120), still, settings())
        self.assertEqual(result["after"]["gap"], 20)
        self.assertEqual(result["changes"]["vacancy_delay"], [5, 30])
        self.assertTrue(result["enough"])
        result = suggest(rows([10] * 120), still, settings(vacancy_delay="200"))
        self.assertNotIn("vacancy_delay", result["changes"])

    def test_raises_a_threshold_the_empty_room_exceeds(self):
        result = suggest(rows([45] * 120), rows([46] * 120), settings())
        self.assertEqual(result["changes"]["gate_4_still_threshold"], [40, 49])
        self.assertFalse(result["enough"])

    def test_ignores_gates_beyond_the_range(self):
        # A range of 4 is four steps: gates 0 to 3.
        empty, still = rows([45] * 120), rows([60] * 120)
        result = suggest(empty, still, settings(max_still_gate="4"))
        self.assertEqual(result["before"], {"false": 0, "gap": 119})
        self.assertNotIn("gate_4_still_threshold", result["changes"])
        suggested = {row["gate"]: row["suggested"] for row in result["gates"]}
        self.assertIsNotNone(suggested[3])
        self.assertIsNone(suggested[4])
        result = suggest(empty, still, settings(max_still_gate="5"))
        self.assertEqual(result["before"], {"false": 120, "gap": 1})
        self.assertEqual(result["changes"]["gate_4_still_threshold"], [40, 49])
        # Movement seen only in gate 8 does not count at the full range of 8.
        far = [(t, bytes([0] * 8 + [90]), still) for t, _, still in rows([5] * 120)]
        result = suggest(far, rows([50] * 120), settings())
        self.assertEqual(result["before"]["false"], 0)

    def test_reports_false_movement_and_missing_data(self):
        result = suggest(rows([5] * 120, moving=60), rows([50] * 120), settings())
        self.assertEqual(result["after"]["false"], 120)
        self.assertFalse(result["enough"])
        self.assertIn("error", suggest([], rows([50] * 120), settings()))
        self.assertIn("error", suggest(rows([5] * 99), rows([50] * 99), {}))


class MatterTests(unittest.TestCase):
    def test_bridged_sensors_follow_occupancy_and_reachability(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        nodes, labels = Nodes(), {}
        node = {
            "node_id": 1,
            "available": True,
            "attributes": {
                "0/40/3": "Hub",
                "2/57/5": "Hall",
                "2/57/17": True,
                "2/1030/0": 0,
                "3/57/17": False,
                "4/1030/0": 1,
            },
            "endpoint_parents": {"1": 0, "2": 1, "3": 1, "4": 3},
        }

        def states(now):
            nodes.report(store, labels, now)
            return [store.live(now)[f"pir-1-{i}"]["state"] for i in (2, 4)]

        nodes.apply({"event": "node_updated", "data": {**node, "node_id": 9}})
        nodes.apply({"message_id": "listen", "result": [node]})
        self.assertEqual(states(100), [VACANT, None])
        self.assertEqual(labels, {"pir-1-2": "Hall", "pir-1-4": "Hub"})
        nodes.apply({"event": "attribute_updated", "data": [1, "2/1030/0", 1]})
        self.assertEqual(states(110), [MOVING, None])
        nodes.apply({"event": "node_updated", "data": {**node, "available": False}})
        self.assertEqual(states(120), [None, None])
        self.assertEqual(store.spans("pir-1-2", 0, 999), [(VACANT, 100, 110)])


class PlanTests(unittest.TestCase):
    def test_example_loads_and_mistakes_are_named(self):
        text = (Path(__file__).parents[1] / "examples/map.toml").read_text()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map.toml"
            (path.parent / "plan.png").write_bytes(b"image")
            path.write_text(text)
            plan, image, kind = load_plan(path)
            self.assertEqual(plan["rooms"]["living"]["sensors"], ["radar1"])
            self.assertEqual((image, kind), (b"image", "image/png"))
            path.write_text(text.replace("facing = 270", 'facing = "left"'))
            with self.assertRaisesRegex(ValueError, "radar1"):
                load_plan(path)

    def test_changes_from_the_page_survive_a_restart(self):
        text = (Path(__file__).parents[1] / "examples/map.toml").read_text()
        with tempfile.TemporaryDirectory() as directory:
            path, saved = Path(directory) / "map.toml", Path(directory) / "map.json"
            (path.parent / "plan.png").write_bytes(b"image")
            path.write_text(text)
            plan = Plan(path, saved)
            before = plan.current()
            self.assertEqual(before["sensors"]["radar1"]["opening"], 120)
            self.assertIn("pir-1-2", before["sensors"])
            place = {"x": 1, "y": 2.5, "facing": 30, "range": 4, "opening": 90}
            changes = {
                "scale": 47,
                "image": {"x": -50, "y": -125, "scale": 1},
                "sensors": {"radar1": place},
            }
            plan.save(changes)
            after = Plan(path, saved).current()
            self.assertEqual(after, before | changes | {"edited": True})
            for broken in (
                changes | {"scale": 0},
                changes | {"sensors": {"radar1": place | {"x": None}}},
                changes | {"sensors": {"../x": place}},
            ):
                with self.assertRaises(ValueError):
                    plan.save(broken)
            self.assertEqual(Plan(path, saved).current(), after)
            saved.write_text("{")
            with self.assertLogs("habitatio-hub", "WARNING"):
                self.assertEqual(Plan(path, saved).current(), before)
            plan.save(None)
            self.assertEqual(Plan(path, saved).current(), before)


class WebTests(unittest.TestCase):
    def test_a_taken_port_is_named(self):
        with socket.create_server(("127.0.0.1", 0)) as taken:
            port = taken.getsockname()[1]
            config = WebConfig(host="127.0.0.1", port=port, password="secret")
            with self.assertRaisesRegex(WebError, f"{port}: Address already in use"):
                Web(config, {}, {}, None, None, None)


class ConfigTests(unittest.TestCase):
    def test_example_needs_its_own_web_password(self):
        example = Path(__file__).parents[1] / "examples/hub.toml"
        with self.assertRaisesRegex(ValueError, "web.password"):
            load_config(example)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hub.toml"
            path.write_text(example.read_text().replace("replace-me", "secret"))
            self.assertEqual(load_config(path).names, {"radar1": "Bedroom"})


if __name__ == "__main__":
    unittest.main()
