const standalone =
  window.matchMedia("(display-mode: standalone)").matches ||
  window.matchMedia("(display-mode: fullscreen)").matches ||
  window.navigator.standalone === true;

let installPrompt = null;

function makeButton(id, label) {
  const button = document.createElement("button");
  button.id = id;
  button.type = "button";
  button.textContent = label;
  Object.assign(button.style, {
    position: "fixed",
    right: "14px",
    zIndex: "2147483646",
    border: "0",
    borderRadius: "999px",
    padding: "10px 14px",
    color: "white",
    background: "#174ea6",
    boxShadow: "0 6px 20px rgba(0,0,0,.3)",
    fontWeight: "700",
    fontSize: "13px",
  });
  document.body.appendChild(button);
  return button;
}

async function registerServiceWorker() {
  if ("serviceWorker" in navigator && window.isSecureContext) {
    try {
      await navigator.serviceWorker.register(
        "/pwa-service-worker.js?v=20260803-pwa-v2",
        { scope: "/" },
      );
    } catch (error) {
      console.warn("ILONA PWA service worker registration failed", error);
    }
  }
}

function isInstalledAppStart() {
  return standalone && window.location.pathname === "/";
}

async function enterCalibrationWhenRuntimeIsReady() {
  if (!isInstalledAppStart()) return;

  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch("/api/orin/status", {
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (response.ok) {
        const status = await response.json();
        const pipeline = status?.pipeline || {};
        if (pipeline.detector_running && !pipeline.detector_error) {
          window.location.replace("/calibration?source=pwa-v2");
          return;
        }
      }
    } catch (error) {
      console.warn("ILONA PWA runtime readiness check failed", error);
    }
    await new Promise((resolve) => window.setTimeout(resolve, 500));
  }

  // The Vue start view remains available as a retry surface. Do not leave a
  // stale disabled button after the REST readiness check has succeeded later.
  const retry = makeButton("ilona-runtime-retry", "연결 다시 확인");
  retry.style.left = "50%";
  retry.style.right = "auto";
  retry.style.bottom = "24px";
  retry.style.transform = "translateX(-50%)";
  retry.onclick = () => window.location.reload();
}

function enableFullscreenButton() {
  if (standalone || !document.documentElement.requestFullscreen) return;
  const button = makeButton("ilona-fullscreen", "전체화면");
  button.style.bottom = "14px";
  button.onclick = async () => {
    try {
      await document.documentElement.requestFullscreen();
      button.remove();
    } catch (error) {
      console.warn("Fullscreen request rejected", error);
    }
  };
}

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  installPrompt = event;
  if (document.getElementById("ilona-install-app")) return;
  const button = makeButton("ilona-install-app", "앱으로 설치");
  button.style.bottom = "62px";
  button.onclick = async () => {
    if (!installPrompt) return;
    installPrompt.prompt();
    await installPrompt.userChoice;
    installPrompt = null;
    button.remove();
  };
});

window.addEventListener("appinstalled", () => {
  document.getElementById("ilona-install-app")?.remove();
});

registerServiceWorker();
enterCalibrationWhenRuntimeIsReady();
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", enableFullscreenButton, {
    once: true,
  });
} else {
  enableFullscreenButton();
}
