"""
Jetson Orin Nano용 REST 클라이언트 (가장 단순한 방식).

발화 WAV 파일을 POST로 업로드하면 합성된 응답 음성을 WAV 파일로 그대로 돌려받는다.
"요청 1번 -> 응답 1번"이라 WebSocket 버전(jetson_voice_client.py)보다 구현이 훨씬 단순하다.
대신 중간 진행 이벤트(STT/LLM 결과가 나오는 즉시 통보)는 받을 수 없고, 최종 결과만 받는다.
(STT/LLM 텍스트 자체는 응답 헤더에 담겨 오므로 확인은 가능하다.)

의존성: requests 만 있으면 된다. (재생까지 하려면 sounddevice, numpy 추가)
  pip3 install requests

사용 예:
  python3 client/jetson_rest_client.py \
      --server-url http://<서버IP>:8000 \
      --file /home/orin/S2S_setting/captures/utt_20260714_060127_495709.wav \
      --output result.wav

핵심 로직은 아래 send_utterance() 한 함수뿐이라, Jetson 쪽 코드에 그대로 붙여 써도 된다.
"""

import argparse
import sys
import time
import wave
from pathlib import Path
from urllib.parse import unquote

import requests

DEFAULT_TIMEOUT_SEC = 180.0


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def send_utterance(server_url: str, wav_path: Path, out_path: Path = None, timeout: float = DEFAULT_TIMEOUT_SEC):
    """발화 WAV 파일을 서버로 보내고 응답 WAV를 받는다.

    성공 시 (응답 WAV 바이트, STT 텍스트, LLM 텍스트)를 반환하고,
    실패 시 RuntimeError를 던진다.

    ── Jetson 쪽에 이식할 때 필요한 건 사실상 이 부분이 전부다 ──
        with open(wav_path, "rb") as f:
            resp = requests.post(f"{server_url}/voice", files={"file": f})
        resp.content  # <- 이게 응답 WAV 파일
    """
    url = f"{server_url.rstrip('/')}/voice"

    with open(wav_path, "rb") as f:
        files = {"file": (wav_path.name, f, "audio/wav")}
        resp = requests.post(url, files=files, timeout=timeout)

    if resp.status_code != 200:
        # 서버는 실패 시 JSON으로 이유를 알려준다.
        try:
            detail = resp.json()
        except ValueError:
            detail = {"message": resp.text[:300]}
        raise RuntimeError(
            f"서버 오류 (HTTP {resp.status_code}): "
            f"stage={detail.get('stage')} {detail.get('message')}"
        )

    stt_text = unquote(resp.headers.get("X-STT-Text", ""))
    llm_text = unquote(resp.headers.get("X-LLM-Text", ""))

    if out_path is not None:
        out_path.write_bytes(resp.content)

    return resp.content, stt_text, llm_text


def _describe_wav(path: Path) -> str:
    try:
        with wave.open(str(path), "rb") as w:
            return (f"{w.getframerate()}Hz, {w.getnchannels()}ch, "
                    f"{w.getsampwidth() * 8}bit, {w.getnframes() / w.getframerate():.2f}s")
    except Exception as e:
        return f"(WAV 헤더 파싱 실패: {e})"


def _play_wav(path: Path) -> None:
    try:
        import numpy as np
        import sounddevice as sd
        import soundfile as sf
    except ImportError:
        _log("sounddevice/soundfile이 없어 재생을 건너뜁니다 (--output 파일로 확인하세요).")
        return
    audio, sr = sf.read(str(path), dtype="int16")
    _log(f"재생 시작 ({sr}Hz)...")
    sd.play(audio, sr)
    sd.wait()
    _log("재생 완료")


def main() -> int:
    parser = argparse.ArgumentParser(description="Jetson용 REST 음성 클라이언트")
    parser.add_argument("--server-url", required=True,
                        help="예: http://192.168.0.10:8000  (실제 서버 IP. 하드코딩 금지)")
    parser.add_argument("--file", required=True, action="append", dest="files",
                        help="보낼 발화 WAV 파일 (여러 번 지정 가능)")
    parser.add_argument("--output", help="응답 WAV 저장 경로 (예: result.wav)")
    parser.add_argument("--play", action="store_true", help="응답을 스피커로 재생")
    parser.add_argument("--check-ready", action="store_true",
                        help="전송 전에 /ready로 서버 준비 상태를 확인")
    args = parser.parse_args()

    base = args.server_url.rstrip("/")

    if args.check_ready:
        try:
            r = requests.get(f"{base}/ready", timeout=10)
            if r.status_code != 200:
                _log(f"서버가 아직 준비되지 않았습니다 (HTTP {r.status_code}). 모델 로딩 중일 수 있습니다.")
                return 2
            _log("서버 준비 완료 (/ready 200)")
        except requests.RequestException as e:
            _log(f"서버에 연결할 수 없습니다: {e}")
            return 2

    failures = 0
    files = [Path(f) for f in args.files]
    out_base = Path(args.output) if args.output else None

    for i, wav_path in enumerate(files):
        if not wav_path.exists():
            _log(f"오류: 파일이 없습니다: {wav_path}")
            failures += 1
            continue

        target = out_base
        if out_base is not None and len(files) > 1:
            target = out_base.with_name(f"{out_base.stem}_{i + 1}{out_base.suffix}")

        _log(f"전송: {wav_path.name} ({wav_path.stat().st_size} bytes, {_describe_wav(wav_path)})")
        start = time.perf_counter()
        try:
            content, stt_text, llm_text = send_utterance(base, wav_path, target)
        except (requests.RequestException, RuntimeError) as e:
            _log(f"  실패: {e}")
            failures += 1
            continue

        _log(f"  STT : {stt_text}")
        _log(f"  LLM : {llm_text}")
        _log(f"  응답 WAV {len(content)} bytes (전체 {time.perf_counter() - start:.2f}s)")
        if target is not None:
            _log(f"  저장: {target}")
            if args.play:
                _play_wav(target)

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
