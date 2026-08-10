#!/usr/bin/env python3
"""테스트용 목(mock) 서버 — 발화 전송부터 응답 재생까지 왕복 경로를 검증한다.

실제 S2S 서버는 아직 합성 음성을 돌려주지 않는다(업로드 확인 JSON만 반환).
그래서 엣지 쪽 재생 경로를 미리 확인하려면, 오디오로 답해주는 상대가 필요하다.
이 서버는 받은 WAV를 **그대로 되돌려준다**(에코). 캡처한 자기 목소리가 스피커로
나오면 전송 → 응답 → 재생이 전 구간 동작한 것이다.

  POST /audio   multipart/form-data (파일 필드명 무관) → received/ 에 저장 후 응답
                  기본       : 받은 WAV를 audio/wav 로 에코
                  MOCK_REPLY=json : 실서버처럼 JSON 메타데이터만 반환
  GET  /health  {"status":"ok"}

파이썬 표준 라이브러리만 쓴다.

실행 (젯슨 호스트에서):
    python3 mock_server.py                  # 기본 포트 8000, 에코 모드
    MOCK_REPLY=json python3 mock_server.py  # 실서버 흉내 (JSON만)
    PORT=9000 python3 mock_server.py        # 포트 변경
"""

import datetime
import http.server
import json
import os
import pathlib
import re

PORT = int(os.environ.get("PORT", "8000"))
REPLY_MODE = os.environ.get("MOCK_REPLY", "echo")   # echo | json
SAVE_DIR = pathlib.Path("received")


def extract_file_part(body, content_type):
    """multipart/form-data 본문에서 첫 파일 파트의 바이트만 꺼낸다.

    예전 버전은 본문을 통째로 .wav 로 저장해서 경계 문자열이 섞인 재생 불가
    파일이 만들어졌다. 에코로 돌려주려면 실제 WAV 바이트여야 한다.
    """
    m = re.search(r'boundary=("?)([^";]+)\1', content_type or "")
    if not m:
        return None
    delimiter = b"--" + m.group(2).encode()
    for part in body.split(delimiter):
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep or b"filename=" not in head:
            continue
        return data[:-2] if data.endswith(b"\r\n") else data   # 끝 CRLF 제거
    return None


class Handler(http.server.BaseHTTPRequestHandler):
    def _respond(self, content_type, payload):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/health":
            self._respond("application/json", b'{"status":"ok"}')
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        ct = self.headers.get("Content-Type")

        audio = extract_file_part(body, ct)
        if audio is None:
            print(f"[경고] multipart 파싱 실패 (type={ct}) — 본문을 그대로 저장한다")
            audio = body

        SAVE_DIR.mkdir(exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        path = SAVE_DIR / f"recv_{ts}.wav"
        path.write_bytes(audio)
        print(f"[수신] {len(audio)}B  -> {path}")

        if REPLY_MODE == "json":
            payload = json.dumps({
                "filename": path.name,
                "content_type": "audio/wav",
                "size_bytes": len(audio),
            }).encode()
            self._respond("application/json", payload)
            print(f"[응답] JSON {len(payload)}B")
        else:
            self._respond("audio/wav", audio)
            print(f"[응답] 받은 WAV를 그대로 에코 ({len(audio)}B)")

    def log_message(self, *args):
        pass  # 기본 접근 로그는 끔 (수신/응답 로그만 위에서 출력)


if __name__ == "__main__":
    mode = "받은 WAV 에코" if REPLY_MODE != "json" else "JSON만 (실서버 흉내)"
    print(f"목 서버 시작: http://0.0.0.0:{PORT}  (POST -> {SAVE_DIR}/ 저장, 응답: {mode})")
    print("Ctrl+C 로 종료")
    http.server.HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
