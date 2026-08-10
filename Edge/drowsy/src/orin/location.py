from __future__ import annotations

"""Receive phone GPS samples and forward the latest sample to the server at 1 Hz."""

import json
import math
import os
import re
import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen


PostJson = Callable[[str, dict[str, Any], float, str | None], Any]
GetJson = Callable[[str, float, str | None], Any]

# OpenStreetMap ways 43947362 and 43947358, Gyeongbu Expressway southbound
# immediately before the Giheung Service Area exit. Sixteen 1 Hz samples
# cover about 315 metres in 15 seconds (roughly 76 km/h), ending before the
# exit so the demo recommendation remains ahead of the vehicle.
GYEONGBU_SOUTHBOUND_TEST_ROUTE = (
    (37.2414432, 127.1046508),
    (37.2386738, 127.1054030),
)
GYEONGBU_TEST_SAMPLE_COUNT = 16
GYEONGBU_TEST_SOURCE = "test:gyeongbu_southbound"

# Gyeongbu Expressway southbound through Cheonan. The middle waypoint is the
# coordinate the application server itself holds for the Manghyang (Busan-bound)
# service area, and the corridor bearing comes from the line between that and
# the Ipjang Geobong Grape service area, so the route tracks the real
# carriageway and the routing engine snaps to it.
#
# The span is the approach band 8 km to 3 km short of Manghyang, both bounds
# measured against the live server:
#   - further north than 8 km puts the vehicle within a few km of the Jungbu
#     Expressway, whose Anseong service area then outranks Manghyang for
#     minutes at a time;
#   - closer than 3 km, routing snaps to the Seoul-bound carriageway and the
#     road distance jumps from 1.7 km to 14.6 km (a U-turn at the next
#     interchange), which makes the demo ETA meaningless.
# The band is 5 km, so a ten-minute replay at 90 km/h wraps three times, each
# pass showing the service area closing from about 10 km to 7 km by road.
CHEONAN_SOUTHBOUND_WAYPOINTS = (
    (36.9263978, 127.1901758),
    (36.8817067, 127.1845709),
)
CHEONAN_TEST_SOURCE = "test:gyeongbu_cheonan_southbound"

# Gyeongbu Expressway southbound approaching the Giheung service area, whose
# coordinate the application server holds at (37.235102, 127.105204). Measured
# against the live server, its road distance falls cleanly from 8 km to 3.5 km
# out (10.8 km -> 5.0 km by road, ETA 21 -> 7 min) and then inflates: at 1.4 km
# out it answers 6.3 km, at 240 m out 7.4 km, because the router picks a route
# that misses the exit ramp. Within about 50 m it is correct again (667 m).
# So the demo drives the clean band and jumps to GIHEUNG_ARRIVAL_POINT for the
# arrival shot. Manghyang near Cheonan behaves the same way, and nudging the
# line onto the southbound carriageway did not help - this is server side.
GIHEUNG_APPROACH_WAYPOINTS = (
    (37.3089153, 127.0863246),
    (37.2694044, 127.0970562),
)
GIHEUNG_ARRIVAL_POINT = (37.2388494, 127.1053553)
# The last 250 m into the entrance at 30 km/h. Replayed on a loop so the vehicle
# keeps a live bearing at the entrance: a stationary hold would make the server
# drop directionApplied, and a single coordinate would not survive the 30 s
# recommendation snapshot cycle.
GIHEUNG_ARRIVAL_WAYPOINTS = (
    (37.2410444, 127.1047591),
    GIHEUNG_ARRIVAL_POINT,
)
GIHEUNG_APPROACH_SOURCE = "test:gyeongbu_giheung_approach"

TEST_ROUTES: dict[str, dict[str, Any]] = {
    "gyeongbu_giheung_southbound": {
        "route_name": "경부고속도로 기흥휴게소 부근 남행",
        "direction": "BUSAN_BOUND",
        "source": GYEONGBU_TEST_SOURCE,
        "waypoints": GYEONGBU_SOUTHBOUND_TEST_ROUTE,
        "sample_count": GYEONGBU_TEST_SAMPLE_COUNT,
        "speed_mps": 21.0,
        "bearing_deg": 169.1,
        "loop": False,
    },
    "gyeongbu_giheung_approach": {
        "route_name": "경부고속도로 기흥복합휴게소 8km 전 접근 남행",
        "direction": "BUSAN_BOUND",
        "source": GIHEUNG_APPROACH_SOURCE,
        "waypoints": GIHEUNG_APPROACH_WAYPOINTS,
        "duration_sec": 600.0,
        "default_run_sec": 180.0,
        "speed_mps": 25.0,
        "loop": True,
    },
    "gyeongbu_giheung_arrival": {
        "route_name": "경부고속도로 기흥복합휴게소 진입 250m",
        "direction": "BUSAN_BOUND",
        "source": GIHEUNG_APPROACH_SOURCE,
        "waypoints": GIHEUNG_ARRIVAL_WAYPOINTS,
        "duration_sec": 60.0,
        "speed_mps": 8.33,
        "loop": True,
    },
    "gyeongbu_cheonan_southbound": {
        "route_name": "경부고속도로 천안 망향휴게소 부근 남행",
        "direction": "BUSAN_BOUND",
        "source": CHEONAN_TEST_SOURCE,
        "waypoints": CHEONAN_SOUTHBOUND_WAYPOINTS,
        # duration_sec caps coordinate generation; the polyline runs out first.
        # default_run_sec is how long a replay lasts, wrapping as needed.
        "duration_sec": 600.0,
        "default_run_sec": 600.0,
        "speed_mps": 25.0,
        "loop": True,
    },
}
TEST_ROUTE_ALIASES = {
    "giheung": "gyeongbu_giheung_southbound",
    "giheung-approach": "gyeongbu_giheung_approach",
    "approach": "gyeongbu_giheung_approach",
    "arrival": "gyeongbu_giheung_arrival",
    "cheonan": "gyeongbu_cheonan_southbound",
}
DEFAULT_TEST_ROUTE_ID = "gyeongbu_giheung_southbound"

_METERS_PER_DEGREE_LATITUDE = 111_320.0


def resolve_test_route_id(route_id: str | None) -> str:
    if not route_id:
        return DEFAULT_TEST_ROUTE_ID
    key = str(route_id).strip()
    key = TEST_ROUTE_ALIASES.get(key, key)
    if key not in TEST_ROUTES:
        raise ValueError(
            f"unknown route: {route_id}; "
            f"available={sorted(TEST_ROUTES) + sorted(TEST_ROUTE_ALIASES)}"
        )
    return key


def _local_meters(
    origin: tuple[float, float],
    point: tuple[float, float],
) -> tuple[float, float]:
    """Flat-earth offset in metres; exact enough over a few tens of km."""

    scale = math.cos(math.radians(origin[0]))
    return (
        (point[0] - origin[0]) * _METERS_PER_DEGREE_LATITUDE,
        (point[1] - origin[1]) * _METERS_PER_DEGREE_LATITUDE * scale,
    )


def _bearing_degrees(
    start: tuple[float, float],
    end: tuple[float, float],
) -> float:
    north, east = _local_meters(start, end)
    if north == 0.0 and east == 0.0:
        return 0.0
    return round(math.degrees(math.atan2(east, north)) % 360.0, 1)


def build_test_route_samples(route: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand a route definition into the 1 Hz coordinates it will replay.

    ``sample_count`` keeps the original short demo bit-for-bit: the polyline is
    split into that many evenly spaced points. Otherwise the vehicle walks the
    polyline at ``speed_mps`` for ``duration_sec``, which is what makes a
    ten-minute replay possible from a handful of waypoints.
    """

    waypoints = [tuple(point) for point in route["waypoints"]]
    if len(waypoints) < 2:
        raise ValueError("a route needs at least two waypoints")
    speed = float(route.get("speed_mps") or 25.0)

    sample_count = route.get("sample_count")
    if sample_count:
        total = int(sample_count)
        start, end = waypoints[0], waypoints[-1]
        bearing = route.get("bearing_deg")
        if bearing is None:
            bearing = _bearing_degrees(start, end)
        return [
            {
                "latitude": start[0] + (end[0] - start[0]) * index / (total - 1),
                "longitude": start[1]
                + (end[1] - start[1]) * index / (total - 1),
                "bearing_deg": float(bearing),
                "speed_mps": speed,
            }
            for index in range(total)
        ]

    interval = float(route.get("interval_sec") or 1.0)
    step_m = max(1.0, speed * interval)
    wanted = max(2, int(round(float(route.get("duration_sec") or 600.0) / interval)))

    samples: list[dict[str, Any]] = []
    segment_index = 0
    travelled_in_segment = 0.0
    while len(samples) < wanted and segment_index < len(waypoints) - 1:
        start = waypoints[segment_index]
        end = waypoints[segment_index + 1]
        north, east = _local_meters(start, end)
        segment_m = math.hypot(north, east)
        if segment_m <= 0.0:
            segment_index += 1
            continue
        bearing = _bearing_degrees(start, end)
        while travelled_in_segment <= segment_m and len(samples) < wanted:
            ratio = travelled_in_segment / segment_m
            samples.append(
                {
                    "latitude": start[0] + (end[0] - start[0]) * ratio,
                    "longitude": start[1] + (end[1] - start[1]) * ratio,
                    "bearing_deg": bearing,
                    "speed_mps": speed,
                }
            )
            travelled_in_segment += step_m
        travelled_in_segment -= segment_m
        segment_index += 1
    return samples


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _epoch_seconds(value: Any) -> float | None:
    number = _finite_number(value)
    if number is not None:
        if number > 10_000_000_000:
            number /= 1000.0
        return number
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # Java/Spring commonly emits nanoseconds, while the Python version on the
    # Jetson accepts at most microseconds.
    text = re.sub(r"(\.\d{6})\d+([+-]\d{2}:\d{2})$", r"\1\2", text)
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _iso_utc(epoch_seconds: float) -> str:
    return (
        datetime.fromtimestamp(epoch_seconds, tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def normalize_location_sample(
    payload: dict[str, Any],
    *,
    received_at: float | None = None,
) -> dict[str, Any]:
    """Validate frontend aliases and produce the exact external POST contract."""

    latitude = _finite_number(payload.get("latitude", payload.get("lat")))
    longitude = _finite_number(
        payload.get("longitude", payload.get("lng", payload.get("lon")))
    )
    if latitude is None or not -90.0 <= latitude <= 90.0:
        raise ValueError("latitude must be between -90 and 90")
    if longitude is None or not -180.0 <= longitude <= 180.0:
        raise ValueError("longitude must be between -180 and 180")

    recorded_raw = payload.get(
        "recordedAt",
        payload.get(
            "recorded_at",
            payload.get("captured_at", payload.get("timestamp")),
        ),
    )
    recorded_epoch = _epoch_seconds(recorded_raw)
    if recorded_raw is not None and recorded_epoch is None:
        raise ValueError("recordedAt must be an ISO-8601 or epoch timestamp")
    # Jetson has no RTC and may run tens of seconds off, so a locally stamped
    # fallback must never be forwarded as if the phone had reported it.
    from_device = recorded_epoch is not None
    if recorded_epoch is None:
        recorded_epoch = received_at if received_at is not None else time.time()

    received_epoch = received_at if received_at is not None else time.time()
    accuracy = _finite_number(
        payload.get("accuracy_m", payload.get("accuracy"))
    )
    speed = _finite_number(payload.get("speed_mps", payload.get("speed")))
    bearing = _finite_number(
        payload.get("bearing_deg", payload.get("heading"))
    )
    source = str(payload.get("source") or "phone_gps").strip()[:64]
    return {
        "sample_id": uuid.uuid4().hex,
        "latitude": round(latitude, 7),
        "longitude": round(longitude, 7),
        "recordedAt": _iso_utc(recorded_epoch),
        "recorded_at_from_device": from_device,
        "recorded_at_epoch": recorded_epoch,
        "received_at_epoch": received_epoch,
        "accuracy_m": round(accuracy, 3) if accuracy is not None else None,
        "speed_mps": round(speed, 3) if speed is not None else None,
        "bearing_deg": round(bearing, 3) if bearing is not None else None,
        "source": source,
    }


class LocationForwarder:
    """Coalesce phone GPS input and POST one latest coordinate per interval.

    The application server owns the rolling 15-second direction estimation.
    Orin keeps the same short window only for delivery diagnostics and never
    derives a competing direction value.
    """

    def __init__(
        self,
        *,
        post_url: str | None,
        recommendations_url: str | None = None,
        send_interval_sec: float = 1.0,
        phone_interval_sec: float = 1.0,
        recommendation_interval_sec: float = 5.0,
        window_sec: float = 15.0,
        max_accuracy_m: float = 50.0,
        timeout_sec: float = 0.8,
        recommendation_timeout_sec: float = 5.0,
        api_token: str | None = None,
        log_path: str | Path | None = None,
        post_json: PostJson | None = None,
        get_json: GetJson | None = None,
    ):
        self.post_url = str(post_url or "").strip()
        self.recommendations_url = str(
            recommendations_url or ""
        ).strip()
        self.send_interval_sec = max(0.1, float(send_interval_sec))
        self.phone_interval_sec = max(0.1, float(phone_interval_sec))
        self.recommendation_interval_sec = max(
            0.5,
            float(recommendation_interval_sec),
        )
        self.window_sec = max(0.1, float(window_sec))
        # The application server ignores fixes worse than this for state
        # estimation but still spends a buffer slot on them, so drop them here.
        # Zero or a negative value disables the filter for offline replays.
        self.max_accuracy_m = float(max_accuracy_m)
        self.timeout_sec = max(0.1, float(timeout_sec))
        self.recommendation_timeout_sec = max(
            0.1,
            float(recommendation_timeout_sec),
        )
        self.api_token = str(api_token or "").strip() or None
        self.log_path = Path(
            log_path
            or os.environ.get(
                "ILONA_LOCATION_LOG",
                Path(__file__).resolve().parents[2]
                / "logs"
                / "location_events.jsonl",
            )
        ).expanduser()
        self._post_json = post_json or self._default_post_json
        self._get_json = get_json or self._default_get_json
        self._lock = threading.RLock()
        self._forward_lock = threading.Lock()
        self._stop = threading.Event()
        self._recommendation_wakeup = threading.Event()
        self._thread: threading.Thread | None = None
        self._recommendation_thread: threading.Thread | None = None
        self._running = False
        self._connected = False
        self._pending: dict[str, Any] | None = None
        self._window: list[dict[str, Any]] = []
        self._latest_forwarded: dict[str, Any] | None = None
        self._latest_server_response: Any = None
        self._latest_recommendations_response: Any = None
        self._recommended_rest_places: list[dict[str, Any]] = []
        self._last_receive_at: float | None = None
        self._last_attempt_at: float | None = None
        self._last_success_at: float | None = None
        self._last_error: str | None = None
        self._last_recommendation_attempt_at: float | None = None
        self._last_recommendation_success_at: float | None = None
        self._last_recommendation_error: str | None = None
        self._received_count = 0
        self._forwarded_count = 0
        self._failed_count = 0
        self._coalesced_count = 0
        self._dropped_low_accuracy_count = 0
        self._dropped_missing_accuracy_count = 0
        self._recommendation_success_count = 0
        self._recommendation_failed_count = 0
        self._client_diagnostic_count = 0
        self._latest_client_diagnostic: dict[str, Any] | None = None
        self._server_clock_offset_sec = 0.0
        self._server_clock_synced_at: float | None = None
        self._device_clock_skew_sec: float | None = None
        self._device_clock_skew_exceeded_count = 0
        self._test_simulation_stop = threading.Event()
        self._test_simulation_thread: threading.Thread | None = None
        self._test_simulation: dict[str, Any] = {
            "running": False,
            "completed": False,
            "cancelled": False,
            "route_id": "gyeongbu_giheung_southbound",
            "route_name": "경부고속도로 기흥휴게소 부근 남행",
            "direction": "BUSAN_BOUND",
            "sample_index": 0,
            "total_samples": GYEONGBU_TEST_SAMPLE_COUNT,
            "interval_sec": 1.0,
            "started_at": None,
            "completed_at": None,
            "latest_sample": None,
            "recommended_rest_place": None,
            "recommendation_status": None,
            "suppressed_phone_samples": 0,
            "server_clock_offset_sec": None,
            "error": None,
        }

    @property
    def configured(self) -> bool:
        return bool(self.post_url)

    @property
    def input_stale_after_sec(self) -> float:
        """Age at which phone input stops counting as fresh.

        The phone guarantees one fix per ``phone_interval_sec`` even while the
        vehicle is parked, so a threshold derived only from the 1 Hz forward
        interval would report ``STALE`` between two healthy phone heartbeats.
        """

        return max(
            3.0,
            self.send_interval_sec * 3.0,
            self.phone_interval_sec * 1.5,
        )

    def start(self) -> None:
        if not self.configured:
            return
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._running = True
            self._thread = threading.Thread(
                target=self._run,
                name="location-forwarder",
                daemon=True,
            )
            self._thread.start()
            if self.recommendations_url:
                self._recommendation_thread = threading.Thread(
                    target=self._run_recommendations,
                    name="rest-recommendation-fetcher",
                    daemon=True,
                )
                self._recommendation_thread.start()

    def stop(self) -> None:
        self._test_simulation_stop.set()
        self._stop.set()
        self._recommendation_wakeup.set()
        simulation_thread = self._test_simulation_thread
        if simulation_thread:
            simulation_thread.join(timeout=2.0)
        thread = self._thread
        if thread:
            thread.join(timeout=max(2.0, self.timeout_sec + 0.5))
        recommendation_thread = self._recommendation_thread
        if recommendation_thread:
            recommendation_thread.join(
                timeout=max(2.0, self.recommendation_timeout_sec + 0.5)
            )
        with self._lock:
            self._running = False

    def _accuracy_drop_reason(self, sample: dict[str, Any]) -> str | None:
        """Reject fixes the application server cannot use for estimation.

        ``accuracyMeters`` is mandatory in the external contract: omitting it
        makes the server treat the fix as accurate without limit, so a fix with
        an unknown accuracy is worse than no fix at all.
        """

        if self.max_accuracy_m <= 0.0:
            return None
        accuracy = sample.get("accuracy_m")
        if accuracy is None:
            return "missing_accuracy"
        if accuracy > self.max_accuracy_m:
            return "low_accuracy"
        return None

    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        received_at = time.time()
        sample = normalize_location_sample(
            payload,
            received_at=received_at,
        )
        with self._lock:
            simulation_running = bool(self._test_simulation["running"])
            simulation_source = self._test_simulation.get(
                "source",
                GYEONGBU_TEST_SOURCE,
            )
            if simulation_running and sample["source"] != simulation_source:
                self._test_simulation["suppressed_phone_samples"] += 1
                suppressed = True
            else:
                suppressed = False
        if suppressed:
            self._append_log(
                {
                    "type": "location_sample_suppressed",
                    "timestamp": received_at,
                    "reason": "test_route_active",
                    "sample": self._public_sample(sample),
                }
            )
            return self.status()

        drop_reason = self._accuracy_drop_reason(sample)
        if drop_reason is not None:
            with self._lock:
                if drop_reason == "missing_accuracy":
                    self._dropped_missing_accuracy_count += 1
                else:
                    self._dropped_low_accuracy_count += 1
            self._append_log(
                {
                    "type": "location_sample_dropped",
                    "timestamp": received_at,
                    "reason": drop_reason,
                    "max_accuracy_m": self.max_accuracy_m,
                    "sample": self._public_sample(sample),
                }
            )
            return self.status()

        with self._lock:
            if self._pending is not None:
                self._coalesced_count += 1
            self._pending = sample
            self._window.append(sample)
            self._prune_window(received_at)
            self._last_receive_at = received_at
            self._received_count += 1
        self._append_log(
            {
                "type": "location_sample_received",
                "timestamp": received_at,
                "sample": self._public_sample(sample),
            }
        )
        return self.status()

    def start_test_route(
        self,
        *,
        interval_sec: float = 1.0,
        route_id: str | None = None,
        duration_sec: float | None = None,
        loop: bool | None = None,
    ) -> dict[str, Any]:
        """Replay a recorded highway route instead of fake phone GPS."""

        interval = max(0.01, float(interval_sec))
        resolved_id = resolve_test_route_id(route_id)
        route = dict(TEST_ROUTES[resolved_id])
        route["interval_sec"] = interval
        route_loop = bool(route.get("loop")) if loop is None else bool(loop)
        # The route definition decides how many coordinates exist; the request
        # decides how long to replay them. A longer run wraps around.
        samples = build_test_route_samples(route)
        run_sec = (
            duration_sec
            if duration_sec is not None
            else route.get("default_run_sec")
        )
        # A non-positive duration means "replay until stopped", which is how the
        # demo keeps a connected phone's own GPS out of the picture.
        unlimited = run_sec is not None and float(run_sec) <= 0.0
        if unlimited:
            planned = 0
        elif run_sec:
            planned = max(1, int(round(max(interval, float(run_sec)) / interval)))
        else:
            planned = len(samples)
        if unlimited and not route_loop:
            raise ValueError("an unlimited replay requires loop=True")
        with self._lock:
            if (
                self._test_simulation_thread
                and self._test_simulation_thread.is_alive()
            ):
                return self.test_simulation_status()
            self._test_simulation_stop.clear()
            self._test_simulation = {
                "running": True,
                "completed": False,
                "cancelled": False,
                "route_id": resolved_id,
                "route_name": route["route_name"],
                "direction": route["direction"],
                "source": route["source"],
                "sample_index": 0,
                "total_samples": planned,
                "unlimited": unlimited,
                "route_samples": len(samples),
                "loop": route_loop,
                "loops_completed": 0,
                "interval_sec": interval,
                "speed_kmh": round(float(route["speed_mps"]) * 3.6, 1),
                "started_at": time.time(),
                "completed_at": None,
                "latest_sample": None,
                "recommended_rest_place": None,
                "recommendation_status": None,
                "suppressed_phone_samples": 0,
                "server_clock_offset_sec": None,
                "error": None,
            }
            self._test_simulation_thread = threading.Thread(
                target=self._run_test_route,
                kwargs={
                    "interval_sec": interval,
                    "samples": samples,
                    "planned": planned,
                    "loop": route_loop,
                    "source": route["source"],
                },
                name="location-route-simulator",
                daemon=True,
            )
            self._test_simulation_thread.start()
        self._append_log(
            {
                "type": "location_test_route_started",
                "timestamp": time.time(),
                "simulation": self.test_simulation_status(),
            }
        )
        return self.test_simulation_status()

    def test_simulation_status(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._test_simulation)

    def jump_to_arrival(self) -> dict[str, Any]:
        """Cut to the service-area entrance for the arrival shot.

        The router only answers a sane distance within about 50 m of the Giheung
        service area, so the demo skips the band where it inflates. The entrance
        replay then loops, because the recommendation snapshot is recomputed on
        the server's own 30 s cycle - a single coordinate would be gone before
        the number it produces ever reaches the screen.
        """

        self.stop_test_route()
        return self.start_test_route(
            route_id="gyeongbu_giheung_arrival",
            duration_sec=0,
        )

    def stop_test_route(self) -> dict[str, Any]:
        """Cancel a running replay so a real phone can take the buffer back."""

        self._test_simulation_stop.set()
        with self._lock:
            thread = self._test_simulation_thread
        if thread and thread.is_alive():
            thread.join(timeout=3.0)
        return self.test_simulation_status()

    def _run_test_route(
        self,
        *,
        interval_sec: float,
        samples: list[dict[str, Any]],
        planned: int,
        loop: bool,
        source: str,
    ) -> None:
        started_monotonic = time.monotonic()
        unlimited = int(planned) <= 0
        total = 0 if unlimited else max(1, int(planned))
        try:
            self.refresh_recommendations(force=True)
            with self._lock:
                self._test_simulation["server_clock_offset_sec"] = round(
                    self._server_clock_offset_sec,
                    3,
                )
            index = -1
            while True:
                index += 1
                if not unlimited and index >= total:
                    break
                if self._test_simulation_stop.is_set():
                    with self._lock:
                        self._test_simulation.update(
                            {
                                "running": False,
                                "cancelled": True,
                                "completed_at": time.time(),
                            }
                        )
                    return
                if index >= len(samples) and not loop:
                    break
                # Replaying from the first coordinate is what keeps a long demo
                # alive; the server drops the single rewind segment as an
                # outlier and recovers on the next one.
                point = samples[index % len(samples)]
                # No recordedAt: Jetson has no RTC, and the server timestamps
                # coordinates when it receives them (ADR-019).
                sample_payload = {
                    "latitude": point["latitude"],
                    "longitude": point["longitude"],
                    "accuracy_m": 5.0,
                    "speed_mps": point["speed_mps"],
                    "bearing_deg": point["bearing_deg"],
                    "source": source,
                }
                self.submit(sample_payload)
                location_status = self.forward_once()
                with self._lock:
                    self._test_simulation.update(
                        {
                            "sample_index": index + 1,
                            "loops_completed": index // len(samples),
                            "latest_sample": deepcopy(
                                location_status.get("latest_received")
                            ),
                            "location_availability": (
                                location_status.get("availability")
                            ),
                        }
                    )
                next_deadline = started_monotonic + (index + 1) * interval_sec
                if unlimited or index + 1 < total:
                    self._test_simulation_stop.wait(
                        max(0.0, next_deadline - time.monotonic())
                    )

            final_status = self.refresh_recommendations(force=True)
            recommendation_status = final_status.get(
                "recommendations", {}
            ).get("status")
            with self._lock:
                if (
                    self._pending is not None
                    and self._pending.get("source") == source
                ):
                    # Do not retry demo coordinates forever after the demo
                    # ends. A real phone sample can take over immediately.
                    self._pending = None
                self._test_simulation.update(
                    {
                        "running": False,
                        "completed": True,
                        "completed_at": time.time(),
                        "recommended_rest_place": deepcopy(
                            final_status.get("recommended_rest_place")
                        ),
                        "recommendation_status": recommendation_status,
                        "error": (
                            final_status.get("error")
                            or final_status.get("recommendations", {}).get(
                                "error"
                            )
                        ),
                    }
                )
        except Exception as exc:
            with self._lock:
                self._test_simulation.update(
                    {
                        "running": False,
                        "completed": False,
                        "completed_at": time.time(),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
        finally:
            self._append_log(
                {
                    "type": "location_test_route_finished",
                    "timestamp": time.time(),
                    "simulation": self.test_simulation_status(),
                }
            )

    def record_client_diagnostic(
        self,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist browser GPS capability/errors without accepting coordinates."""

        now = time.time()
        allowed_keys = {
            "stage",
            "page_url",
            "secure_context",
            "geolocation_available",
            "permission_state",
            "error_code",
            "error_message",
            "user_agent",
        }
        diagnostic = {
            key: payload.get(key)
            for key in allowed_keys
            if key in payload
        }
        diagnostic["timestamp"] = now
        with self._lock:
            self._latest_client_diagnostic = deepcopy(diagnostic)
            self._client_diagnostic_count += 1
        self._append_log(
            {
                "type": "location_client_diagnostic",
                **deepcopy(diagnostic),
            }
        )
        return self.status()

    def forward_once(self) -> dict[str, Any]:
        if not self._forward_lock.acquire(blocking=False):
            return self.status()
        try:
            return self._forward_once_locked()
        finally:
            self._forward_lock.release()

    def _forward_once_locked(self) -> dict[str, Any]:
        with self._lock:
            pending = deepcopy(self._pending)
        if pending is None:
            return self.status()

        attempted_at = time.time()
        # ADR-019: the server timestamps coordinates on receipt and keeps
        # deviceRecordedAt only as a clock-skew diagnostic. The legacy
        # recordedAt name is still accepted through @JsonAlias.
        body = {
            "latitude": pending["latitude"],
            "longitude": pending["longitude"],
        }
        if pending.get("recorded_at_from_device"):
            body["deviceRecordedAt"] = pending["recordedAt"]
        if pending["accuracy_m"] is not None:
            body["accuracyMeters"] = pending["accuracy_m"]
        with self._lock:
            self._last_attempt_at = attempted_at
        try:
            response = self._post_json(
                self.post_url,
                body,
                self.timeout_sec,
                self.api_token,
            )
            completed_at = time.time()
            with self._lock:
                if (
                    self._pending is not None
                    and self._pending["sample_id"] == pending["sample_id"]
                ):
                    self._pending = None
                self._connected = True
                self._last_success_at = completed_at
                self._last_error = None
                self._latest_forwarded = pending
                self._latest_server_response = deepcopy(response)
                self._forwarded_count += 1
            self._update_server_clock(
                response,
                attempted_at=attempted_at,
                completed_at=completed_at,
            )
            self._append_log(
                {
                    "type": "location_forward_success",
                    "timestamp": completed_at,
                    "sample": self._public_sample(pending),
                    "server_response": response,
                }
            )
            self._recommendation_wakeup.set()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._connected = False
                self._last_error = error
                self._failed_count += 1
            self._append_log(
                {
                    "type": "location_forward_failed",
                    "timestamp": time.time(),
                    "sample": self._public_sample(pending),
                    "error": error,
                }
            )
        return self.status()

    def refresh_recommendations(
        self,
        *,
        force: bool = False,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Refresh the server-owned recommendation list after GPS delivery."""

        if not self.recommendations_url:
            return self.status()
        attempted_at = now if now is not None else time.time()
        with self._lock:
            if (
                not force
                and self._last_recommendation_attempt_at is not None
                and attempted_at - self._last_recommendation_attempt_at
                < self.recommendation_interval_sec
            ):
                return self.status()
            self._last_recommendation_attempt_at = attempted_at
        try:
            response = self._get_json(
                self.recommendations_url,
                self.recommendation_timeout_sec,
                self.api_token,
            )
            completed_at = time.time()
            # ADR-020: generatedAt is the snapshot computation time, up to
            # snapshotAgeMillis in the past, so it cannot date the server clock.
            places = self._extract_recommended_rest_places(response)
            with self._lock:
                self._latest_recommendations_response = deepcopy(response)
                self._recommended_rest_places = places
                self._last_recommendation_success_at = completed_at
                self._last_recommendation_error = None
                self._recommendation_success_count += 1
            self._append_log(
                {
                    "type": "rest_area_recommendations_received",
                    "timestamp": completed_at,
                    "server_status": (
                        response.get("status")
                        if isinstance(response, dict)
                        else None
                    ),
                    "recommended_rest_places": deepcopy(places),
                    "server_response": response,
                }
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._last_recommendation_error = error
                self._recommendation_failed_count += 1
            self._append_log(
                {
                    "type": "rest_area_recommendations_failed",
                    "timestamp": time.time(),
                    "error": error,
                }
            )
        return self.status()

    def status(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._prune_window(now)
            latest_received = self._window[-1] if self._window else None
            input_age = (
                max(0.0, now - self._last_receive_at)
                if self._last_receive_at is not None
                else None
            )
            success_age = (
                max(0.0, now - self._last_success_at)
                if self._last_success_at is not None
                else None
            )
            input_fresh = bool(
                latest_received is not None
                and input_age is not None
                and input_age <= self.input_stale_after_sec
            )
            if not self.configured:
                availability = "DISABLED"
            elif self._last_error and not self._connected:
                availability = "ERROR"
            elif latest_received is None:
                availability = "WAITING_FOR_GPS"
            elif self._pending is not None:
                availability = "PENDING"
            elif self._connected and input_fresh:
                availability = "READY"
            else:
                availability = "STALE"
            return {
                "configured": self.configured,
                "running": self._running,
                "connected": self._connected,
                "input_fresh": input_fresh,
                "availability": availability,
                "server_url": self.post_url or None,
                "recommendations_url": self.recommendations_url or None,
                "send_interval_sec": self.send_interval_sec,
                "phone_interval_sec": self.phone_interval_sec,
                "input_stale_after_sec": round(
                    self.input_stale_after_sec,
                    3,
                ),
                "recommendation_interval_sec": (
                    self.recommendation_interval_sec
                ),
                "recommendation_timeout_sec": (
                    self.recommendation_timeout_sec
                ),
                "server_window_sec": self.window_sec,
                "max_accuracy_m": self.max_accuracy_m,
                "server_computes_direction": True,
                "input_interval": self._input_interval_stats_locked(),
                "device_clock_skew_sec": (
                    round(self._device_clock_skew_sec, 3)
                    if self._device_clock_skew_sec is not None
                    else None
                ),
                "device_clock_skew_exceeded_count": (
                    self._device_clock_skew_exceeded_count
                ),
                "server_clock_offset_sec": round(
                    self._server_clock_offset_sec,
                    3,
                ),
                "server_clock_synced_at": self._server_clock_synced_at,
                "last_receive_at": self._last_receive_at,
                "last_attempt_at": self._last_attempt_at,
                "last_success_at": self._last_success_at,
                "input_age_sec": (
                    round(input_age, 3) if input_age is not None else None
                ),
                "success_age_sec": (
                    round(success_age, 3) if success_age is not None else None
                ),
                "pending": self._pending is not None,
                "samples_in_window": len(self._window),
                "latest_received": self._public_sample(latest_received),
                "latest_forwarded": self._public_sample(
                    self._latest_forwarded
                ),
                "latest_server_response": deepcopy(
                    self._latest_server_response
                ),
                "client_diagnostic": deepcopy(
                    self._latest_client_diagnostic
                ),
                "recommended_rest_place": deepcopy(
                    self._recommended_rest_places[0]
                    if self._recommended_rest_places
                    else None
                ),
                "recommended_rest_places": deepcopy(
                    self._recommended_rest_places
                ),
                "recommendations": {
                    "configured": bool(self.recommendations_url),
                    "last_attempt_at": self._last_recommendation_attempt_at,
                    "last_success_at": self._last_recommendation_success_at,
                    "status": (
                        self._latest_recommendations_response.get("status")
                        if isinstance(
                            self._latest_recommendations_response,
                            dict,
                        )
                        else None
                    ),
                    "response": deepcopy(
                        self._latest_recommendations_response
                    ),
                    "error": self._last_recommendation_error,
                    "success_count": self._recommendation_success_count,
                    "failed_count": self._recommendation_failed_count,
                    **self._recommendation_snapshot_fields_locked(),
                },
                "direction_applied": self._recommendation_field_locked(
                    "directionApplied"
                ),
                "counters": {
                    "received": self._received_count,
                    "forwarded": self._forwarded_count,
                    "failed": self._failed_count,
                    "coalesced": self._coalesced_count,
                    "dropped_low_accuracy": self._dropped_low_accuracy_count,
                    "dropped_missing_accuracy": (
                        self._dropped_missing_accuracy_count
                    ),
                    "client_diagnostics": self._client_diagnostic_count,
                },
                "error": self._last_error,
                "log_path": str(self.log_path),
            }

    def _recommendation_field_locked(self, key: str) -> Any:
        response = self._latest_recommendations_response
        if not isinstance(response, dict):
            return None
        return response.get(key)

    def _recommendation_snapshot_fields_locked(self) -> dict[str, Any]:
        """Surface the ADR-020 snapshot freshness fields for callers.

        A stale snapshot is still displayable; a missing direction is not
        (ADR-021 §3-4), so both travel with the recommendation status instead of
        staying buried in the raw response.
        """

        age_ms = _finite_number(
            self._recommendation_field_locked("snapshotAgeMillis")
        )
        return {
            "generated_at": self._recommendation_field_locked("generatedAt"),
            "cached": self._recommendation_field_locked("cached"),
            "stale": self._recommendation_field_locked("stale"),
            "snapshot_age_ms": int(age_ms) if age_ms is not None else None,
            "direction_applied": self._recommendation_field_locked(
                "directionApplied"
            ),
            "direction_context_available": self._recommendation_field_locked(
                "directionContextAvailable"
            ),
        }

    def _input_interval_stats_locked(self) -> dict[str, Any]:
        """Measured phone input spacing, for the 1 Hz contract report."""

        epochs = [sample["received_at_epoch"] for sample in self._window]
        gaps = [
            round(later - earlier, 3)
            for earlier, later in zip(epochs, epochs[1:])
            if later >= earlier
        ]
        if not gaps:
            return {
                "samples": len(epochs),
                "mean_sec": None,
                "max_sec": None,
                "over_send_interval": 0,
            }
        return {
            "samples": len(epochs),
            "mean_sec": round(sum(gaps) / len(gaps), 3),
            "max_sec": max(gaps),
            "over_send_interval": sum(
                1 for gap in gaps if gap > self.send_interval_sec * 1.5
            ),
        }

    def _run(self) -> None:
        try:
            while not self._stop.wait(self.send_interval_sec):
                with self._lock:
                    simulation_running = bool(
                        self._test_simulation["running"]
                    )
                if not simulation_running:
                    self.forward_once()
        finally:
            with self._lock:
                self._running = False

    def _run_recommendations(self) -> None:
        while not self._stop.is_set():
            self._recommendation_wakeup.wait(
                timeout=self.recommendation_interval_sec
            )
            self._recommendation_wakeup.clear()
            if self._stop.is_set():
                return
            with self._lock:
                location_available = self._last_success_at is not None
            if location_available:
                self.refresh_recommendations()

    def _prune_window(self, now: float) -> None:
        cutoff = now - self.window_sec
        self._window = [
            sample
            for sample in self._window
            if sample["received_at_epoch"] >= cutoff
        ]

    @staticmethod
    def _default_post_json(
        url: str,
        payload: dict[str, Any],
        timeout_sec: float,
        api_token: str | None,
    ) -> Any:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if api_token:
            headers["Authorization"] = f"Bearer {api_token}"
        request = Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=timeout_sec) as response:
                body = response.read(1024 * 1024 + 1)
                if len(body) > 1024 * 1024:
                    raise ValueError("location response exceeds 1 MiB")
        except HTTPError as exc:
            error_body = exc.read(64 * 1024).decode(
                "utf-8",
                errors="replace",
            )
            raise RuntimeError(
                f"location server HTTP {exc.code}: {error_body[:1000]}"
            ) from exc
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"raw": body.decode("utf-8", errors="replace")}

    @staticmethod
    def _default_get_json(
        url: str,
        timeout_sec: float,
        api_token: str | None,
    ) -> Any:
        headers = {"Accept": "application/json"}
        if api_token:
            headers["Authorization"] = f"Bearer {api_token}"
        request = Request(url, headers=headers, method="GET")
        with urlopen(request, timeout=timeout_sec) as response:
            body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise ValueError("recommendations response exceeds 1 MiB")
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"raw": body.decode("utf-8", errors="replace")}

    @staticmethod
    def _extract_recommended_rest_places(
        response: Any,
    ) -> list[dict[str, Any]]:
        if not isinstance(response, dict):
            return []
        recommendations = response.get("recommendations")
        if not isinstance(recommendations, list) or not recommendations:
            return []
        candidates = [
            item for item in recommendations if isinstance(item, dict)
        ]
        if not candidates:
            return []
        # A rest area behind the driver is not somewhere they can stop, and the
        # server can still rank one first when it is closer by road. Keep the
        # server's order, just move those to the back.
        ahead = [
            item
            for item in candidates
            if str(item.get("directionBand") or "").upper() != "REAR"
        ]
        if ahead:
            candidates = ahead
        normalized: list[dict[str, Any]] = []
        for item in candidates[:3]:
            road_distance = _finite_number(
                item.get("roadDistanceMeters")
            )
            straight_distance = _finite_number(
                item.get("straightDistanceMeters")
            )
            reasons = item.get("reasons")
            normalized.append(
                {
                    "rank": item.get("rank"),
                    "placeId": item.get("placeId"),
                    "name": item.get("name") or "추천 휴식 장소",
                    "category": item.get("category"),
                    "source": item.get("source"),
                    "latitude": _finite_number(item.get("latitude")),
                    "longitude": _finite_number(item.get("longitude")),
                    "distanceMeters": (
                        road_distance
                        if road_distance is not None
                        else straight_distance
                    ),
                    "straightDistanceMeters": straight_distance,
                    "roadDistanceMeters": road_distance,
                    "etaMinutes": _finite_number(
                        item.get("etaMinutes")
                    ),
                    "etaSeconds": _finite_number(
                        item.get("etaSeconds")
                    ),
                    "directionBand": item.get("directionBand"),
                    "facilities": (
                        " · ".join(
                            str(reason) for reason in reasons if reason
                        )
                        if isinstance(reasons, list)
                        else ""
                    ),
                    "reasons": (
                        deepcopy(reasons)
                        if isinstance(reasons, list)
                        else []
                    ),
                }
            )
        return normalized

    def _update_server_clock(
        self,
        response: Any,
        *,
        attempted_at: float,
        completed_at: float,
    ) -> None:
        """Date the server clock from the POST receipt and log device skew.

        ``data.receivedAt`` is the moment the server accepted this coordinate,
        so it can be compared against the local request midpoint. Recommendation
        snapshots cannot be used for this (ADR-020).
        """

        if not isinstance(response, dict):
            return
        data = response.get("data")
        payload = data if isinstance(data, dict) else response
        server_epoch = _epoch_seconds(payload.get("receivedAt"))
        skew = _finite_number(payload.get("deviceClockSkewSeconds"))
        if skew is not None:
            with self._lock:
                self._device_clock_skew_sec = skew
                if abs(skew) > 5.0:
                    self._device_clock_skew_exceeded_count += 1
        if server_epoch is None:
            return
        local_midpoint = (attempted_at + completed_at) / 2.0
        offset = server_epoch - local_midpoint
        if not math.isfinite(offset) or abs(offset) > 3600.0:
            return
        with self._lock:
            previous_offset = self._server_clock_offset_sec
            previous_synced_at = self._server_clock_synced_at
            self._server_clock_offset_sec = offset
            self._server_clock_synced_at = completed_at
        # Every accepted coordinate carries a receipt, so log a periodic sample
        # instead of one line per 1 Hz tick.
        if (
            previous_synced_at is not None
            and completed_at - previous_synced_at < 30.0
            and abs(offset - previous_offset) <= 1.0
        ):
            return
        self._append_log(
            {
                "type": "location_server_clock_synced",
                "timestamp": completed_at,
                "offset_sec": round(offset, 3),
                "server_received_at": payload.get("receivedAt"),
                "device_clock_skew_sec": (
                    round(skew, 3) if skew is not None else None
                ),
            }
        )

    @staticmethod
    def _public_sample(
        sample: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if sample is None:
            return None
        return {
            key: value
            for key, value in sample.items()
            if key
            not in {
                "sample_id",
                "recorded_at_epoch",
                "received_at_epoch",
            }
        }

    def _append_log(self, record: dict[str, Any]) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as log_file:
                log_file.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            # GPS forwarding must never stop drowsiness monitoring.
            pass
