"""
화자 등록(few-shot) 및 프로필 관리.

GPT-SoVITS 공식 학습 파이프라인(레포 내 스크립트)을 subprocess로 그대로 호출해
오디오 슬라이싱 -> ASR 라벨링 -> 텍스트/hubert/semantic 특징 추출
-> SoVITS 파인튜닝 -> GPT 파인튜닝 순서로 진행한다.

버전은 "v2"로 고정한다 (VRAM 예산 8GB 안에서 v3/v4보다 가볍고,
STEP 0에서 이미 사전학습 가중치가 받아져 있음 — 2026-07-27 결정).
"""

import glob
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import soundfile as sf
import yaml

from server.audio_utils import resample_audio, to_mono_16bit_pcm
from server.config import GPT_SOVITS_ROOT, PROJECT_ROOT, STT_MODEL_LOCAL_DIR, VOICE_PROFILES_DIR
from server.utils.logger import get_logger

logger = get_logger(__name__)

VERSION = "v2"
PYTHON_EXEC = sys.executable

PROFILES_DIR = VOICE_PROFILES_DIR
RAW_DIR = PROFILES_DIR / "raw"
REGISTRY_PATH = PROFILES_DIR / "registry.json"

PRETRAINED_S2G = "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s2G2333k.pth"
PRETRAINED_S2D = "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s2D2333k.pth"
PRETRAINED_S1 = "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt"
BERT_PRETRAINED_DIR = "GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large"
CNHUBERT_PRETRAINED_DIR = "GPT_SoVITS/pretrained_models/chinese-hubert-base"

SOVITS_WEIGHTS_DIR = GPT_SOVITS_ROOT / "SoVITS_weights_v2"
GPT_WEIGHTS_DIR = GPT_SOVITS_ROOT / "GPT_weights_v2"


def _pythonpath_env() -> dict:
    """GPT-SoVITS 스크립트들이 'text.cleaner', 'tools.my_utils', 'slicer2' 등을
    상대 임포트할 수 있도록 PYTHONPATH를 구성한다 (실측으로 필요성 확인, 2026-07-27:
    cwd만으로는 ModuleNotFoundError 발생).

    PYTHONIOENCODING=utf-8도 여기서 강제한다: GPT-SoVITS 내부 코드(예:
    TTS_infer_pack/TTS.py의 i18n 디버그 print)가 가끔 중국어 등 CJK 문자를 그대로
    stdout에 출력하는데, 이 서브프로세스들이 Windows 한국어 로캘의 기본 콘솔
    코드페이지(cp949)를 상속받으면 그 문자를 인코딩하지 못해 UnicodeEncodeError로
    죽는다 (2026-07-28 실측: 이게 원인이 되어 스트리밍 응답이 "Response ended
    prematurely"로 중간에 끊기는 걸 확인 — STEP 9의 NLTK 버그와는 별개의 원인)."""
    import os

    env = os.environ.copy()
    parts = [str(GPT_SOVITS_ROOT), str(GPT_SOVITS_ROOT / "GPT_SoVITS"), str(GPT_SOVITS_ROOT / "tools")]
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run(cmd: list, env: dict, step_name: str) -> None:
    logger.info(f"[{step_name}] 실행: {' '.join(cmd)}")
    start = time.perf_counter()
    result = subprocess.run(cmd, cwd=str(GPT_SOVITS_ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    elapsed = time.perf_counter() - start
    if result.returncode != 0:
        logger.error(f"[{step_name}] 실패 (rc={result.returncode}, {elapsed:.1f}s)\nSTDOUT:\n{result.stdout[-3000:]}\nSTDERR:\n{result.stderr[-3000:]}")
        raise RuntimeError(f"{step_name} 실패 (자세한 내용은 로그 참고)")
    logger.info(f"[{step_name}] 완료 ({elapsed:.1f}s)")


def _preprocess(raw_path: Path, profile_id: str) -> Path:
    """32kHz mono 16bit로 변환한다 (4-2)."""
    audio, sr = sf.read(str(raw_path), dtype="float32")
    audio = resample_audio(audio, sr, 32000)
    pcm16 = to_mono_16bit_pcm(audio)
    out_path = RAW_DIR / f"{profile_id}_32k16bit.wav"
    sf.write(str(out_path), pcm16, 32000, subtype="PCM_16")
    logger.info(f"전처리 완료 → {out_path} (32kHz mono 16bit)")
    return out_path


def _slice_audio(preprocessed_wav: Path, profile_id: str) -> Path:
    """오디오 슬라이싱 (4-3 첫 단계)."""
    opt_root = GPT_SOVITS_ROOT / "output" / "slicer_opt" / profile_id
    opt_root.mkdir(parents=True, exist_ok=True)
    cmd = [
        PYTHON_EXEC, "-s", "tools/slice_audio.py",
        str(preprocessed_wav), str(opt_root),
        "-34", "4000", "300", "10", "500", "0.9", "0.25", "0", "1",
    ]
    _run(cmd, _pythonpath_env(), "오디오 슬라이싱")
    n_slices = len(list(opt_root.glob("*.wav")))
    logger.info(f"슬라이싱 결과: {n_slices}개 조각 생성 → {opt_root}")
    if n_slices == 0:
        raise RuntimeError("슬라이싱 결과 조각이 0개입니다. 원본 오디오를 확인하세요.")
    return opt_root


def _ensure_asr_whisper_model() -> None:
    """ASR용 faster-whisper 모델을 GPT-SoVITS의 기본 경로에 준비한다.
    STEP 3에서 이미 받아둔 로컬 모델을 복사해 재다운로드(symlink 문제 포함)를 피한다."""
    target = GPT_SOVITS_ROOT / "tools" / "asr" / "models" / "faster-whisper-large-v3"
    if target.exists() and any(target.iterdir()):
        return
    if not STT_MODEL_LOCAL_DIR.exists():
        logger.warning("STT_MODEL_LOCAL_DIR이 없어 ASR이 자체적으로 모델을 새로 받습니다 (시간 소요).")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(STT_MODEL_LOCAL_DIR, target)
    logger.info(f"ASR용 faster-whisper 모델을 STEP 3 로컬 모델에서 복사함 → {target}")


def _run_asr(slice_dir: Path, profile_id: str) -> Path:
    """ASR 라벨링 (4-3, 자체 내장 Whisper 사용)."""
    _ensure_asr_whisper_model()
    asr_opt_dir = GPT_SOVITS_ROOT / "output" / "asr_opt" / profile_id
    asr_opt_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        PYTHON_EXEC, "-s", "tools/asr/fasterwhisper_asr.py",
        "-i", str(slice_dir), "-o", str(asr_opt_dir),
        "-s", "large-v3", "-l", "ko", "-p", "float16",
    ]
    _run(cmd, _pythonpath_env(), "ASR 라벨링")
    list_path = asr_opt_dir / f"{profile_id}.list"
    if not list_path.exists():
        raise RuntimeError(f"ASR 결과 파일을 찾을 수 없습니다: {list_path}")
    return list_path


def _prepare_dataset(list_path: Path, slice_dir: Path, profile_id: str) -> Path:
    """텍스트/hubert/semantic 특징 추출 (1a -> 1b -> 1c)."""
    import os

    opt_dir = GPT_SOVITS_ROOT / "logs" / profile_id
    opt_dir.mkdir(parents=True, exist_ok=True)
    base_env = _pythonpath_env()
    base_env.update({
        "inp_text": str(list_path),
        "inp_wav_dir": str(slice_dir),
        "exp_name": profile_id,
        "opt_dir": str(opt_dir),
        "i_part": "0",
        "all_parts": "1",
        "_CUDA_VISIBLE_DEVICES": "0",
        "is_half": "True",
        "version": VERSION,
    })

    env_1a = base_env.copy()
    env_1a["bert_pretrained_dir"] = BERT_PRETRAINED_DIR
    _run([PYTHON_EXEC, "-s", "GPT_SoVITS/prepare_datasets/1-get-text.py"], env_1a, "1a. 텍스트 특징 추출")
    # all_parts=1(단일 파일)이어도 스크립트는 항상 "-{i_part}" 접미사를 붙여 저장하므로
    # 학습 스크립트가 기대하는 이름(접미사 없음)으로 직접 병합해야 한다 (webui.py open1abc와 동일 로직).
    text_part_path = opt_dir / "2-name2text-0.txt"
    text_path = opt_dir / "2-name2text.txt"
    lines = text_part_path.read_text(encoding="utf-8").strip("\n").split("\n")
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    text_part_path.unlink()
    if len("".join(lines)) == 0:
        raise RuntimeError("1a 텍스트 특징 추출 결과가 비어 있습니다.")

    env_1b = base_env.copy()
    env_1b["cnhubert_base_dir"] = CNHUBERT_PRETRAINED_DIR
    _run([PYTHON_EXEC, "-s", "GPT_SoVITS/prepare_datasets/2-get-hubert-wav32k.py"], env_1b, "1b. HuBERT 특징 추출")

    env_1c = base_env.copy()
    env_1c["pretrained_s2G"] = PRETRAINED_S2G
    env_1c["s2config_path"] = "GPT_SoVITS/configs/s2.json"
    _run([PYTHON_EXEC, "-s", "GPT_SoVITS/prepare_datasets/3-get-semantic.py"], env_1c, "1c. semantic 특징 추출")
    semantic_part_path = opt_dir / "6-name2semantic-0.tsv"
    semantic_path = opt_dir / "6-name2semantic.tsv"
    lines = semantic_part_path.read_text(encoding="utf-8").strip("\n").split("\n")
    semantic_path.write_text("item_name\tsemantic_audio\n" + "\n".join(lines) + "\n", encoding="utf-8")
    semantic_part_path.unlink()

    if not semantic_path.exists():
        raise RuntimeError(f"semantic 특징 파일이 생성되지 않았습니다: {semantic_path}")
    return opt_dir


def _train_sovits(profile_id: str, batch_size: int = 4, total_epoch: int = 8, save_every_epoch: int = 4) -> None:
    tmp_dir = GPT_SOVITS_ROOT / "TEMP"
    tmp_dir.mkdir(exist_ok=True)
    s2_dir = GPT_SOVITS_ROOT / "logs" / profile_id
    # register_profile()을 같은 profile_id로 다시 돌릴 때, 이전 시도의 체크포인트가 남아있으면
    # 학습이 "이미 끝난 epoch"로 판단해 0 epoch만 돌고 최종 가중치 저장을 건너뛰거나(SoVITS),
    # PyTorch 2.6 torch.load(weights_only=True) 기본값 때문에 재개 자체가 깨진다(GPT, 실측 확인 2026-07-27).
    # 재학습은 항상 처음부터 다시 돈다는 전제이므로 이전 체크포인트를 지우고 시작한다.
    shutil.rmtree(s2_dir / f"logs_s2_{VERSION}", ignore_errors=True)
    (s2_dir / f"logs_s2_{VERSION}").mkdir(parents=True, exist_ok=True)
    # save_weight_dir가 미리 존재하지 않으면 학습 스크립트의 최종 가중치 저장이
    # FileNotFoundError로 실패함 (실측 확인, 2026-07-27 — webui.py는 시작 시 이 폴더들을
    # 미리 만들어두지만 우리는 스크립트만 직접 호출하므로 직접 생성해야 함).
    SOVITS_WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)

    with open(GPT_SOVITS_ROOT / "GPT_SoVITS" / "configs" / "s2.json", encoding="utf-8") as f:
        data = json.load(f)
    data["train"]["batch_size"] = batch_size
    data["train"]["epochs"] = total_epoch
    data["train"]["text_low_lr_rate"] = 0.4
    data["train"]["pretrained_s2G"] = PRETRAINED_S2G
    data["train"]["pretrained_s2D"] = PRETRAINED_S2D
    data["train"]["if_save_latest"] = True
    data["train"]["if_save_every_weights"] = True
    data["train"]["save_every_epoch"] = save_every_epoch
    data["train"]["gpu_numbers"] = "0"
    data["train"]["grad_ckpt"] = False
    data["train"]["lora_rank"] = 32
    data["model"]["version"] = VERSION
    data["data"]["exp_dir"] = data["s2_ckpt_dir"] = str(s2_dir)
    data["save_weight_dir"] = str(SOVITS_WEIGHTS_DIR)
    data["name"] = profile_id
    data["version"] = VERSION

    tmp_config_path = tmp_dir / "tmp_s2.json"
    with open(tmp_config_path, "w", encoding="utf-8") as f:
        json.dump(data, f)

    env = _pythonpath_env()
    env["_CUDA_VISIBLE_DEVICES"] = "0"
    _run(
        [PYTHON_EXEC, "-s", "GPT_SoVITS/s2_train.py", "--config", str(tmp_config_path)],
        env, f"SoVITS 파인튜닝 ({total_epoch} epoch)",
    )


def _train_gpt(profile_id: str, batch_size: int = 4, total_epoch: int = 15, save_every_epoch: int = 5) -> None:
    tmp_dir = GPT_SOVITS_ROOT / "TEMP"
    tmp_dir.mkdir(exist_ok=True)
    s1_dir = GPT_SOVITS_ROOT / "logs" / profile_id
    (s1_dir / "logs_s1").mkdir(parents=True, exist_ok=True)
    # 실제 체크포인트는 output_dir(logs_s1_{version})에 저장되며, s1_train.py는 여기 남은
    # 최신 체크포인트를 자동으로 이어서 학습하려 한다. PyTorch 2.6 기본값(weights_only=True)에서
    # 이전 체크포인트를 불러오다 UnpicklingError로 깨지는 문제를 실측으로 확인(2026-07-27) —
    # 항상 처음부터 다시 학습한다는 전제이므로 지우고 시작한다.
    shutil.rmtree(s1_dir / f"logs_s1_{VERSION}", ignore_errors=True)
    GPT_WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)

    config_name = "s1longer.yaml" if VERSION == "v1" else "s1longer-v2.yaml"
    with open(GPT_SOVITS_ROOT / "GPT_SoVITS" / "configs" / config_name, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    data["train"]["batch_size"] = batch_size
    data["train"]["epochs"] = total_epoch
    data["pretrained_s1"] = PRETRAINED_S1
    data["train"]["save_every_n_epoch"] = save_every_epoch
    data["train"]["if_save_every_weights"] = True
    data["train"]["if_save_latest"] = True
    data["train"]["if_dpo"] = False
    data["train"]["half_weights_save_dir"] = str(GPT_WEIGHTS_DIR)
    data["train"]["exp_name"] = profile_id
    data["train_semantic_path"] = str(s1_dir / "6-name2semantic.tsv")
    data["train_phoneme_path"] = str(s1_dir / "2-name2text.txt")
    data["output_dir"] = str(s1_dir / f"logs_s1_{VERSION}")

    tmp_config_path = tmp_dir / "tmp_s1.yaml"
    with open(tmp_config_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, default_flow_style=False, allow_unicode=True)

    env = _pythonpath_env()
    env["_CUDA_VISIBLE_DEVICES"] = "0"
    env["hz"] = "25hz"
    _run(
        [PYTHON_EXEC, "-s", "GPT_SoVITS/s1_train.py", "--config_file", str(tmp_config_path)],
        env, f"GPT 파인튜닝 ({total_epoch} epoch)",
    )


def _latest_weight(weight_dir: Path, pattern: str) -> Path:
    candidates = sorted(glob.glob(str(weight_dir / pattern)), key=lambda p: Path(p).stat().st_mtime)
    if not candidates:
        raise RuntimeError(f"학습된 가중치를 찾을 수 없습니다: {weight_dir}/{pattern}")
    return Path(candidates[-1])


def _pick_reference_clip(slice_dir: Path, list_path: Path) -> tuple:
    """3~10초 분량의 대표 발화 조각과 그 인식 텍스트를 참조 오디오로 선택한다."""
    text_by_path = {}
    with open(list_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split("|")
            if len(parts) >= 4:
                text_by_path[Path(parts[0]).name] = parts[3]

    candidates = []
    for wav_path in slice_dir.glob("*.wav"):
        try:
            _, start_s, end_s = wav_path.stem.rsplit("_", 2)
            duration = (int(end_s) - int(start_s)) / 32000
        except ValueError:
            continue
        text = text_by_path.get(wav_path.name, "")
        if text:
            candidates.append((wav_path, text, duration))

    if not candidates:
        raise RuntimeError("참조 오디오로 쓸 조각을 찾지 못했습니다 (ASR 텍스트 매칭 실패).")

    in_range = [c for c in candidates if 3.0 <= c[2] <= 10.0]
    chosen = (in_range or candidates)
    chosen.sort(key=lambda c: abs(c[2] - 6.0))
    return chosen[0][0], chosen[0][1]


def register_profile(raw_audio_path: Path, profile_id: str, speaker_name: str) -> dict:
    """녹음 파일을 전처리 후 GPT-SoVITS few-shot 파인튜닝을 진행하고,
    결과 가중치/참조 오디오를 voice_profiles/{profile_id}/에 저장한다.
    voice_profiles/registry.json에 메타데이터를 기록한다."""
    raw_audio_path = Path(raw_audio_path)
    if not raw_audio_path.exists():
        raise FileNotFoundError(raw_audio_path)

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_copy = RAW_DIR / f"{profile_id}{raw_audio_path.suffix}"
    shutil.copy(raw_audio_path, raw_copy)
    logger.info(f"화자 등록 시작: profile_id={profile_id}, speaker_name={speaker_name}, 원본={raw_copy}")

    preprocessed = _preprocess(raw_copy, profile_id)
    slice_dir = _slice_audio(preprocessed, profile_id)
    list_path = _run_asr(slice_dir, profile_id)
    _prepare_dataset(list_path, slice_dir, profile_id)
    _train_sovits(profile_id)
    _train_gpt(profile_id)

    sovits_weight = _latest_weight(SOVITS_WEIGHTS_DIR, f"{profile_id}_e*.pth")
    gpt_weight = _latest_weight(GPT_WEIGHTS_DIR, f"{profile_id}-e*.ckpt")
    ref_audio_src, ref_text = _pick_reference_clip(slice_dir, list_path)

    profile_dir = PROFILES_DIR / profile_id
    profile_dir.mkdir(parents=True, exist_ok=True)
    sovits_dst = profile_dir / "sovits_weight.pth"
    gpt_dst = profile_dir / "gpt_weight.ckpt"
    ref_audio_dst = profile_dir / "ref_audio.wav"
    shutil.copy(sovits_weight, sovits_dst)
    shutil.copy(gpt_weight, gpt_dst)
    shutil.copy(ref_audio_src, ref_audio_dst)
    (profile_dir / "ref_text.txt").write_text(ref_text, encoding="utf-8")

    entry = {
        "profile_id": profile_id,
        "speaker_name": speaker_name,
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "version": VERSION,
        "source_audio": str(raw_copy),
        "sovits_weight": str(sovits_dst),
        "gpt_weight": str(gpt_dst),
        "ref_audio": str(ref_audio_dst),
        "ref_text": ref_text,
    }
    registry = {}
    if REGISTRY_PATH.exists():
        registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    registry[profile_id] = entry
    REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")

    logger.info(f"화자 등록 완료: {profile_dir} (참조 텍스트: '{ref_text}')")

    test_wav = _test_synthesis(entry, "안녕, 테스트야")
    entry["test_synthesis"] = str(test_wav)
    registry[profile_id] = entry
    REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")

    return entry


def _test_synthesis(entry: dict, text: str) -> Path:
    """등록 직후 짧은 문장을 이 프로필로 합성해 검증한다 (4-5)."""
    profile_dir = Path(entry["gpt_weight"]).parent
    out_path = profile_dir / "test_synthesis.wav"
    script_path = PROJECT_ROOT / "scripts" / "_gpt_sovits_synthesize.py"
    cmd = [
        PYTHON_EXEC, "-s", str(script_path),
        "--gpt", entry["gpt_weight"],
        "--sovits", entry["sovits_weight"],
        "--bert", str(GPT_SOVITS_ROOT / BERT_PRETRAINED_DIR),
        "--cnhubert", str(GPT_SOVITS_ROOT / CNHUBERT_PRETRAINED_DIR),
        "--ref-audio", entry["ref_audio"],
        "--ref-text", entry["ref_text"],
        "--text", text,
        "--out", str(out_path),
    ]
    _run(cmd, _pythonpath_env(), "등록 검증 합성")
    if not out_path.exists():
        raise RuntimeError("검증 합성 결과 wav가 생성되지 않았습니다.")
    return out_path


_PATH_KEYS = ("sovits_weight", "gpt_weight", "ref_audio", "source_audio", "test_synthesis")


def _relocate_profile_paths(profile_id: str, entry: dict) -> dict:
    """registry.json에 기록된 파일 경로를 현재 실행 환경 기준으로 재해석한다.

    registry.json은 등록 당시의 절대 경로를 그대로 저장하는데(예:
    'C:\\Users\\SSAFY\\...\\voice_profiles\\minjae\\gpt_weight.ckpt'), 이 값을 그대로 쓰면
    Docker(Linux) 컨테이너나 다른 PC에서는 파일을 찾지 못한다. 실제 파일은 항상
    voice_profiles/{profile_id}/ 아래에 같은 파일명으로 존재하므로, 파일명만 떼어내
    현재 VOICE_PROFILES_DIR 기준으로 다시 붙인다. 원본 경로가 이미 유효하면 그대로 둔다.
    (2026-07-28 Docker 통합 시 추가 — Windows 절대경로가 컨테이너에서 깨지는 문제 대응)"""
    relocated = dict(entry)
    profile_dir = PROFILES_DIR / profile_id
    for key in _PATH_KEYS:
        raw_value = entry.get(key)
        if not raw_value:
            continue
        if Path(raw_value).exists():
            relocated[key] = str(Path(raw_value))
            continue
        # Windows 경로 구분자가 섞여 있어도 파일명을 안전하게 뽑아낸다
        # (PurePosixPath/PureWindowsPath 어느 쪽이든 마지막 구분자 뒤가 파일명).
        filename = str(raw_value).replace("\\", "/").rsplit("/", 1)[-1]
        candidate = profile_dir / filename
        if candidate.exists():
            relocated[key] = str(candidate)
        else:
            logger.warning(
                f"[{profile_id}] 프로필 파일을 찾을 수 없습니다: {key}={raw_value} "
                f"(재해석 시도: {candidate})"
            )
    return relocated


def get_profile(profile_id: str) -> Optional[dict]:
    """registry.json에서 프로필 메타데이터를 조회한다.
    저장된 절대 경로는 현재 실행 환경(로컬/컨테이너) 기준으로 재해석해서 돌려준다."""
    if not REGISTRY_PATH.exists():
        return None
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    entry = registry.get(profile_id)
    if entry is None:
        return None
    return _relocate_profile_paths(profile_id, entry)
