from __future__ import annotations

import unittest
import json
import re
from pathlib import Path


from _paths import FRONTEND_DIST

DIST = FRONTEND_DIST


class FrontendRuntimePatchTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def dist_file(self, pattern: str) -> Path:
        """dist 안에서 패턴에 맞는 파일 하나를 돌려준다.

        번들 파일명에는 Vite 가 붙인 내용 해시가 들어 있어서
        (index-CbDPYPeH.js) 재빌드하면 바뀐다. 해시를 박아두면 프론트를 다시
        빌드할 때마다 테스트가 깨지므로 glob 으로 찾는다.
        """
        if not (DIST / "index.html").is_file():
            self.skipTest(
                f"프론트엔드 dist 를 찾지 못했다 ({DIST}). "
                "ILONA_FRONTEND_DIST 로 경로를 지정하면 이 테스트가 돈다."
            )
        matches = sorted(DIST.glob(pattern))
        if not matches:
            self.skipTest(f"{DIST} 에 {pattern} 이 없다 (다른 빌드 산출물일 수 있다)")
        return matches[0]

    def read_dist(self, pattern: str) -> str:
        return self.dist_file(pattern).read_text(encoding="utf-8")

    def test_alert_uses_actual_intervention_count(self):
        bundle = self.read_dist("assets/index-*.js")

        self.assertIn("t.control.intervention_count", bundle)
        self.assertNotIn("t.control.accepted_level", bundle)

    def test_management_ui_does_not_expose_legacy_levels(self):
        """Stage labels are still rewritten even though the modal is gone."""
        bridge = (
            self.ROOT / "frontend_pcm" / "frontend-bridge.js"
        ).read_text(encoding="utf-8")

        self.assertIn("function applyManagementUi()", bridge)
        self.assertIn("강한 휴식 권고 · 안전한 정차 제안", bridge)
        self.assertNotIn("1단계 · 주의 · 휴식 권고\", ", bridge)

    def test_drowsiness_modal_is_suppressed(self):
        """The warning is spoken and the third one hands the screen to Naver Map,
        so a modal would only cover the live feed the driver must look at."""
        bridge = (
            self.ROOT / "frontend_pcm" / "frontend-bridge.js"
        ).read_text(encoding="utf-8")

        self.assertIn("function hideDrowsinessPopups()", bridge)
        self.assertIn(".alert-root, .voice-alert-root", bridge)
        self.assertIn('root.style.display = "none"', bridge)
        # The modal copy helper is dead once the roots are collapsed.
        self.assertNotIn("managementCopy", bridge)

    def test_dashboard_opens_on_the_live_feed(self):
        """The cabin feed sits below the metric cards, so entering /dashboard
        would otherwise land the driver on text."""
        bridge = (
            self.ROOT / "frontend_pcm" / "frontend-bridge.js"
        ).read_text(encoding="utf-8")

        self.assertIn("function focusLiveCameraOnce()", bridge)
        self.assertIn('img[alt="운전자 캐빈 영상"]', bridge)
        self.assertIn("scrollIntoView", bridge)
        # Once per visit, so a driver who scrolls away is not yanked back.
        self.assertIn("cameraFocus.done", bridge)

    def test_alert_popup_is_deduplicated_by_server_transition(self):
        bundle = self.read_dist("assets/index-*.js")

        self.assertIn("t.pipeline.session_id", bundle)
        self.assertIn("t.control.generation_id", bundle)
        self.assertIn("irona.lastAlertTransition.v1", bundle)
        self.assertIn("localStorage.getItem(Ie)", bundle)
        self.assertIn("localStorage.setItem(Ie,te)", bundle)
        self.assertNotIn('riskLevel===0?(u=0,c.value="none")', bundle)

    def test_alert_bundle_cache_version_is_current(self):
        """The runtime rewrites the bundle's script tags at serve time.

        Pin the invariant, not one literal version: exactly one bridge version
        may be injected, and the shipped index.html must reference the script so
        the rewrite has something to match.
        """
        index = self.read_dist("index.html")
        runtime = (self.ROOT / "orin_runtime.py").read_text(encoding="utf-8")

        self.assertIn("/frontend-bridge.js", index)
        versions = set(
            re.findall(r"/frontend-bridge\.js\?v=([0-9a-zA-Z._-]+)", runtime)
        )
        self.assertEqual(len(versions), 1, versions)

    def test_pcm_ack_preserves_dynamic_intervention_kind(self):
        bootstrap = (
            self.ROOT / "frontend_pcm" / "pcm-stream-bootstrap.js"
        ).read_text(encoding="utf-8")
        runtime = (self.ROOT / "orin_runtime.py").read_text(
            encoding="utf-8"
        )

        self.assertIn('kind: state.active.kind || "voice_reply"', bootstrap)

        # The cache buster must be bumped whenever the bootstrap changes, and
        # every page must request the same version, or a phone keeps replaying
        # a stale bundle. Pin the invariant, not one literal version.
        pattern = r"/pcm-stream-bootstrap\.js\?v=([0-9a-zA-Z._-]+)"
        runtime_versions = set(re.findall(pattern, runtime))
        ui_versions = set(
            re.findall(
                pattern,
                (self.ROOT / "conversation_ui.html").read_text(
                    encoding="utf-8"
                ),
            )
        )

        self.assertEqual(len(runtime_versions), 1, runtime_versions)
        self.assertEqual(runtime_versions, ui_versions)

    def test_phone_sends_gps_at_one_hertz_from_a_cached_watch_fix(self):
        bridge = (
            self.ROOT / "frontend_pcm" / "frontend-bridge.js"
        ).read_text(encoding="utf-8")
        runtime = (self.ROOT / "orin_runtime.py").read_text(encoding="utf-8")

        # EDGE_INTEGRATION §4: anything slower than ~3.7s leaves the server
        # in COLLECTING forever, so the 30s heartbeat cannot come back.
        self.assertIn("const GPS_SEND_INTERVAL_MS = 1000;", bridge)
        self.assertIn(
            "setInterval(sendPhoneGpsFix, GPS_SEND_INTERVAL_MS)",
            bridge,
        )
        # One open watch feeding a 1 Hz post, not a per-tick position request.
        self.assertIn("navigator.geolocation.watchPosition(", bridge)
        self.assertNotIn("navigator.geolocation.getCurrentPosition(", bridge)
        self.assertIn("const GPS_MAX_ACCURACY_M = 50;", bridge)
        self.assertIn("startPhoneGpsLoop();", bridge)
        self.assertIn('document.visibilityState === "visible"', bridge)
        # A parked phone must stop billing the server's routing provider.
        self.assertIn("stopPhoneGpsLoop", bridge)
        self.assertIn('window.addEventListener("pagehide"', bridge)
        # A one-shot probe at page load was the original bug.
        self.assertNotIn("probePhoneGps", bridge)
        self.assertIn("ILONA_LOCATION_PHONE_INTERVAL_SEC", runtime)
        self.assertIn("ILONA_LOCATION_MAX_ACCURACY_M", runtime)

    def test_rest_area_button_runs_gyeongbu_route_simulation(self):
        bridge = (
            Path(__file__).resolve().parents[1]
            / "frontend_pcm"
            / "frontend-bridge.js"
        ).read_text(encoding="utf-8")

        self.assertIn("경부고속도로 ${current}/${total}", bridge)
        self.assertIn('fetch("/api/orin/rest-area/test"', bridge)
        self.assertIn('method: "GET"', bridge)

    def test_pwa_manifest_uses_address_bar_free_display_mode(self):
        manifest = json.loads(
            (self.ROOT / "frontend_pcm" / "manifest.webmanifest").read_text(
                encoding="utf-8",
            )
        )

        self.assertEqual(manifest["scope"], "/")
        self.assertEqual(manifest["display"], "standalone")
        self.assertIn("fullscreen", manifest["display_override"])
        self.assertTrue(manifest["start_url"].startswith("/calibration"))

    def test_pwa_bootstrap_registers_service_worker_and_fullscreen_action(self):
        bootstrap = (
            self.ROOT / "frontend_pcm" / "pwa-bootstrap.js"
        ).read_text(encoding="utf-8")

        self.assertIn("beforeinstallprompt", bootstrap)
        self.assertIn("requestFullscreen", bootstrap)
        self.assertIn("window.isSecureContext", bootstrap)
        self.assertIn("/pwa-service-worker.js", bootstrap)
        self.assertIn('fetch("/api/orin/status"', bootstrap)
        self.assertIn('window.location.replace("/calibration', bootstrap)

    def test_calibration_face_alignment_circle_is_removed(self):
        bundle = self.read_dist("assets/CalibrationView-*.js")

        self.assertIn('w-[92%] aspect-square hidden', bundle)
        self.assertIn('w-[96%] aspect-[3/4] hidden', bundle)
        self.assertNotIn('w-[46%] aspect-[4/5]', bundle)
        self.assertIn('화면 안에서 고개를 천천히 돌리세요', bundle)

    def test_calibration_bridge_uses_exact_frame_and_explicit_stages(self):
        bridge = (
            self.ROOT / "frontend_pcm" / "frontend-bridge.js"
        ).read_text(encoding="utf-8")

        self.assertIn('object-fit: contain !important', bridge)
        self.assertIn('viewport.style.aspectRatio = "4 / 3"', bridge)
        self.assertIn('fetch("/api/calibration/ready"', bridge)
        self.assertIn('정면 응시 5초 시작', bridge)
        self.assertIn('고개 회전 5초 시작', bridge)
        self.assertIn('3단계 · 정면 복귀', bridge)
        self.assertIn('얼굴 추적 유지 중', bridge)
        self.assertIn('img[alt="운전자 캐빈 영상"]', bridge)
        self.assertIn('object-fit: contain !important', bridge)
        self.assertIn('.w-56.h-56.border-2.rounded-full.relative', bridge)
        self.assertNotIn('운전자 감지 영역', bridge)
        self.assertIn('now - stableFaceUi.missingSince >= 3000', bridge)
        self.assertIn('applyStableFaceUi()', bridge)

    def test_calibration_waiting_keeps_face_inference_active(self):
        server = (self.ROOT / "dashboard_server.py").read_text(
            encoding="utf-8"
        )
        runtime = (self.ROOT / "orin_runtime.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("result = face_mesh.process(frame)", server)
        self.assertIn('"calibration_face_status"', runtime)

    def test_camera_stream_retries_after_navigation_stall(self):
        bridge = (
            self.ROOT / "frontend_pcm" / "frontend-bridge.js"
        ).read_text(encoding="utf-8")

        self.assertIn("refreshCameraStreamWatchdog", bridge)
        self.assertIn('img[alt="운전자 캐빈 영상"]', bridge)
        self.assertIn("ilona_camera_retry", bridge)
        self.assertIn("performance.now() - state.startedAt < 2500", bridge)


if __name__ == "__main__":
    unittest.main()
