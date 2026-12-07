from __future__ import annotations

import json
import os
import signal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from carpool_ab_arbiter import CarpoolAbEngine
from carpool_ab_arbiter.core import (
    AllocationBudgetError,
    ArbiterStoreError,
    BucketBoundaryError,
    RegistryConflictError,
)

AB_ROUTES: list[dict[str, str]] = [
    {"method": "GET", "path": "/healthz", "summary": "Arbiter health and active global config hash"},
    {"method": "GET", "path": "/routes", "summary": "Available HTTP JSON endpoints"},
    {"method": "GET", "path": "/ab/registry/active", "summary": "Active orthogonal layers and tripped arms"},
    {"method": "POST", "path": "/ab/registry/publish", "summary": "Publish/update layer allocations summing to 10000 bps"},
    {"method": "POST", "path": "/ab/route/assign", "summary": "Assign intercity carpool ride across orthogonal layers"},
    {"method": "GET", "path": "/ab/route/decision", "summary": "Look up one order's confirmed exposure decision (replayable)"},
    {"method": "POST", "path": "/ab/srm/evaluate", "summary": "Run Chi-square & G-test SRM evaluation"},
    {"method": "POST", "path": "/ab/breaker/evaluate", "summary": "Evaluate arm no-show guardrail and trip if exceeded"},
    {"method": "POST", "path": "/ab/cuped/estimate", "summary": "Run CUPED fare lift estimator with causal covariate guard"},
    {"method": "GET", "path": "/ab/ledger/records", "summary": "Query SQLite WAL A/B decision ledger and summary"},
]


def build_arbiter_handler(engine: CarpoolAbEngine) -> type[BaseHTTPRequestHandler]:
    class ArbiterHttpHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _emit(self, status: int, ok: bool, payload: dict[str, Any]) -> None:
            envelope = {"ok": ok, **payload}
            raw = json.dumps(envelope, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _parse_body(self) -> dict[str, Any]:
            size = int(self.headers.get("Content-Length", "0") or "0")
            if size <= 0:
                return {}
            data = json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Request body must be a JSON object")
            return data

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path == "/healthz":
                    snap = engine.registry.snapshot()
                    self._emit(
                        HTTPStatus.OK,
                        True,
                        {
                            "service": "carpool_ab_arbiter",
                            "global_config_hash": snap.global_config_hash,
                            "layer_count": len(snap.layers),
                            "active_trips": len(engine.breaker.active_trips()),
                        },
                    )
                    return
                if path == "/routes":
                    self._emit(HTTPStatus.OK, True, {"routes": AB_ROUTES})
                    return
                if path == "/ab/registry/active":
                    snap = engine.registry.snapshot()
                    self._emit(
                        HTTPStatus.OK,
                        True,
                        {
                            "registry": snap.to_dict(),
                            "tripped_arms": [t.to_dict() for t in engine.breaker.active_trips()],
                        },
                    )
                    return
                if path == "/ab/route/decision":
                    rid = (qs.get("request_id") or [None])[0]
                    chash = (qs.get("config_hash") or [None])[0]
                    if not rid:
                        self._emit(HTTPStatus.BAD_REQUEST, False, {"error_code": "MISSING_REQUEST_ID"})
                        return
                    replay = engine.replay_decision(rid, config_hash=chash)
                    if replay is None:
                        self._emit(HTTPStatus.NOT_FOUND, False, {"error_code": "DECISION_NOT_FOUND", "request_id": rid})
                        return
                    self._emit(HTTPStatus.OK, True, replay)
                    return
                if path == "/ab/ledger/records":
                    lim = int((qs.get("limit") or ["50"])[0])
                    corridor = (qs.get("corridor") or [None])[0]
                    request_id = (qs.get("request_id") or [None])[0]
                    self._emit(
                        HTTPStatus.OK,
                        True,
                        {
                            "summary": engine.ledger.summarize(limit=lim).to_dict(),
                            "corridors": engine.ledger.corridor_breakdown(),
                            "entries": [
                                e.to_dict()
                                for e in engine.ledger.list_entries(
                                    limit=lim, corridor=corridor, request_id=request_id
                                )
                            ],
                        },
                    )
                    return
                self._emit(HTTPStatus.NOT_FOUND, False, {"error_code": "NOT_FOUND", "path": path})
            except ArbiterStoreError as exc:
                self._emit(HTTPStatus.BAD_REQUEST, False, {"error_code": type(exc).__name__, "detail": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                body = self._parse_body()
                if path == "/ab/registry/publish":
                    layer = body.get("layer", body)
                    exp_rev = body.get("expected_revision")
                    self._emit(HTTPStatus.OK, True, engine.publish_layer_config(layer, expected_revision=exp_rev))
                    return
                if path == "/ab/route/assign":
                    self._emit(HTTPStatus.OK, True, engine.assign_ride_request(body))
                    return
                if path == "/ab/srm/evaluate":
                    res = engine.evaluate_srm(
                        layer_id=str(body["layer_id"]),
                        observed_counts=dict(body["observed_counts"]),
                        use_logit_weights=bool(body.get("use_logit_weights", False)),
                    )
                    self._emit(HTTPStatus.OK, True, res)
                    return
                if path == "/ab/breaker/evaluate":
                    self._emit(HTTPStatus.OK, True, engine.evaluate_noshow_breaker(body))
                    return
                if path == "/ab/cuped/estimate":
                    res = engine.estimate_cuped(
                        observations=list(body.get("observations") or []),
                        control_arm=str(body["control_arm"]),
                        treatment_arm=str(body["treatment_arm"]),
                        assign_ts=int(body["assign_ts"]),
                    )
                    self._emit(HTTPStatus.OK, True, res)
                    return
                self._emit(HTTPStatus.NOT_FOUND, False, {"error_code": "NOT_FOUND", "path": path})
            except RegistryConflictError as exc:
                self._emit(HTTPStatus.CONFLICT, False, {"error_code": type(exc).__name__, "detail": str(exc)})
            except (AllocationBudgetError, BucketBoundaryError, ArbiterStoreError, ValueError, KeyError, json.JSONDecodeError) as exc:
                self._emit(HTTPStatus.BAD_REQUEST, False, {"error_code": type(exc).__name__, "detail": str(exc)})

    return ArbiterHttpHandler


def launch_ab_server(
    host: str = "0.0.0.0",
    port: int = 8000,
    db_path: str | None = None,
) -> tuple[ThreadingHTTPServer, CarpoolAbEngine]:
    resolved_db = db_path or os.environ.get("CARPOOL_AB_DB") or "/tmp/carpool_arbiter.db"
    engine = CarpoolAbEngine(resolved_db)
    httpd = ThreadingHTTPServer((host, port), build_arbiter_handler(engine))
    return httpd, engine


def serve_forever() -> int:
    host = os.environ.get("CARPOOL_AB_HOST", "0.0.0.0")
    port = int(os.environ.get("CARPOOL_AB_PORT", "8000"))
    httpd, _ = launch_ab_server(host=host, port=port)

    def _on_signal(_sig: int, _frame: Any) -> None:
        httpd.shutdown()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_forever())
