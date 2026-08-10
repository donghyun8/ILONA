"""
================================================================================
[AI Eye Drowsiness Detection System - src/drowsy/calibration.py]
================================================================================

[설명]
사용자마다 다른 눈/입 크기, 피부색, 자세 등의 기준점(Baseline)을 캘리브레이션(영점 조절)하는 모듈입니다.

[주요 기능]
1. 5가지 방향(정면, 좌, 우, 상, 하)을 바라보게 유도하며 기준 데이터 수집\n2. 머리 회전(Pitch, Yaw)에 따른 정상 EAR/MAR 변화 모델링\n3. 눈/입 주변의 평상시 기준 피부색(B, G, R 평균) 저장

[사용 방법 / 세팅 시 주의사항]
1. 처음 실행 시 반드시 진행되며, 사용자가 바뀔 경우 재진행해야 합니다.\n2. 수집된 평상시 피부색은 이후 '색상 기반 가림 탐지'의 기준(Temporal Color Baseline)이 됩니다.
================================================================================
"""
from __future__ import annotations

"""세션 시작 시 사용자별 기준값(정면 응시 상태의 EAR/머리각도/선명도)을 재서 임계값을 개인화한다.

같은 EAR 값이라도 눈 모양이나 카메라와의 거리/각도에 따라 "정상적으로 뜬 눈"의 값 자체가
사람/세팅마다 다르다 (실측으로도 세션마다 중립 머리각도가 0~5도였다가 22~30도였다가 함).
그래서 절대값 임계값 대신, 시작할 때 몇 초간 정면을 편하게 보게 해서 기준값을 재고
그 기준값 대비 상대적인 임계값을 쓴다.

정면뿐 아니라 위/아래/좌/우를 볼 때의 EAR도 같이 잰다 - 고개를 숙이거나 들면 눈을 뜨고
있어도 EAR이 자연스럽게 낮아지는데(눈꺼풀 투영이 눌리므로), 극단적인 각도가 아닌 이상
이건 오탐 원인이지 실제 눈감음이 아니다. 위/아래 둘 다에서 EAR이 낮아지는 대칭적인
패턴이라 1차(선형) 항만으로는 못 잡는다(실측해보니 계수가 거의 0으로 나옴) - 정면을
0으로 둔 편차의 2차항까지 써서 "정면 근처가 제일 높고 위/아래/좌/우로 갈수록 낮아지는"
모양을 잡는다. 5개 방향에서 (EAR, pitch, yaw)를 모아 이 곡면을 맞추고, 실행 중에는 고정
임계값이 아니라 현재 머리각도에서 기대되는 EAR 대비로 눈감음을 판단한다.

가림(선글라스/손 등) 감지용 눈/입 선명도도 여기서 같이 잰다 (정면 데이터만 사용) - 이마
대비 절대 비교로는 안 통한다: 뜬 눈은 원래 이마보다 훨씬(수십 배) 선명해서, "손으로 가린
눈"이 이마 수준 선명도로 떨어져도 여전히 이마와 밝기가 비슷해 못 잡을 수 있다. 그래서 이
사람의 "정상적으로 뜬 눈"이 실제로 얼마나 선명한지 자체를 기준값으로 잡아, 거기서 크게
떨어질 때를 가림으로 본다.

배치 처리(예: extract_features.py로 AIHub 데이터 여러 명 처리)처럼 캘리브레이션이 불가능한
경우에는 이 모듈을 쓰지 않고 config.yaml의 고정 절대값(이마 대비 비교)을 그대로 쓰면 된다.
"""

import statistics
import time
from dataclasses import dataclass

import cv2
import numpy as np

from .metrics import head_pose_angles, mean_ear, occlusion_signals

# (방향 이름, 화면에 보여줄 안내 문구)
DIRECTIONS = [
    ("center", "정면을 편안하게 응시해주세요"),
    ("circular", "고개를 둥글게 천천히 한 바퀴 돌려주세요"),
]


@dataclass
class Sample:
    """캘리브레이션 한 프레임에서 뽑은 값들.

    가림 관련 값(sharp_norm / skin_ratio / bgr)은 반드시 metrics.occlusion_signals로만
    만든다 - 실행 중 판정도 같은 함수를 쓰므로, 영역 정의나 정규화 방식이 갈라질 수 없다.
    """
    ear: float
    pitch: float
    yaw: float
    eye_sharp_norm: float
    mouth_sharp_norm: float
    eye_bgr: tuple[float, float, float]
    mouth_bgr: tuple[float, float, float]
    eye_skin_ratio: float
    mouth_skin_ratio: float


def make_sample(frame_bgr, points, transform) -> Sample:
    """한 프레임에서 캘리브레이션 샘플 하나를 만든다 (CLI/대시보드 양쪽이 공유)."""
    pitch = yaw = 0.0
    if transform is not None:
        pitch, yaw, _roll = head_pose_angles(transform)
    sig = occlusion_signals(frame_bgr, points)
    return Sample(
        ear=mean_ear(points),
        pitch=pitch,
        yaw=yaw,
        eye_sharp_norm=sig["eye_sharp_norm"],
        mouth_sharp_norm=sig["mouth_sharp_norm"],
        eye_bgr=sig["eye_bgr"],
        mouth_bgr=sig["mouth_bgr"],
        eye_skin_ratio=sig["eye_skin_ratio"],
        mouth_skin_ratio=sig["mouth_skin_ratio"],
    )


@dataclass
class Calibration:
    ear_baseline: float
    pitch_baseline: float
    yaw_baseline: float
    eye_sharp_norm_baseline: float
    mouth_sharp_norm_baseline: float
    eye_bgr_baseline: tuple[float, float, float]
    mouth_bgr_baseline: tuple[float, float, float]
    eye_dark_ratio_threshold: float
    mouth_dark_ratio_threshold: float
    # (intercept, pitch편차계수, pitch편차^2계수, yaw편차계수, yaw편차^2계수) or None.
    # "편차"는 pitch_baseline/yaw_baseline(정면) 대비 - 정면이 원점이 되게 중심을 맞춘다.
    ear_pose_model: tuple[float, float, float, float, float] | None
    # 캘리브레이션이 실제로 관측한 편차 범위 (min, max). 곡면은 이 안에서만 의미가 있고,
    # 밖으로 외삽하면 2차항이 제곱으로 폭주한다 - 런타임에서 여기로 입력을 조인다.
    ear_pose_pitch_range: tuple[float, float]
    ear_pose_yaw_range: tuple[float, float]
    n_samples: int


def _ridge_fit(feats: np.ndarray, y: np.ndarray,
               lam_scale: float = 1e-2) -> tuple[float, np.ndarray] | None:
    """절편에는 벌점을 주지 않는 릿지 회귀. (절편, 계수배열)을 반환한다.

    열을 표준화해서 푼 뒤 원래 스케일로 되돌린다 - 안 그러면 dp와 dp^2처럼 크기가 수십 배
    차이 나는 열에 같은 벌점이 걸려 한쪽만 과하게 눌린다.
    """
    mu = feats.mean(axis=0)
    sd = feats.std(axis=0)
    sd = np.where(sd < 1e-9, 1.0, sd)
    z = (feats - mu) / sd
    y_mean = float(y.mean())
    lam = lam_scale * len(y)
    try:
        beta_z = np.linalg.solve(z.T @ z + lam * np.eye(z.shape[1]), z.T @ (y - y_mean))
    except np.linalg.LinAlgError:
        return None
    beta = beta_z / sd
    return y_mean - float(mu @ beta), beta


def _fit_ear_pose_model(samples: list[Sample], pitch_baseline: float,
                         yaw_baseline: float) -> tuple[float, float, float, float, float] | None:
    """(ear, pitch, yaw) 점들로 ear ≈ intercept + b1*dp + b2*dp^2 + c1*dy + c2*dy^2 곡면을 맞춘다
    (dp/dy = 정면 기준 대비 pitch/yaw 편차). 2차항이 있어야 "위를 봐도 아래를 봐도 둘 다
    낮아지는" 대칭적인 패턴을 잡을 수 있다 (1차항만으로는 한쪽 방향으로만 기울어짐).

    점이 너무 적거나 결과가 말이 안 되면(절편이 0 이하 등) None을 반환해서 호출부가
    곡면 보정 없이 기존 방식(정면 기준 고정값)으로 폴백하게 한다.

    순수 최소제곱을 쓰면 안 된다: 캘리브레이션 동작이 "고개를 둥글게 한 바퀴"라서
    (dpitch, dyaw)가 타원을 그리는데, 타원 위에서는 dp^2 = A^2 - (A^2/B^2)*dy^2 이라
    dp^2가 상수항과 dy^2의 선형결합으로 정확히 표현된다. 즉 설계행렬의 rank가 구조적으로
    하나 모자라고, lstsq는 그중 아무 해(최소 노름)나 고른다. 그 해는 학습 점들 위에서는
    맞지만 조금만 벗어나면 제멋대로다 (실측: 관측 범위를 12도 벗어난 pitch -21도에서
    기대 EAR이 4.1까지 치솟아, 눈을 떠도 전부 "감음"으로 판정됐다).

    그래서 열을 표준화한 뒤 릿지(작은 L2 벌점)로 푼다. 벌점이 있으면 rank가 모자라도
    해가 하나로 정해지고, 계수가 커지는 방향에 비용이 붙어 곡면이 완만해진다. 절편은
    벌점 대상에서 빼야 하므로(수축시키면 EAR 전체가 0쪽으로 끌려간다) y를 중심화해서
    따로 복원한다.

    그리고 깜빡임 프레임을 빼고 맞춘다. 이 곡면이 나타내야 하는 건 "눈을 뜬 상태의 EAR이
    각도에 따라 어떻게 변하는가"인데, 캘리브레이션 몇 초 동안 사람은 반드시 몇 번 깜빡인다.
    최소제곱은 이상치에 약해서 그 프레임들이 곡면 전체를 아래로 끌어내리고, 그만큼 눈감음
    임계값도 같이 낮아져 정작 졸려서 눈이 반쯤 감겼을 때를 놓친다.

    다만 "EAR이 낮으면 깜빡임"이라는 전역 컷오프는 쓰면 안 된다 - 고개를 크게 돌리면
    눈을 뜬 상태에서도 EAR이 그만큼 낮아지므로(실측: 정면 0.285 -> yaw 29도 0.195),
    그 컷오프는 정작 필요한 큰 각도 표본을 통째로 버린다. 대신 "곡면 대비 잔차"로 판단한다:
    깜빡임은 자기 각도에서 기대되는 값보다 아래로만 벗어나므로(눈이 정상보다 더 크게
    떠지지는 않는다), 아래쪽으로 크게 벗어난 점만 빼고 다시 맞추기를 몇 번 반복한다.
    """
    if len(samples) < 15:
        return None
    ears = np.array([s.ear for s in samples], dtype=np.float64)
    dpitch = np.array([s.pitch for s in samples], dtype=np.float64) - pitch_baseline
    dyaw = np.array([s.yaw for s in samples], dtype=np.float64) - yaw_baseline
    feats = np.column_stack([dpitch, dpitch ** 2, dyaw, dyaw ** 2])

    keep = np.ones(len(ears), dtype=bool)
    for _ in range(4):
        fit = _ridge_fit(feats[keep], ears[keep])
        if fit is None:
            return None
        intercept, beta = fit
        resid = ears - (intercept + feats @ beta)
        # MAD 기반 산포 - 이상치가 섞여 있어도 표준편차처럼 부풀지 않는다.
        scale = 1.4826 * float(np.median(np.abs(resid)))
        if scale < 1e-6:
            break
        new_keep = resid > -1.5 * scale     # 아래로만 자른다 (위쪽 이탈은 깜빡임이 아니다)
        if int(new_keep.sum()) < 15 or np.array_equal(new_keep, keep):
            break
        keep = new_keep

    fit = _ridge_fit(feats[keep], ears[keep])
    if fit is None:
        return None
    intercept, beta = fit
    b1, b2, c1, c2 = (float(v) for v in beta)
    if not np.isfinite([intercept, b1, b2, c1, c2]).all() or intercept <= 0:
        return None
    return intercept, b1, b2, c1, c2


def _dark_ratio_threshold(ratios: list[float], lo: float, hi: float, margin: float = 0.85) -> float:
    """"영역 밝기 / 주변 피부 밝기" 비율의 가림 판정 임계값을 실측 분포에서 뽑는다.

    이 비율은 고개 각도에 따라 자연스럽게 흔들린다 - 고개를 숙이면 코/턱 그림자가 입 주변에
    지고, 조명이 위에 있으면 이마·볼은 더 밝아지면서 비율이 같이 떨어진다. 고정값 하나로
    모든 각도를 커버하려던 예전 방식이 특정 각도에서 오탐(맨 얼굴인데 가림)을 낸 원인이 이것.
    캘리브레이션의 원형 회전이 이미 고개를 숙인 구간까지 다 훑고 지나가므로, 그 안에서
    "가리지 않았을 때 정상적으로 나올 수 있는 가장 낮은 비율"을 하위 5퍼센타일로 잡고 거기서
    15% 더 낮춰 임계값으로 쓴다 - 이 사람/이 조명에서 실제 관찰된 정상 범위보다는 항상
    아래에 있도록 보장하기 위함.
    """
    if not ratios:
        return lo
    sorted_ratios = sorted(ratios)
    p5 = sorted_ratios[max(0, int(len(sorted_ratios) * 0.05))]
    return max(lo, min(hi, p5 * margin))


def compute_calibration(samples_by_direction: dict[str, list[Sample]]) -> Calibration | None:
    """방향별로 모은 (ear, pitch, yaw, eye_sharp, mouth_sharp) 샘플로 기준값을 계산한다.

    원형 회전 캘리브레이션에서는 수집된 모든 샘플의 중앙값을 정면(Center) 기준으로 삼는다.
    EAR-머리각도 평면은 전체 샘플을 모두 합쳐서 맞춘다.
    """
    all_samples = [s for samples in samples_by_direction.values() for s in samples]
    if not all_samples:
        return None

    # 원형으로 고개를 돌리면 극단값들이 대칭적으로 모이므로 중앙값이 사실상 정면 기준이 된다
    center = all_samples
    
    ears = [s.ear for s in center]
    pitches = [s.pitch for s in center]
    yaws = [s.yaw for s in center]
    pitch_baseline = statistics.median(pitches)
    yaw_baseline = statistics.median(yaws)

    def _median_color(colors):
        b = statistics.median([c[0] for c in colors])
        g = statistics.median([c[1] for c in colors])
        r = statistics.median([c[2] for c in colors])
        return (b, g, r)

    return Calibration(
        ear_baseline=statistics.median(ears),
        pitch_baseline=pitch_baseline,
        yaw_baseline=yaw_baseline,
        eye_sharp_norm_baseline=statistics.median([s.eye_sharp_norm for s in center]),
        mouth_sharp_norm_baseline=statistics.median([s.mouth_sharp_norm for s in center]),
        eye_bgr_baseline=_median_color([s.eye_bgr for s in center]),
        mouth_bgr_baseline=_median_color([s.mouth_bgr for s in center]),
        eye_dark_ratio_threshold=_dark_ratio_threshold(
            [s.eye_skin_ratio for s in center], lo=0.3, hi=0.75),
        mouth_dark_ratio_threshold=_dark_ratio_threshold(
            [s.mouth_skin_ratio for s in center], lo=0.25, hi=0.85),
        ear_pose_model=_fit_ear_pose_model(all_samples, pitch_baseline, yaw_baseline),
        ear_pose_pitch_range=(min(pitches) - pitch_baseline, max(pitches) - pitch_baseline),
        ear_pose_yaw_range=(min(yaws) - yaw_baseline, max(yaws) - yaw_baseline),
        n_samples=len(all_samples),
    )


def run_calibration_ui(cap, face_mesh, window_name: str, duration_sec: float) -> Calibration | None:
    """정면/위/아래/오른쪽/왼쪽 5방향을 순서대로 안내하며 EAR/머리각도/선명도를 수집한다.

    duration_sec은 "방향당" 시간이다(총 소요시간은 duration_sec * 5). 얼굴이 한 번도
    인식되지 않으면 None을 반환한다 (호출 쪽에서 폴백 절대값을 쓰면 된다).
    """
    samples_by_direction: dict[str, list[Sample]] = {}

    for direction, prompt in DIRECTIONS:
        samples: list[Sample] = []
        t0 = time.time()
        while time.time() - t0 < duration_sec:
            ok, frame = cap.read()
            if not ok:
                continue
            frame = cv2.flip(frame, 1)
            result = face_mesh.process(frame)
            remaining = max(duration_sec - (time.time() - t0), 0.0)

            if result.found:
                samples.append(make_sample(frame, result.points, result.transform))
                msg = f"Calibrating ({direction}): {prompt} ({remaining:.1f}s)"
                color = (0, 200, 0)
            else:
                msg = f"Calibrating ({direction}): face not detected - {prompt}"
                color = (0, 165, 255)

            cv2.putText(frame, msg, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2, cv2.LINE_AA)
            cv2.putText(frame, "(setup step, not the real detector yet)", (10, 60),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1, cv2.LINE_AA)
            cv2.imshow(window_name, frame)
            cv2.waitKey(1)

        samples_by_direction[direction] = samples

    return compute_calibration(samples_by_direction)


def apply_calibration(rule_cfg: dict, calib: Calibration) -> dict:
    """rule_based 설정에 캘리브레이션 결과를 반영한 새 dict를 반환한다 (원본은 건드리지 않음)."""
    cfg = dict(rule_cfg)
    cfg["ear_threshold"] = calib.ear_baseline * rule_cfg["ear_closed_ratio"]  # 곡면 없을 때 폴백
    if calib.ear_pose_model is not None:
        intercept, b1, b2, c1, c2 = calib.ear_pose_model
        cfg["ear_pose_intercept"] = intercept
        cfg["ear_pose_pitch_coef"] = b1
        cfg["ear_pose_pitch2_coef"] = b2
        cfg["ear_pose_yaw_coef"] = c1
        cfg["ear_pose_yaw2_coef"] = c2
        cfg["ear_pose_pitch_baseline"] = calib.pitch_baseline
        # 곡면을 신뢰할 수 있는 각도 범위. rule_based._ear_threshold_for가 이 밖으로는
        # 외삽하지 않고 가장자리 값으로 고정한다.
        cfg["ear_pose_pitch_min"], cfg["ear_pose_pitch_max"] = calib.ear_pose_pitch_range
        cfg["ear_pose_yaw_min"], cfg["ear_pose_yaw_max"] = calib.ear_pose_yaw_range
    cfg["head_pitch_down_deg"] = calib.pitch_baseline + rule_cfg["head_pitch_down_offset_deg"]
    cfg["head_pitch_unreliable_deg"] = calib.pitch_baseline + rule_cfg["head_pitch_unreliable_offset_deg"]
    # 위쪽(고개 젖힘)도 같은 폭으로 막는다 - 젖혀도 눈꺼풀이 눌려 보여 EAR이 똑같이 왜곡된다.
    cfg["head_pitch_up_unreliable_deg"] = calib.pitch_baseline - rule_cfg["head_pitch_unreliable_offset_deg"]
    cfg["head_yaw_neutral_deg"] = calib.yaw_baseline
    # 가림 판정 기준값 - 전부 "이 사람 / 이 조명 / 이 카메라 거리"에서 실측한 값이다.
    # sharp_norm은 밝기로 정규화된 선명도라, 캘리브레이션 때보다 방이 어두워져도 기준이
    # 그대로 유효하다(metrics.normalized_sharpness 참고).
    cfg["occlusion_eye_sharp_norm_baseline"] = calib.eye_sharp_norm_baseline
    cfg["occlusion_mouth_sharp_norm_baseline"] = calib.mouth_sharp_norm_baseline
    cfg["occlusion_eye_bgr_baseline"] = calib.eye_bgr_baseline
    cfg["occlusion_mouth_bgr_baseline"] = calib.mouth_bgr_baseline
    # config.yaml의 고정값 대신, 여러 각도(원형 회전)에서 실측한 정상 범위 바로 아래로
    # 캘리브레이션된 임계값을 쓴다 - 고개를 숙였을 때 그림자로 비율이 떨어지는 것까지
    # 정상 범위 안에 포함되므로, 그림자를 가림으로 오판하지 않는다.
    cfg["occlusion_eye_dark_ratio"] = calib.eye_dark_ratio_threshold
    cfg["occlusion_mouth_dark_ratio"] = calib.mouth_dark_ratio_threshold
    return cfg
