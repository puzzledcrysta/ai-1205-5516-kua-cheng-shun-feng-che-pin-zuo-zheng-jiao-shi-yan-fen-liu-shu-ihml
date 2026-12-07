from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from carpool_ab_arbiter import CarpoolAbEngine, load_ab_fixture
from carpool_ab_arbiter.server import launch_ab_server


class TestCarpoolAbEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "e2e_ab.db"
        self.engine = CarpoolAbEngine(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_orthogonal_routing_and_override_arbitration(self) -> None:
        requests = load_ab_fixture("intercity_ride_requests.json")
        res1 = self.engine.assign_ride_request(requests[0])
        res2 = self.engine.assign_ride_request(requests[1])
        self.assertEqual(len(res1["decision"]["assignments"]), 2)
        self.assertEqual(res2["decision"]["assignments"][0]["selected_arm"], "control_base")
        self.assertEqual(self.engine.ledger.summarize().total_decisions, 2)

    def test_breaker_trip_and_registry_hash_propagate_across_modules(self) -> None:
        requests = load_ab_fixture("intercity_ride_requests.json")
        self.engine.assign_ride_request(requests[0])
        r_ep0 = self.engine.router.cache_epoch
        a_ep0 = self.engine.assigner.cache_epoch

        anomalies = load_ab_fixture("ab_anomaly_scenarios.json")
        trip_out = self.engine.evaluate_noshow_breaker(anomalies["noshow_spike_telemetry"])
        self.assertTrue(trip_out["state"]["tripped"])
        self.assertTrue(all(trip_out["cache_invalidations"].values()))
        self.assertGreater(self.engine.router.cache_epoch, r_ep0)
        self.assertGreater(self.engine.assigner.cache_epoch, a_ep0)

        post_trip = self.engine.assign_ride_request(requests[0])
        self.assertEqual(post_trip["decision"]["global_config_hash"], trip_out["new_global_config_hash"])
        self.assertEqual(len(self.engine.ledger.summarize().distinct_config_hashes), 2)

    def test_srm_and_cuped_anomalies_pipeline(self) -> None:
        anomalies = load_ab_fixture("ab_anomaly_scenarios.json")
        srm_res = self.engine.evaluate_srm(
            anomalies["srm_skew_counts"]["layer_id"],
            anomalies["srm_skew_counts"]["observed_counts"],
        )
        self.assertTrue(srm_res["srm_detected"])

        cuped_res = self.engine.estimate_cuped(
            observations=anomalies["cuped_leaky_and_offset"]["observations"],
            control_arm="control_base",
            treatment_arm="treat_dynamic_split",
            assign_ts=int(anomalies["cuped_leaky_and_offset"]["assign_ts"]),
        )
        self.assertEqual(cuped_res["leakage_rejected_count"], 1)
        self.assertGreater(cuped_res["theta"], 0.5)

    def test_cli_demo_and_degraded_run_cleanly(self) -> None:
        proj_root = Path(__file__).resolve().parents[1]
        for subcmd in ("demo", "degraded"):
            proc = subprocess.run(
                [sys.executable, "-m", "carpool_ab_arbiter.cli", subcmd],
                cwd=str(proj_root),
                env={"PYTHONPATH": str(proj_root / "src"), "PATH": "/usr/bin:/bin:/usr/local/bin"},
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], subcmd)

    def test_http_server_health_routes_and_assign(self) -> None:
        httpd, _ = launch_ab_server(host="127.0.0.1", port=0, db_path=str(self.db_path))
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as resp:
                h = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(h["ok"])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/routes", timeout=3) as resp:
                routes = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(routes["routes"]), 9)

            req_data = load_ab_fixture("intercity_ride_requests.json")[0]
            post_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/ab/route/assign",
                data=json.dumps(req_data).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(post_req, timeout=3) as resp:
                assigned = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(assigned["ok"])
                self.assertEqual(assigned["decision"]["request_id"], "ride_req_301")
        finally:
            httpd.shutdown()
            httpd.server_close()
            t.join(timeout=2)

    def test_http_server_breaker_and_cuped_endpoints(self) -> None:
        httpd, _ = launch_ab_server(host="127.0.0.1", port=0, db_path=str(self.db_path))
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            anomalies = load_ab_fixture("ab_anomaly_scenarios.json")
            brk_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/ab/breaker/evaluate",
                data=json.dumps(anomalies["noshow_spike_telemetry"]).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(brk_req, timeout=3) as resp:
                brk_res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(brk_res["action_taken"], "TRIPPED_TO_CONTROL")

            cuped_body = {
                **anomalies["cuped_leaky_and_offset"],
                "control_arm": "control_base",
                "treatment_arm": "treat_dynamic_split",
            }
            cup_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/ab/cuped/estimate",
                data=json.dumps(cuped_body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(cup_req, timeout=3) as resp:
                cup_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(cup_res["ok"])
                self.assertEqual(cup_res["leakage_rejected_count"], 1)
        finally:
            httpd.shutdown()
            httpd.server_close()
            t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
