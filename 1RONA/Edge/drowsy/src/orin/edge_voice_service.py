from __future__ import annotations

"""Manage the standalone edge2server wake-word process from the Orin runtime."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit


def normalize_voice_server_url(raw_url: str, endpoint_path: str = "/voice") -> str:
    """Turn a server base URL into the agreed HTTP voice endpoint.

    An explicitly supplied path is preserved. Only an empty/root path gets the
    team API contract path, so alternative test servers can still use /audio.
    """
    value = raw_url.strip()
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.path not in {"", "/"}:
        return value.rstrip("/")
    normalized_path = f"/{endpoint_path.strip('/')}" if endpoint_path else "/voice"
    return urlunsplit(
        (parts.scheme, parts.netloc, normalized_path, parts.query, parts.fragment)
    )


def normalize_voice_ws_url(
    raw_url: str, endpoint_path: str = "/ws/voice-stream"
) -> str:
    """Normalize http(s)/ws(s) input to the streaming WebSocket endpoint."""

    value = raw_url.strip()
    if not value:
        return ""
    parts = urlsplit(value)
    scheme = {"http": "ws", "https": "wss"}.get(parts.scheme, parts.scheme)
    if scheme not in {"ws", "wss"}:
        raise ValueError(f"unsupported voice WebSocket scheme: {parts.scheme}")
    path = parts.path
    if path in {"", "/", "/voice"}:
        path = f"/{endpoint_path.strip('/')}"
    return urlunsplit(
        (scheme, parts.netloc, path, parts.query, parts.fragment)
    ).rstrip("/")


class EdgeVoiceProcess:
    """Runs the isolated wake/VAD capture process."""

    def __init__(
        self,
        *,
        callback_base: str,
        callback_token: str,
        root: str | Path | None = None,
    ):
        self.root = Path(
            root or os.environ.get("ILONA_EDGE_VOICE_ROOT", "/home/orin/edge2server")
        ).expanduser()
        self.profile = os.environ.get("ILONA_VOICE_PROFILE", "custom").strip() or "custom"
        self.streaming = (
            os.environ.get("ILONA_EDGE_VOICE_STREAMING", "1").lower()
            not in {"0", "false", "no", "off"}
        )
        self.capture_path = self.root / (
            "capture_stream.py" if self.streaming else "capture.py"
        )
        raw_enabled = os.environ.get("ILONA_EDGE_VOICE_ENABLED", "auto").lower()
        self.enabled = raw_enabled not in {"0", "false", "no", "off"} and (
            raw_enabled != "auto" or self.capture_path.exists()
        )
        self.callback_base = callback_base.rstrip("/")
        self.callback_token = callback_token
        if self.streaming:
            raw_server_url = os.environ.get(
                "ILONA_EDGE_VOICE_WS_URL",
                os.environ.get(
                    "ILONA_EDGE_VOICE_SERVER_URL",
                    os.environ.get("WS_URL", ""),
                ),
            )
            self.server_url = normalize_voice_ws_url(
                raw_server_url,
                os.environ.get(
                    "ILONA_EDGE_VOICE_WS_PATH", "/ws/voice-stream"
                ),
            )
        else:
            raw_server_url = os.environ.get(
                "ILONA_EDGE_VOICE_SERVER_URL",
                os.environ.get("SERVER_URL", ""),
            )
            self.server_url = normalize_voice_server_url(
                raw_server_url,
                os.environ.get("ILONA_EDGE_VOICE_SERVER_PATH", "/voice"),
            )
        self.docker_image = os.environ.get(
            "ILONA_EDGE_VOICE_DOCKER_IMAGE", ""
        ).strip()
        self.container_name = f"ilona-edge-voice-{os.getpid()}"
        self._control_path = Path(
            os.environ.get(
                "ILONA_EDGE_VOICE_CONTROL_FILE",
                f"/tmp/ilona-edge-voice-control-{os.getpid()}.json",
            )
        )
        self._control_lock = threading.Lock()
        self._control_sequence = 0
        self._last_control: dict[str, Any] | None = None
        self._process: subprocess.Popen | None = None
        self._monitor_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_event: dict[str, Any] | None = None
        self._last_error: str | None = None
        self._started_at: float | None = None
        self._ready = False
        self._server_connected = False

    def _python_executable(self) -> str:
        configured = os.environ.get("ILONA_EDGE_VOICE_PYTHON", "").strip()
        if configured:
            return str(Path(configured).expanduser())
        for candidate in (
            self.root / ".venv" / "bin" / "python",
            self.root / "venv" / "bin" / "python",
        ):
            if candidate.exists():
                return str(candidate)
        return sys.executable

    def _command(self, env: dict[str, str]) -> list[str]:
        if not self.docker_image:
            return [self._python_executable(), str(self.capture_path)]

        command = [
            "docker",
            "run",
            "--rm",
            "--network",
            "host",
            "--device",
            "/dev/snd",
            "--name",
            self.container_name,
            "--volume",
            f"{self.root}:/app",
            "--workdir",
            "/app",
        ]
        forwarded_names = (
            "ORIN_CALLBACK_BASE",
            "ORIN_CALLBACK_TOKEN",
            "SERVER_URL",
            "SERVER_FIELD",
            "SERVER_TIMEOUT_S",
            "WS_URL",
            "ILONA_EDGE_VOICE_WS_URL",
            "SOFT_ENDPOINT_MS",
            "HARD_ENDPOINT_MS",
            "VOICE_STREAM_FRAME_MS",
            "START_VOICED_MS",
            "RESUME_VOICED_CHUNKS",
            "SILERO_START_THRESHOLD",
            "SILERO_CONTINUE_THRESHOLD",
            "SPEECH_RMS_MIN",
            "SPEECH_NOISE_RATIO",
            "VOICE_STREAM_QUEUE_SIZE",
            "VOICE_STREAM_COMMIT_SEQUENCE_MODE",
            "VOICE_REPLY_AUDIO_MODES",
            "VOICE_PCM_FORWARD_QUEUE_SIZE",
            "SAVE_COPY",
            "SAVE_REPLY",
            "OWW_MODEL",
            "OWW_THRESHOLD",
            "SILERO_THRESHOLD",
            "END_SILENCE_MS",
            "LISTEN_TIMEOUT_MS",
            "LISTEN_PROBE_MS",
            "VAD_TRIM_PADDING_MS",
            "MAX_UTTERANCE_MS",
            "INPUT_DEVICE",
            "INPUT_DEVICE_MATCH",
            "AUTO_INPUT_DEVICE",
            "ILONA_AUDIO_INPUT_MATCH",
            "OUTPUT_DEVICE",
        )
        for name in forwarded_names:
            value = env.get(name)
            if value:
                command.extend(["--env", f"{name}={value}"])
        command.append(self.docker_image)
        return command

    def start(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return
            if not self.capture_path.exists():
                self._last_error = (
                    f"capture entrypoint not found: {self.capture_path}"
                )
                return

            env = os.environ.copy()
            env["ORIN_CALLBACK_BASE"] = self.callback_base
            env["ORIN_CALLBACK_TOKEN"] = self.callback_token
            env["SAVE_REPLY"] = env.get("SAVE_REPLY", "1")
            env["AUTO_INPUT_DEVICE"] = env.get("AUTO_INPUT_DEVICE", "1")
            if not self.docker_image:
                env["ILONA_EDGE_VOICE_CONTROL_FILE"] = str(
                    self._control_path
                )
                env["ILONA_EDGE_VOICE_CONTROL_TOKEN"] = self.callback_token
            if self.server_url and self.streaming:
                env["WS_URL"] = self.server_url
                env["ILONA_EDGE_VOICE_WS_URL"] = self.server_url
            elif self.server_url:
                env["SERVER_URL"] = self.server_url
            input_device = os.environ.get("ILONA_AUDIO_INPUT_DEVICE", "").strip()
            if input_device and not env.get("INPUT_DEVICE"):
                env["INPUT_DEVICE"] = input_device
            self._clear_control_file()

            try:
                self._process = subprocess.Popen(
                    self._command(env),
                    cwd=str(self.root),
                    env=env,
                )
                self._started_at = time.time()
                self._last_error = None
                self._last_event = None
                self._ready = False
                self._server_connected = False
            except OSError as exc:
                self._process = None
                self._last_error = str(exc)
                return

            process = self._process
            self._monitor_thread = threading.Thread(
                target=self._monitor,
                args=(process,),
                name="edge-voice-monitor",
                daemon=True,
            )
            self._monitor_thread.start()

    def _monitor(self, process: subprocess.Popen) -> None:
        return_code = process.wait()
        with self._lock:
            if self._process is process:
                self._ready = False
                self._server_connected = False
                self._last_error = (
                    None if return_code == 0 else f"capture.py exited with {return_code}"
                )

    def stop(self) -> None:
        with self._lock:
            process = self._process
        if process is None or process.poll() is not None:
            return
        if self.docker_image:
            subprocess.run(
                ["docker", "stop", "--time", "2", self.container_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        else:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        self._clear_control_file()

    def _clear_control_file(self) -> None:
        try:
            self._control_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _write_control_command(
        self,
        *,
        action: str,
        process: subprocess.Popen,
        drowsiness_context: dict[str, Any] | None = None,
        keep_playback: bool = False,
    ) -> dict[str, Any]:
        self._control_sequence += 1
        command = {
            "action": action,
            "token": self.callback_token,
            "target_pid": process.pid,
            "sequence": self._control_sequence,
            "issued_monotonic_ns": time.monotonic_ns(),
            "issued_at": time.time(),
        }
        if drowsiness_context is not None:
            command["drowsiness_context"] = deepcopy(
                drowsiness_context
            )
        if keep_playback:
            command["keep_playback"] = True
        temporary_path = self._control_path.with_name(
            f"{self._control_path.name}.tmp"
        )
        temporary_path.write_text(
            json.dumps(command, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary_path.replace(self._control_path)
        return command

    def _send_control_signal(
        self,
        control_signal: signal.Signals,
        *,
        drowsiness_context: dict[str, Any] | None = None,
        action_override: str | None = None,
        keep_playback: bool = False,
    ) -> bool:
        with self._lock:
            process = self._process
            running = process is not None and process.poll() is None
            ready = self._ready
        # SIGUSR1/SIGUSR2 have terminating default actions. capture.py reports
        # wake_voice_ready only after its handlers and audio/VAD stack are ready.
        if not running or not ready or process is None:
            if running and not ready:
                with self._lock:
                    self._last_error = "capture.py is running but not ready for control"
            return False
        signal_action = {
            signal.SIGUSR1: "listen",
            signal.SIGUSR2: "pause",
            signal.SIGHUP: "wake",
        }[control_signal]
        action = str(action_override or signal_action)
        try:
            if self.docker_image:
                completed = subprocess.run(
                    [
                        "docker",
                        "kill",
                        "--signal",
                        control_signal.name,
                        self.container_name,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                )
                return completed.returncode == 0
            with self._control_lock:
                command = self._write_control_command(
                    action=action,
                    process=process,
                    drowsiness_context=drowsiness_context,
                    keep_playback=keep_playback,
                )
                with self._lock:
                    self._last_control = {
                        **command,
                        "token": "[redacted]",
                        "signal": control_signal.name,
                        "authenticated": True,
                        "sent": False,
                    }
                process.send_signal(control_signal)
                with self._lock:
                    if self._last_control is not None:
                        self._last_control["sent"] = True
            # A missing handler terminates Python for SIGUSR1/SIGUSR2. Do not
            # report control success merely because kill(2) accepted the PID.
            time.sleep(0.05)
            return_code = process.poll()
            if return_code is not None:
                with self._lock:
                    self._last_error = (
                        f"capture.py exited with {return_code} after "
                        f"{control_signal.name}"
                    )
                self._clear_control_file()
                return False
            return True
        except (OSError, subprocess.SubprocessError) as exc:
            self._clear_control_file()
            with self._lock:
                self._last_error = f"voice control {control_signal.name} failed: {exc}"
            return False

    def pause_listening(self, *, keep_playback: bool = False) -> bool:
        """마이크(웨이크워드/VAD)를 멈춘다.

        keep_playback=True 는 "인형이 지금 이 응답을 재생하는 중이라 에코를
        막으려는 pause" 라는 표시다. capture 는 이 표시가 없는 pause 를 경고
        선점으로 보고 재생 중인 응답 스트림까지 취소한다 — pcm_stream 전환
        직후 모든 응답이 시작 98ms 만에 잘려 무음이 됐던 원인이다
        (2026-08-08, reason=warning_preempted_voice, received_chunks=0).
        경고 경로(level_alert)는 기본값 False 로 둬야 경고가 진행 중 응답을
        계속 선점할 수 있다.
        """
        return self._send_control_signal(
            signal.SIGUSR2, keep_playback=keep_playback
        )

    def request_listen(
        self,
        *,
        drowsiness_context: dict[str, Any] | None = None,
    ) -> bool:
        """Enter VAD LISTEN directly without waiting for the wake word."""
        with self._lock:
            server_connected = self._server_connected
        if self.streaming and not server_connected:
            with self._lock:
                self._last_error = (
                    "voice streaming server is not connected; "
                    "LISTEN was not started"
                )
            return False
        return self._send_control_signal(
            signal.SIGUSR1,
            drowsiness_context=drowsiness_context,
        )

    def request_intervention(
        self,
        *,
        drowsiness_context: dict[str, Any],
        request_kind: str = "intervention",
    ) -> dict[str, Any]:
        """Request a proactive LLM/TTS warning without microphone audio.

        `request_kind` picks the server contract: "rest_stop_alert" names the
        recommended rest area, "intervention" is the generic escalation.
        """
        with self._lock:
            running = (
                self._process is not None
                and self._process.poll() is None
            )
            ready = self._ready
            server_connected = self._server_connected
        request_id = str(
            drowsiness_context.get("request_id") or uuid.uuid4().hex
        )
        context = deepcopy(drowsiness_context)
        context["request_id"] = request_id
        context["request_kind"] = str(request_kind or "intervention")
        if not self.streaming:
            return {
                "ok": False,
                "reason": "streaming_transport_required",
                "request_id": request_id,
            }
        if not running or not ready:
            return {
                "ok": False,
                "reason": "edge_voice_process_unavailable",
                "request_id": request_id,
            }
        if not server_connected:
            return {
                "ok": False,
                "reason": "voice_server_disconnected",
                "request_id": request_id,
            }
        controlled = self._send_control_signal(
            signal.SIGUSR1,
            drowsiness_context=context,
            action_override="intervention",
        )
        return {
            "ok": controlled,
            "reason": None if controlled else "voice_control_failed",
            "request_id": request_id,
        }

    def resume_wake(
        self, *, drowsiness_context: dict[str, Any] | None = None
    ) -> bool:
        """Cancel a pending forced turn and return to wake-word mode.

        capture_stream.py는 wake를 받으면 보류 중인 졸음 맥락을 지운다. 그래서
        wake 이후 웨이크워드로 시작된 발화는 맥락 없이 서버로 나갔고, 서버는
        management_active/recovery_state를 못 받아 졸음 단계만으로 판정했다
        (서버 점검 2026-08-06: "management_active=None"). 여기서 최신 맥락을
        같이 실어 보내 그 공백을 없앤다.
        """
        return self._send_control_signal(
            signal.SIGHUP, drowsiness_context=drowsiness_context
        )

    def note_event(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._last_event = deepcopy(event)
            event_type = event.get("type")
            if event_type == "wake_voice_ready":
                self._ready = True
                self._last_error = None
            elif event_type == "session_ready":
                self._server_connected = True
                self._last_error = None
            elif event_type == "voice_server_response_received":
                self._server_connected = True
                self._last_error = None
            elif event_type in {
                "voice_stream_connection_failed",
                "voice_stream_disconnected",
                "voice_server_request_failed",
            }:
                self._server_connected = False
                self._last_error = str(
                    event.get("error")
                    or event.get("error_type")
                    or event_type
                )

    def status(self) -> dict[str, Any]:
        with self._lock:
            process = self._process
            running = process is not None and process.poll() is None
            return {
                "enabled": self.enabled,
                "configured": self.capture_path.exists(),
                "running": running,
                "ready": self._ready if running else False,
                "server_connected": (
                    self._server_connected if running else False
                ),
                "pid": process.pid if running else None,
                "root": str(self.root),
                "capture_path": str(self.capture_path),
                "profile": self.profile,
                "transport": (
                    "websocket_stream" if self.streaming else "http_wav"
                ),
                "mode": "docker" if self.docker_image else "python",
                "python": None if self.docker_image else self._python_executable(),
                "docker_image": self.docker_image or None,
                "server_url": self.server_url,
                "started_at": self._started_at,
                "control_authenticated": (
                    not bool(self.docker_image)
                ),
                "last_control": deepcopy(self._last_control),
                "last_event": deepcopy(self._last_event),
                "error": self._last_error,
            }
