"""
Jetson Orin Nano용 통합 음성 클라이언트.

하나의 WebSocket 연결에서 발화 WAV 전송과 결과(텍스트 이벤트 + 바이너리 오디오) 수신을
모두 처리한다. 프로토콜 상세는 docs/voice-protocol.md 참고.

왜 통합 클라이언트가 필요한가:
  기존 mic_client.py / playback_client.py는 각자 독립된 WebSocket 연결을 만드는데,
  서버는 연결 1개당 세션 1개를 만들고 응답을 "보낸 그 연결로만" 돌려준다. 따라서 둘을
  따로 실행하면 재생 클라이언트는 응답을 영원히 받지 못한다 (실측 확인, 2026-07-28).

Jetson의 마이크 캡처와 자체 VAD는 이미 엣지 쪽에 구현돼 있으므로 여기서 중복 구현하지
않는다. 이 클라이언트는 "이미 만들어진 발화 WAV 파일"을 보내는 역할만 한다.

사용 예:
  python client/jetson_voice_client.py \
      --server-url ws://<서버IP>:8000/ws/voice \
      --file /home/orin/S2S_setting/captures/utt_20260714_060127_495709.wav \
      --output result.wav

  # 여러 파일을 순차 전송 (연결 재사용)
  python client/jetson_voice_client.py --server-url ws://<서버IP>:8000/ws/voice \
      --file a.wav --file b.wav --no-play
"""

import argparse
import asyncio
import json
import sys
import time
import wave
from pathlib import Path

import websockets

RECONNECT_BACKOFF_START_SEC = 0.5
RECONNECT_BACKOFF_MAX_SEC = 16.0
DEFAULT_MAX_ATTEMPTS = 5
# 서버가 모델 로드/추론에 시간이 걸릴 수 있어 넉넉히 잡는다.
RESPONSE_TIMEOUT_SEC = 180.0


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _describe_wav(path: Path) -> str:
    """보내려는 WAV 파일의 실제 포맷을 읽어 사람이 확인할 수 있게 한 줄로 만든다."""
    try:
        with wave.open(str(path), "rb") as w:
            ch, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        return f"{rate}Hz, {ch}ch, {width * 8}bit, {frames / rate:.2f}s"
    except Exception as e:
        return f"(WAV 헤더 파싱 실패: {e})"


class ResponseAudio:
    """tts_start가 알려준 포맷으로 수신 PCM을 모아두었다가 저장/재생한다."""

    def __init__(self) -> None:
        self.sample_rate = 32000
        self.channels = 1
        self.sample_width = 2  # s16le
        self.buffer = bytearray()

    def configure(self, event: dict) -> None:
        self.sample_rate = int(event.get("sample_rate", self.sample_rate))
        self.channels = int(event.get("channels", self.channels))
        fmt = event.get("sample_format", "s16le")
        if fmt != "s16le":
            _log(f"경고: 예상치 못한 sample_format={fmt} (s16le로 가정하고 처리합니다)")
        self.sample_width = 2

    def save(self, out_path: Path) -> None:
        with wave.open(str(out_path), "wb") as w:
            w.setnchannels(self.channels)
            w.setsampwidth(self.sample_width)
            w.setframerate(self.sample_rate)
            w.writeframes(bytes(self.buffer))
        duration = len(self.buffer) / self.sample_width / self.channels / self.sample_rate
        _log(f"응답 오디오 저장: {out_path} ({len(self.buffer)} bytes, {duration:.2f}s)")

    def play(self) -> bool:
        """스피커로 재생한다. sounddevice가 없으면 False를 반환(저장은 여전히 가능)."""
        if not self.buffer:
            _log("재생할 오디오가 없습니다.")
            return False
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError:
            _log("sounddevice/numpy가 없어 재생을 건너뜁니다 (--output으로 저장해서 확인하세요).")
            return False

        audio = np.frombuffer(bytes(self.buffer), dtype=np.int16)
        if self.channels > 1:
            audio = audio.reshape(-1, self.channels)
        _log(f"재생 시작 ({self.sample_rate}Hz, {self.channels}ch)...")
        sd.play(audio, self.sample_rate)
        sd.wait()
        _log("재생 완료")
        return True


async def send_one_utterance(ws, wav_path: Path, play: bool, out_path: Path = None) -> bool:
    """WAV 파일 하나를 보내고 tts_end(또는 error)까지 수신한다. 성공 시 True."""
    data = wav_path.read_bytes()
    _log(f"전송: {wav_path.name} ({len(data)} bytes, {_describe_wav(wav_path)})")

    start = time.perf_counter()
    await ws.send(data)

    audio = ResponseAudio()
    first_audio_at = None
    deadline = time.time() + RESPONSE_TIMEOUT_SEC

    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            _log(f"오류: {RESPONSE_TIMEOUT_SEC}초 내에 응답이 완료되지 않았습니다.")
            return False

        message = await asyncio.wait_for(ws.recv(), timeout=remaining)

        if isinstance(message, (bytes, bytearray)):
            if first_audio_at is None:
                first_audio_at = time.perf_counter() - start
                _log(f"  첫 오디오 청크 수신 ({first_audio_at:.2f}s)")
            audio.buffer.extend(message)
            continue

        event = json.loads(message)
        etype = event.get("type")

        if etype == "accepted":
            _log(f"  accepted (duration={event.get('duration_sec')}s)")
        elif etype == "stt_result":
            _log(f"  STT : {event.get('text')}")
        elif etype == "llm_result":
            _log(f"  LLM : {event.get('text')}")
        elif etype == "tts_start":
            audio.configure(event)
            _log(f"  TTS 시작 ({audio.sample_rate}Hz, {audio.channels}ch, {event.get('sample_format')})")
        elif etype == "tts_end":
            total = time.perf_counter() - start
            reported = event.get("total_bytes")
            _log(f"  TTS 완료: {reported} bytes (전체 {total:.2f}s)")
            if reported is not None and reported != len(audio.buffer):
                _log(f"  경고: 수신 바이트({len(audio.buffer)})가 서버 보고값({reported})과 다릅니다.")
            if out_path is not None:
                audio.save(out_path)
            if play:
                audio.play()
            return True
        elif etype == "busy":
            _log(f"  서버 사용 중(busy): {event.get('message')}")
            return False
        elif etype == "error":
            _log(f"  오류 [{event.get('stage')}]: {event.get('message')}")
            return False
        else:
            _log(f"  (알 수 없는 이벤트: {event})")


async def run(server_url: str, files: list, play: bool, out_path: Path, max_attempts: int) -> int:
    backoff = RECONNECT_BACKOFF_START_SEC
    attempt = 0

    while attempt < max_attempts:
        attempt += 1
        try:
            _log(f"연결 시도 {attempt}/{max_attempts}: {server_url}")
            async with websockets.connect(server_url, max_size=None) as ws:
                _log("연결 성공")
                backoff = RECONNECT_BACKOFF_START_SEC

                failures = 0
                for i, wav_path in enumerate(files):
                    if not wav_path.exists():
                        _log(f"오류: 파일이 없습니다: {wav_path}")
                        failures += 1
                        continue
                    # 파일이 여러 개면 출력 파일명이 겹치지 않게 인덱스를 붙인다.
                    target = out_path
                    if out_path is not None and len(files) > 1:
                        target = out_path.with_name(f"{out_path.stem}_{i + 1}{out_path.suffix}")
                    ok = await send_one_utterance(ws, wav_path, play, target)
                    if not ok:
                        failures += 1
                return 0 if failures == 0 else 1

        except (websockets.exceptions.WebSocketException, OSError) as e:
            _log(f"연결 실패/끊김: {e}")
            if attempt >= max_attempts:
                _log("최대 재시도 횟수를 초과했습니다.")
                return 2
            _log(f"{backoff:.1f}초 후 재연결합니다...")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX_SEC)

    return 2


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Jetson용 통합 음성 클라이언트 (발화 WAV 전송 + 응답 수신/재생)"
    )
    parser.add_argument(
        "--server-url", required=True,
        help="예: ws://192.168.0.10:8000/ws/voice  (실제 서버 IP를 지정. 하드코딩 금지)",
    )
    parser.add_argument(
        "--file", required=True, action="append", dest="files",
        help="보낼 발화 WAV 파일 경로 (여러 번 지정 가능)",
    )
    parser.add_argument("--output", help="응답 오디오를 저장할 WAV 경로 (예: result.wav)")
    parser.add_argument("--no-play", action="store_true", help="스피커 재생을 하지 않음")
    parser.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS,
                        help=f"연결 재시도 최대 횟수 (기본 {DEFAULT_MAX_ATTEMPTS})")
    args = parser.parse_args()

    files = [Path(f) for f in args.files]
    out_path = Path(args.output) if args.output else None

    try:
        return asyncio.run(run(args.server_url, files, not args.no_play, out_path, args.max_attempts))
    except KeyboardInterrupt:
        _log("사용자 중단")
        return 130


if __name__ == "__main__":
    sys.exit(main())
