from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from carpool_ab_arbiter import CarpoolAbEngine, load_ab_fixture


def _run_demo(db_path: str | None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmpdir:
        target = Path(db_path) if db_path else Path(tmpdir) / "ab_demo.db"
        engine = CarpoolAbEngine(target)
        requests = load_ab_fixture("intercity_ride_requests.json")
        routed = [engine.assign_ride_request(req) for req in requests]

        balanced_srm = engine.evaluate_srm(
            "layer_seat_pricing",
            {"control_base": 5020, "treat_dynamic_split": 2985, "treat_early_bird": 1995},
        )
        updated_layer = {
            "layer_id": "layer_seat_pricing",
            "layer_order": 1,
            "salt": "salt_seat_pricing_2026_v2",
            "arms": [
                {"arm_id": "control_base", "low_bps": 0, "high_bps": 4000, "is_baseline": True},
                {"arm_id": "treat_dynamic_split", "low_bps": 4000, "high_bps": 7500, "is_baseline": False},
                {"arm_id": "treat_early_bird", "low_bps": 7500, "high_bps": 10000, "is_baseline": False},
            ],
        }
        reconfigured = engine.publish_layer_config(updated_layer, expected_revision=1)
        post_route = engine.assign_ride_request(requests[0])

        return {
            "mode": "demo",
            "initial_routes": routed,
            "balanced_srm": balanced_srm,
            "reconfigured_layer": reconfigured,
            "post_reconfig_route": post_route,
            "ledger_summary": engine.ledger.summarize().to_dict(),
        }


def _run_degraded(db_path: str | None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmpdir:
        target = Path(db_path) if db_path else Path(tmpdir) / "ab_degraded.db"
        engine = CarpoolAbEngine(target)
        anomalies = load_ab_fixture("ab_anomaly_scenarios.json")
        requests = load_ab_fixture("intercity_ride_requests.json")

        trip_res = engine.evaluate_noshow_breaker(anomalies["noshow_spike_telemetry"])
        post_trip_route = engine.assign_ride_request(requests[1])
        srm_alert = engine.evaluate_srm(
            anomalies["srm_skew_counts"]["layer_id"],
            anomalies["srm_skew_counts"]["observed_counts"],
        )
        cuped_res = engine.estimate_cuped(
            observations=anomalies["cuped_leaky_and_offset"]["observations"],
            control_arm="control_base",
            treatment_arm="treat_dynamic_split",
            assign_ts=int(anomalies["cuped_leaky_and_offset"]["assign_ts"]),
        )
        return {
            "mode": "degraded",
            "breaker_trip": trip_res,
            "post_trip_route": post_trip_route,
            "srm_alert": srm_alert,
            "cuped_anti_leakage": cuped_res,
            "ledger_summary": engine.ledger.summarize().to_dict(),
        }


def _cmd_assign_ride(args: argparse.Namespace) -> dict[str, Any]:
    req = json.loads(Path(args.request_json).read_text(encoding="utf-8"))
    engine = CarpoolAbEngine(args.db)
    return engine.assign_ride_request(req)


def _cmd_check_srm(args: argparse.Namespace) -> dict[str, Any]:
    counts = json.loads(Path(args.counts_json).read_text(encoding="utf-8"))
    engine = CarpoolAbEngine(args.db)
    return engine.evaluate_srm(args.layer_id, counts, use_logit_weights=args.logit_weights)


def _cmd_trip_breaker(args: argparse.Namespace) -> dict[str, Any]:
    engine = CarpoolAbEngine(args.db)
    return engine.evaluate_noshow_breaker(
        {
            "layer_id": args.layer_id,
            "arm_id": args.arm_id,
            "completed_rides": args.completed,
            "noshow_rides": args.noshow,
            "reason": args.reason,
        }
    )


def _cmd_cuped_eval(args: argparse.Namespace) -> dict[str, Any]:
    payload = json.loads(Path(args.obs_json).read_text(encoding="utf-8"))
    engine = CarpoolAbEngine(args.db)
    return engine.estimate_cuped(
        observations=list(payload["observations"]),
        control_arm=args.control_arm,
        treatment_arm=args.treatment_arm,
        assign_ts=int(payload["assign_ts"]),
    )


def cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="carpool-ab-arbiter", description="Intercity carpool A/B arbiter CLI")
    parser.add_argument("--db", default=None, help="SQLite WAL db path")
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("demo", help="Run orthogonal routing, SRM check, and layer evolution demo")
    sub.add_parser("degraded", help="Run no-show breaker trip, SRM skew, and CUPED leakage demo")

    assign_p = sub.add_parser("assign-ride", help="Assign ride request across orthogonal layers")
    assign_p.add_argument("--request-json", required=True)
    assign_p.add_argument("--db", default="./carpool_arbiter.db")

    srm_p = sub.add_parser("check-srm", help="Run SRM chi-square/G-test check")
    srm_p.add_argument("--layer-id", required=True)
    srm_p.add_argument("--counts-json", required=True)
    srm_p.add_argument("--logit-weights", action="store_true")
    srm_p.add_argument("--db", default="./carpool_arbiter.db")

    trip_p = sub.add_parser("trip-breaker", help="Evaluate no-show rate and trip arm if breached")
    trip_p.add_argument("--layer-id", required=True)
    trip_p.add_argument("--arm-id", required=True)
    trip_p.add_argument("--completed", type=int, required=True)
    trip_p.add_argument("--noshow", type=int, required=True)
    trip_p.add_argument("--reason", default="cli_manual_eval")
    trip_p.add_argument("--db", default="./carpool_arbiter.db")

    cuped_p = sub.add_parser("cuped-eval", help="Compute CUPED fare lift with pre-assign anti-leakage")
    cuped_p.add_argument("--obs-json", required=True)
    cuped_p.add_argument("--control-arm", required=True)
    cuped_p.add_argument("--treatment-arm", required=True)
    cuped_p.add_argument("--db", default="./carpool_arbiter.db")

    args = parser.parse_args(argv)
    dispatch = {
        "demo": lambda a: _run_demo(a.db),
        "degraded": lambda a: _run_degraded(a.db),
        "assign-ride": _cmd_assign_ride,
        "check-srm": _cmd_check_srm,
        "trip-breaker": _cmd_trip_breaker,
        "cuped-eval": _cmd_cuped_eval,
    }
    output = dispatch[args.action](args)
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_main())
