import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class DrowsinessContextNeutralityTest(unittest.TestCase):
    """관리 세션이 끝나면 맥락이 경고를 지시하지 않아야 한다.

    2026-08-06 17:32 실측: management_active=false, drowsy=false,
    drowsy_ratio=0.0, recovery_state=RECOVERED인 맥락이
    required_action=REST_STOP_GUIDANCE와 risk_summary="졸음 관리 세션 진행 중"을
    들고 나갔고 "내 말 들려?"에 "위험하다고 느끼면 무조건 멈춰야 돼"가 돌아왔다.
    서버가 아니라 Orin이 보낸 맥락이 원인이었다.
    """

    def _runtime(self):
        return (REPO / "orin_runtime.py").read_text()

    def test_required_action_is_dropped_without_an_active_session(self):
        runtime = self._runtime()
        builder = runtime.split("    management_active = bool(")[1].split(
            "conversation = ConversationCoordinator("
        )[0]

        self.assertIn("if management_active", builder)
        self.assertIn("else None", builder)
        # next_required_action은 세션이 끝난 뒤에도 남는다. 그게 누출 경로였다.
        self.assertIn("next_required_action", builder)

    def test_neutral_event_and_tone_when_not_managing(self):
        builder = self._runtime()
        self.assertIn('"NORMAL_CONVERSATION"', builder)
        self.assertIn('speech_tone = "warm_casual"', builder)
        self.assertIn('speech_tone = "firm_but_calm"', builder)
        self.assertIn('"tone": speech_tone', builder)

    def test_rest_place_is_withheld_from_free_conversation(self):
        # 이 레코드의 용도는 휴게소 안내뿐이다. 평상 대화에 들어 있으면 모델이
        # 묻지도 않은 휴게소를 권한다.
        runtime = self._runtime()
        self.assertIn("if management_active and isinstance(place, dict)", runtime)

    def test_risk_summary_is_not_hardcoded_to_a_session_message(self):
        runtime = self._runtime()
        self.assertIn('"risk_summary": risk_summary', runtime)


class LocalPlaybackConfirmsDeliveryTest(unittest.TestCase):
    """인형 재생이 대화 배달을 확정해야 한다.

    감시견(delivery_ack_timeout_sec = 1.0)은 폰의 `audio_ack`로만 취소된다.
    폰이 음소거되면 그 ACK가 영원히 오지 않아 1초 뒤 재전송이 터지고 같은 답변이
    인형에서 두 번 난다 - 실측 event_id 645/727/882/1369, 간격 3.1~4.0초.
    """

    def _report_fn(self):
        runtime = (REPO / "orin_runtime.py").read_text()
        return runtime.split("def _report_pico_playback(")[1].split(
            "def _handle_pcm_phone_message("
        )[0]

    def test_started_marks_the_reply_as_delivered(self):
        body = self._report_fn()

        self.assertIn('voice_latency.phone_stage(', body)
        self.assertIn('"phone_play_started"', body)
        # note_turn_completed가 감시견을 취소하고 _pending_reply_event_id를
        # 설정한다. 후자가 없으면 reply_ended()가 거부되어 턴이 끝나지 않는다.
        self.assertIn("conversation.note_turn_completed(", body)

    def test_watchdog_timeout_is_still_short(self):
        # 값이 커지면 이 버그가 "느리게 두 번 재생"으로 바뀌어 더 헷갈린다.
        source = (REPO / "src" / "orin" / "conversation.py").read_text()
        self.assertIn("self.delivery_ack_timeout_sec = 1.0", source)

    def test_watchdog_is_only_cancelled_by_a_playback_report(self):
        source = (REPO / "src" / "orin" / "conversation.py").read_text()
        completed = source.split("def note_turn_completed(")[1].split(
            "def status("
        )[0]

        self.assertIn("self._delivery_timer = None", completed)
        self.assertIn("self._pending_reply_event_id = int(", completed)


class WindowDrowsyAttributionTest(unittest.TestCase):
    """창이 졸음으로 판정된 이유를 사후에 알 수 있어야 한다."""

    def _control(self, **overrides):
        from src.orin.intervention_control import InterventionControl

        return InterventionControl(**overrides)

    def test_immediate_reasons_names_each_signal(self):
        control = self._control()

        self.assertEqual(control._immediate_reasons({}), ())
        self.assertEqual(
            control._immediate_reasons({"nod_active": True}), ("nod",)
        )
        self.assertEqual(
            control._immediate_reasons({"yawning": True, "looking_away": True}),
            ("yawning", "looking_away"),
        )
        self.assertEqual(
            control._immediate_reasons(
                {"eye_closed_duration": 99.0, "occluded_head_drop": True}
            ),
            ("eye_closed", "head_drop"),
        )

    def test_immediate_evidence_keeps_its_boolean_contract(self):
        # 판정 동작이 바뀌면 안 된다. 로깅만 추가하는 변경이다.
        control = self._control()

        self.assertFalse(control._immediate_evidence({}))
        self.assertTrue(control._immediate_evidence({"nod_active": True}))
        self.assertTrue(
            control._immediate_evidence({"eye_closed_duration": 99.0})
        )

    def test_window_summary_reports_reason_counts(self):
        from src.orin.intervention_control import _WindowFrame

        control = self._control()
        control._window_frames.extend(
            [
                _WindowFrame(1.0, True, True, 0.1, ("nod",)),
                _WindowFrame(1.1, True, True, 0.1, ("nod",)),
                _WindowFrame(1.2, True, True, 0.1, ("nod", "yawning")),
                _WindowFrame(1.3, True, False, 0.0, ()),
                _WindowFrame(1.4, False, False, 0.0, ()),
            ]
        )
        summary = control._window_summary()

        self.assertEqual(summary["drowsy_reasons"]["nod"], 3)
        self.assertEqual(summary["drowsy_reasons"]["yawning"], 1)
        # 단독 nod가 2건. 대화 중 머리 움직임 오판을 이 숫자로 구분한다.
        self.assertEqual(summary["drowsy_sole_reasons"]["nod"], 2)
        self.assertNotIn("yawning", summary["drowsy_sole_reasons"])

    def test_window_frame_reasons_default_to_empty(self):
        from src.orin.intervention_control import _WindowFrame

        frame = _WindowFrame(1.0, True, False, 0.0)
        self.assertEqual(frame.reasons, ())

    def test_metric_event_carries_the_attribution(self):
        control = self._control()
        event = control._window_metric_event()

        self.assertIn("drowsy_reasons", event)
        self.assertIn("drowsy_sole_reasons", event)



class EveryListenCarriesContextTest(unittest.TestCase):
    """LISTEN/wake를 열 때마다 졸음 맥락이 실려야 한다.

    서버 점검 2026-08-06: 맥락이 안 오는 턴에서 서버가 졸음 단계만으로 판정해
    회복 후에도 경고 톤을 유지했다("management_active=None"). 실측 로그에서
    ('listen', 컨텍스트없음) 2건, ('wake', 컨텍스트없음) 5건이 나갔다.
    """

    def test_no_contextless_request_listen_in_level_alert(self):
        source = (REPO / "src" / "orin" / "level_alert.py").read_text()

        # request_listen()/resume_wake()를 인자 없이 부르는 곳이 없어야 한다.
        self.assertNotIn("self.edge_voice.request_listen()", source)
        self.assertNotIn("self.edge_voice.resume_wake()", source)
        self.assertIn("def _listen_context(self)", source)

    def test_resume_wake_forwards_the_context(self):
        source = (REPO / "src" / "orin" / "edge_voice_service.py").read_text()
        body = source.split("def resume_wake(")[1].split("def note_event(")[0]

        self.assertIn("drowsiness_context=drowsiness_context", body)
        self.assertIn("signal.SIGHUP", body)

    def test_capture_stream_refreshes_context_on_wake(self):
        # wake에서 무조건 None으로 지우면 그 다음 발화가 맥락 없이 나간다.
        from _paths import EDGE_VOICE_ROOT

        path = EDGE_VOICE_ROOT / "capture_stream.py"
        if not path.is_file():
            self.skipTest(
                f"edge2server 를 찾지 못했다 ({EDGE_VOICE_ROOT}). "
                "ILONA_EDGE_VOICE_ROOT 로 경로를 지정하면 이 테스트가 돈다."
            )
        source = path.read_text()
        wake_branch = source.split('elif command_action == "wake":')[1].split(
            "return command_action"
        )[0]

        self.assertIn("command.get(\"drowsiness_context\")", wake_branch)
        self.assertIn("dict(context) if isinstance(context, dict) else None", wake_branch)

    def test_level_alert_listen_context_survives_a_failing_provider(self):
        # 제공자가 던져도 LISTEN 자체는 열려야 한다. 맥락이 없다고 청취를
        # 포기하면 대화가 아예 안 열린다.
        from src.orin.level_alert import LevelAlertCoordinator

        def boom():
            raise RuntimeError("provider down")

        coordinator = LevelAlertCoordinator.__new__(LevelAlertCoordinator)
        coordinator.intervention_context_provider = boom
        self.assertIsNone(coordinator._listen_context())

        coordinator.intervention_context_provider = lambda: {"a": 1}
        self.assertEqual(coordinator._listen_context(), {"a": 1})

        coordinator.intervention_context_provider = lambda: "not a dict"
        self.assertIsNone(coordinator._listen_context())

    def test_provider_is_never_called_while_holding_the_coordinator_lock(self):
        # provider는 supervisor.snapshot()을 거쳐 _machine_lock을 잡는다.
        # supervisor는 _machine_lock을 쥔 채 이벤트 구독자(= LevelAlertCoordinator)
        # 를 호출하므로, self._lock을 쥐고 provider를 부르면 락 순서가 역전되어
        # 교착된다. 락 진입 전에 미리 만들어 두는 패턴을 잠근다.
        import ast

        path = REPO / "src" / "orin" / "level_alert.py"
        tree = ast.parse(path.read_text())

        def holds_coordinator_lock(node):
            for item in node.items:
                expression = item.context_expr
                if (
                    isinstance(expression, ast.Attribute)
                    and expression.attr == "_lock"
                    and isinstance(expression.value, ast.Name)
                    and expression.value.id == "self"
                ):
                    return True
            return False

        offenders = []
        for with_node in ast.walk(tree):
            if not isinstance(with_node, ast.With):
                continue
            if not holds_coordinator_lock(with_node):
                continue
            for inner in ast.walk(with_node):
                if not isinstance(inner, ast.Call):
                    continue
                function = inner.func
                if (
                    isinstance(function, ast.Attribute)
                    and function.attr == "_listen_context"
                ):
                    offenders.append(inner.lineno)

        self.assertEqual(offenders, [], f"_lock 안에서 provider 호출: {offenders}")


if __name__ == "__main__":
    unittest.main()
