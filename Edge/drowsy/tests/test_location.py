from __future__ import annotations

import math
import tempfile
import time
import unittest
from pathlib import Path

from src.orin.location import (
    TEST_ROUTES,
    LocationForwarder,
    _epoch_seconds,
    _local_meters,
    build_test_route_samples,
    normalize_location_sample,
)


class LocationSampleTest(unittest.TestCase):
    def test_parses_server_nanosecond_timestamp(self):
        self.assertIsNotNone(
            _epoch_seconds("2026-07-31T06:42:19.494296169Z")
        )

    def test_normalizes_frontend_aliases_to_server_contract(self):
        sample = normalize_location_sample(
            {
                "lat": 37.12345678,
                "lng": 127.76543218,
                "timestamp": "2026-07-31T03:00:00Z",
                "accuracy": 4.5,
                "speed": 12.3,
                "heading": 91,
            },
            received_at=100.0,
        )

        self.assertEqual(sample["latitude"], 37.1234568)
        self.assertEqual(sample["longitude"], 127.7654322)
        self.assertEqual(sample["recordedAt"], "2026-07-31T03:00:00.000Z")
        self.assertEqual(sample["accuracy_m"], 4.5)
        self.assertEqual(sample["bearing_deg"], 91.0)

    def test_missing_recorded_at_uses_orin_receive_time(self):
        sample = normalize_location_sample(
            {"latitude": 37.0, "longitude": 127.0},
            received_at=1_785_465_600.0,
        )

        self.assertEqual(sample["recordedAt"], "2026-07-31T02:40:00.000Z")

    def test_rejects_invalid_coordinate(self):
        with self.assertRaisesRegex(ValueError, "latitude"):
            normalize_location_sample(
                {"latitude": 91, "longitude": 127},
            )


class LocationForwarderTest(unittest.TestCase):
    def test_posts_exact_external_server_contract(self):
        requests: list[dict] = []

        def post(url: str, payload: dict, timeout: float, token: str | None):
            requests.append(
                {
                    "url": url,
                    "payload": payload,
                    "timeout": timeout,
                    "token": token,
                }
            )
            return {"ok": True}

        with tempfile.TemporaryDirectory() as temp_dir:
            forwarder = LocationForwarder(
                post_url=(
                    "http://i15a403.p.ssafy.io:8080"
                    "/api/v1/driving/location"
                ),
                timeout_sec=0.5,
                api_token="token",
                log_path=Path(temp_dir) / "locations.jsonl",
                post_json=post,
            )
            forwarder.submit(
                {
                    "latitude": 37.0,
                    "longitude": 127.0,
                    "recordedAt": "2026-07-31T03:00:00Z",
                    "accuracy_m": 3,
                }
            )

            status = forwarder.forward_once()

            self.assertEqual(
                requests[0]["payload"],
                {
                    "latitude": 37.0,
                    "longitude": 127.0,
                    "deviceRecordedAt": "2026-07-31T03:00:00.000Z",
                    "accuracyMeters": 3.0,
                },
            )
            self.assertEqual(requests[0]["timeout"], 0.5)
            self.assertEqual(requests[0]["token"], "token")
            self.assertTrue(status["connected"])
            self.assertFalse(status["pending"])
            self.assertEqual(status["counters"]["forwarded"], 1)
            self.assertEqual(
                status["latest_server_response"],
                {"ok": True},
            )
            self.assertTrue(Path(status["log_path"]).exists())

    def test_fetches_eta_ranked_rest_place_recommendations(self):
        responses = [
            {
                "status": "READY",
                "recommendations": [
                    {
                        "rank": 1,
                        "placeId": 11,
                        "name": "ETA 1순위 휴식 장소",
                        "category": "DROWSINESS_SHELTER",
                        "roadDistanceMeters": 3845,
                        "straightDistanceMeters": 1250.4,
                        "etaSeconds": 682,
                        "etaMinutes": 12,
                        "reasons": [
                            "자동차로 약 12분 거리",
                            "현재 진행 방향과 가까움",
                        ],
                    },
                    {
                        "rank": 2,
                        "placeId": 12,
                        "name": "ETA 2순위 휴게소",
                        "category": "REST_AREA",
                        "etaMinutes": 15,
                    },
                ],
            }
        ]
        get_calls: list[str] = []

        def get(url: str, _timeout: float, _token: str | None):
            get_calls.append(url)
            return responses[0]

        forwarder = LocationForwarder(
            post_url="http://server/api/v1/driving/location",
            recommendations_url=(
                "http://server/api/v1/driving/recommendations"
            ),
            recommendation_interval_sec=5,
            post_json=lambda *_args: {"success": True},
            get_json=get,
        )
        forwarder.submit(
            {
                "latitude": 37.0,
                "longitude": 127.0,
                "accuracy_m": 5,
            }
        )

        forwarder.forward_once()
        self.assertEqual(get_calls, [])
        status = forwarder.refresh_recommendations(force=True)

        self.assertEqual(len(get_calls), 1)
        self.assertEqual(status["recommendations"]["status"], "READY")
        self.assertEqual(len(status["recommended_rest_places"]), 2)
        first = status["recommended_rest_place"]
        self.assertEqual(first["name"], "ETA 1순위 휴식 장소")
        self.assertEqual(first["category"], "DROWSINESS_SHELTER")
        self.assertEqual(first["distanceMeters"], 3845.0)
        self.assertEqual(first["etaMinutes"], 12.0)
        self.assertIn("현재 진행 방향", first["facilities"])

    def test_no_location_response_clears_recommendations(self):
        forwarder = LocationForwarder(
            post_url="http://server/api/v1/driving/location",
            recommendations_url=(
                "http://server/api/v1/driving/recommendations"
            ),
            post_json=lambda *_args: {"success": True},
            get_json=lambda *_args: {
                "status": "NO_LOCATION",
                "recommendations": [],
            },
        )

        status = forwarder.refresh_recommendations(force=True)

        self.assertEqual(status["recommendations"]["status"], "NO_LOCATION")
        self.assertIsNone(status["recommended_rest_place"])
        self.assertEqual(status["recommended_rest_places"], [])

    def test_fast_input_is_coalesced_to_latest_sample(self):
        posted: list[dict] = []

        def post(_url: str, payload: dict, _timeout: float, _token: str | None):
            posted.append(payload)
            return None

        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=post,
        )
        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 5}
        )
        forwarder.submit(
            {"latitude": 37.1, "longitude": 127.1, "accuracy_m": 5}
        )

        status = forwarder.forward_once()

        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0]["latitude"], 37.1)
        self.assertEqual(status["counters"]["received"], 2)
        self.assertEqual(status["counters"]["coalesced"], 1)

    def test_failed_post_keeps_pending_sample_for_retry(self):
        calls = 0

        def post(_url: str, _payload: dict, _timeout: float, _token: str | None):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TimeoutError("server unavailable")
            return {"accepted": True}

        with tempfile.TemporaryDirectory() as temp_dir:
            forwarder = LocationForwarder(
                post_url="http://server/location",
                log_path=Path(temp_dir) / "locations.jsonl",
                post_json=post,
            )
            forwarder.submit(
                {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 5}
            )

            failed = forwarder.forward_once()
            succeeded = forwarder.forward_once()

            self.assertFalse(failed["connected"])
            self.assertTrue(failed["pending"])
            self.assertEqual(failed["availability"], "ERROR")
            self.assertTrue(succeeded["connected"])
            self.assertFalse(succeeded["pending"])
            self.assertEqual(succeeded["counters"]["forwarded"], 1)

    def test_local_diagnostic_window_keeps_only_recent_received_samples(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            window_sec=0.1,
            post_json=lambda *_args: None,
        )
        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 5}
        )
        time.sleep(0.12)
        forwarder.submit(
            {"latitude": 37.1, "longitude": 127.1, "accuracy_m": 5}
        )

        status = forwarder.status()

        self.assertEqual(status["samples_in_window"], 1)
        self.assertTrue(status["server_computes_direction"])

    def test_phone_heartbeat_interval_keeps_parked_input_fresh(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            send_interval_sec=1.0,
            phone_interval_sec=30.0,
            post_json=lambda *_args: {"success": True},
        )
        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 5}
        )
        forwarder.forward_once()

        status = forwarder.status()

        # A parked phone sends one fix per 30 s, so the 1 Hz forward interval
        # must not decide when that input counts as stale.
        self.assertEqual(status["phone_interval_sec"], 30.0)
        self.assertEqual(status["input_stale_after_sec"], 45.0)
        self.assertTrue(status["input_fresh"])
        self.assertEqual(status["availability"], "READY")

    def test_faster_phone_input_keeps_the_tight_stale_threshold(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            send_interval_sec=1.0,
            phone_interval_sec=1.0,
            post_json=lambda *_args: {"success": True},
        )

        self.assertEqual(forwarder.status()["input_stale_after_sec"], 3.0)

    def test_records_browser_gps_diagnostic_without_fake_sample(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "locations.jsonl"
            forwarder = LocationForwarder(
                post_url="http://server/location",
                log_path=log_path,
            )

            status = forwarder.record_client_diagnostic(
                {
                    "stage": "position_error",
                    "secure_context": False,
                    "geolocation_available": True,
                    "permission_state": "denied",
                    "error_code": 1,
                    "error_message": "Only secure origins are allowed",
                    "ignored": "not persisted",
                }
            )

            self.assertEqual(status["availability"], "WAITING_FOR_GPS")
            self.assertEqual(status["counters"]["received"], 0)
            self.assertEqual(status["counters"]["client_diagnostics"], 1)
            self.assertFalse(
                status["client_diagnostic"]["secure_context"]
            )
            self.assertNotIn("ignored", status["client_diagnostic"])
            self.assertIn(
                "location_client_diagnostic",
                log_path.read_text(encoding="utf-8"),
            )

    def test_gyeongbu_test_route_posts_directional_samples_and_fetches_result(self):
        posted: list[dict] = []

        def post(_url: str, payload: dict, _timeout: float, _token: str | None):
            posted.append(payload)
            return {"success": True}

        forwarder = LocationForwarder(
            post_url="http://server/location",
            recommendations_url="http://server/recommendations",
            post_json=post,
            get_json=lambda *_args: {
                "status": "READY",
                "recommendations": [
                    {
                        "rank": 1,
                        "name": "기흥휴게소",
                        "category": "REST_AREA",
                        "roadDistanceMeters": 600,
                        "etaMinutes": 1,
                        "directionBand": "FORWARD",
                    }
                ],
            },
        )

        started = forwarder.start_test_route(interval_sec=0.01)
        self.assertTrue(started["running"])
        deadline = time.time() + 2.0
        while (
            forwarder.test_simulation_status()["running"]
            and time.time() < deadline
        ):
            time.sleep(0.01)
        simulation = forwarder.test_simulation_status()
        forwarder.stop()

        self.assertTrue(simulation["completed"])
        self.assertEqual(simulation["sample_index"], 16)
        self.assertEqual(len(posted), 16)
        self.assertGreater(posted[0]["latitude"], posted[-1]["latitude"])
        self.assertLess(posted[0]["longitude"], posted[-1]["longitude"])
        self.assertEqual(
            simulation["recommended_rest_place"]["name"],
            "기흥휴게소",
        )
        self.assertEqual(simulation["recommendation_status"], "READY")

    def test_omits_device_time_when_orin_stamped_the_sample(self):
        posted: list[dict] = []
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda _url, payload, *_rest: posted.append(payload),
        )

        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 5}
        )
        forwarder.forward_once()

        # Jetson has no RTC; forwarding its own clock as deviceRecordedAt would
        # log a false skew warning on the server for every coordinate.
        self.assertEqual(
            posted[0],
            {"latitude": 37.0, "longitude": 127.0, "accuracyMeters": 5.0},
        )

    def test_drops_fixes_the_server_cannot_use_for_estimation(self):
        posted: list[dict] = []
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda _url, payload, *_rest: posted.append(payload),
        )

        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 51}
        )
        forwarder.submit({"latitude": 37.1, "longitude": 127.1})
        status = forwarder.forward_once()

        # Neither fix may reach the buffer: one is too coarse, and the other
        # would be treated as accurate without limit for lacking the field.
        self.assertEqual(posted, [])
        self.assertEqual(status["counters"]["received"], 0)
        self.assertEqual(status["counters"]["dropped_low_accuracy"], 1)
        self.assertEqual(status["counters"]["dropped_missing_accuracy"], 1)
        self.assertEqual(status["availability"], "WAITING_FOR_GPS")
        self.assertEqual(status["max_accuracy_m"], 50.0)

    def test_accepts_a_fix_at_the_accuracy_limit(self):
        posted: list[dict] = []
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda _url, payload, *_rest: posted.append(payload),
        )

        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 50}
        )
        forwarder.forward_once()

        self.assertEqual(posted[0]["accuracyMeters"], 50.0)

    def test_device_clock_skew_comes_from_the_post_receipt(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda *_args: {
                "success": True,
                "data": {
                    "accepted": True,
                    "receivedAt": "2026-08-05T03:29:01.628Z",
                    "deviceClockSkewSeconds": -20.5,
                },
                "error": None,
            },
        )

        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 5}
        )
        status = forwarder.forward_once()

        self.assertEqual(status["device_clock_skew_sec"], -20.5)
        self.assertEqual(status["device_clock_skew_exceeded_count"], 1)

    def test_recommendation_snapshot_freshness_is_exposed(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            recommendations_url="http://server/recommendations",
            post_json=lambda *_args: {"success": True},
            get_json=lambda *_args: {
                "status": "READY",
                "generatedAt": "2026-08-05T03:31:41.793Z",
                "cached": True,
                "snapshotAgeMillis": 5541,
                "stale": False,
                "directionContextAvailable": True,
                "directionApplied": False,
                "recommendations": [
                    {"rank": 1, "name": "서울만남(부산)휴게소", "etaMinutes": 15}
                ],
            },
        )

        status = forwarder.refresh_recommendations(force=True)

        recommendations = status["recommendations"]
        self.assertTrue(recommendations["cached"])
        self.assertFalse(recommendations["stale"])
        self.assertEqual(recommendations["snapshot_age_ms"], 5541)
        self.assertTrue(recommendations["direction_context_available"])
        # A snapshot computed without a bearing must stay recognisable so the
        # spoken reply does not present a rest area behind the driver.
        self.assertFalse(recommendations["direction_applied"])
        self.assertFalse(status["direction_applied"])

    def test_recommendation_snapshot_does_not_date_the_server_clock(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            recommendations_url="http://server/recommendations",
            post_json=lambda *_args: {"success": True},
            get_json=lambda *_args: {
                "status": "READY",
                # 30 seconds in the past: ADR-020 pre-computes the snapshot.
                "generatedAt": "2000-01-01T00:00:00Z",
                "snapshotAgeMillis": 30000,
                "recommendations": [],
            },
        )

        status = forwarder.refresh_recommendations(force=True)

        self.assertEqual(status["server_clock_offset_sec"], 0.0)
        self.assertIsNone(status["server_clock_synced_at"])

    def test_measured_input_interval_is_reported(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            send_interval_sec=1.0,
            post_json=lambda *_args: {"success": True},
        )

        forwarder.submit(
            {"latitude": 37.0, "longitude": 127.0, "accuracy_m": 5}
        )
        time.sleep(0.05)
        forwarder.submit(
            {"latitude": 37.1, "longitude": 127.1, "accuracy_m": 5}
        )

        interval = forwarder.status()["input_interval"]

        self.assertEqual(interval["samples"], 2)
        self.assertGreaterEqual(interval["mean_sec"], 0.05)
        self.assertEqual(interval["over_send_interval"], 0)

    def test_cheonan_route_replays_ten_minutes_from_the_approach_band(self):
        samples = build_test_route_samples(
            {**TEST_ROUTES["gyeongbu_cheonan_southbound"], "interval_sec": 1.0}
        )

        # 5 km of approach at 90 km/h; a ten-minute replay wraps three times.
        self.assertEqual(len(samples), 200)
        manghyang = (36.854892, 127.181208)
        distances = [
            math.hypot(
                *_local_meters(
                    manghyang,
                    (sample["latitude"], sample["longitude"]),
                )
            )
            for sample in samples
        ]
        # Staying inside 3-8 km is what keeps the server's road distance and
        # ETA monotonic; outside it the demo numbers stop making sense.
        self.assertLess(max(distances), 8100.0)
        self.assertGreater(min(distances), 2900.0)
        # Closing on the service area, not driving away from it.
        self.assertLess(distances[-1], distances[0])
        self.assertTrue(
            all(
                150.0 <= sample["bearing_deg"] <= 250.0
                for sample in samples
            )
        )

    def test_cheonan_replay_defaults_to_a_ten_minute_wrapping_run(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda *_args: {"success": True},
        )

        status = forwarder.start_test_route(route_id="cheonan")
        try:
            self.assertEqual(status["total_samples"], 600)
            self.assertEqual(status["route_samples"], 200)
            self.assertTrue(status["loop"])
            self.assertEqual(status["speed_kmh"], 90.0)
        finally:
            forwarder.stop_test_route()
            forwarder.stop()

    def test_short_route_definition_is_unchanged(self):
        samples = build_test_route_samples(
            {**TEST_ROUTES["gyeongbu_giheung_southbound"], "interval_sec": 1.0}
        )

        self.assertEqual(len(samples), 16)
        self.assertAlmostEqual(samples[0]["latitude"], 37.2414432)
        self.assertAlmostEqual(samples[-1]["latitude"], 37.2386738)
        self.assertEqual(samples[0]["bearing_deg"], 169.1)

    def test_replay_wraps_to_the_first_coordinate_when_it_runs_out(self):
        posted: list[dict] = []
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda _url, payload, *_rest: posted.append(payload),
            get_json=lambda *_args: {"status": "READY", "recommendations": []},
            recommendations_url="http://server/recommendations",
        )

        forwarder.start_test_route(
            route_id="giheung",
            interval_sec=0.01,
            duration_sec=0.25,
            loop=True,
        )
        deadline = time.monotonic() + 10.0
        while (
            forwarder.test_simulation_status()["running"]
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        simulation = forwarder.test_simulation_status()
        forwarder.stop()

        self.assertTrue(simulation["completed"])
        self.assertEqual(simulation["total_samples"], 25)
        self.assertEqual(simulation["route_samples"], 16)
        self.assertEqual(simulation["loops_completed"], 1)
        self.assertEqual(len(posted), 25)
        # Sample 17 restarts the route rather than ending the replay.
        self.assertEqual(posted[16]["latitude"], posted[0]["latitude"])
        self.assertEqual(posted[16]["longitude"], posted[0]["longitude"])

    def test_unlimited_replay_keeps_cycling_until_stopped(self):
        posted: list[dict] = []
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda _url, payload, *_rest: posted.append(payload),
        )

        status = forwarder.start_test_route(
            route_id="giheung",
            interval_sec=0.01,
            duration_sec=0,
            loop=True,
        )
        try:
            self.assertTrue(status["unlimited"])
            self.assertEqual(status["total_samples"], 0)
            deadline = time.monotonic() + 5.0
            while (
                forwarder.test_simulation_status()["loops_completed"] < 2
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            running = forwarder.test_simulation_status()
            self.assertTrue(running["running"])
            self.assertGreaterEqual(running["loops_completed"], 2)
        finally:
            stopped = forwarder.stop_test_route()
            forwarder.stop()

        self.assertFalse(stopped["running"])
        self.assertTrue(stopped["cancelled"])
        self.assertGreater(len(posted), 32)

    def test_unlimited_replay_requires_looping(self):
        forwarder = LocationForwarder(post_url="http://server/location")

        with self.assertRaisesRegex(ValueError, "unlimited"):
            forwarder.start_test_route(
                route_id="giheung",
                duration_sec=0,
                loop=False,
            )

    def test_phone_gps_is_ignored_while_a_route_replays(self):
        posted: list[dict] = []
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda _url, payload, *_rest: posted.append(payload),
        )

        forwarder.start_test_route(
            route_id="cheonan",
            interval_sec=0.01,
            duration_sec=0,
        )
        try:
            time.sleep(0.05)
            # A real phone connecting mid-demo must not reach the server.
            status = forwarder.submit(
                {
                    "latitude": 37.4979,
                    "longitude": 127.0276,
                    "accuracy_m": 8,
                    "source": "phone_gps",
                }
            )
            self.assertGreaterEqual(
                status["simulation"]["suppressed_phone_samples"]
                if "simulation" in status
                else forwarder.test_simulation_status()[
                    "suppressed_phone_samples"
                ],
                1,
            )
        finally:
            forwarder.stop_test_route()
            forwarder.stop()

        self.assertTrue(posted)
        self.assertTrue(
            all(
                abs(payload["latitude"] - 37.4979) > 0.001
                for payload in posted
            ),
            "phone coordinates leaked into the forwarded stream",
        )

    def test_giheung_approach_stops_before_the_router_inflates(self):
        samples = build_test_route_samples(
            {**TEST_ROUTES["gyeongbu_giheung_approach"], "interval_sec": 1.0}
        )

        # 4.5 km at 90 km/h: the band where the server's road distance falls
        # cleanly from 10.8 km to 5.0 km.
        self.assertEqual(len(samples), 180)
        self.assertAlmostEqual(samples[0]["latitude"], 37.3089153, places=6)
        self.assertAlmostEqual(samples[0]["longitude"], 127.0863246, places=6)
        arrival = (37.235102, 127.105204)
        first = math.hypot(
            *_local_meters(
                arrival,
                (samples[0]["latitude"], samples[0]["longitude"]),
            )
        )
        last = math.hypot(
            *_local_meters(
                arrival,
                (samples[-1]["latitude"], samples[-1]["longitude"]),
            )
        )
        self.assertGreater(first, 8000.0)
        self.assertGreater(last, 3500.0)
        self.assertLess(last, first)

    def test_rest_areas_behind_the_driver_lose_their_rank(self):
        forwarder = LocationForwarder(
            post_url="http://server/location",
            recommendations_url="http://server/recommendations",
            post_json=lambda *_args: {"success": True},
            get_json=lambda *_args: {
                "status": "READY",
                "directionApplied": True,
                "recommendations": [
                    {
                        "rank": 1,
                        "name": "죽전(서울)휴게소",
                        "directionBand": "REAR",
                        "etaMinutes": 6,
                    },
                    {
                        "rank": 2,
                        "name": "기흥복합휴게소",
                        "directionBand": "FORWARD",
                        "etaMinutes": 9,
                    },
                ],
            },
        )

        status = forwarder.refresh_recommendations(force=True)

        # The server can rank a rest area behind the driver first when it is
        # closer by road; the driver cannot stop there.
        self.assertEqual(
            status["recommended_rest_place"]["name"],
            "기흥복합휴게소",
        )
        self.assertEqual(len(status["recommended_rest_places"]), 1)

    def test_arrival_cut_loops_the_entrance_so_the_snapshot_catches_up(self):
        posted: list[dict] = []
        forwarder = LocationForwarder(
            post_url="http://server/location",
            post_json=lambda _url, payload, *_rest: posted.append(payload),
        )

        simulation = forwarder.jump_to_arrival()
        try:
            self.assertEqual(
                simulation["route_id"],
                "gyeongbu_giheung_arrival",
            )
            # Looping forever: the server only recomputes the recommendation
            # snapshot every 30 s, so the entrance has to stay occupied.
            self.assertTrue(simulation["unlimited"])
            self.assertTrue(simulation["loop"])
            deadline = time.monotonic() + 5.0
            while not posted and time.monotonic() < deadline:
                time.sleep(0.05)
        finally:
            forwarder.stop_test_route()
            forwarder.stop()

        self.assertTrue(posted)
        entrance = (37.2388494, 127.1053553)
        self.assertTrue(
            all(
                math.hypot(
                    *_local_meters(
                        entrance,
                        (payload["latitude"], payload["longitude"]),
                    )
                )
                <= 260.0
                for payload in posted
            )
        )

    def test_unknown_route_is_rejected(self):
        forwarder = LocationForwarder(post_url="http://server/location")

        with self.assertRaisesRegex(ValueError, "unknown route"):
            forwarder.start_test_route(route_id="tokyo")

    def test_unconfigured_forwarder_is_disabled(self):
        forwarder = LocationForwarder(post_url=None)

        status = forwarder.status()

        self.assertFalse(status["configured"])
        self.assertEqual(status["availability"], "DISABLED")


if __name__ == "__main__":
    unittest.main()
