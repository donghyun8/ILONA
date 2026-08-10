// Stable frontend glue served outside replaceable Vue dist bundles.
const restArea =
  window.__ILONA_REST_AREA__ ||
  (window.__ILONA_REST_AREA__ = {
    name: "졸음쉼터 조회 중",
    facilities: "",
    distance: "-",
    eta: "-",
  });

function replaceExactText(root, expected, value) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (
      node.nodeValue?.trim() === expected &&
      value &&
      node.nodeValue !== value
    ) {
      node.nodeValue = value;
    }
  }
}

function setText(element, value) {
  if (element && value && element.textContent !== value) {
    element.textContent = value;
  }
}

// The application server rebuilds speed and bearing from a rolling 15-second
// buffer that needs 5 valid coordinates and 4 seconds of observation, so any
// spacing beyond ~3.7s leaves it in COLLECTING forever (EDGE_INTEGRATION §4).
// Keep one watchPosition stream open and post its newest fix every second:
// calling getCurrentPosition on each tick would drain the battery and get
// throttled in a backgrounded PWA.
const GPS_SEND_INTERVAL_MS = 1000;
const GPS_DIAGNOSTIC_REPEAT_MS = 300000;
// The server ignores fixes worse than this and they still cost a buffer slot.
const GPS_MAX_ACCURACY_M = 50;
// A parked phone left on the charger would otherwise keep the server calling
// its routing provider every 30 s (EDGE_INTEGRATION §7).
const GPS_IDLE_STOP_MS = 120000;

const phoneGps = {
  timer: null,
  watchId: null,
  sending: false,
  latestFix: null,
  sentFixTimestamp: null,
  hiddenSince: null,
  // Orin owns the threshold through ILONA_LOCATION_MAX_ACCURACY_M so an indoor
  // test can relax it without editing this file.
  maxAccuracyM: GPS_MAX_ACCURACY_M,
  reportedAt: new Map(),
};

async function syncGpsAccuracyLimit() {
  try {
    const response = await fetch("/api/orin/location", {cache: "no-store"});
    if (!response.ok) return;
    const limit = Number((await response.json())?.max_accuracy_m);
    if (Number.isFinite(limit) && limit > 0) phoneGps.maxAccuracyM = limit;
  } catch {
    // The compiled-in default stays in effect until the next page load.
  }
}

async function reportGpsDiagnostic(extra = {}) {
  const payload = {
    stage: "frontend_loaded",
    page_url: location.href,
    secure_context: window.isSecureContext,
    geolocation_available: Boolean(navigator.geolocation),
    permission_state: "unknown",
    user_agent: navigator.userAgent,
    ...extra,
  };
  // Without this the 30-second retry loop would repeat one denied permission
  // forever.  /api/orin/location counters still record every attempt.
  const key = `${payload.stage}:${payload.error_code ?? ""}`;
  const lastReportedAt = phoneGps.reportedAt.get(key);
  if (
    lastReportedAt !== undefined &&
    performance.now() - lastReportedAt < GPS_DIAGNOSTIC_REPEAT_MS
  ) {
    return;
  }
  phoneGps.reportedAt.set(key, performance.now());
  try {
    if (navigator.permissions?.query) {
      const permission = await navigator.permissions.query({
        name: "geolocation",
      });
      payload.permission_state = permission.state;
    }
  } catch {
    // Some mobile browsers expose geolocation but not its Permissions query.
  }
  fetch("/api/orin/location/diagnostic", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
    cache: "no-store",
  }).catch(() => {});
}

function startPhoneGpsWatch() {
  if (phoneGps.watchId !== null) return;
  phoneGps.watchId = navigator.geolocation.watchPosition(
    (position) => {
      if (position.coords.accuracy > phoneGps.maxAccuracyM) {
        // Dropped here rather than at Orin: the server would spend a buffer
        // slot on it and break the segments around it.
        reportGpsDiagnostic({
          stage: "position_low_accuracy",
          error_message: `accuracy ${Math.round(position.coords.accuracy)}m`,
        });
        return;
      }
      phoneGps.latestFix = position;
      reportGpsDiagnostic({stage: "position_acquired"});
    },
    (error) => {
      reportGpsDiagnostic({
        stage: "position_error",
        error_code: error.code,
        error_message: error.message,
      });
    },
    {enableHighAccuracy: true, maximumAge: 1000, timeout: 10000},
  );
}

async function sendPhoneGpsFix() {
  const position = phoneGps.latestFix;
  // Nothing new to say: skip the tick instead of queueing or replaying an old
  // coordinate, which the server would read as a zero-length segment.
  if (position === null) return;
  if (position.timestamp === phoneGps.sentFixTimestamp) return;
  // A slow request must not let ticks pile up into a burst.
  if (phoneGps.sending) return;
  phoneGps.sending = true;
  try {
    const response = await fetch("/api/orin/location", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        latitude: position.coords.latitude,
        longitude: position.coords.longitude,
        recordedAt: new Date(position.timestamp).toISOString(),
        accuracy_m: position.coords.accuracy,
        speed_mps: position.coords.speed,
        bearing_deg: position.coords.heading,
      }),
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    phoneGps.sentFixTimestamp = position.timestamp;
  } catch (error) {
    // The fix is deliberately not retried: the next tick carries a fresher one.
    reportGpsDiagnostic({
      stage: "location_post_failed",
      error_message: error?.message || String(error),
    });
  } finally {
    phoneGps.sending = false;
  }
}

function stopPhoneGpsLoop(reason) {
  if (phoneGps.timer === null && phoneGps.watchId === null) return;
  if (phoneGps.timer !== null) {
    clearInterval(phoneGps.timer);
    phoneGps.timer = null;
  }
  if (phoneGps.watchId !== null) {
    navigator.geolocation.clearWatch(phoneGps.watchId);
    phoneGps.watchId = null;
  }
  phoneGps.latestFix = null;
  phoneGps.sentFixTimestamp = null;
  reportGpsDiagnostic({stage: "gps_loop_stopped", error_message: reason});
}

function startPhoneGpsLoop() {
  if (!navigator.geolocation) {
    reportGpsDiagnostic({
      stage: "geolocation_unavailable",
      error_message: "navigator.geolocation is unavailable",
    });
    return;
  }
  if (phoneGps.timer !== null) return;
  reportGpsDiagnostic();
  syncGpsAccuracyLimit();
  startPhoneGpsWatch();
  phoneGps.timer = setInterval(sendPhoneGpsFix, GPS_SEND_INTERVAL_MS);
}

function watchPhoneGpsLifecycle() {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      phoneGps.hiddenSince = null;
      // Mobile browsers freeze timers for a backgrounded PWA, so restart rather
      // than assume the interval survived.
      startPhoneGpsLoop();
      sendPhoneGpsFix();
      return;
    }
    phoneGps.hiddenSince = Date.now();
    window.setTimeout(() => {
      if (
        phoneGps.hiddenSince !== null &&
        Date.now() - phoneGps.hiddenSince >= GPS_IDLE_STOP_MS
      ) {
        stopPhoneGpsLoop("hidden_for_idle_timeout");
      }
    }, GPS_IDLE_STOP_MS);
  });
  // Trip over: closing or navigating away must stop the server's routing calls.
  window.addEventListener("pagehide", () => stopPhoneGpsLoop("pagehide"));
}

function syncRestAreaTestButton() {
  const buttonId = "ilona-rest-area-test-button";
  const existing = document.getElementById(buttonId);
  if (!["/main", "/dashboard"].includes(location.pathname)) {
    existing?.remove();
    return;
  }
  if (existing) return;
  const button = document.createElement("button");
  button.id = buttonId;
  button.type = "button";
  button.textContent = "졸음쉼터 테스트";
  Object.assign(button.style, {
    position: "fixed",
    right: "16px",
    bottom: "88px",
    zIndex: "45",
    padding: "10px 14px",
    border: "1px solid rgba(255,255,255,.7)",
    borderRadius: "999px",
    background: "#0052ff",
    color: "white",
    fontSize: "13px",
    fontWeight: "700",
    boxShadow: "0 6px 18px rgba(0,0,0,.22)",
  });
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "주행 준비 중…";
    try {
      const startResponse = await fetch("/api/orin/rest-area/test", {
        method: "POST",
        cache: "no-store",
      });
      if (!startResponse.ok) {
        throw new Error(`시뮬레이션 시작 실패: HTTP ${startResponse.status}`);
      }
      let result = await startResponse.json();
      const startedAt = performance.now();
      // A continuous demo replay never completes, so read its current
      // recommendation instead of waiting for a route that has no end.
      while (result.simulation?.running && !result.simulation?.unlimited) {
        const current = Number(result.simulation?.sample_index || 0);
        const total = Number(result.simulation?.total_samples || 16);
        button.textContent = `경부고속도로 ${current}/${total}`;
        if (performance.now() - startedAt > 45000) {
          throw new Error("GPS 시뮬레이션 응답 제한시간 초과");
        }
        await new Promise((resolve) => setTimeout(resolve, 1000));
        const pollResponse = await fetch("/api/orin/rest-area/test", {
          method: "GET",
          cache: "no-store",
        });
        if (!pollResponse.ok) {
          throw new Error(`시뮬레이션 조회 실패: HTTP ${pollResponse.status}`);
        }
        result = await pollResponse.json();
      }
      if (result.simulation?.error) {
        throw new Error(result.simulation.error);
      }
      const place =
        result.simulation?.recommended_rest_place ||
        result.location?.recommended_rest_place;
      if (place) {
        Object.assign(restArea, {
          name: place.name || restArea.name,
          facilities: Array.isArray(place.reasons)
            ? place.reasons.join(" · ")
            : restArea.facilities,
          distance: Number.isFinite(Number(place.roadDistanceMeters))
            ? `${(Number(place.roadDistanceMeters) / 1000).toFixed(1)}km`
            : restArea.distance,
          eta: Number.isFinite(Number(place.etaMinutes))
            ? `${Math.round(Number(place.etaMinutes))}분`
            : restArea.eta,
        });
        location.assign("/navigation");
        return;
      }
      const serverStatus =
        result.simulation?.recommendation_status ||
        result.location?.recommendations?.status ||
        result.location?.availability ||
        "NO_RESULT";
      alert(
        `경부고속도로 남행 시뮬레이션은 완료됐지만 추천 결과가 없습니다: ${serverStatus}`,
      );
    } catch (error) {
      alert(`경부고속도로 GPS 테스트 실패: ${error?.message || error}`);
    } finally {
      button.disabled = false;
      button.textContent = "졸음쉼터 테스트";
    }
  });
  document.body.appendChild(button);
}

function refreshRestAreaText() {
  syncRestAreaTestButton();
  replaceExactText(document.body, "여주 휴게소", restArea.name);
  replaceExactText(document.body, "2.4km", restArea.distance);
  replaceExactText(document.body, "3분", restArea.eta);
  replaceExactText(document.body, "졸음쉼터 조회 중", restArea.name);

  const alertTitle = [...document.querySelectorAll("h2")].find((element) =>
    ["휴게소 안내", "휴식 장소 안내"].includes(element.textContent?.trim()),
  );
  const alert = alertTitle?.closest("div.fixed") || alertTitle?.parentElement?.parentElement;
  if (alert) {
    const name = alert.querySelector("h3.text-lg");
    const facilities = alert.querySelector("p.text-sm");
    const metrics = alert.querySelectorAll("p.text-3xl");
    setText(name, restArea.name);
    setText(facilities, restArea.facilities);
    setText(metrics[0], restArea.distance);
    setText(metrics[1], restArea.eta);
  }

  if (location.pathname === "/navigation") {
    replaceExactText(document.body, "259m", restArea.distance);
    const destination = [...document.querySelectorAll("span.text-lg.font-bold")];
    const name = destination.find(
      (element) => !element.classList.contains("tabular-nums"),
    );
    const distance = destination.find((element) =>
      element.classList.contains("tabular-nums"),
    );
    setText(name, restArea.name);
    setText(distance, restArea.distance);
  }
}

const calibrationUi = {
  latest: null,
  polling: false,
  readyPending: false,
};

const stableFaceUi = {
  detected: true,
  missingSince: null,
  polling: false,
};

function applyManagementUi() {
  replaceExactText(
    document.body,
    "1단계 · 주의 · 휴식 권고",
    "최초 경고 · 전방 집중 요청",
  );
  replaceExactText(
    document.body,
    "2단계 · 위험 · 경로 안내 제공",
    "졸음 재확인 · 자세 교정 요청",
  );
  replaceExactText(
    document.body,
    "3단계 · 심각 · 운전자 대화 진행",
    "강한 휴식 권고 · 안전한 정차 제안",
  );
  replaceExactText(document.body, "Moderate", "관리 시작");
  replaceExactText(document.body, "High", "재확인");
  replaceExactText(document.body, "Danger", "휴식 권고");
  replaceExactText(document.body, "Critical", "휴식 필요");

}

// The warning already reaches the driver as speech, and on the third one Naver
// Map takes over the screen anyway. A modal on top of that only hides the live
// feed the driver is being asked to look at, so keep those roots collapsed.
// (DrowsinessDetectedModal / voice alert in index-*.js.)
function hideDrowsinessPopups() {
  for (const root of document.querySelectorAll(
    ".alert-root, .voice-alert-root",
  )) {
    if (root.dataset.ilonaHidden === "1") continue;
    root.dataset.ilonaHidden = "1";
    root.style.display = "none";
  }
}

// The dashboard stacks the cabin feed below the grade and metric cards, so
// pressing "모니터링 정보 보기" lands on text and the driver has to scroll.
// Bring the feed into view once per visit and then leave scrolling alone.
const cameraFocus = {lastPath: null, done: false};

function focusLiveCameraOnce() {
  if (location.pathname !== "/dashboard") {
    cameraFocus.lastPath = location.pathname;
    cameraFocus.done = false;
    return;
  }
  if (cameraFocus.lastPath !== "/dashboard") {
    cameraFocus.lastPath = "/dashboard";
    cameraFocus.done = false;
  }
  if (cameraFocus.done) return;
  const image = document.querySelector('img[alt="운전자 캐빈 영상"]');
  if (!image) return;
  const card = image.closest("section, article, div[class*='rounded']") || image;
  try {
    card.scrollIntoView({block: "start", behavior: "smooth"});
    cameraFocus.done = true;
  } catch (_error) {
    // Older WebViews reject the options object; a plain call still helps.
    card.scrollIntoView();
    cameraFocus.done = true;
  }
}

// The deployed CameraView uses a long-lived MJPEG <img>.  On mobile WebView
// navigation, an old stream can occasionally remain half-open while the new
// component waits forever for its first JPEG ("카메라 연결 중").  Retry only
// the initial load; once the first frame arrives the normal MJPEG stream is
// left untouched.
const cameraStreamWatch = new WeakMap();

function refreshCameraStreamWatchdog() {
  for (const image of document.querySelectorAll(
    'img[alt="운전자 캐빈 영상"]',
  )) {
    if (!image.src) continue;
    let state = cameraStreamWatch.get(image);
    if (!state) {
      state = {startedAt: performance.now(), live: false, attempts: 0};
      cameraStreamWatch.set(image, state);
      image.addEventListener("load", () => {
        state.live = true;
      });
      image.addEventListener("error", () => {
        state.live = false;
        // Retry on the following watchdog tick rather than inside the error
        // handler, so the Vue error handler completes first.
        state.startedAt = 0;
      });
    }
    if (state.live || performance.now() - state.startedAt < 2500) continue;

    state.startedAt = performance.now();
    state.attempts += 1;
    const url = new URL(image.src, location.href);
    url.searchParams.set("ilona_camera_retry", `${Date.now()}_${state.attempts}`);
    image.src = url.pathname + url.search;
  }
}

function applyStableFaceUi() {
  if (!document.body) return;
  const detected = stableFaceUi.detected;
  replaceExactText(document.body, detected ? "Undetected" : "Detected", detected ? "Detected" : "Undetected");
  replaceExactText(
    document.body,
    detected ? "얼굴 미감지" : "얼굴 감지됨",
    detected ? "얼굴 감지됨" : "얼굴 미감지",
  );
  for (const badge of document.querySelectorAll(
    '[title="얼굴이 감지되고 있습니다"], [title="얼굴이 감지되지 않습니다"]',
  )) {
    badge.title = detected
      ? "얼굴이 감지되고 있습니다"
      : "얼굴이 감지되지 않습니다";
    badge.classList.toggle("bg-success/10", detected);
    badge.classList.toggle("text-success", detected);
    badge.classList.toggle("bg-error/10", !detected);
    badge.classList.toggle("text-error", !detected);
    const dot = badge.querySelector("span");
    if (dot) {
      dot.classList.toggle("bg-success", detected);
      dot.classList.toggle("bg-error", !detected);
      dot.classList.toggle("animate-pulse", !detected);
    }
  }
}

async function refreshStableFaceUi() {
  if (stableFaceUi.polling) return;
  stableFaceUi.polling = true;
  try {
    const response = await fetch("/api/orin/status", {cache: "no-store"});
    if (!response.ok) return;
    const payload = await response.json();
    const reported =
      payload?.detector?.face_found ??
      payload?.pipeline?.calibration?.face_found;
    const now = performance.now();
    if (reported === true) {
      stableFaceUi.detected = true;
      stableFaceUi.missingSince = null;
    } else if (reported === false) {
      stableFaceUi.missingSince ??= now;
      if (now - stableFaceUi.missingSince >= 3000) {
        stableFaceUi.detected = false;
      }
    }
    applyStableFaceUi();
    applyManagementUi();
  } catch {
    // A network reconnect is not evidence that the driver's face disappeared.
  } finally {
    stableFaceUi.polling = false;
  }
}

function ensureCalibrationStyles() {
  if (document.getElementById("ilona-calibration-styles")) return;
  const style = document.createElement("style");
  style.id = "ilona-calibration-styles";
  style.textContent = `
    body.ilona-calibration-page img[alt="운전자 캐빈 영상"] {
      object-fit: contain !important;
      background: #05080d !important;
    }
    #ilona-calibration-panel {
      margin-top: 12px; padding: 14px; border-radius: 16px;
      background: linear-gradient(145deg, rgba(0,82,255,.16), rgba(4,16,34,.86));
      border: 1px solid rgba(107,164,255,.48); color: white;
      box-shadow: 0 10px 28px rgba(0,0,0,.2);
    }
    #ilona-calibration-panel .ilona-calibration-top {
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
    }
    #ilona-calibration-phase {
      display: inline-flex; align-items: center; padding: 5px 10px; border-radius: 999px;
      background: #0052ff; font-size: 12px; font-weight: 900;
    }
    #ilona-calibration-countdown {font-size: 25px; line-height: 1; font-weight: 900;}
    #ilona-calibration-instruction {margin-top: 11px; font-size: 18px; line-height: 1.35; font-weight: 900;}
    #ilona-calibration-detail {margin-top: 5px; color: rgba(255,255,255,.74); font-size: 13px; line-height: 1.4;}
    #ilona-calibration-face-status {margin-top: 10px; font-size: 13px; font-weight: 800; color: #7dffb2;}
    #ilona-calibration-ready {
      width: 100%; margin-top: 12px; padding: 13px 14px; border: 0; border-radius: 13px;
      background: #fff; color: #003dbd; font-size: 16px; font-weight: 900;
      box-shadow: 0 5px 16px rgba(0,0,0,.22);
    }
    #ilona-calibration-ready:disabled {opacity: .55;}
    img[alt="운전자 캐빈 영상"] {
      object-fit: contain !important;
      background: #09111f !important;
    }
    .w-56.h-56.border-2.rounded-full.relative {
      display: none !important;
    }
  `;
  document.head.appendChild(style);
}

function syncCalibrationLayout() {
  const active = location.pathname === "/calibration";
  document.body.classList.toggle("ilona-calibration-page", active);
  if (!active) {
    document.getElementById("ilona-driver-roi-guide")?.remove();
    document.getElementById("ilona-calibration-panel")?.remove();
    return;
  }

  ensureCalibrationStyles();
  const image = document.querySelector('img[alt="운전자 캐빈 영상"]');
  if (!image) return;
  image.style.objectFit = "contain";
  const viewport = image.closest("div.relative.rounded-lg.overflow-hidden") || image.parentElement;
  if (!viewport) return;
  viewport.style.aspectRatio = "4 / 3";

  const oldCameraGuide = [...viewport.querySelectorAll("div")].find((element) =>
    element.className?.includes?.("absolute bottom-4"),
  );
  if (oldCameraGuide) oldCameraGuide.style.display = "none";

  document.getElementById("ilona-driver-roi-guide")?.remove();

  let panel = document.getElementById("ilona-calibration-panel");
  if (!panel) {
    panel = document.createElement("section");
    panel.id = "ilona-calibration-panel";
    panel.innerHTML = `
      <div class="ilona-calibration-top">
        <span id="ilona-calibration-phase">카메라 준비</span>
        <strong id="ilona-calibration-countdown">준비</strong>
      </div>
      <div id="ilona-calibration-instruction">카메라를 준비하고 있습니다</div>
      <div id="ilona-calibration-detail">얼굴 전체가 점선 영역 안에 보이도록 앉아주세요.</div>
      <div id="ilona-calibration-face-status">● 카메라 연결 확인 중</div>
      <button id="ilona-calibration-ready" type="button" hidden>측정 시작</button>
    `;
    viewport.insertAdjacentElement("afterend", panel);
    panel.querySelector("#ilona-calibration-ready")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      calibrationUi.readyPending = true;
      button.disabled = true;
      button.textContent = "시작 중…";
      try {
        const response = await fetch("/api/calibration/ready", {
          method: "POST",
          cache: "no-store",
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
      } catch (error) {
        calibrationUi.readyPending = false;
        button.disabled = false;
        button.textContent = "다시 시도";
        console.error("Calibration ready failed", error);
      }
    });
  }

  const subtitle = document.querySelector("h1")?.nextElementSibling;
  setText(subtitle, "안내에 따라 정면 5초와 고개 회전 5초를 측정합니다.");
  for (const heading of document.querySelectorAll("h2, h3")) {
    if (["머리 회전 진행", "회전 단계"].includes(heading.textContent?.trim())) {
      heading.parentElement.style.display = "none";
    }
  }
  if (calibrationUi.latest) renderCalibrationState(calibrationUi.latest);
}

function renderCalibrationState(payload) {
  const panel = document.getElementById("ilona-calibration-panel");
  if (!panel) return;
  const info = payload.calibration || {};
  const mode = payload.mode || "waiting";
  const direction = info.direction || "center";
  const waiting = Boolean(info.waiting_for_ready);
  if (!waiting) calibrationUi.readyPending = false;
  const remaining = Number(info.remaining_sec);
  const faceFound = info.face_found;
  const rawFaceFound = info.raw_face_found;
  const phase = panel.querySelector("#ilona-calibration-phase");
  const countdown = panel.querySelector("#ilona-calibration-countdown");
  const instruction = panel.querySelector("#ilona-calibration-instruction");
  const detail = panel.querySelector("#ilona-calibration-detail");
  const faceStatus = panel.querySelector("#ilona-calibration-face-status");
  const button = panel.querySelector("#ilona-calibration-ready");

  let phaseText = "카메라 준비";
  let instructionText = "카메라를 준비하고 있습니다";
  let detailText = "얼굴 전체가 점선 영역 안에 보이도록 앉아주세요.";
  let countdownText = "준비";
  let buttonText = "측정 시작";
  let showButton = false;

  if (info.done) {
    phaseText = "완료";
    instructionText = "캘리브레이션이 완료되었습니다";
    detailText = "졸음 감지 화면으로 이동합니다.";
    countdownText = "✓";
  } else if (mode === "stabilizing" || direction === "center_return") {
    phaseText = "3단계 · 정면 복귀";
    instructionText = "다시 정면을 보고 잠시 유지하세요";
    detailText = "고개와 시선을 정면으로 두면 자동 완료됩니다.";
    countdownText = Number.isFinite(remaining) ? `${remaining.toFixed(1)}초` : "2초";
  } else if (direction === "circular") {
    phaseText = "2단계 · 고개 회전";
    if (waiting) {
      instructionText = "준비되면 고개 회전 측정을 시작하세요";
      detailText = "시작 후 5초 동안 좌·우·위·아래로 천천히 크게 돌립니다.";
      countdownText = "5초";
      buttonText = "고개 회전 5초 시작";
      showButton = mode === "calibration";
    } else {
      instructionText = "고개를 천천히 크게 돌리세요";
      detailText = "좌 → 우 → 위 → 아래 방향을 자연스럽게 모두 보여주세요.";
      countdownText = Number.isFinite(remaining) ? `${remaining.toFixed(1)}초` : "5초";
    }
  } else {
    phaseText = "1단계 · 정면 응시";
    if (waiting) {
      instructionText = "얼굴을 맞춘 뒤 정면 측정을 시작하세요";
      detailText = "눈을 자연스럽게 뜨고 정면을 편안하게 5초간 봅니다.";
      countdownText = "5초";
      buttonText = "정면 응시 5초 시작";
      showButton = mode === "calibration";
    } else if (mode === "calibration") {
      instructionText = "움직이지 말고 정면을 보세요";
      detailText = "눈을 자연스럽게 뜬 상태를 유지해 주세요.";
      countdownText = Number.isFinite(remaining) ? `${remaining.toFixed(1)}초` : "5초";
    }
  }

  setText(phase, phaseText);
  setText(countdown, countdownText);
  setText(instruction, instructionText);
  setText(detail, detailText);
  button.hidden = !showButton;
  if (showButton) {
    button.disabled = calibrationUi.readyPending;
    setText(button, calibrationUi.readyPending ? "시작 중…" : buttonText);
  }

  if (faceFound === false) {
    setText(faceStatus, "● 얼굴 미검출 · 측정 시간이 일시정지됩니다");
    faceStatus.style.color = "#ff8d8d";
  } else if (faceFound === true && rawFaceFound === false) {
    setText(faceStatus, "● 얼굴 추적 유지 중 · 그대로 유지하세요");
    faceStatus.style.color = "#7dffb2";
  } else if (faceFound === true) {
    setText(faceStatus, "● 얼굴 감지 양호 · 그대로 유지하세요");
    faceStatus.style.color = "#7dffb2";
  } else {
    setText(faceStatus, "● 얼굴 감지를 확인하고 있습니다");
    faceStatus.style.color = "rgba(255,255,255,.72)";
  }
}

async function refreshCalibrationState() {
  if (location.pathname !== "/calibration" || calibrationUi.polling) return;
  calibrationUi.polling = true;
  try {
    const response = await fetch("/api/health", {cache: "no-store"});
    if (!response.ok) return;
    calibrationUi.latest = await response.json();
    syncCalibrationLayout();
    renderCalibrationState(calibrationUi.latest);
  } catch {
    // The existing camera/error UI remains visible during a short reconnect.
  } finally {
    calibrationUi.polling = false;
  }
}

// ── Android app bridge ──────────────────────────────────────────────────────
// The app injects window.AndroidBridge and its foreground service is the client
// that consumes rest_stop_guidance_started from /ws/orin. That service only
// starts when the web calls startMonitoring(), so without this the real drive
// flow never receives an event — only the app's own test button works.
const nativeBridge = {
  startedSessionId: null,
  lastState: null,
  failures: 0,
  reportedSignature: null,
};

function androidBridge() {
  const bridge = window.AndroidBridge;
  return bridge && typeof bridge.startMonitoring === "function" ? bridge : null;
}

// Report bridge reachability to Orin so a missing navigation launch can be
// traced without a USB console: the event log then says whether the bridge was
// injected at all and what the service reported back.
function reportBridgeState(extra = {}) {
  const bridge = androidBridge();
  let state = null;
  if (bridge && typeof bridge.getMonitoringState === "function") {
    try {
      state = String(bridge.getMonitoringState());
    } catch (error) {
      state = "ERROR:" + error;
    }
  }
  nativeBridge.lastState = state;
  const body = {
    bridge_available: Boolean(bridge),
    monitoring_state: state,
    started_session_id: nativeBridge.startedSessionId,
    page: location.pathname,
    ...extra,
  };
  // One event per distinct state, not one per poll.
  const signature = JSON.stringify(body);
  if (signature === nativeBridge.reportedSignature) return;
  nativeBridge.reportedSignature = signature;
  fetch("/api/orin/app-bridge", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: signature,
    keepalive: true,
  }).catch(() => {});
}

async function syncNativeMonitoring() {
  const bridge = androidBridge();
  if (!bridge) {
    // Plain browser, or the app did not inject the bridge on this page.
    reportBridgeState({start_called: false});
    return;
  }
  if (nativeBridge.failures > 3) return;
  try {
    const response = await fetch("/api/orin/status", {cache: "no-store"});
    if (!response.ok) return;
    const status = await response.json();
    const pipeline = status.pipeline || {};
    // Only a driving session is worth a foreground service; calibration is not.
    if (pipeline.mode !== "monitoring") return;
    const sessionId = String(pipeline.session_id || "");
    if (!sessionId || sessionId === nativeBridge.startedSessionId) return;

    bridge.startMonitoring(
      JSON.stringify({
        deviceId: "orin-" + (status.runtime?.run_id || "unknown"),
        sessionId,
      }),
    );
    nativeBridge.startedSessionId = sessionId;
    reportBridgeState({start_called: true});
    console.log(
      "[ilona] native monitoring started",
      sessionId,
      nativeBridge.lastState,
    );
  } catch (error) {
    nativeBridge.failures += 1;
    reportBridgeState({start_called: false, error: String(error)});
    console.warn("[ilona] native monitoring bridge failed", error);
  }
}

// The app calls this with raw server messages plus its own state changes.
window.onNativeMonitoringEvent = function (eventJson) {
  let payload = null;
  try {
    payload = typeof eventJson === "string" ? JSON.parse(eventJson) : eventJson;
  } catch (_error) {
    return;
  }
  if (!payload) return;

  if (payload.type === "MONITORING_STATE") {
    nativeBridge.lastState = payload.connected ? "MONITORING" : "STOPPED";
    // A dropped service means no navigation will fire. Re-arm on reconnect.
    if (!payload.connected) nativeBridge.startedSessionId = null;
    return;
  }
  if (
    payload.type === "event" &&
    payload.event &&
    payload.event.type === "rest_stop_guidance_started"
  ) {
    const nav = payload.event.navigation || {};
    console.log(
      "[ilona] rest stop guidance",
      payload.event.guidance_id,
      nav.allowed ? nav.name : "blocked:" + nav.blocked_reason,
    );
    window.dispatchEvent(
      new CustomEvent("ilona-rest-stop-guidance", {detail: payload.event}),
    );
  }
};

// Deliberately NOT wired to pagehide/visibilitychange: Naver Map covering the
// screen fires those, and stopping the service there would kill monitoring at
// the exact moment the driver is being guided. Only an explicit end-of-drive
// should stop it.
function stopNativeMonitoring(reason) {
  const bridge = androidBridge();
  if (!bridge || typeof bridge.stopMonitoring !== "function") return;
  bridge.stopMonitoring();
  nativeBridge.startedSessionId = null;
  console.log("[ilona] native monitoring stopped", reason);
}

window.ilonaStopNativeMonitoring = stopNativeMonitoring;

// ---------------------------------------------------------------------------
// 시연용 화면 흐름
//
//   첫 실행 -> /calibration (강제, 카메라 풀화면 + 안내 오버레이)
//     완료  -> /main ("안전운전 부탁해요~~")   <- 앱이 이미 push 한다
//   중앙 버튼 -> /dashboard (라이브 카메라 풀화면)
//   하단 네비 -> 설정만
//
// 번들을 건드리지 않는다. 배포된 dist 에는 패치가 5겹 쌓여 있고(ILONA_PATCH_
// MANIFEST.json) 재빌드 도구도 이 장비에 없다. 여기서 DOM/라우트만 조정한다.

// 캘리브레이션을 통과한 것으로 볼 모드. dashboard_server 의 전이는
//   waiting -> calibration_pending -> calibration -> stabilizing -> monitoring
// 이고, 앱은 캘리브레이션이 끝나면 곧바로 /main 으로 push 한다. 그 시점의 Orin
// 모드는 아직 stabilizing 이므로 monitoring 만 허용하면 /calibration 으로
// 되돌려버린다.
const CALIBRATED_MODES = new Set(["stabilizing", "monitoring"]);

// 캘리브레이션을 건너뛸 수 없는 경로.
//
// /settings 는 일부러 뺀다 - 화면이 막혔을 때 빠져나갈 구멍이 하나는 있어야 한다.
//
// /dashboard 도 뺀다. 넣었더니 실시간 영상을 보는 도중 모드가 monitoring 이 아닌
// 순간(예: 얼굴 미검출로 대기 상태) 가드가 화면을 캘리브레이션으로 튕겨냈다.
// 사용자는 x 를 누를 때까지 그 화면에 머물러야 한다. 보호에는 구멍이 안 생긴다 -
// /dashboard 는 /main 의 버튼으로만 갈 수 있고 /main 은 여전히 가드 대상이다.
const CALIBRATION_GUARDED_PATHS = new Set(["/", "/main", "/navigation"]);

const flowState = {mode: null, modeAt: 0, polling: false, lastRedirectAt: 0};

async function refreshPipelineMode() {
  if (flowState.polling) return;
  flowState.polling = true;
  try {
    const response = await fetch("/api/orin/status", {cache: "no-store"});
    if (!response.ok) return;
    const payload = await response.json();
    const mode = payload?.pipeline?.mode;
    if (typeof mode === "string") {
      flowState.mode = mode;
      flowState.modeAt = performance.now();
    }
  } catch (_error) {
    // 네트워크가 끊긴 동안에는 마지막으로 읽은 모드를 유지한다. 여기서 모드를
    // 비우면 가드가 사용자를 캘리브레이션으로 튕겨낸다.
  } finally {
    flowState.polling = false;
  }
}

function navigateTo(path) {
  if (location.pathname === path) return;
  // Vue Router 4 는 popstate 를 듣는다. router 인스턴스를 번들에서 꺼내오는
  // 것보다 이 경로가 안전하다.
  history.pushState({}, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

function enforceCalibrationFirst() {
  // 모드를 한 번도 못 읽었으면 아무것도 하지 않는다. 판단 근거 없이 화면을
  // 옮기면 사용자가 이유를 알 수 없다.
  if (flowState.mode === null) return;
  // 오래된 값으로 튕기지 않는다.
  if (performance.now() - flowState.modeAt > 5000) return;
  if (CALIBRATED_MODES.has(flowState.mode)) return;
  if (!CALIBRATION_GUARDED_PATHS.has(location.pathname)) return;
  // 되돌리기를 반복하면 앱의 자체 라우팅과 싸운다.
  if (performance.now() - flowState.lastRedirectAt < 1500) return;
  flowState.lastRedirectAt = performance.now();
  navigateTo("/calibration");
}

function ensureFlowStyles() {
  if (document.getElementById("ilona-flow-styles")) return;
  const style = document.createElement("style");
  style.id = "ilona-flow-styles";
  style.textContent = `
    /* 카메라를 화면 전체로. fixed 로 띄우고 안내는 그 위에 겹친다. */
    body.ilona-fullscreen-cam .ilona-cam-stage {
      position: fixed !important; inset: 0 !important; z-index: 40 !important;
      margin: 0 !important; padding: 0 !important; border-radius: 0 !important;
      aspect-ratio: auto !important; width: 100vw !important; height: 100vh !important;
      max-width: none !important; max-height: none !important;
      background: #05080d !important;
    }
    body.ilona-fullscreen-cam .ilona-cam-stage img {
      width: 100% !important; height: 100% !important;
      object-fit: contain !important; background: #05080d !important;
    }
    /* 풀화면 동안 아래 내용이 스크롤되지 않게 */
    body.ilona-fullscreen-cam { overflow: hidden !important; }

    /* 풀화면에서 빠져나가는 버튼. 하단 네비에서 경로를 지웠으므로 이게 없으면
       사용자가 카메라 화면에 갇힌다. */
    #ilona-cam-close {
      position: fixed; z-index: 42; top: 14px; right: 14px;
      width: 44px; height: 44px; border: 0; border-radius: 999px;
      background: rgba(8,14,26,.72); color: #fff; font-size: 22px; line-height: 1;
      font-weight: 900; box-shadow: 0 6px 18px rgba(0,0,0,.34);
    }

    /* 하단 네비에서 숨긴 항목 */
    [data-ilona-nav-hidden="1"] { display: none !important; }

    /* 대시보드에서 카메라만 남긴다. 등급 카드/지표/헤더를 덮는 것이 아니라
       실제로 숨긴다 - 덮기만 하면 z-index 가 더 높은 요소(헤더, 네비)가 위로
       올라오고, 전환 순간에 대시보드가 한 번 보였다 사라진다.
       body 클래스로 게이트하므로 다른 화면으로 나가면 표시가 남아 있어도
       규칙이 적용되지 않는다. */
    body.ilona-cam-isolate [data-ilona-cam-sibling="1"] { display: none !important; }
  `;
  document.head.appendChild(style);
}

// 하단 네비게이션은 Main / Dashboard / Calibration / Settings 4개다(BottomNav).
// 설정만 남긴다. 라벨이 영어라 href 로 고른다.
const NAV_KEEP = new Set(["/settings"]);

// 하단 네비를 통째로 숨기는 화면.
//   /calibration - 설정 하나만 떠 있으면 무엇을 하라는 화면인지 흐려지고,
//                  측정 도중 빠져나가면 처음부터 다시 해야 한다.
//   /dashboard   - 실시간 영상 전체 화면이다. 그 위에 버튼이 떠 있을 이유가 없고,
//                  나가는 길은 x 하나로 통일한다.
const NAV_HIDDEN_PATHS = new Set(["/calibration", "/dashboard"]);

function syncNavVisibility() {
  const hide = NAV_HIDDEN_PATHS.has(location.pathname);
  for (const link of document.querySelectorAll('a[href="/settings"]')) {
    const bar = link.closest("nav");
    if (!bar) continue;
    const container = bar.parentElement || bar;
    container.style.display = hide ? "none" : "";
  }
}

function syncBottomNav() {
  const links = document.querySelectorAll(
    'a[href="/main"], a[href="/dashboard"], a[href="/calibration"], a[href="/settings"]',
  );
  for (const link of links) {
    // 하단 네비 안의 링크만 건드린다. 본문에 같은 href 가 있어도 남겨둔다.
    const bar = link.closest("nav, footer, [class*='bottom']");
    if (!bar) continue;
    const keep = NAV_KEEP.has(link.getAttribute("href"));
    if (keep) {
      if (link.dataset.ilonaNavHidden) delete link.dataset.ilonaNavHidden;
      continue;
    }
    if (link.dataset.ilonaNavHidden !== "1") link.dataset.ilonaNavHidden = "1";
  }
}

function camStageFor(image) {
  return (
    image.closest("div.relative.rounded-lg.overflow-hidden") ||
    image.closest("section, article, div[class*='rounded']") ||
    image.parentElement
  );
}

function ensureCamCloseButton(active) {
  const existing = document.getElementById("ilona-cam-close");
  if (!active) {
    existing?.remove();
    return;
  }
  if (existing) return;
  const button = document.createElement("button");
  button.id = "ilona-cam-close";
  button.type = "button";
  button.textContent = "×";
  button.setAttribute("aria-label", "카메라 화면 닫기");
  button.addEventListener("click", () => navigateTo("/main"));
  document.body.appendChild(button);
}

// 대시보드("안전 운전 대시보드")는 등급 카드, 지표 카드, 주행 환경, 그리고
// "실시간 캐빈 영상" 섹션으로 구성된다. /main 의 "모니터링 정보 보기" 버튼은
// 카메라를 보려고 누르는 것이므로 나머지를 걷어낸다.
//
// 클래스명을 짚지 않고 카메라에서 페이지 루트까지 올라가며 형제를 표시한다.
// 번들이 바뀌어도 카메라 하나만 찾으면 동작한다.
function markCameraSiblings(image) {
  let node = image;
  while (node && node.parentElement && node.parentElement !== document.body) {
    for (const sibling of node.parentElement.children) {
      if (sibling === node) continue;
      if (sibling.id === "ilona-cam-close") continue;
      // 하단 네비는 남긴다 - 설정으로 갈 유일한 통로다.
      if (sibling.tagName === "NAV" || sibling.querySelector?.("nav")) continue;
      if (sibling.dataset.ilonaCamSibling !== "1") {
        sibling.dataset.ilonaCamSibling = "1";
      }
    }
    node = node.parentElement;
  }
}

function syncFullscreenCamera() {
  if (!document.body) return;
  ensureFlowStyles();
  const path = location.pathname;
  // /dashboard 만. 캘리브레이션에도 걸었더니 카메라가 헤더까지 덮어 상단이
  // 어두워지고 안내 패널이 카메라 위로 떠서 레이아웃이 망가졌다. 캘리브레이션은
  // 기존 레이아웃(ensureCalibrationStyles/syncCalibrationLayout)을 그대로 쓴다.
  const wantFullscreen = path === "/dashboard";
  const image = document.querySelector('img[alt="운전자 캐빈 영상"]');

  if (!wantFullscreen || !image) {
    document.body.classList.remove("ilona-fullscreen-cam");
    document.body.classList.remove("ilona-cam-isolate");
    for (const stage of document.querySelectorAll(".ilona-cam-stage")) {
      stage.classList.remove("ilona-cam-stage");
    }
    ensureCamCloseButton(false);
    return;
  }

  const stage = camStageFor(image);
  if (stage && !stage.classList.contains("ilona-cam-stage")) {
    stage.classList.add("ilona-cam-stage");
  }
  markCameraSiblings(image);
  document.body.classList.add("ilona-fullscreen-cam");
  document.body.classList.add("ilona-cam-isolate");
  // 캘리브레이션 중에는 안내 패널이 닫기 버튼 자리를 대신한다. 그리고 측정을
  // 중간에 벗어나면 다시 처음부터 해야 하므로 탈출구를 두지 않는다.
  ensureCamCloseButton(path === "/dashboard");
}

function refreshFrontendEnhancements() {
  refreshRestAreaText();
  syncCalibrationLayout();
  applyStableFaceUi();
  applyManagementUi();
  hideDrowsinessPopups();
  syncBottomNav();
  syncNavVisibility();
  syncFullscreenCamera();
  enforceCalibrationFirst();
  // 카메라가 풀화면이면 스크롤로 끌어올릴 것이 없다. 그대로 두면 fixed 요소를
  // 대상으로 scrollIntoView 를 계속 호출한다.
  if (!document.body?.classList.contains("ilona-fullscreen-cam")) {
    focusLiveCameraOnce();
  }
  refreshCameraStreamWatchdog();
}

const observer = new MutationObserver(refreshFrontendEnhancements);
observer.observe(document.documentElement, {
  childList: true,
  characterData: true,
  subtree: true,
});
window.addEventListener("ilona-rest-area-updated", refreshRestAreaText);
window.addEventListener("popstate", refreshFrontendEnhancements);
startPhoneGpsLoop();
watchPhoneGpsLifecycle();
refreshFrontendEnhancements();
setInterval(refreshCalibrationState, 250);
syncNativeMonitoring();
setInterval(syncNativeMonitoring, 2000);
refreshStableFaceUi();
setInterval(refreshStableFaceUi, 250);
setInterval(refreshCameraStreamWatchdog, 500);
// 캘리브레이션 가드는 Orin 의 pipeline.mode 를 근거로 판단한다. 클라이언트에
// 완료 플래그를 두지 않는다 - 앱이 저장하지 않고, 두 곳에 상태가 생기면 어긋난다.
refreshPipelineMode();
setInterval(refreshPipelineMode, 1000);
setInterval(enforceCalibrationFirst, 1000);
