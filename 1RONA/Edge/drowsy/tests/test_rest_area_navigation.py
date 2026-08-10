from __future__ import annotations

import unittest

from src.orin.rest_area import (
    map_search_name,
    navigation_payload,
    rest_area_block_reason,
    rest_area_speakable,
)

# Shape taken from a live EC2 response: the same rest area arrives twice, once
# without a direction and once with, 1.5m apart.
GIHEUNG_SIBLINGS = [
    {
        "rank": 1,
        "placeId": 37,
        "name": "기흥복합휴게소",
        "latitude": 37.235102,
        "longitude": 127.105204,
    },
    {
        "rank": 2,
        "placeId": 3,
        "name": "기흥(부산)휴게소",
        "latitude": 37.235090,
        "longitude": 127.105190,
    },
]


def rest_area(**overrides):
    payload = {
        "available": True,
        "name": "기흥복합휴게소",
        "eta_min": 14.0,
        "distance_m": 8578.0,
        "latitude": 37.235102,
        "longitude": 127.105204,
        "direction_band": "FORWARD",
        "direction_confirmed": True,
        "stale": False,
    }
    payload.update(overrides)
    return payload


class MapSearchNameTest(unittest.TestCase):
    """Highway rest areas are direction-specific POIs on the map.

    Searching a name without a direction can land on the stop across the median,
    so prefer the sibling that spells the direction out.
    """

    def test_prefers_the_direction_qualified_sibling(self):
        self.assertEqual(
            map_search_name(GIHEUNG_SIBLINGS[0], GIHEUNG_SIBLINGS),
            "기흥(부산)휴게소",
        )

    def test_keeps_a_name_that_already_has_a_direction(self):
        self.assertEqual(
            map_search_name(GIHEUNG_SIBLINGS[1], GIHEUNG_SIBLINGS),
            "기흥(부산)휴게소",
        )

    def test_ignores_a_distant_namesake(self):
        """A stop 20km away must never be substituted for this one."""
        far = [
            GIHEUNG_SIBLINGS[0],
            {
                "name": "죽전(서울)휴게소",
                "latitude": 37.332583,
                "longitude": 127.104397,
            },
        ]
        self.assertIsNone(map_search_name(far[0], far))

    def test_no_sibling_leaves_the_name_alone(self):
        self.assertIsNone(
            map_search_name(GIHEUNG_SIBLINGS[0], [GIHEUNG_SIBLINGS[0]])
        )

    def test_missing_coordinates_are_not_matched(self):
        place = {"name": "기흥복합휴게소"}
        self.assertIsNone(map_search_name(place, GIHEUNG_SIBLINGS))

    def test_handles_missing_inputs(self):
        self.assertIsNone(map_search_name(None, GIHEUNG_SIBLINGS))
        self.assertIsNone(map_search_name(GIHEUNG_SIBLINGS[0], None))

    def test_navigation_uses_search_name_and_keeps_spoken_name(self):
        payload = navigation_payload(
            {
                "available": True,
                "name": "기흥복합휴게소",
                "map_name": "기흥(부산)휴게소",
                "eta_min": 12.0,
                "latitude": 37.235102,
                "longitude": 127.105204,
                "direction_confirmed": True,
                "stale": False,
            }
        )

        self.assertEqual(payload["name"], "기흥(부산)휴게소")
        # TTS would read the parentheses aloud, so speech keeps the plain name.
        self.assertEqual(payload["spoken_name"], "기흥복합휴게소")

    def test_navigation_falls_back_to_the_plain_name(self):
        payload = navigation_payload(
            {
                "available": True,
                "name": "망향(부산)휴게소",
                "map_name": None,
                "eta_min": 8.0,
                "latitude": 36.854892,
                "longitude": 127.181208,
                "direction_confirmed": True,
                "stale": False,
            }
        )

        self.assertEqual(payload["name"], "망향(부산)휴게소")
        self.assertEqual(payload["spoken_name"], "망향(부산)휴게소")


class NavigationPayloadTest(unittest.TestCase):
    """ADR-021 §3-4: an unvouched destination can sit behind the driver.

    A blocked payload must not carry coordinates at all, so an app that forgets
    to check `allowed` still cannot route the driver backwards.
    """

    def test_vouched_rest_area_is_navigable(self):
        payload = navigation_payload(rest_area())

        self.assertTrue(payload["allowed"])
        self.assertEqual(payload["name"], "기흥복합휴게소")
        self.assertEqual(payload["latitude"], 37.235102)
        self.assertEqual(payload["longitude"], 127.105204)
        self.assertEqual(payload["eta_min"], 14.0)

    def test_direction_not_confirmed_carries_no_coordinates(self):
        payload = navigation_payload(
            rest_area(available=False, direction_confirmed=False)
        )

        self.assertFalse(payload["allowed"])
        self.assertEqual(payload["blocked_reason"], "direction_not_confirmed")
        self.assertNotIn("latitude", payload)
        self.assertNotIn("longitude", payload)
        self.assertNotIn("name", payload)

    def test_stale_recommendation_is_blocked(self):
        payload = navigation_payload(rest_area(stale=True))

        self.assertFalse(payload["allowed"])
        self.assertEqual(payload["blocked_reason"], "stale_recommendation")
        self.assertNotIn("latitude", payload)

    def test_unavailable_keeps_a_name_but_is_still_blocked(self):
        """The API can drop availability while the name lingers in the cache."""
        payload = navigation_payload(rest_area(available=False))

        self.assertFalse(payload["allowed"])
        self.assertEqual(payload["blocked_reason"], "unavailable")
        self.assertNotIn("name", payload)

    def test_missing_coordinates_block_navigation_but_allow_speech(self):
        candidate = rest_area(latitude=None, longitude=None)

        self.assertTrue(rest_area_speakable(candidate))
        payload = navigation_payload(candidate)
        self.assertFalse(payload["allowed"])
        self.assertEqual(payload["blocked_reason"], "coordinates_missing")

    def test_blank_name_is_blocked(self):
        payload = navigation_payload(rest_area(name="   "))

        self.assertFalse(payload["allowed"])
        self.assertEqual(payload["blocked_reason"], "name_missing")

    def test_none_rest_area_is_blocked(self):
        self.assertEqual(
            rest_area_block_reason(None), "rest_area_missing"
        )
        self.assertFalse(navigation_payload(None)["allowed"])
        self.assertFalse(rest_area_speakable(None))

    def test_speech_and_navigation_share_one_verdict(self):
        """Voice and map must never disagree about the same rest area."""
        for candidate in (
            rest_area(),
            rest_area(available=False),
            rest_area(stale=True),
            rest_area(name=""),
            None,
        ):
            speakable = rest_area_speakable(candidate)
            navigable = navigation_payload(candidate)["allowed"]
            # Coordinates are the only reason navigation may be stricter.
            if speakable and not navigable:
                self.assertEqual(
                    navigation_payload(candidate)["blocked_reason"],
                    "coordinates_missing",
                )
            else:
                self.assertEqual(speakable, navigable)


if __name__ == "__main__":
    unittest.main()


class StaleRecommendationBypassTest(unittest.TestCase):
    """EC2가 stale로 표시해도 시연할 수 있어야 한다. 단, 방향이 확인된 것만.

    실측 2026-08-06: Orin의 RTC가 죽어 시계가 24시간 뒤로 밀렸고(우리 09:17:45Z /
    EC2 09:17:53Z), EC2가 우리 recordedAt을 하루 전으로 보고 stale=true와 30분 전
    캐시를 돌려줬다. rest_stop_guidance_started 3회 전부
    blocked_reason=stale_recommendation으로 내비게이션이 막혔다.
    """

    def _rest_area(self, **overrides):
        base = {
            "available": True,
            "stale": True,
            "direction_confirmed": True,
            "name": "기흥복합휴게소",
            "latitude": 37.235102,
            "longitude": 127.105204,
            "eta_min": 15.0,
            "snapshot_age_sec": 1818.8,
        }
        base.update(overrides)
        return base

    def test_stale_blocks_by_default(self):
        from src.orin.rest_area import BLOCKED_STALE, rest_area_block_reason

        self.assertEqual(
            rest_area_block_reason(self._rest_area(), allow_stale=False),
            BLOCKED_STALE,
        )

    def test_bypass_allows_a_direction_confirmed_stale_recommendation(self):
        from src.orin.rest_area import rest_area_block_reason

        self.assertIsNone(
            rest_area_block_reason(self._rest_area(), allow_stale=True)
        )

    def test_bypass_never_allows_an_unconfirmed_direction(self):
        # 오래된 데다 뒤에 있을 수 있는 목적지로 안내하는 것이 가장 나쁜 실패다.
        from src.orin.rest_area import BLOCKED_STALE, rest_area_block_reason

        self.assertEqual(
            rest_area_block_reason(
                self._rest_area(direction_confirmed=False),
                allow_stale=True,
            ),
            BLOCKED_STALE,
        )

    def test_bypassed_payload_is_marked(self):
        # 로그와 앱이 우회로 통과한 건을 구분할 수 있어야 한다.
        from src.orin.rest_area import navigation_payload

        import src.orin.rest_area as module

        original = module.allow_stale_enabled
        module.allow_stale_enabled = lambda: True
        try:
            payload = navigation_payload(self._rest_area())
        finally:
            module.allow_stale_enabled = original

        self.assertTrue(payload["allowed"])
        self.assertTrue(payload["stale_override"])
        self.assertEqual(payload["snapshot_age_sec"], 1818.8)

    def test_fresh_payload_is_not_marked(self):
        from src.orin.rest_area import navigation_payload

        payload = navigation_payload(self._rest_area(stale=False))

        self.assertTrue(payload["allowed"])
        self.assertNotIn("stale_override", payload)

    def test_speech_and_navigation_unblock_together(self):
        # 이름을 말할 수 있으면 목적지로도 넘길 수 있어야 한다. 둘이 갈라지면
        # "이름은 부르는데 지도는 안 뜬다"가 된다.
        from src.orin.rest_area import navigation_payload, rest_area_speakable

        import src.orin.rest_area as module

        original = module.allow_stale_enabled
        module.allow_stale_enabled = lambda: True
        try:
            rest_area = self._rest_area()
            self.assertTrue(rest_area_speakable(rest_area))
            self.assertTrue(navigation_payload(rest_area)["allowed"])
        finally:
            module.allow_stale_enabled = original

    def test_bypass_is_off_unless_explicitly_enabled(self):
        import os

        import src.orin.rest_area as module

        saved = os.environ.pop(module.ALLOW_STALE_ENV, None)
        try:
            self.assertFalse(module.allow_stale_enabled())
            for value in ("0", "false", "no", ""):
                os.environ[module.ALLOW_STALE_ENV] = value
                self.assertFalse(module.allow_stale_enabled(), msg=value)
            for value in ("1", "true", "yes"):
                os.environ[module.ALLOW_STALE_ENV] = value
                self.assertTrue(module.allow_stale_enabled(), msg=value)
        finally:
            os.environ.pop(module.ALLOW_STALE_ENV, None)
            if saved is not None:
                os.environ[module.ALLOW_STALE_ENV] = saved


class GuidanceDispatchDiagnosticTest(unittest.TestCase):
    """내비게이션이 안 뜰 때 원인 세 갈래가 로그로 구분되어야 한다.

    실측 2026-08-06 18:24:28: navigation.allowed=true로 나갔는데
    rest_stop_guidance_ack가 없었다. 앱이 이벤트를 못 받은 것인지, 받고도 인텐트가
    실패한 것인지 구분할 수단이 없었다.
    """

    def _runtime(self):
        from pathlib import Path

        return (
            Path(__file__).resolve().parents[1] / "orin_runtime.py"
        ).read_text()

    def test_dispatch_records_the_subscriber_count(self):
        runtime = self._runtime()
        body = runtime.split("def _record_guidance_dispatch(")[1].split(
            "_unsubscribe_guidance_dispatch = "
        )[0]

        self.assertIn('"rest_stop_guidance_dispatched"', body)
        self.assertIn('orin_ws_clients["count"]', body)
        self.assertIn('"navigation_allowed"', body)
        self.assertIn('"blocked_reason"', body)

    def test_client_counter_is_declared_before_its_reader(self):
        # 구독자가 발행 시점에 읽으므로 선언이 뒤에 있으면 NameError가 된다.
        runtime = self._runtime()
        declaration = runtime.index('orin_ws_clients: dict[str, int]')
        reader = runtime.index("def _record_guidance_dispatch(")

        self.assertLess(declaration, reader)

    def test_websocket_lifecycle_events_are_timestamped(self):
        # 타임스탬프가 없으면 "이벤트가 나갈 때 앱이 붙어 있었나"를 시간축에서
        # 확인할 수 없다.
        runtime = self._runtime()
        for marker in (
            '"type": "orin_websocket_connected"',
            '"type": "orin_websocket_disconnected"',
            '"type": "app_bridge_reported"',
        ):
            block = runtime.split(marker)[1][:500]
            self.assertIn(
                '"timestamp": time.time()',
                block,
                msg=f"{marker} 에 timestamp가 없다",
            )

    def test_events_reach_the_app_without_a_type_filter(self):
        # 앱은 /ws/orin에서 rest_stop_guidance_started를 직접 받는다. 화이트리스트를
        # 넣으면 조용히 누락된다.
        runtime = self._runtime()
        sender = runtime.split("async def event_sender()")[1].split(
            "async def receiver()"
        )[0]

        self.assertIn('{"type": "event", "event": event}', sender)
