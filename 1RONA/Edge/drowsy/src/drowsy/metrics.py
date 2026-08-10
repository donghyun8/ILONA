"""
================================================================================
[AI Eye Drowsiness Detection System - src/drowsy/metrics.py]
================================================================================

[설명]
MediaPipe에서 추출한 랜드마크 좌표를 이용해 눈 감김(EAR), 하품(MAR) 및 가림(Occlusion) 여부를 계산하는 유틸리티 파일입니다.

[주요 기능]
1. EAR(Eye Aspect Ratio), MAR(Mouth Aspect Ratio) 계산\n2. 눈, 입, 이마 주변 피부색 및 선명도 측정 (region_stats, region_color)\n3. 선글라스/마스크 등에 의한 가림(Occlusion) 감지 및 색상(Temporal Color Baseline) 변화 추적

[사용 방법 / 세팅 시 주의사항]
1. 가림 감지(occlusion) 로직에 활용되는 패딩 비율(`pad_ratio`)은 너무 좁히면 크롭이 찌그러질 수 있으므로 주의 깊게 수정해야 합니다.
================================================================================
"""
from __future__ import annotations

"""EAR / MAR / PERCLOS 계산."""

import time
from collections import deque

import numpy as np

from .landmarks import LEFT_EYE, LEFT_EYE_CONTOUR, MOUTH, RIGHT_EYE, RIGHT_EYE_CONTOUR


def _dist(p1: np.ndarray, p2: np.ndarray) -> float:
    return float(np.linalg.norm(p1 - p2))


def eye_aspect_ratio(points: np.ndarray, eye_idx: list[int]) -> float:
    p1, p2, p3, p4, p5, p6 = (points[i] for i in eye_idx)
    vertical = _dist(p2, p6) + _dist(p3, p5)
    horizontal = 2.0 * _dist(p1, p4)
    if horizontal == 0:
        return 0.0
    return vertical / horizontal


def mean_ear(points: np.ndarray) -> float:
    return (eye_aspect_ratio(points, RIGHT_EYE) + eye_aspect_ratio(points, LEFT_EYE)) / 2.0


def mouth_aspect_ratio(points: np.ndarray) -> float:
    top, bottom = points[MOUTH["top"]], points[MOUTH["bottom"]]
    left, right = points[MOUTH["left"]], points[MOUTH["right"]]
    horizontal = _dist(left, right)
    if horizontal == 0:
        return 0.0
    return _dist(top, bottom) / horizontal


def eyebrow_furrow_ratio(points: np.ndarray) -> float:
    """미간이 찌푸려지거나(furrowing) 이마 근육이 쳐지는 걸 측정하기 위해
    좌우 양쪽 안쪽 눈썹 사이의 거리를 양 눈 바깥쪽 폭으로 나눈 비율을 구한다.
    피로할 때 이 비율이 좁아지는(찌푸림) 경향이 있다.
    """
    inner_brow_dist = _dist(points[107], points[336])
    eye_width = _dist(points[33], points[263])
    if eye_width == 0:
        return 0.0
    return inner_brow_dist / eye_width


# 이마(중앙), 입(양쪽 입꼬리 포함 넓은 영역) 가림 감지에 쓰는 랜드마크 인덱스
FOREHEAD_IDX = [10, 108, 337, 151]
MOUTH_REGION_IDX = [61, 291, 13, 14, 78, 308]
# 눈/입 가림 판정의 "피부 밝기 기준값"을 이마 하나에만 의존하면, 앞머리(뱅)가 이마를
# 가리는 사람은 그 값이 머리카락 색이 되어 기준 자체가 틀어진다 (실측: 이마가 머리카락에
# 가려지면 forehead_mean이 실제보다 어둡게 나와, 선글라스로 눈이 가려져도 "이마보다 안
# 어둡다"고 판단해 미탐이 남). 양쪽 볼(눈꼬리~입꼬리~턱선 사이 측면 피부)을 추가 기준점으로
# 같이 재서, 세 값의 중앙값을 쓴다 - 한쪽이 머리카락/그림자로 오염돼도 나머지 두 곳이
# 정상 피부색이면 중앙값이 자동으로 그쪽을 따라간다("다수결"의 연속값 버전).
LEFT_CHEEK_IDX = [263, 291, 454]   # 왼쪽 눈꼬리, 왼쪽 입꼬리, 왼쪽 턱선(귀 쪽) 사이 볼
RIGHT_CHEEK_IDX = [33, 61, 234]    # 오른쪽 눈꼬리, 오른쪽 입꼬리, 오른쪽 턱선(귀 쪽) 사이 볼


def _bbox(points: np.ndarray, idx_list: list[int], pad_ratio: float, min_pad_px: float = 12.0) -> tuple[int, int, int, int]:
    """랜드마크 바운딩박스에 비율 패딩을 더한다.

    pad_ratio는 원본 박스 크기(w, h)에 비례하므로, 입을 다물거나 눈을 감아 원본 높이가
    몇 픽셀 안 되면 비율 패딩도 같이 쪼그라들어 크롭 높이가 3픽셀 미만으로 찌그러질 수 있다
    (실측: 입을 다물면(MAR≈0) 크롭이 찌그러져 _sharpness가 강제로 0을 반환 -> 마스크를
    안 썼는데도 "선명도 급락"으로 오판되던 버그). 그래서 비율 패딩과 별개로 최소 절대
    픽셀 패딩(min_pad_px)을 보장한다.
    """
    pts = points[idx_list]
    x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
    x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
    w, h = x1 - x0, y1 - y0
    pad_x = max(w * pad_ratio, min_pad_px)
    pad_y = max(h * pad_ratio, min_pad_px)
    x0 -= pad_x
    x1 += pad_x
    y0 -= pad_y
    y1 += pad_y
    return int(max(x0, 0)), int(max(y0, 0)), int(x1), int(y1)


def _sharpness(gray: np.ndarray) -> float:
    """라플라시안(2차 미분) 분산으로 선명도를 잰다 - 표준적인 블러 감지 지표.

    실제 눈/입은 초점이 맞아 있고 속눈썹/입술 굴곡 같은 미세한 결이 있어 값이 높다.
    반면 손이든 선글라스든 뭔가로 가리면 카메라에 훨씬 가까워지거나(초점 밖으로 나가
    흐려짐) 표면이 매끈해서 이 값이 뚝 떨어진다 - 가리는 물체의 색이나 재질과 무관하게
    통하는 신호라 "무엇으로 가리든" 일반화가 잘 된다.
    """
    if gray.shape[0] < 3 or gray.shape[1] < 3:
        return 0.0
    lap = (-4 * gray[1:-1, 1:-1] + gray[:-2, 1:-1] + gray[2:, 1:-1]
           + gray[1:-1, :-2] + gray[1:-1, 2:])
    return float(lap.var())


def region_stats(frame_bgr: np.ndarray, points: np.ndarray, idx_list: list[int],
                  pad_ratio: float = 0.2) -> tuple[float, float, float]:
    """랜드마크들의 바운딩박스(패딩 포함)를 잘라 (밝기평균, 밝기표준편차, 선명도)를 구한다."""
    h, w = frame_bgr.shape[:2]
    x0, y0, x1, y1 = _bbox(points, idx_list, pad_ratio)
    x1, y1 = min(x1, w), min(y1, h)
    if x1 <= x0 or y1 <= y0:
        return 0.0, 0.0, 0.0
    crop = frame_bgr[y0:y1, x0:x1].astype(np.float32)
    gray = crop[..., 0] * 0.114 + crop[..., 1] * 0.587 + crop[..., 2] * 0.299  # BGR -> 밝기
    return float(gray.mean()), float(gray.std()), _sharpness(gray)


def region_color(frame_bgr: np.ndarray, points: np.ndarray, idx_list: list[int],
                  pad_ratio: float = 0.2) -> tuple[float, float, float]:
    """랜드마크들의 바운딩박스(패딩 포함)를 잘라 평균 (B, G, R) 색상을 구한다."""
    h, w = frame_bgr.shape[:2]
    x0, y0, x1, y1 = _bbox(points, idx_list, pad_ratio)
    x1, y1 = min(x1, w), min(y1, h)
    if x1 <= x0 or y1 <= y0:
        return 0.0, 0.0, 0.0
    crop = frame_bgr[y0:y1, x0:x1]
    b = float(crop[..., 0].mean())
    g = float(crop[..., 1].mean())
    r = float(crop[..., 2].mean())
    return b, g, r


SKIN_REGIONS = ((FOREHEAD_IDX, 0.4), (LEFT_CHEEK_IDX, 0.15), (RIGHT_CHEEK_IDX, 0.15))


def skin_reference_color(frame_bgr: np.ndarray, points: np.ndarray) -> tuple[float, float, float]:
    """skin_reference_mean과 똑같은 3곳(이마/양쪽 볼)에서 채널별 중앙값 BGR을 구한다.

    밝기(skin_reference_mean)만으로는 "그림자로 어두워진 피부"와 "원래 다른 색인 물체"를
    구분할 수 없어서, 색조 비교(_chromaticity)를 위한 기준 색이 따로 필요하다.
    """
    colors = []
    for idx_list, pad in SKIN_REGIONS:
        b, g, r = region_color(frame_bgr, points, idx_list, pad_ratio=pad)
        if b > 0 or g > 0 or r > 0:
            colors.append((b, g, r))
    if not colors:
        return (0.0, 0.0, 0.0)
    return (float(np.median([c[0] for c in colors])),
            float(np.median([c[1] for c in colors])),
            float(np.median([c[2] for c in colors])))


def _chromaticity(bgr) -> np.ndarray:
    """BGR을 세 채널 합으로 나눈 색도(chromaticity) 벡터.

    그림자는 세 채널을 거의 같은 비율로 낮추는 "곱셈" 변화라 여기서 상쇄된다. 반대로 마스크
    천처럼 색 자체가 다른 물체가 덮이면 채널 비율이 바뀌므로 이 벡터가 움직인다. 원본 BGR
    유클리드 거리는 이 둘을 구분하지 못해서(고개를 숙여 입 주변이 어두워지기만 해도 거리가
    커짐) 가림 판정 기준으로는 쓸 수 없다.
    """
    v = np.asarray(bgr, dtype=np.float64)
    total = float(v.sum())
    if total <= 1e-6:
        return np.zeros(3)
    return v / total


def chroma_distance(bgr_a, bgr_b) -> float:
    """두 색의 색도 거리 (0 ~ 약 1.4). 밝기 차이는 무시하고 색조 차이만 잰다."""
    return float(np.linalg.norm(_chromaticity(bgr_a) - _chromaticity(bgr_b)))


def normalized_sharpness(sharp: float, mean_luma: float, floor_luma: float = 0.0) -> float:
    """라플라시안 분산을 밝기 제곱으로 나눠 "조명 밝기에 불변인 선명도"로 바꾼다.

    크롭 전체 픽셀값이 k배 어두워지면 라플라시안도 k배, 그 분산은 k^2배가 된다. 그래서
    고개를 숙여 입 주변이 그림자에 들어가기만 해도 원시 선명도가 뚝 떨어져 "마스크를 썼다"고
    오판했다. mean^2으로 나누면 그 곱셈 성분이 정확히 상쇄되고, 실제로 질감이 사라졌을
    때(매끈한 천/손으로 덮임)만 값이 떨어진다. 1000배는 그냥 읽기 좋은 자릿수로 만들려는 것.

    floor_luma는 분모의 하한이다. 이 보정은 "원래 영역이 k배 어두워졌다"는 가정 위에서만
    성립하는데, 선글라스처럼 아주 어두운 물체가 영역을 통째로 대체하면 그 가정이 깨진다
    (실측: 선글라스 렌즈+테가 들어간 눈 크롭은 원시 선명도가 맨눈과 비슷한데 밝기만 낮아서,
    나눠주면 값이 오히려 6배로 부풀어 "아주 선명함"으로 읽혔다). 그림자가 만들 수 있는
    현실적인 어두움까지만 보정하고 그 아래로는 분모를 고정해 이 폭주를 막는다.
    """
    denom = max(float(mean_luma), float(floor_luma), 1.0)
    return float(sharp) / (denom ** 2) * 1000.0


def skin_reference_mean(frame_bgr: np.ndarray, points: np.ndarray) -> tuple[float, dict]:
    """눈/입 가림 판정에 쓸 "피부 밝기 기준값"을 이마+양쪽 볼 3곳의 중앙값으로 구한다.

    이마 한 곳만 보면 앞머리(뱅)가 이마를 덮는 사람은 그 값이 머리카락 색이 되어버려
    기준 자체가 틀어진다(가려짐 판정이 미탐/오탐 남). 세 곳 중 중앙값을 쓰면, 한 곳이
    머리카락/그림자로 오염돼도 나머지 두 곳이 정상 피부색인 이상 자동으로 그쪽을 따라간다.
    detect_occlusion과 calibration이 반드시 이 함수를 공유해서 써야 한다(캘리브레이션 때
    계산한 임계값과 실행 중 신호가 같은 기준으로 비교돼야 하므로).
    """
    forehead_mean, _, _ = region_stats(frame_bgr, points, FOREHEAD_IDX, pad_ratio=0.4)
    left_cheek_mean, _, _ = region_stats(frame_bgr, points, LEFT_CHEEK_IDX, pad_ratio=0.15)
    right_cheek_mean, _, _ = region_stats(frame_bgr, points, RIGHT_CHEEK_IDX, pad_ratio=0.15)

    candidates = [forehead_mean, left_cheek_mean, right_cheek_mean]
    valid = [v for v in candidates if v > 0]
    skin_mean = float(np.median(valid)) if valid else 0.0

    diag = {
        "forehead_mean": round(forehead_mean, 1),
        "left_cheek_mean": round(left_cheek_mean, 1),
        "right_cheek_mean": round(right_cheek_mean, 1),
        "skin_ref_mean": round(skin_mean, 1),
    }
    return skin_mean, diag


def is_point_in_box(point, box):
    x, y = point
    x1, y1, x2, y2 = box
    return x1 <= x <= x2 and y1 <= y <= y2


def check_hand_overlap(
    hand_points: np.ndarray | None,
    face_points: np.ndarray,
    region_idx: list[int],
    pad_ratio: float = 0.5,
) -> bool:
    """통합 런타임의 비동기 손 랜드마크가 얼굴 영역을 가렸는지 확인한다."""
    if hand_points is None or len(hand_points) == 0:
        return False
    x0, y0, x1, y1 = _bbox(face_points, region_idx, pad_ratio)
    return any(x0 <= point[0] <= x1 and y0 <= point[1] <= y1 for point in hand_points)


# 가림 판정에 쓰는 눈/입 영역 정의. 캘리브레이션과 실행 중 판정이 반드시 같은 크롭을 봐야
# 기준값과 신호가 같은 축 위에 놓인다 - 예전에는 두 곳이 서로 다른 랜드마크/패딩을 써서
# 캘리브레이션된 기준값이 사실상 무의미했다. 이제 양쪽 다 occlusion_signals()만 호출한다.
#
# 눈은 좌/우를 **따로** 잰다. 예전엔 양쪽 윤곽을 한 리스트로 합쳐 바운딩박스를 만들었는데,
# 그러면 박스가 오른쪽 눈꼬리부터 왼쪽 눈꼬리까지 이어져서 콧대와 양 관자놀이까지 포함하는
# "얼굴 가로 띠"가 된다(실측: 맨눈일 때 눈/피부 밝기비가 1.01 - 사실상 피부만 재고 있었다).
# 게다가 고개를 좌우로 돌리면 먼 쪽 눈이 접히면서 이 띠의 구성이 통째로 바뀌어, 각도에 따라
# 신호가 출렁였다. 이제 각 눈을 따로 재고 "카메라를 더 정면으로 향한 쪽"만 쓴다.
OCCLUSION_RIGHT_EYE_IDX = RIGHT_EYE_CONTOUR
OCCLUSION_LEFT_EYE_IDX = LEFT_EYE_CONTOUR
OCCLUSION_EYE_PAD = 0.15
OCCLUSION_MOUTH_PAD = 0.25
# 밝기 비율이 캘리브레이션 임계값의 이 배율보다 더 내려가면 "그림자로는 설명 안 되는
# 어두움"으로 본다 (detect_occlusion 참고).
DARK_SEVERE_FACTOR = 0.6
# 선명도 정규화에서 분모(영역 밝기)의 하한 = 주변 피부 밝기 * 이 비율.
# 그림자가 현실적으로 만들 수 있는 어두움까지만 보정한다 (normalized_sharpness 참고).
SHARP_NORM_FLOOR_RATIO = 0.35


def _landmark_width(points: np.ndarray, idx_list: list[int]) -> float:
    """랜드마크들의 가로 폭. 어느 눈이 카메라를 더 정면으로 향하는지 고르는 데 쓴다.

    고개를 돌리면 먼 쪽 눈은 원근으로 가로가 눌려 좁아지고, 가까운 쪽은 그대로다. 세로는
    눈을 감으면 양쪽이 같이 줄어들어 구분에 도움이 안 되므로 가로만 본다.
    """
    pts = points[idx_list]
    return float(pts[:, 0].max() - pts[:, 0].min())


def _region_signals(frame_bgr: np.ndarray, points: np.ndarray, idx_list: list[int],
                    pad_ratio: float, skin_mean: float, sharp_floor: float) -> dict:
    """한 영역(눈 한쪽 / 입)의 밝기·질감·색 신호를 조명 불변 형태로 뽑는다."""
    mean, std, sharp = region_stats(frame_bgr, points, idx_list, pad_ratio=pad_ratio)
    bgr = region_color(frame_bgr, points, idx_list, pad_ratio=pad_ratio)
    return {
        "mean": mean,
        "std": std,
        "sharp_raw": sharp,
        "sharp_norm": normalized_sharpness(sharp, mean, sharp_floor),
        "bgr": bgr,
        "skin_ratio": mean / skin_mean if skin_mean > 0 else 1.0,
    }


def occlusion_signals(frame_bgr: np.ndarray, points: np.ndarray) -> dict:
    """눈/입 가림 판정의 원시 신호를 한 번에 뽑는다 (캘리브레이션과 실행 중이 공유).

    반환하는 값 중 판정에 실제로 쓰이는 세 가지는 전부 "조명/거리에 불변"이 되도록 만든다:
      - *_skin_ratio  : 영역 밝기 / 주변 피부 밝기. 방 전체가 어두워지면 분자·분모가 같이
                        내려가므로 비율은 그대로다.
      - *_sharp_norm  : 밝기 제곱으로 정규화한 선명도 (normalized_sharpness 참고).
      - *_bgr         : 색도(chromaticity) 비교용 원본 색. 그림자에 강한 비교는
                        chroma_distance가 담당한다.

    눈은 좌/우를 따로 잰 뒤 가로 폭이 넓은 쪽(=카메라를 더 정면으로 향한 쪽)을 대표값으로
    쓴다. 고개를 돌렸을 때 접혀서 왜곡된 먼 쪽 눈을 신호에 섞지 않기 위함이다.
    """
    skin_mean, skin_diag = skin_reference_mean(frame_bgr, points)
    skin_bgr = skin_reference_color(frame_bgr, points)
    sharp_floor = skin_mean * SHARP_NORM_FLOOR_RATIO

    right = _region_signals(frame_bgr, points, OCCLUSION_RIGHT_EYE_IDX,
                            OCCLUSION_EYE_PAD, skin_mean, sharp_floor)
    left = _region_signals(frame_bgr, points, OCCLUSION_LEFT_EYE_IDX,
                           OCCLUSION_EYE_PAD, skin_mean, sharp_floor)
    right_width = _landmark_width(points, OCCLUSION_RIGHT_EYE_IDX)
    left_width = _landmark_width(points, OCCLUSION_LEFT_EYE_IDX)
    if right_width >= left_width:
        eye, eye_primary = right, "R"
    else:
        eye, eye_primary = left, "L"

    mouth = _region_signals(frame_bgr, points, MOUTH_REGION_IDX,
                            OCCLUSION_MOUTH_PAD, skin_mean, sharp_floor)

    return {
        "eye_mean": eye["mean"],
        "eye_std": eye["std"],
        "eye_sharp_raw": eye["sharp_raw"],
        "eye_sharp_norm": eye["sharp_norm"],
        "eye_bgr": eye["bgr"],
        "eye_skin_ratio": eye["skin_ratio"],
        "eye_primary": eye_primary,
        # 진단용: 어느 쪽을 골랐는지 / 다른 쪽은 어땠는지 확인할 수 있게 둘 다 남긴다.
        "right_eye_skin_ratio": right["skin_ratio"],
        "left_eye_skin_ratio": left["skin_ratio"],
        "mouth_mean": mouth["mean"],
        "mouth_std": mouth["std"],
        "mouth_sharp_raw": mouth["sharp_raw"],
        "mouth_sharp_norm": mouth["sharp_norm"],
        "mouth_bgr": mouth["bgr"],
        "mouth_skin_ratio": mouth["skin_ratio"],
        "skin_mean": skin_mean,
        "skin_bgr": skin_bgr,
        "skin_diag": skin_diag,
    }


def detect_occlusion(
    frame_bgr: np.ndarray,
    points: np.ndarray,
    cfg: dict,
    hand_points: np.ndarray | None = None,
    pitch: float = 0.0,
    yolo_objects: list | None = None,
) -> tuple[bool, bool, dict]:
    """선글라스(눈 가림), 마스크 등(입 가림)을 감지한다.

    판정에 쓰는 세 신호는 전부 "주변 피부 대비 상대값"이거나 "밝기 정규화 값"이다. 예전에는
    원본 BGR 거리 > 100, 라플라시안 분산 < 100 같은 고정 절대값을 썼는데, 둘 다 화면 전체
    밝기에 그대로 비례하는 양이라 조명이 조금만 달라져도 기준이 통째로 어긋났다. 특히 고개를
    숙이면 코/턱 그림자가 입 주변에 지면서 (1) 원본 색이 통째로 어두워져 색 거리가 커지고
    (2) 대비가 줄어 선명도가 떨어져서, 맨 얼굴인데도 두 조건이 동시에 만족돼 "마스크"로
    오판했다. 이제는:

      - 밝기: mouth_mean / skin_mean 비율로 본다. 그림자는 분자만 낮추므로 비율이 실제로
        떨어지긴 하지만, 그 "정상 범위"를 캘리브레이션의 원형 회전(고개를 숙인 구간 포함)에서
        직접 측정해 사람/조명별 임계값으로 쓴다(occlusion_mouth_dark_ratio).
      - 색: 채널 비율(색도)만 비교한다. 그림자는 세 채널을 같은 비율로 낮추므로 색도는
        거의 그대로고, 마스크 천처럼 색 자체가 다를 때만 움직인다.
      - 선명도: 밝기 제곱으로 나눠 정규화한 뒤 캘리브레이션 기준값과 비율로 비교한다.

    그리고 "어둡다" 하나만으로는 절대 가림으로 보지 않는다 - 그림자는 밝기만 바꾸는 현상이고,
    실제 가림은 밝기·색·질감 중 최소 둘을 함께 바꾸기 때문이다.
    """
    sig = occlusion_signals(frame_bgr, points)
    yolo_objects = yolo_objects or []
    hand_eyes = check_hand_overlap(
        hand_points,
        points,
        OCCLUSION_RIGHT_EYE_IDX + OCCLUSION_LEFT_EYE_IDX,
        pad_ratio=0.2,
    )
    hand_mouth = check_hand_overlap(
        hand_points, points, MOUTH_REGION_IDX, pad_ratio=0.5
    )

    # --- 1. 임계값 결정 (캘리브레이션 값이 있으면 그걸, 없으면 config 폴백) ---
    mouth_dark_thresh = float(cfg.get("occlusion_mouth_dark_ratio", 0.45))
    mouth_chroma_thresh = float(cfg.get("occlusion_mouth_chroma_dist", 0.055))
    mouth_sharp_baseline = cfg.get("occlusion_mouth_sharp_norm_baseline")
    if mouth_sharp_baseline:
        mouth_sharp_thresh = float(mouth_sharp_baseline) * float(cfg.get("occlusion_mouth_sharp_ratio", 0.2))
    else:
        mouth_sharp_thresh = float(cfg.get("occlusion_mouth_sharp_norm_min", 0.35))

    eye_dark_thresh = float(cfg.get("occlusion_eye_dark_ratio", 0.55))
    eye_sharp_baseline = cfg.get("occlusion_eye_sharp_norm_baseline")
    if eye_sharp_baseline:
        eye_sharp_thresh = float(eye_sharp_baseline) * float(cfg.get("occlusion_eye_sharp_ratio", 0.35))
    else:
        eye_sharp_thresh = float(cfg.get("occlusion_eye_sharp_norm_min", 0.6))

    # --- 2. 입 가림 판정 ---
    # 색도는 "이 사람의 맨입 색"과 비교해야 의미가 있다(입술은 원래 볼보다 붉어서 피부색과
    # 비교하면 맨얼굴에서도 거리가 크게 나온다). 그래서 캘리브레이션 기준색이 없으면 색
    # 조건은 아예 쓰지 않고 밝기+질감 조건만으로 판단한다.
    mouth_ref_bgr = cfg.get("occlusion_mouth_bgr_baseline")
    mouth_chroma_dist = chroma_distance(sig["mouth_bgr"], mouth_ref_bgr) if mouth_ref_bgr else 0.0
    mouth_color_changed = bool(mouth_ref_bgr) and mouth_chroma_dist > mouth_chroma_thresh
    mouth_sharp_drop = sig["mouth_sharp_norm"] < mouth_sharp_thresh
    mouth_dark = sig["mouth_skin_ratio"] < mouth_dark_thresh
    # "어둡다"는 단독으로는 가림 근거가 못 된다. 정규화 선명도/색도와 달리 밝기 비율만은
    # 그림자에 실제로 반응하고(합성 검증: 그림자 0 -> 0.8을 주면 비율이 1.02 -> 0.48까지
    # 떨어지는데 정규화 선명도는 14.5 -> 15.4로 사실상 불변), 주행 중 조명은 캘리브레이션
    # 때보다 얼마든지 더 나쁠 수 있어 임계값을 넘길 수 있다. 대신 캘리브레이션이 관찰한
    # 정상 범위보다 한참(기본 40%) 더 아래로 내려가면 그건 그림자가 아니라 물체로 본다.
    mouth_dark_severe = sig["mouth_skin_ratio"] < mouth_dark_thresh * DARK_SEVERE_FACTOR

    # 하품하면 입 안이 어두워지고 질감도 사라져 마스크로 오인되므로, 크게 벌린 상태는 제외한다.
    mar = mouth_aspect_ratio(points)
    mouth_wide_open = mar >= float(cfg.get("occlusion_mouth_mar_max", 0.3))
    is_mouth_occluded = hand_mouth or ((not mouth_wide_open) and (
        mouth_sharp_drop or mouth_color_changed or mouth_dark_severe))

    # --- 3. 눈 가림 판정 ---
    # 선글라스에는 "어두움" 하나면 충분하다. 원래 config.yaml이 선명도 하락을 AND로 같이
    # 요구했던 건, 그때 어두움 임계값이 고정값(0.55)이라 믿을 수 없었기 때문이다. 지금은
    # 캘리브레이션이 고개를 한 바퀴 돌리는 동안 실측한 "맨눈이 낼 수 있는 가장 어두운 값"
    # 아래로 임계값을 잡으므로, 이걸 넘었다는 것 자체가 이미 강한 증거다.
    #
    # 반대로 선명도를 AND로 요구하면 선글라스를 놓친다: 렌즈 반사와 두꺼운 테가 크롭에
    # 들어가서 원시 선명도가 맨눈만큼 높게 나오기 때문이다(실측: 맨눈 566 vs 선글라스 484).
    # 즉 선명도는 "테 없는 매끈한 가림"에만 통하는 신호라 단독 조건으로 남겨두면 일반
    # 안경까지 걸리고, AND로 묶으면 정작 선글라스를 놓친다. 그래서 어두움을 주 조건으로
    # 쓰고, 선명도+색 변화가 동시에 만족될 때만 보조 경로로 인정한다(밝은 색 렌즈 대응).
    eye_ref_bgr = cfg.get("occlusion_eye_bgr_baseline")
    eye_chroma_dist = chroma_distance(sig["eye_bgr"], eye_ref_bgr) if eye_ref_bgr else 0.0
    eye_color_changed = bool(eye_ref_bgr) and eye_chroma_dist > float(cfg.get("occlusion_eye_chroma_dist", 0.06))
    eye_dark = sig["eye_skin_ratio"] < eye_dark_thresh
    eye_sharp_drop = sig["eye_sharp_norm"] < eye_sharp_thresh
    is_eye_occluded = hand_eyes or eye_dark or (eye_sharp_drop and eye_color_changed)

    # --- 4. YOLO 보조 판정 ---
    left_eye_pt = (int(points[159][0]), int(points[159][1]))
    mouth_pt = (int(points[13][0]), int(points[13][1]))
    yolo_has_mask = False
    yolo_has_sunglasses = False
    yolo_has_glasses = False
    for obj_name, box in yolo_objects:
        if obj_name == 'mask' and is_point_in_box(mouth_pt, box): yolo_has_mask = True
        if obj_name == 'sunglasses' and is_point_in_box(left_eye_pt, box): yolo_has_sunglasses = True
        if obj_name == 'glasses' and is_point_in_box(left_eye_pt, box): yolo_has_glasses = True

    diag = {
        # 기준값
        **sig["skin_diag"],
        "eye_dark_ratio_threshold": round(eye_dark_thresh, 3),
        "mouth_dark_ratio_threshold": round(mouth_dark_thresh, 3),
        # 눈 (좌/우 중 카메라를 더 정면으로 향한 쪽을 골라 판정에 쓴다)
        "eye_primary": sig["eye_primary"],
        "right_eye_skin_ratio": round(sig["right_eye_skin_ratio"], 3),
        "left_eye_skin_ratio": round(sig["left_eye_skin_ratio"], 3),
        "eye_mean": round(sig["eye_mean"], 1),
        "eye_std": round(sig["eye_std"], 1),
        "eye_skin_ratio": round(sig["eye_skin_ratio"], 3),
        "eye_sharp": round(sig["eye_sharp_norm"], 2),
        "eye_sharp_threshold": round(eye_sharp_thresh, 2),
        "eye_sharp_raw": round(sig["eye_sharp_raw"], 1),
        "eye_color_dist": round(eye_chroma_dist, 4),
        "eye_dark": bool(eye_dark),
        "eye_sharp_drop": bool(eye_sharp_drop),
        "eye_color_changed": bool(eye_color_changed),
        "eye_clarity": round(sig["eye_sharp_raw"], 1),
        "hand_eyes": bool(hand_eyes),
        # 입
        "mouth_mean": round(sig["mouth_mean"], 1),
        "mouth_std": round(sig["mouth_std"], 1),
        "mouth_skin_ratio": round(sig["mouth_skin_ratio"], 3),
        "mouth_sharp": round(sig["mouth_sharp_norm"], 2),
        "mouth_sharp_threshold": round(mouth_sharp_thresh, 2),
        "mouth_sharp_raw": round(sig["mouth_sharp_raw"], 1),
        "mouth_color_dist": round(mouth_chroma_dist, 4),
        "mouth_color_threshold": round(mouth_chroma_thresh, 4),
        "mouth_dark": bool(mouth_dark),
        "mouth_dark_severe": bool(mouth_dark_severe),
        "mouth_sharp_drop": bool(mouth_sharp_drop),
        "mouth_color_changed": bool(mouth_color_changed),
        "mouth_wide_open": bool(mouth_wide_open),
        "mouth_clarity": round(sig["mouth_sharp_raw"], 1),
        "mouth_color_distance": round(mouth_chroma_dist, 4),
        "hand_mouth": bool(hand_mouth),
        "mar": round(mar, 3),
        "pitch": round(float(pitch), 1),
        "calibrated": bool(mouth_sharp_baseline and mouth_ref_bgr),
        # YOLO
        "yolo_mask": bool(yolo_has_mask),
        "yolo_sunglasses": bool(yolo_has_sunglasses),
        "yolo_glasses": bool(yolo_has_glasses),
    }

    diag["mouth_status"] = "Occluded (Mask)" if (is_mouth_occluded and yolo_has_mask) else "Occluded (Hand/Other)" if is_mouth_occluded else "Visible"
    diag["eye_status"] = "Occluded (Sunglasses)" if (is_eye_occluded and (yolo_has_sunglasses or not yolo_has_glasses)) else "Occluded (Unknown)" if is_eye_occluded else "Visible (Glasses)" if yolo_has_glasses else "Visible"

    return is_eye_occluded, is_mouth_occluded, diag


def head_pose_angles(transform: np.ndarray) -> tuple[float, float, float]:
    """FaceLandmarker의 4x4 얼굴 변환행렬에서 (pitch, yaw, roll)을 도(degree)로 뽑는다.

    MediaPipe 얼굴 좌표계는 X=오른쪽, Y=위, Z=카메라 쪽(얼굴 정면 방향)이라, 회전 3x3을
    X-Y-Z 오일러각으로 분해하면 X축 회전=pitch(끄덕임), Y축 회전=yaw(좌우 돌림),
    Z축 회전=roll(갸우뚱)이 된다. 부호는 실제 웹캠으로 고개를 움직여 확인 후 필요하면
    rule_based.py 쪽 임계값 부호만 뒤집으면 된다(여기 수식 자체는 표준 분해라 안 바꿔도 됨).
    """
    r = transform[:3, :3]
    sy = float(np.sqrt(r[0, 0] ** 2 + r[1, 0] ** 2))
    if sy > 1e-6:
        pitch = np.arctan2(r[2, 1], r[2, 2])
        yaw = np.arctan2(-r[2, 0], sy)
        roll = np.arctan2(r[1, 0], r[0, 0])
    else:
        pitch = np.arctan2(-r[1, 2], r[1, 1])
        yaw = np.arctan2(-r[2, 0], sy)
        roll = 0.0
    return float(np.degrees(pitch)), float(np.degrees(yaw)), float(np.degrees(roll))


class PerclosTracker:
    """최근 window_seconds 동안 어떤 bool 이벤트가 참이었던 비율을 추적.

    이름은 PERCLOS(눈감음 비율)에서 왔지만, "최근 N초 내 고개 끄덕임 빈도"처럼
    임의의 시간창 이벤트-비율 계산에 재사용한다.
    """

    def __init__(self, window_seconds: float = 60.0):
        self.window_seconds = window_seconds
        self._events: deque[tuple[float, bool]] = deque()

    def update(self, event: bool, now: float | None = None) -> float:
        now = now if now is not None else time.time()
        self._events.append((now, event))
        cutoff = now - self.window_seconds
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()
        if not self._events:
            return 0.0
        true_count = sum(1 for _, c in self._events if c)
        return true_count / len(self._events)

    def clear(self) -> None:
        self._events.clear()


class RatioHysteresisGate:
    """최근 N초 중 True였던 "비율"로 on/off를 결정하되, 켜는 기준과 끄는 기준을 다르게 둔다.

    선글라스/마스크는 한 번 쓰면 계속 쓰고 있는 상태지, 0.5초마다 벗었다 썼다 하는 게 아니다.
    그런데 원시 판정은 고개 각도/렌즈 반사/자동노출 때문에 순간적으로 뚝뚝 끊긴다. 여기서
    켜짐과 꺼짐 임계값이 같으면(예전: 둘 다 50%) 그 경계에서 상태가 덜덜 떨린다 - 원시
    신호가 55%와 45%를 오가기만 해도 최종 판정이 뒤집힌다.

    그래서 켤 때는 충분한 증거(enter_ratio)를 요구하고, 한 번 켜진 뒤에는 확실히 사라졌을
    때(exit_ratio 미만)만 끈다. 사이 구간에서는 직전 상태를 유지한다.
    """

    def __init__(self, window_seconds: float = 1.0, enter_ratio: float = 0.5,
                 exit_ratio: float = 0.2):
        self._tracker = PerclosTracker(window_seconds=window_seconds)
        self.enter_ratio = enter_ratio
        self.exit_ratio = exit_ratio
        self._state = False

    def update(self, event: bool, now: float | None = None) -> tuple[bool, float]:
        """(확정 상태, 최근 창의 True 비율)을 반환한다."""
        ratio = self._tracker.update(event, now=now)
        if self._state:
            if ratio < self.exit_ratio:
                self._state = False
        elif ratio >= self.enter_ratio:
            self._state = True
        return self._state, ratio

    @property
    def state(self) -> bool:
        return self._state

    def clear(self) -> None:
        self._tracker.clear()
        self._state = False


class EventCounter:
    """최근 window_seconds 동안 발생한 이산적인 이벤트의 "횟수"를 센다.

    PerclosTracker는 비율(예: 최근 1분의 40%가 눈감음)을 구하지만, "최근 1분 내
    고개를 3번 이상 떨궜다"처럼 반복 횟수 자체가 중요한 경우에는 비율이 아니라
    타임스탬프 개수를 세야 한다.
    """

    def __init__(self, window_seconds: float = 60.0):
        self.window_seconds = window_seconds
        self._timestamps: deque[float] = deque()

    def add_event(self, now: float | None = None) -> int:
        now = now if now is not None else time.time()
        self._timestamps.append(now)
        return self.count(now)

    def count(self, now: float | None = None) -> int:
        now = now if now is not None else time.time()
        cutoff = now - self.window_seconds
        while self._timestamps and self._timestamps[0] < cutoff:
            self._timestamps.popleft()
        return len(self._timestamps)

    def clear(self) -> None:
        self._timestamps.clear()


class SustainedStateTracker:
    """bool 상태가 "실제로 몇 초째 연속으로 참인가"를 프레임 수가 아니라 타임스탬프로 추적.

    프레임 카운터(예: 15프레임 연속)는 실제 fps에 따라 의미하는 시간이 들쭉날쭉해서,
    정상 깜빡임(0.15~0.25초)과 microsleep(통상 0.5초 이상) 같은 실제 시간 기준 구분을
    할 수 없다. 이 클래스는 상태가 True로 바뀐 시각을 기록해두고 그 이후 경과 시간을 잰다.
    """

    def __init__(self):
        self._started_at: float | None = None

    def update(self, active: bool, now: float | None = None) -> float:
        """active를 반영하고, 현재까지 연속으로 active였던 시간(초)을 반환한다."""
        now = now if now is not None else time.time()
        if not active:
            self._started_at = None
            return 0.0
        if self._started_at is None:
            self._started_at = now
            return 0.0
        return now - self._started_at


class FlickerTolerantSustainedTracker:
    """SustainedStateTracker와 같지만, active가 아주 짧게(grace_sec 이하) 끊겨도
    지속시간 스트릭을 리셋하지 않는다.

    가림(occlusion) 원시 판정처럼 임계값 바로 근처를 오가는 신호는 한 프레임만 반대로
    튀어도 SustainedStateTracker가 즉시 0으로 리셋해버려서, occlusion_min_duration_sec
    같은 디바운스가 사실상 무력화된다(실측: 눈 밝기 비율이 0.587로 임계값 0.55를 3%p
    차이로 살짝 넘긴 프레임 한 번 때문에, 계속 선글라스를 쓰고 있는데도 가림 판정이
    통째로 리셋되고 다시 처음부터 쌓아야 했음). grace_sec 이내의 순간적인 끊김은
    "노이즈"로 보고 무시하되, 그보다 길게 꺼지면(=실제로 벗었으면) 정상적으로 리셋한다.

    반환하는 지속시간은 "실제로 active였던 시간"만 센다. 끊겨 있던 grace 구간은 스트릭을
    유지시켜줄 뿐 지속시간에는 포함하지 않는다 - 안 그러면 잠깐 꺼져 있던 시간까지 쌓인
    것으로 계산돼서, 예를 들어 2.0초짜리 동작이 grace 0.5초를 더해 2.5초로 보고된다.
    """

    def __init__(self, grace_sec: float = 0.3):
        self.grace_sec = grace_sec
        self._started_at: float | None = None
        self._last_active_at: float | None = None
        self._gap_started_at: float | None = None   # 지금 grace 공백 중이면 그 시작 시각

    def update(self, active: bool, now: float | None = None) -> float:
        now = now if now is not None else time.time()
        if active:
            if self._started_at is None:
                self._started_at = now
            elif self._gap_started_at is not None:
                # 끊겨 있던 만큼 시작점을 뒤로 밀어 지속시간에서 공백을 빼준다.
                self._started_at += now - self._gap_started_at
            self._gap_started_at = None
            self._last_active_at = now
            return now - self._started_at
        if self._last_active_at is not None and (now - self._last_active_at) <= self.grace_sec:
            # 짧은 끊김 - 스트릭은 유지하되 지속시간은 마지막 active 시점에서 멈춰 있는다.
            if self._gap_started_at is None:
                self._gap_started_at = self._last_active_at
            return self._last_active_at - self._started_at
        self._started_at = None
        self._last_active_at = None
        self._gap_started_at = None
        return 0.0


class EmaTracker:
    """지수 이동 평균(EMA)을 사용하여 상태 비율을 부드럽게 추적한다.
    슬라이딩 윈도우의 급격한 값 변동(Drastic Drop)을 방지한다.
    """
    def __init__(self, time_constant_sec: float = 60.0):
        self.time_constant_sec = max(time_constant_sec, 1e-3)
        self._last_time: float | None = None
        self._ema = 0.0

    def update(self, active: bool, now: float | None = None) -> float:
        now = now if now is not None else time.time()
        val = 1.0 if active else 0.0
        
        if self._last_time is None:
            self._ema = val
            self._last_time = now
            return self._ema
            
        dt = now - self._last_time
        self._last_time = now
        
        if dt > 0:
            import math
            # alpha = 1 - e^(-dt / time_constant)
            alpha = 1.0 - math.exp(-dt / self.time_constant_sec)
            self._ema = alpha * val + (1.0 - alpha) * self._ema
            
        return self._ema

    def clear(self) -> None:
        self._ema = 0.0
        self._last_time = None


class TimeSeriesForecaster:
    """Holt's Linear Trend (이중 지수 이동 평균, Double EMA) 기반 예측기.

    단순 선형 회귀는 데이터가 짧은 구간에서 살짝만 튀어도 기울기가 하늘로 치솟거나(Spike) 
    음수로 떨어지는 문제가 있다. EMA를 사용하면 최근 변화의 추세를 잡으면서도 곡선을
    부드럽게 만들어 수치가 급등락하는 현상을 막아준다.
    """
    def __init__(self, history_seconds: float = 60.0):
        self._history: deque[tuple[float, float]] = deque()
        self.history_seconds = history_seconds
        # Holt's parameters
        self.alpha = 0.3  # 데이터 평활화 계수 (클수록 최근 값에 민감)
        self.beta = 0.1   # 추세(기울기) 평활화 계수
        
        self.level = 0.0
        self.trend = 0.0

    def add_point(self, value: float, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        self._history.append((now, value))
        while self._history and now - self._history[0][0] > self.history_seconds:
            self._history.popleft()
            
        if len(self._history) == 1:
            self.level = value
            self.trend = 0.0
        else:
            prev_level = self.level
            self.level = self.alpha * value + (1 - self.alpha) * (prev_level + self.trend)
            self.trend = self.beta * (self.level - prev_level) + (1 - self.beta) * self.trend

    def forecast(self, future_seconds: float, now: float | None = None) -> float:
        if not self._history:
            return 0.0
        # level + trend * steps (여기는 프레임 기준이 아니라 대략적인 추세 연장)
        # trend는 프레임당 변화량이므로 초 단위 horizon에 맞게 대략 곱해준다 (가정: 30fps)
        forecast_val = self.level + (self.trend * 30.0 * future_seconds)
        return float(max(0.0, forecast_val))
