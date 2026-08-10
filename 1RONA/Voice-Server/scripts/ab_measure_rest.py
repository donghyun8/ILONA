"""
LLM 이관(Qwen -> Kanana) A/B 비교 측정 스크립트 (REST /voice 경로).

ab_extract_utterances.py로 고정해둔 발화 WAV들을 순서대로 POST /voice에 보내고,
교체 전/후를 비교할 지표를 수집해 JSON + 콘솔 요약으로 남긴다.

수집 지표
  - 응답 지연: 서버 자체 측정치(X-Elapsed-Sec)와 클라이언트 왕복 시간 둘 다
  - STT 텍스트 / LLM 원문 응답 텍스트
  - **외국어 혼입**: 이번 교체의 핵심 목적. X-LLM-Text는 text_postprocess를 거치기
    전의 LLM 원문이므로(pipeline.run_text_turn이 on_llm_sentence를 후처리 전에 호출),
    중국어/영어 글리치를 그대로 관찰할 수 있다.
  - 응답 오디오 길이 및 파일 저장(품질 청취 비교용)
  - HTTP 실패 분류(400 invalid_audio / 422 no_audio_generated / 429 busy / 500)

주의: 서버는 전역 동시 추론 1건 제한이라 요청은 반드시 순차로 보낸다(429 방지).

사용:
  .venv\\Scripts\\python.exe scripts/ab_measure_rest.py --label qwen-baseline
  .venv\\Scripts\\python.exe scripts/ab_measure_rest.py --label kanana --passes 2
"""

import argparse
import json
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 후처리가 "제거하려고 하는 문자"를 그대로 혼입 지표로 쓴다 — 판정 기준을 서버 코드와
# 일치시켜 두면, 나중에 필터 정책이 바뀌어도 측정과 실제 동작이 어긋나지 않는다.
from server.text_postprocess import _FOREIGN_FRAGMENT_RE  # noqa: E402

DEFAULT_UTT_DIR = Path.home() / "ilona-baseline-qwen" / "utterances"
DEFAULT_OUT_ROOT = Path.home() / "ilona-baseline-qwen"

# 혼입 문자를 종류별로 나눠 보면 원인 판단에 도움이 된다(한자 = 중국어 코드스위칭,
# 라틴 = 영어 조각). 공백/허용 문장부호는 _FOREIGN_FRAGMENT_RE가 이미 제외한다.
_HAN_RE = re.compile(r"[一-鿿]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_HANGUL_JAMO_RE = re.compile(r"[ㄱ-ㆎ]")  # 조각난 자모(ㄱ, ㅏ 등) — 깨진 출력 신호


def analyze_text(text: str) -> dict:
    """LLM 원문에서 외국어/이상 문자 혼입 여부를 정량화한다."""
    foreign = _FOREIGN_FRAGMENT_RE.findall(text or "")
    return {
        "foreign_chars": "".join(foreign),
        "foreign_count": len(foreign),
        "han_count": len(_HAN_RE.findall(text or "")),
        "latin_count": len(_LATIN_RE.findall(text or "")),
        "jamo_count": len(_HANGUL_JAMO_RE.findall(text or "")),
        # 종결 문장부호 기준 추정치. REST 헤더는 문장들을 join한 결과라 정확한
        # 문장 경계를 복원할 수 없어 추정값임을 명시한다.
        "sentence_estimate": len([s for s in re.split(r"[.!?]+", text or "") if s.strip()]),
    }


def post_one(server_url: str, wav_path: Path, out_dir: Path, timeout: float, retries: int) -> dict:
    """발화 WAV 하나를 POST하고 결과를 dict로 반환한다. 429는 잠시 후 재시도한다."""
    result: dict = {"file": wav_path.name, "input_bytes": wav_path.stat().st_size}

    for attempt in range(retries + 1):
        with open(wav_path, "rb") as f:
            started = time.perf_counter()
            try:
                resp = requests.post(
                    f"{server_url.rstrip('/')}/voice", files={"file": (wav_path.name, f, "audio/wav")},
                    timeout=timeout,
                )
            except Exception as e:
                result.update({"status": None, "ok": False, "error": f"{type(e).__name__}: {e}"})
                return result
            wall = time.perf_counter() - started

        if resp.status_code == 429 and attempt < retries:
            # 다른 클라이언트(팀원 Jetson 등)가 쓰는 중일 수 있어 잠깐 기다린다.
            print(f"    429 busy — 3초 후 재시도 ({attempt + 1}/{retries})")
            time.sleep(3)
            continue
        break

    result["status"] = resp.status_code
    result["wall_sec"] = round(wall, 3)

    if resp.status_code != 200:
        result["ok"] = False
        try:
            result["error_body"] = resp.json()
        except Exception:
            result["error_body"] = resp.text[:500]
        return result

    stt_text = unquote(resp.headers.get("X-STT-Text", ""))
    llm_text = unquote(resp.headers.get("X-LLM-Text", ""))
    server_elapsed = resp.headers.get("X-Elapsed-Sec")

    out_wav = out_dir / f"resp_{wav_path.stem}.wav"
    out_wav.write_bytes(resp.content)

    result.update({
        "ok": True,
        "request_id": resp.headers.get("X-Request-Id"),
        "stt_text": stt_text,
        "llm_text": llm_text,
        "server_elapsed_sec": float(server_elapsed) if server_elapsed else None,
        "response_wav": out_wav.name,
        "response_bytes": len(resp.content),
        # 32kHz mono 16bit 기준 재생 길이(헤더 44바이트 제외 근사)
        "response_audio_sec": round(max(len(resp.content) - 44, 0) / 2 / 32000, 2),
        "analysis": analyze_text(llm_text),
    })
    return result


def summarize(records: list) -> dict:
    ok = [r for r in records if r.get("ok")]
    elapsed = [r["server_elapsed_sec"] for r in ok if r.get("server_elapsed_sec") is not None]
    contaminated = [r for r in ok if r["analysis"]["foreign_count"] > 0]
    han = [r for r in ok if r["analysis"]["han_count"] > 0]

    summary = {
        "total": len(records),
        "success": len(ok),
        "failed": len(records) - len(ok),
        "failure_breakdown": {},
        "latency_sec": {},
        "foreign_contamination_turns": len(contaminated),
        "chinese_han_turns": len(han),
        "foreign_chars_observed": "".join(sorted({c for r in ok for c in r["analysis"]["foreign_chars"]})),
        "sentence_estimate_distribution": {},
    }
    for r in records:
        if not r.get("ok"):
            key = str(r.get("status")) + ":" + str((r.get("error_body") or {}).get("error", r.get("error", "?")))
            summary["failure_breakdown"][key] = summary["failure_breakdown"].get(key, 0) + 1
    if elapsed:
        summary["latency_sec"] = {
            "mean": round(statistics.mean(elapsed), 2),
            "median": round(statistics.median(elapsed), 2),
            "min": round(min(elapsed), 2),
            "max": round(max(elapsed), 2),
            "under_2s": sum(1 for e in elapsed if e <= 2.0),
        }
    for r in ok:
        n = r["analysis"]["sentence_estimate"]
        summary["sentence_estimate_distribution"][str(n)] = summary["sentence_estimate_distribution"].get(str(n), 0) + 1
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="REST /voice 기반 A/B 지표 측정")
    parser.add_argument("--label", required=True, help="측정 라벨 (예: qwen-baseline, kanana)")
    parser.add_argument("--server-url", default="http://localhost:8000", help="서버 base URL")
    parser.add_argument("--utt-dir", type=Path, default=DEFAULT_UTT_DIR, help="고정 입력 발화 WAV 폴더")
    parser.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT, help="결과 저장 루트")
    parser.add_argument("--passes", type=int, default=1, help="같은 발화 집합을 몇 회 반복할지 (표본 확대용)")
    parser.add_argument("--timeout", type=float, default=180.0, help="요청 타임아웃(초)")
    parser.add_argument("--retries", type=int, default=3, help="429 busy 시 재시도 횟수")
    args = parser.parse_args()

    wavs = sorted(args.utt_dir.glob("utt_*.wav"))
    if not wavs:
        raise SystemExit(f"발화 WAV가 없습니다: {args.utt_dir}\n먼저 ab_extract_utterances.py를 실행하세요.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out_root / f"{args.label}_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 측정 환경을 함께 기록해두지 않으면, 나중에 숫자만 보고는 어떤 조건이었는지 알 수 없다.
    try:
        ready = requests.get(f"{args.server_url.rstrip('/')}/ready", timeout=20)
        ready_body = ready.json()
        print(f"/ready: HTTP {ready.status_code}, vram_used_gb={ready_body.get('vram_used_gb')}, "
              f"profile={ready_body.get('voice_profile_id')}")
        if ready.status_code != 200:
            raise SystemExit("서버가 준비되지 않았습니다(/ready != 200). 모델 로드 완료 후 다시 실행하세요.")
    except SystemExit:
        raise
    except Exception as e:
        raise SystemExit(f"/ready 확인 실패 — 서버가 떠 있는지 확인하세요: {e}")

    print(f"\n라벨={args.label} / 발화 {len(wavs)}개 x {args.passes}회 = {len(wavs) * args.passes}턴")
    print(f"결과 저장: {out_dir}\n")

    records: list = []
    for p in range(1, args.passes + 1):
        for wav in wavs:
            idx = len(records) + 1
            pass_out = out_dir / f"pass{p}"
            pass_out.mkdir(exist_ok=True)
            r = post_one(args.server_url, wav, pass_out, args.timeout, args.retries)
            r["pass"] = p
            r["turn"] = idx
            records.append(r)

            if r.get("ok"):
                a = r["analysis"]
                flag = f"  [혼입 {a['foreign_count']}자: {a['foreign_chars']}]" if a["foreign_count"] else ""
                print(f"  turn {idx:>2} {wav.name}  서버 {r['server_elapsed_sec']:>5.2f}s / 왕복 {r['wall_sec']:>5.2f}s"
                      f"  오디오 {r['response_audio_sec']:>4.1f}s{flag}")
                print(f"        STT: {r['stt_text']}")
                print(f"        LLM: {r['llm_text']}")
            else:
                print(f"  turn {idx:>2} {wav.name}  실패 HTTP {r['status']} {r.get('error_body') or r.get('error')}")

    summary = summarize(records)
    report = {
        "label": args.label,
        "measured_at": datetime.now().isoformat(timespec="seconds"),
        "server_url": args.server_url,
        "ready_snapshot": ready_body,
        "utterance_dir": str(args.utt_dir),
        "passes": args.passes,
        "summary": summary,
        "records": records,
    }
    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 요약 ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n리포트: {report_path}")


if __name__ == "__main__":
    main()
