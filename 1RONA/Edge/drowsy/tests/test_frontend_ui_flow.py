import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BRIDGE = REPO / "frontend_pcm" / "frontend-bridge.js"


def bridge() -> str:
    return BRIDGE.read_text(encoding="utf-8")


class BridgeStaysLoadableTest(unittest.TestCase):
    """구문 오류 하나면 브리지 전체가 로드되지 않는다.

    GPS 전송, 캘리브레이션 동기화, 네이티브 브리지가 같은 파일에 있다. 증상은
    "폰에서 아무것도 안 된다"로만 보여서 원인 찾기가 어렵다.
    """

    def test_syntax_is_valid(self):
        import shutil

        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs 가 없어 구문 검사를 못 한다")
        checker = REPO / "scripts" / "check_js_syntax.js"
        self.assertTrue(checker.is_file(), "구문 검사기가 없다")
        result = subprocess.run(
            [gjs, str(checker), str(BRIDGE)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            result.returncode, 0, f"{result.stdout}\n{result.stderr}"
        )

    def test_existing_features_are_still_wired(self):
        # UI 흐름을 얹으면서 기존 기능을 떨어뜨리지 않았는지.
        tick = bridge().split("function refreshFrontendEnhancements() {")[1].split("\n}")[0]
        for name in (
            "refreshRestAreaText",
            "syncCalibrationLayout",
            "applyStableFaceUi",
            "applyManagementUi",
            "hideDrowsinessPopups",
            "refreshCameraStreamWatchdog",
        ):
            self.assertIn(name, tick, f"{name} 이 틱에서 빠졌다")

    def test_gps_and_native_bridge_survive(self):
        source = bridge()
        for name in (
            "startPhoneGpsLoop",
            "watchPhoneGpsLifecycle",
            "syncNativeMonitoring",
            "refreshCalibrationState",
        ):
            self.assertIn(f"{name}(", source)


class CalibrationFirstTest(unittest.TestCase):
    """첫 실행에는 캘리브레이션을 거쳐야 한다."""

    def test_guard_reads_orin_mode_not_client_storage(self):
        # 앱은 완료 플래그를 저장하지 않는다. 두 곳에 상태가 생기면 어긋난다.
        source = bridge()
        self.assertIn("payload?.pipeline?.mode", source)
        self.assertNotIn("localStorage.setItem", source)

    def test_stabilizing_counts_as_calibrated(self):
        # 앱은 캘리브레이션이 끝나면 곧바로 /main 으로 push 하는데 그때 Orin 모드는
        # 아직 stabilizing 이다. monitoring 만 허용하면 되돌려버린다.
        source = bridge()
        self.assertIn('CALIBRATED_MODES = new Set(["stabilizing", "monitoring"])', source)

    def test_settings_is_an_escape_hatch(self):
        # 화면이 막혔을 때 빠져나갈 구멍이 하나는 있어야 한다.
        source = bridge()
        guarded = source.split("CALIBRATION_GUARDED_PATHS = new Set(")[1].split(")")[0]
        self.assertNotIn("/settings", guarded)
        for path in ("/main", "/navigation"):
            self.assertIn(path, guarded)

    def test_live_view_is_not_yanked_away(self):
        # /dashboard 를 가드에 넣었더니 영상을 보는 도중 모드가 monitoring 이 아닌
        # 순간 화면이 캘리브레이션으로 튕겼다. x 를 누를 때까지 머물러야 한다.
        guarded = bridge().split("CALIBRATION_GUARDED_PATHS = new Set(")[1].split(")")[0]
        self.assertNotIn("/dashboard", guarded)

    def test_removing_dashboard_from_the_guard_leaves_no_hole(self):
        # /dashboard 는 /main 의 버튼으로만 갈 수 있고 /main 은 여전히 가드 대상이다.
        guarded = bridge().split("CALIBRATION_GUARDED_PATHS = new Set(")[1].split(")")[0]
        self.assertIn("/main", guarded)
        self.assertIn('"/"', guarded)

    def test_guard_ignores_a_stale_or_missing_reading(self):
        # 근거 없이 화면을 옮기면 사용자가 이유를 알 수 없다.
        body = bridge().split("function enforceCalibrationFirst()")[1].split("\nfunction ")[0]
        self.assertIn("flowState.mode === null", body)
        self.assertIn("flowState.modeAt > 5000", body)

    def test_guard_does_not_fight_app_routing(self):
        body = bridge().split("function enforceCalibrationFirst()")[1].split("\nfunction ")[0]
        self.assertIn("lastRedirectAt", body)

    def test_network_failure_keeps_the_last_mode(self):
        # 모드를 비우면 가드가 사용자를 캘리브레이션으로 튕겨낸다.
        body = bridge().split("async function refreshPipelineMode()")[1].split("\nfunction ")[0]
        self.assertIn("catch", body)
        self.assertNotIn("flowState.mode = null", body)


class FullscreenCameraTest(unittest.TestCase):
    """캘리브레이션과 대시보드에서 카메라를 화면 전체로 쓴다."""

    def test_only_dashboard_goes_fullscreen(self):
        # 캘리브레이션에도 걸었더니 카메라가 헤더까지 덮어 상단이 어두워지고
        # 안내 패널이 카메라 위로 떠서 레이아웃이 망가졌다.
        body = bridge().split("function syncFullscreenCamera()")[1].split("\nfunction ")[0]
        self.assertIn('wantFullscreen = path === "/dashboard"', body)
        self.assertNotIn('path === "/calibration" ||', body)

    def test_calibration_keeps_its_original_layout(self):
        # 캘리브레이션은 기존 ensureCalibrationStyles/syncCalibrationLayout 을
        # 그대로 쓴다. 풀화면 CSS 가 그 패널을 건드리면 안 된다.
        css = bridge().split("function ensureFlowStyles()")[1].split("document.head.appendChild")[0]
        self.assertNotIn("#ilona-calibration-panel", css)
        self.assertIn("function ensureCalibrationStyles", bridge())

    def test_nav_is_hidden_on_calibration_and_live_view(self):
        source = bridge()
        hidden = source.split("NAV_HIDDEN_PATHS = new Set(")[1].split(")")[0]
        self.assertIn("/calibration", hidden)
        self.assertIn("/dashboard", hidden)
        body = source.split("function syncNavVisibility()")[1].split("\nfunction ")[0]
        self.assertIn("NAV_HIDDEN_PATHS.has(location.pathname)", body)
        tick = source.split("function refreshFrontendEnhancements() {")[1].split("\n}")[0]
        self.assertIn("syncNavVisibility()", tick)

    def test_dashboard_has_a_way_out(self):
        # 하단 네비에서 경로를 지웠으므로 닫기 버튼이 없으면 갇힌다.
        body = bridge().split("function syncFullscreenCamera()")[1].split("\nfunction ")[0]
        self.assertIn('ensureCamCloseButton(path === "/dashboard")', body)
        close = bridge().split("function ensureCamCloseButton(")[1].split("\nfunction ")[0]
        self.assertIn('navigateTo("/main")', close)

    def test_calibration_has_no_escape_button(self):
        # 측정을 중간에 벗어나면 처음부터 다시 해야 한다.
        body = bridge().split("function syncFullscreenCamera()")[1].split("\nfunction ")[0]
        self.assertNotIn('ensureCamCloseButton(true)', body)

    def test_scroll_focus_is_skipped_while_fullscreen(self):
        # fixed 요소에 scrollIntoView 를 계속 호출할 이유가 없다.
        tick = bridge().split("function refreshFrontendEnhancements() {")[1].split("\n}")[0]
        self.assertIn('classList.contains("ilona-fullscreen-cam")', tick)
        self.assertIn("focusLiveCameraOnce()", tick)


class BottomNavTest(unittest.TestCase):
    """하단 네비게이션은 설정만 남긴다."""

    def test_only_settings_is_kept(self):
        source = bridge()
        self.assertIn('NAV_KEEP = new Set(["/settings"])', source)

    def test_it_only_touches_the_nav_bar(self):
        # 본문에 같은 href 가 있어도 남겨야 한다.
        body = bridge().split("function syncBottomNav()")[1].split("\nfunction ")[0]
        self.assertIn('link.closest("nav, footer,', body)
        self.assertIn("if (!bar) continue", body)

    def test_hiding_is_idempotent(self):
        body = bridge().split("function syncBottomNav()")[1].split("\nfunction ")[0]
        self.assertIn("ilonaNavHidden", body)


class CacheBusterTest(unittest.TestCase):
    def test_runtime_serves_a_fresh_version(self):
        # 폰 WebView 는 이전 브리지를 캐시한다. 버전을 올리지 않으면 반영되지 않는다.
        runtime = (REPO / "orin_runtime.py").read_text()
        self.assertIn("frontend-bridge.js?v=20260807-ui-flow-v3", runtime)


if __name__ == "__main__":
    unittest.main()


class DiagnosticOverlayTest(unittest.TestCase):
    """EAR/MAR/PERCLOS 오버레이는 모니터링 중에만 그린다.

    `/video` 는 캘리브레이션 화면과 대시보드가 공유하는 단일 스트림이다. 프레임을
    한 번만 인코딩해 모든 클라이언트에 보내므로 클라이언트별로 오버레이를 다르게
    할 수 없다. 그래서 그리는 시점을 모드로 가른다.
    """

    def _server(self) -> str:
        return (REPO / "dashboard_server.py").read_text()

    def test_overlay_is_gated_on_mode(self):
        source = self._server()
        self.assertIn("OVERLAY_ONLY_WHILE_MONITORING", source)
        self.assertIn('if overlay_mode == "monitoring":', source)

    def test_gate_reads_mode_under_the_lock(self):
        # shared.mode 는 감지 루프와 API 스레드가 같이 만진다.
        source = self._server()
        block = source.split("if OVERLAY_ONLY_WHILE_MONITORING:")[1][:200]
        self.assertIn("with shared.lock:", block)
        self.assertIn("overlay_mode = shared.mode", block)

    def test_it_can_be_turned_back_on_for_debugging(self):
        source = self._server()
        self.assertIn("ILONA_OVERLAY_ONLY_WHILE_MONITORING", source)

    def test_calibration_guidance_is_untouched(self):
        # 캘리브레이션 자체 안내는 별도 함수가 그린다. 같이 지우면 안 된다.
        source = self._server()
        self.assertIn("_draw_calibration_feedback(", source)


class DashboardIsolationTest(unittest.TestCase):
    """`/main` 의 "모니터링 정보 보기" 는 실시간 영상만 보여준다.

    대시보드("안전 운전 대시보드")에는 등급 카드, 지표 카드, 주행 환경이 같이
    있는데 그 버튼은 카메라를 보려고 누르는 것이다.
    """

    def test_siblings_are_hidden_not_merely_covered(self):
        # 덮기만 하면 z-index 가 더 높은 요소가 위로 올라오고, 전환 순간에
        # 대시보드가 한 번 보였다 사라진다.
        source = bridge()
        self.assertIn("function markCameraSiblings(", source)
        css = source.split("function ensureFlowStyles()")[1].split("document.head.appendChild")[0]
        self.assertIn('body.ilona-cam-isolate [data-ilona-cam-sibling="1"]', css)
        self.assertIn("display: none", css)

    def test_isolation_is_gated_by_a_body_class(self):
        # 표시가 남아 있어도 다른 화면에서는 규칙이 적용되지 않아야 한다.
        body = bridge().split("function syncFullscreenCamera()")[1].split("\nfunction ")[0]
        self.assertIn('classList.remove("ilona-cam-isolate")', body)
        self.assertIn('classList.add("ilona-cam-isolate")', body)

    def test_it_walks_up_instead_of_naming_classes(self):
        # 번들이 바뀌어도 카메라 하나만 찾으면 동작해야 한다.
        body = bridge().split("function markCameraSiblings(")[1].split("\nfunction ")[0]
        self.assertIn("node.parentElement", body)
        self.assertIn("!== document.body", body)

    def test_the_close_button_is_never_hidden(self):
        body = bridge().split("function markCameraSiblings(")[1].split("\nfunction ")[0]
        self.assertIn('sibling.id === "ilona-cam-close"', body)
