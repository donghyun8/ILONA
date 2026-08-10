import re
import unittest
from pathlib import Path

from src.orin.intervention_control import InterventionControl

REPO = Path(__file__).resolve().parents[1]


def control(**cfg):
    c = InterventionControl(cfg)
    c.management_session_id = 7
    c.last_required_action = "REST_STOP_GUIDANCE"
    return c


class EmergencyCallGatingTest(unittest.TestCase):
    """시연에서 실수로 아무 번호에 걸리면 안 된다. 기본은 꺼져 있다."""

    def test_disabled_by_default(self):
        c = control()
        self.assertEqual(c.emergency_call_index, 0)
        self.assertEqual(c.emergency_call_number, "")
        c.intervention_count = 4
        self.assertIsNone(c._emergency_call_event())

    def test_index_zero_never_fires(self):
        c = control(emergency_call_index=0, emergency_call_number="01012345678")
        for count in range(1, 8):
            c.intervention_count = count
            self.assertIsNone(c._emergency_call_event())

    def test_missing_number_never_fires(self):
        # 빈 번호로 다이얼러를 띄우면 무엇이 잘못됐는지 알기 어렵다.
        c = control(emergency_call_index=4, emergency_call_number="   ")
        c.intervention_count = 4
        self.assertIsNone(c._emergency_call_event())

    def test_fires_exactly_at_the_configured_index(self):
        c = control(emergency_call_index=4, emergency_call_number="01012345678")
        for count in (1, 2, 3, 5, 6):
            c.intervention_count = count
            self.assertIsNone(c._emergency_call_event(), msg=f"{count}회")
        c.intervention_count = 4
        self.assertIsNotNone(c._emergency_call_event())

    def test_fires_once_per_management_session(self):
        c = control(emergency_call_index=4, emergency_call_number="01012345678")
        c.intervention_count = 4
        self.assertIsNotNone(c._emergency_call_event())
        self.assertIsNone(c._emergency_call_event())
        # 새 세션에서는 다시 발행된다.
        c.management_session_id = 8
        self.assertIsNotNone(c._emergency_call_event())

    def test_mode_defaults_to_the_safe_one(self):
        # ACTION_DIAL 은 권한이 필요 없고 사용자가 눌러야 걸린다.
        self.assertEqual(control().emergency_call_mode, "dial")
        self.assertEqual(control(emergency_call_mode="쓰레기").emergency_call_mode, "dial")
        self.assertEqual(control(emergency_call_mode="CALL").emergency_call_mode, "call")

    def test_payload_carries_what_the_app_needs(self):
        c = control(
            emergency_call_index=4,
            emergency_call_number="01012345678",
            emergency_call_label="보호자",
            emergency_call_mode="call",
        )
        c.intervention_count = 4
        event = c._emergency_call_event()
        # 앱 계약(2026-08-09): type="emergency_call", 번호는 phone_number.
        self.assertEqual(event["type"], "emergency_call")
        self.assertEqual(event["phone_number"], "01012345678")
        # 우리 로그·진단이 쓰던 number 도 유지한다.
        self.assertEqual(event["number"], "01012345678")
        self.assertEqual(event["label"], "보호자")
        self.assertEqual(event["mode"], "call")
        self.assertEqual(event["intervention_count"], 4)
        # 앱이 중복 실행을 막을 수 있어야 한다.
        self.assertIn("call_id", event)


class EmergencyCallWiringTest(unittest.TestCase):
    def _runtime(self) -> str:
        return (REPO / "orin_runtime.py").read_text()

    def test_it_is_emitted_alongside_rest_stop_guidance(self):
        # 경고 재생이 끝난 뒤여야 한다. 재생 시작에 걸면 문장이 끊긴다.
        source = (REPO / "src" / "orin" / "intervention_control.py").read_text()
        block = source.split("guidance = self._rest_stop_guidance_event()")[1][:300]
        self.assertIn("self._emergency_call_event()", block)

    def test_dispatch_records_subscriber_count(self):
        body = self._runtime().split("def _record_emergency_call_dispatch(")[1][:900]
        self.assertIn('"emergency_call_dispatched"', body)
        self.assertIn('orin_ws_clients["count"]', body)

    def test_full_number_is_not_logged(self):
        # 로그를 공유·발표에 쓴다.
        body = self._runtime().split("def _record_emergency_call_dispatch(")[1][:900]
        self.assertIn("number_suffix", body)
        self.assertNotIn('"number": event.get("number")', body)

    def test_ack_is_received(self):
        source = self._runtime()
        self.assertIn('message_type == "emergency_call_ack"', source)
        self.assertIn('"emergency_call_placed"', source)
        self.assertIn('"emergency_call_failed"', source)

    def test_debug_endpoint_refuses_an_empty_number(self):
        body = self._runtime().split("def debug_emergency_call(")[1][:900]
        self.assertIn("status_code=400", body)

    def test_subscription_is_released_on_shutdown(self):
        self.assertIn("_unsubscribe_emergency_call_dispatch()", self._runtime())

    def test_config_ships_disabled(self):
        config = (REPO / "config" / "orin_mvp.yaml").read_text()
        self.assertIn("emergency_call_index: ${ILONA_EMERGENCY_CALL_INDEX:-0}", config)
        self.assertIn("emergency_call_number: ${ILONA_EMERGENCY_CALL_NUMBER:-}", config)
        self.assertIn("emergency_call_mode: ${ILONA_EMERGENCY_CALL_MODE:-dial}", config)


if __name__ == "__main__":
    unittest.main()


class EmergencyCallAckTest(unittest.TestCase):
    """앱이 보내는 ACK 를 우리가 제대로 읽는지 - 필드 이름 불일치 회귀 방지."""

    SOURCE = (
        Path(__file__).resolve().parents[1] / "orin_runtime.py"
    ).read_text(encoding="utf-8")

    def test_ack_accepts_the_app_field_name(self):
        """앱 계약(2026-08-09)은 휴게소 안내와 같은 `launched` 를 쓴다.

        우리가 `placed` 만 읽던 시절에는 성공 ACK 도 전부
        emergency_call_failed 로 기록됐다 - 앱이 제대로 걸었는데 로그만 보고
        "앱이 못 걸었다"고 오진하게 된다.
        """
        match = re.search(
            r'elif message_type == "emergency_call_ack":(.*?)elif message_type',
            self.SOURCE,
            re.S,
        )
        self.assertIsNotNone(match)
        branch = match.group(1)
        self.assertIn('message.get("launched"', branch)
        # 구 필드도 계속 받아야 이전 빌드의 폰이 붙어도 깨지지 않는다.
        self.assertIn('message.get("placed")', branch)

    def test_demo_ids_are_unique_per_press(self):
        """앱이 call_id/guidance_id 로 중복을 막는다.

        초 단위 id 는 연타할 때 같은 값이 나와 두 번째부터 조용히 무시된다.
        리허설에서 "왜 안 걸리지"로 오해할 자리라 ns 단위로 만든다.
        """
        self.assertIn('f"call-demo-{time.time_ns()}"', self.SOURCE)
        self.assertIn('f"guidance-demo-{time.time_ns()}"', self.SOURCE)
