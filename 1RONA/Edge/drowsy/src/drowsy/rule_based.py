"""
================================================================================
[AI Eye Drowsiness Detection System - src/drowsy/rule_based.py]
================================================================================

[설명]
순수 랜드마크 기반(EAR, MAR, Head Pose 등)으로 졸음 여부를 판별하는 핵심 로직 파일입니다.

[주요 기능]
1. EMA(지수 이동 평균) 기반의 Drowsy Ratio(피로도) 누적 계산\n2. Hysteresis(진입/해제 임계값 분리) 및 Cooldown(최소 유지 시간) 로직 적용\n3. 눈 가림/입 가림 시 랜드마크 신뢰도를 낮추는 기능 포함

[사용 방법 / 세팅 시 주의사항]
1. 피로도 증가/감소 속도는 `config.yaml`의 `escalation_levelX_up_ratio` 등으로 조절합니다.\n2. `detector.update()` 가 매 프레임마다 호출되어 상태를 갱신합니다.
================================================================================
"""
from __future__ import annotations

"""1단계: EAR/MAR/PERCLOS + 머리자세 기반 졸음 판정.

핵심 원칙: "한 프레임"이 아니라 "지속/반복"된 증거만 졸음으로 인정한다.
- 눈감음/하품: 프레임 카운트가 아니라 실제 경과 시간(초)으로 판단 (정상 깜빡임 0.15~0.25초
  vs microsleep 통상 0.5초 이상을 구분하기 위함).
- 사람은 가끔 0.5~1초짜리 "느린 깜빡임"을 자연스럽게도 한다. 그래서 눈감음은 2단계로 본다:
  아주 길게(예: 1.5초+) 감으면 그 자체로 바로 경고하고, 그보다 짧은 "느린 깜빡임"은 반복
  횟수가 쌓일 때만(예: 1분에 3번+) 경고한다 - 고개 끄덕임과 완전히 같은 논리.
- 머리를 크게 숙이거나(pitch) 좌우로 돌리면(yaw) EAR 자체가 왜곡되므로(눈을 떠도 낮게
  나옴) 그 구간의 EAR은 눈감음 판정에 아예 반영하지 않는다. (실측: 정면 기준을 벗어나
  좌우로 크게 돌아간 상태가 몇 초 이어지는 동안 EAR이 0.08~0.2 사이에서 계속 흔들렸는데,
  실제로 눈을 감은 게 아니라 옆모습이라 랜드마크가 왜곡된 것이었다.)
- 반복 횟수(느린 깜빡임/고개 끄덕임/PERCLOS)는 최근 1분 창을 보기 때문에, 테스트 중 몇 번
  몰아서 트리거하면 실제로는 다시 멀쩡한데도 최대 1분 가까이 계속 경고가 남아있을 수 있다.
  그래서 눈도 뜨고 있고 고개도 숙이지 않은 "확실히 멀쩡한" 상태가 recovery_alert_sec 이상
  이어지면 이 신호들을 그 자리에서 지운다 (지금 당장 괜찮으면 과거 기록은 잊는다).
- 위와는 별개로, "최근 몇 분 중 졸음 상태였던 시간의 비율"을 보는 에스컬레이션 레이어를
  하나 더 둔다. 판정 횟수(몇 번 졸았는가)가 아니라 시간 비율(%)로 보는 이유는, 예를 들어
  "졸다가 금방 회복"을 5번 반복한 경우와 "한 번 졸았지만 오래 지속"된 경우를 횟수만으로는
  구분할 수 없기 때문이다. escalation_window_seconds(5분) 창에서 drowsy였던 시간의 비율을
  계속 갱신하고, 그 비율로 레벨(0/1/2/3)을 매긴다 - 창이 지나가면(=시간이 지나면) 오래된
  구간은 자연히 빠지므로 비율도 따라 낮아진다. 이건 앞의 recovery_alert_sec로는 지우지
  않는다 - 수 초짜리가 아니라 수 분짜리 패턴(반복 졸음 경향)을 보기 위함이다.
- 선글라스로 눈이, 마스크로 입이 가려지면 EAR/MAR 자체가 의미 없어진다(가림을
  metrics.detect_occlusion으로 감지). 가려진 동안은 그 프레임을 "감지 없음(False)"으로
  넣어 즉시 리셋한다(SustainedStateTracker는 False가 들어오면 그 자리에서 0으로 돌아가므로,
  가리기 시작한 순간 눈감음/하품 관련 신호가 바로 정리된다 - 오래 정체되는 문제 방지).
  머리자세는 눈/입과 무관하므로 가려져도 그대로 유효한 신호로 남는다. 가림 원시 신호는
  조명/자동초점/랜드마크 지터로 프레임마다 값이 튀어서, occlusion_min_duration_sec 이상
  연속으로 감지돼야 실제 가림으로 인정한다 (안 그러면 가만히 있어도 가림이 껐다 켜졌다
  깜빡인다).
- 눈이 가려진 동안은 눈감음 신호 자체를 못 쓰므로, 머리자세(고개 떨굼)를 대체 신호로
  쓴다. 반복 횟수가 쌓여야 경고하는 일반 끄덕임 판정(nod_rate_threshold)과 달리, 가려진
  상태에서 고개를 떨군 채 occluded_head_drop_immediate_sec(1초) 이상 버티면 그 자체로
  바로 졸음으로 본다 - 눈을 볼 수 없는 상황에서는 반복을 기다릴 여유가 없기 때문이다.
  단, 고개를 다시 들었다고 즉시 정상으로 돌리면 살짝 든 순간의 흔들림에도 오락가락할 수
  있어서, occluded_head_drop_recovery_sec(0.5초) 이상 계속 들고 있어야만 이 신호를
  해제한다(히스테리시스) - eye_closed_long처럼 단순 지속시간 임계값이 아니라, 켜짐/꺼짐
  기준 시간이 서로 다른 래치 구조.
- 얼굴 자체가 아예 안 보이는 경우(고개가 완전히 꺾여 프레임 밖으로 나가는 등)는 그동안
  눈/입/머리자세 신호를 하나도 얻을 수 없다. 이 상태가 짧으면(카메라 앞에서 잠깐 움직인
  정도) 무시하지만, no_face_min_duration_sec 이상 계속되면 그 자체를 졸음 신호로 본다.
  이때는 다른 트래커(눈감음/하품/고개끄덕임 등)를 건드리지 않고 그대로 얼려둔다 - 다시
  얼굴이 보이면 사라지기 전 맥락에서 이어서 판단하기 위함.
"""

import time
import numpy as np
from dataclasses import dataclass, field

from .metrics import (EventCounter, PerclosTracker, SustainedStateTracker, TimeSeriesForecaster,
                       FlickerTolerantSustainedTracker, head_pose_angles, mean_ear,
                       mouth_aspect_ratio, eyebrow_furrow_ratio)
from .temporal import EmaTracker


@dataclass
class DrowsinessStatus:
    ear: float
    mar: float
    ebar: float
    perclos: float
    forecasted_perclos: float
    eye_closed_duration: float
    eye_closed_long: bool       # 아주 길게(즉시 경고 임계값 이상) 감은 상태
    slow_blink_rate: int        # 최근 윈도우 내 "느린 깜빡임"(짧은 임계값 이상) 반복 횟수
    yawning: bool
    head_pitch_deg: float
    head_yaw_deg: float
    head_roll_deg: float
    head_reliable: bool
    nod_rate: int
    eyes_occluded: bool
    mouth_occluded: bool
    occluded_head_drop: bool   # 눈 가림 중 고개 떨굼 대체 신호가 활성 상태인가 (히스테리시스 적용)
    nod_active: bool           # 지금 이 순간 고개가 "숙인" 각도(head_pitch_down_deg 초과)인가
    head_pitch_down_deg: float  # nod_active 판정에 쓰는 임계 각도 (캘리브레이션된 값)
    ear_threshold_now: float   # 지금 이 각도에서 실제로 쓰인 눈감음 EAR 임계값 (각도 보정 후)
    looking_away: bool         # 전방 주시 이탈이 확정된 상태인가 (고개가 판정 범위 밖으로 지속)
    looking_away_duration: float       # 판정 범위 밖 상태가 연속으로 지속된 시간(초)
    head_away_min_duration_sec: float  # looking_away가 켜지는 데 필요한 지속시간(초)
    occluded_drop_duration: float          # 눈 가림+고개 숙임이 연속으로 지속된 시간(초)
    occluded_head_drop_immediate_sec: float  # occluded_head_drop이 켜지는 데 필요한 지속시간(초)
    face_found: bool
    no_face_duration: float   # 얼굴이 연속으로 안 보인 지 몇 초째인가
    drowsy: bool
    drowsy_ratio: float      # 최근 escalation_window_seconds 중 drowsy였던 시간의 비율 (0~1)
    escalation_level: int    # 0=평상시, 1=위험 1단계, 2=위험 2단계, 3=위험 3단계(휴식 강력 권장)
    reasons: list[str] = field(default_factory=list)


class RuleBasedDrowsinessDetector:
    def __init__(self, cfg: dict):
        self.ear_threshold = cfg["ear_threshold"]  # 각도 보정 곡면이 없을 때 쓰는 고정 폴백
        self.ear_closed_ratio = cfg.get("ear_closed_ratio", 1.0)
        self.ear_pose_intercept = cfg.get("ear_pose_intercept")
        self.ear_pose_pitch_coef = cfg.get("ear_pose_pitch_coef", 0.0)
        self.ear_pose_pitch2_coef = cfg.get("ear_pose_pitch2_coef", 0.0)
        self.ear_pose_yaw_coef = cfg.get("ear_pose_yaw_coef", 0.0)
        self.ear_pose_yaw2_coef = cfg.get("ear_pose_yaw2_coef", 0.0)
        self.ear_pose_pitch_baseline = cfg.get("ear_pose_pitch_baseline", 0.0)
        # 곡면을 믿을 수 있는 각도 범위(캘리브레이션이 실제로 본 편차)와 기준 EAR.
        # _ear_threshold_for에서 외삽과 이상값을 막는 데 쓴다.
        self.ear_pose_pitch_min = cfg.get("ear_pose_pitch_min", -90.0)
        self.ear_pose_pitch_max = cfg.get("ear_pose_pitch_max", 90.0)
        self.ear_pose_yaw_min = cfg.get("ear_pose_yaw_min", -90.0)
        self.ear_pose_yaw_max = cfg.get("ear_pose_yaw_max", 90.0)
        self.mar_threshold = cfg["mar_threshold"]
        self.eye_closed_slow_sec = cfg["eye_closed_slow_sec"]
        self.eye_closed_immediate_sec = cfg["eye_closed_immediate_sec"]
        self.slow_blink_window_seconds = cfg["slow_blink_window_seconds"]
        self.slow_blink_rate_threshold = cfg["slow_blink_rate_threshold"]
        self.yawn_min_duration_sec = cfg["yawn_min_duration_sec"]
        self.perclos_drowsy_threshold = cfg["perclos_drowsy_threshold"]
        self.head_pitch_down_deg = cfg["head_pitch_down_deg"]
        self.head_pitch_unreliable_deg = cfg["head_pitch_unreliable_deg"]
        # 고개를 뒤로 크게 젖혔을 때(위쪽)의 EAR 신뢰 한계. 예전엔 아래쪽만 막고 위쪽은
        # 아예 안 봐서, 고개를 젖히면 눈을 떠도 EAR이 뚝 떨어지는데 그대로 눈감음으로 셌다.
        self.head_pitch_up_unreliable_deg = cfg.get("head_pitch_up_unreliable_deg", -90.0)
        self.head_yaw_neutral_deg = cfg["head_yaw_neutral_deg"]
        self.head_yaw_unreliable_deg = cfg["head_yaw_unreliable_deg"]
        self.head_away_min_duration_sec = cfg.get("head_away_min_duration_sec", 2.5)
        self.nod_min_duration_sec = cfg["nod_min_duration_sec"]
        self.nod_rate_threshold = cfg["nod_rate_threshold"]
        self.occlusion_min_duration_sec = cfg.get("occlusion_min_duration_sec", 0.4)
        self.occluded_head_drop_immediate_sec = cfg.get("occluded_head_drop_immediate_sec", 1.0)
        self.occluded_head_drop_recovery_sec = cfg.get("occluded_head_drop_recovery_sec", 0.5)
        self.recovery_alert_sec = cfg["recovery_alert_sec"]
        self.escalation_level1_up_ratio = cfg.get("escalation_level1_up_ratio", 0.15)
        self.escalation_level2_up_ratio = cfg.get("escalation_level2_up_ratio", 0.25)
        self.escalation_level3_up_ratio = cfg.get("escalation_level3_up_ratio", 0.30)
        self.escalation_level1_down_ratio = cfg.get("escalation_level1_down_ratio", 0.10)
        self.escalation_level2_down_ratio = cfg.get("escalation_level2_down_ratio", 0.20)
        self.escalation_level3_down_ratio = cfg.get("escalation_level3_down_ratio", 0.25)
        self.escalation_cooldown_sec = cfg.get("escalation_cooldown_sec", 5.0)
        self.no_face_min_duration_sec = cfg["no_face_min_duration_sec"]

        self._perclos = PerclosTracker(window_seconds=cfg["perclos_window_seconds"])
        self._perclos_forecaster = TimeSeriesForecaster(history_seconds=cfg["perclos_window_seconds"])
        self._nod_rate = EventCounter(window_seconds=cfg["nod_window_seconds"])
        self._slow_blink_rate = EventCounter(window_seconds=cfg["slow_blink_window_seconds"])
        self._drowsy_ratio_tracker = EmaTracker(time_constant_sec=cfg.get("escalation_time_constant_sec", 60.0))
        self._eye_closed_tracker = SustainedStateTracker()
        self._yawn_tracker = SustainedStateTracker()
        self._nod_tracker = SustainedStateTracker()
        self._alert_tracker = SustainedStateTracker()
        self._no_face_tracker = SustainedStateTracker()
        # 가림 원시 신호는 임계값 근처에서 프레임마다 튈 수 있어(예: 눈 밝기 비율이 0.55
        # 임계값 바로 위아래를 오감), 한 프레임 끊김도 못 참는 SustainedStateTracker를 쓰면
        # occlusion_min_duration_sec 디바운스가 사실상 무력화된다. 짧은 끊김을 봐주는
        # FlickerTolerantSustainedTracker를 대신 쓴다.
        occlusion_flicker_grace_sec = cfg.get("occlusion_flicker_grace_sec", 0.3)
        self._eyes_occluded_tracker = FlickerTolerantSustainedTracker(grace_sec=occlusion_flicker_grace_sec)
        self._mouth_occluded_tracker = FlickerTolerantSustainedTracker(grace_sec=occlusion_flicker_grace_sec)
        self._occluded_drop_tracker = FlickerTolerantSustainedTracker(grace_sec=occlusion_flicker_grace_sec)
        self._occluded_up_tracker = FlickerTolerantSustainedTracker(grace_sec=occlusion_flicker_grace_sec)
        self._occluded_head_drop_active = False
        # 전방 주시 이탈. 머리각도가 판정 신뢰 범위 경계에 걸치면 프레임마다 안팎을 오갈 수
        # 있으므로, 한 프레임 끊김에 스트릭이 초기화되지 않는 트래커를 쓴다.
        self._looking_away_tracker = FlickerTolerantSustainedTracker(
            grace_sec=cfg.get("head_away_flicker_grace_sec", 0.5))
        self._last_looking_away_duration = 0.0
        self._nod_already_counted = False
        self._slow_blink_already_counted = False
        # 고개가 신뢰 가능한 각도였을 때 마지막으로 측정된 눈 가림 원시 판정. 극단적인
        # 각도에서는 이 값을 새로 갱신하지 않고 그대로 얼려 쓴다.
        self._confirmed_eyes_occluded = False

        self._last_eye_closed_duration = 0.0
        self._last_perclos = 0.0
        self._last_drowsy_ratio = 0.0
        self._perclos_warmup_sec = cfg["perclos_window_seconds"] / 4
        self._started_at: float | None = None
        self._last_escalation_level = 0
        self._last_escalation_time = 0.0

    def reset_escalation(self, now: float | None = None) -> None:
        """졸음 관리 세션이 회복으로 끝났을 때 에스컬레이션 이력을 지운다.

        drowsy_ratio는 시정수 60초 EMA이고 escalation_level은 히스테리시스로만
        내려가므로, 한 번 올라간 레벨은 회복 이후에도 오래 남는다. Orin이 4초
        윈도우 3연속 CLEAR로 회복을 확정했다면 그 이력은 이미 소진된 것이므로
        여기서 0으로 되돌린다. 다시 레벨 1이 되려면 약 6.3초의 졸음 재누적이
        필요하고, 그 둔감함이 회복 직후 과민 재trigger를 막는다.

        눈/입/머리자세 트래커와 캘리브레이션 결과는 건드리지 않는다 - 지금 프레임의
        졸음 판정 자체는 그대로 유지돼야 한다.
        """
        self._drowsy_ratio_tracker.clear()
        self._last_drowsy_ratio = 0.0
        self._last_escalation_level = 0
        self._last_escalation_time = (
            now if now is not None else time.time()
        )

    def _ear_threshold_for(self, pitch: float, yaw: float) -> float:
        """현재 머리각도에서 "정상적으로 뜬 눈"으로 기대되는 EAR 대비 눈감음 임계값을 낸다.

        캘리브레이션에서 방향별(정면/상/하/좌/우) EAR-각도 곡면을 구했으면 그걸 쓰고
        (고개를 숙이거나 들면 눈을 떠도 EAR이 자연히 낮아지는 걸 반영, 위/아래 둘 다 낮아지는
        대칭적인 패턴이라 정면 기준 편차의 2차항까지 쓴다), 없으면(캘리브레이션 생략 등)
        정면 기준 고정 임계값으로 폴백한다.
        """
        if self.ear_pose_intercept is None:
            return self.ear_threshold
        dpitch = pitch - self.ear_pose_pitch_baseline
        dyaw = yaw - self.head_yaw_neutral_deg

        # 1) 외삽 금지. 곡면은 캘리브레이션이 실제로 훑은 각도 안에서만 의미가 있다. 밖으로
        #    나가면 2차항이 제곱으로 커져서 "뜬 눈의 EAR"이 물리적으로 불가능한 값까지
        #    치솟는다 (실측: 관측 범위를 12도 벗어난 지점에서 4.148 -> 눈을 떠도 무조건
        #    감음 판정 -> PERCLOS 100%). 범위를 넘으면 가장자리 값으로 고정한다.
        dpitch = min(max(dpitch, self.ear_pose_pitch_min), self.ear_pose_pitch_max)
        dyaw = min(max(dyaw, self.ear_pose_yaw_min), self.ear_pose_yaw_max)

        expected_open_ear = (self.ear_pose_intercept
                              + self.ear_pose_pitch_coef * dpitch
                              + self.ear_pose_pitch2_coef * dpitch ** 2
                              + self.ear_pose_yaw_coef * dyaw
                              + self.ear_pose_yaw2_coef * dyaw ** 2)

        # 2) 고개를 돌리면 뜬 눈의 EAR은 "떨어지기만" 한다 - 눈꺼풀이 카메라 쪽으로 눌려
        #    보이기 때문이고, 돌린다고 눈이 정면보다 더 크게 떠질 수는 없다. 그래서 기대값의
        #    상한은 정면 예측값(절편)이다. 이 상한이 없으면, 회전 폭이 좁은 캘리브레이션에서
        #    2차항 부호가 노이즈로 뒤집혔을 때 "돌릴수록 눈이 커진다"는 곡면이 그대로 먹혀
        #    임계값이 치솟는다 (실측: 정면 기준 0.284인데 기대값 0.355 -> 눈을 떠도 오탐).
        frontal = self.ear_pose_intercept
        expected_open_ear = min(expected_open_ear, frontal)
        expected_open_ear = max(expected_open_ear, frontal * 0.45, 0.05)
        return expected_open_ear * self.ear_closed_ratio

    def _escalate(self, drowsy: bool, now: float) -> float:
        """최근 escalation_window_seconds 중 drowsy였던 시간의 비율을 반환한다."""
        self._last_drowsy_ratio = self._drowsy_ratio_tracker.update(
            drowsy, now=now
        )
        return self._last_drowsy_ratio

    def update_face_absent(self, now: float | None = None) -> DrowsinessStatus:
        """얼굴이 이번 프레임에 아예 안 보일 때 호출한다.

        눈/입/머리자세 신호가 전혀 없으므로 그 트래커들은 건드리지 않고 그대로 얼려둔다
        (다시 얼굴이 보이면 사라지기 전 맥락에서 이어서 판단). "얼마나 오래 안 보였는가"만
        추적해서, 그 자체가 충분히 길면 졸음 신호로 본다.
        """
        now = now if now is not None else time.time()
        if self._started_at is None:
            self._started_at = now

        no_face_duration = self._no_face_tracker.update(True, now=now)
        # 얼굴이 안 보이면 머리각도를 잴 수 없으므로 전방 주시 이탈 스트릭은 끊는다.
        # (안 그러면 얼굴이 사라진 동안 스트릭이 그대로 멈춰 있다가, 다시 나타난 순간
        #  그 사이 시간까지 합쳐진 것처럼 보여 엉뚱하게 즉시 경고가 뜬다.)
        # "얼굴이 안 보임" 자체는 아래 no_face_duration이 별도 신호로 이미 다룬다.
        self._looking_away_tracker.update(False, now=now)
        self._last_looking_away_duration = 0.0
        missing_long = no_face_duration >= self.no_face_min_duration_sec
        # Sensor loss is a quality/availability state, not proof of drowsiness.
        # Do not feed it into the long-term EMA: the old path accumulated a
        # synthetic Level 3 while the face was absent, then accepted that stale
        # Level 3 on the first valid frame after the driver returned.
        drowsy = False
        reasons = ["face_not_detected"] if missing_long else []
        drowsy_ratio = self._last_drowsy_ratio
        escalation_level = self._last_escalation_level

        return DrowsinessStatus(
            ear=0.0, mar=0.0, ebar=0.0, perclos=self._last_perclos, forecasted_perclos=0.0,
            eye_closed_duration=self._last_eye_closed_duration, eye_closed_long=False,
            slow_blink_rate=self._slow_blink_rate.count(now=now), yawning=False,
            head_pitch_deg=0.0, head_yaw_deg=0.0, head_roll_deg=0.0,
            head_reliable=False,
            nod_rate=self._nod_rate.count(now=now), eyes_occluded=False, mouth_occluded=False,
            occluded_head_drop=False,
            nod_active=False, head_pitch_down_deg=self.head_pitch_down_deg,
            ear_threshold_now=self.ear_threshold,
            looking_away=False, looking_away_duration=0.0,
            head_away_min_duration_sec=self.head_away_min_duration_sec,
            occluded_drop_duration=0.0,
            occluded_head_drop_immediate_sec=self.occluded_head_drop_immediate_sec,
            face_found=False, no_face_duration=no_face_duration,
            drowsy=drowsy, drowsy_ratio=drowsy_ratio, escalation_level=escalation_level,
            reasons=reasons,
        )

    def update(self, points, transform=None, eyes_occluded: bool = False,
               mouth_occluded: bool = False, now: float | None = None) -> DrowsinessStatus:
        now = now if now is not None else time.time()
        if self._started_at is None:
            self._started_at = now
        self._no_face_tracker.update(False, now=now)  # 얼굴이 보이므로 "안 보임" 스트릭 리셋

        ear = mean_ear(points)
        mar = mouth_aspect_ratio(points)
        ebar = eyebrow_furrow_ratio(points)

        pitch = 0.0
        yaw = 0.0
        roll = 0.0   # transform이 없는 프레임에서도 아래 nod_active가 참조하므로 반드시 초기화
        head_reliable = True
        eye_measure_reliable = True
        if transform is not None:
            pitch, yaw, roll = head_pose_angles(transform)
            # pitch는 아래(숙임)뿐 아니라 위(젖힘)로도 EAR을 왜곡시킨다 - 젖히면 눈꺼풀이
            # 카메라 쪽으로 눌려 보여서, 눈을 완전히 떠도 EAR이 크게 낮아진다. 예전엔
            # 아래쪽만 막혀 있어서(pitch < 임계) 고개를 젖힌 구간이 전부 "눈감음"으로
            # 셌다. yaw가 이미 양방향(abs)인 것과 맞춰 pitch도 양방향으로 본다.
            pitch_ok = self.head_pitch_up_unreliable_deg < pitch < self.head_pitch_unreliable_deg
            yaw_ok = abs(yaw - self.head_yaw_neutral_deg) < self.head_yaw_unreliable_deg
            # EAR은 좌우로 돌리기만 해도 랜드마크가 눌려 왜곡되므로 pitch/yaw 둘 다 본다.
            head_reliable = pitch_ok and yaw_ok
            # 반면 눈 가림 측정은 이제 좌/우 눈을 따로 재서 "카메라를 더 정면으로 향한 쪽"만
            # 쓰기 때문에(metrics.occlusion_signals), yaw는 측정 단계에서 이미 처리된다.
            # 고개를 깊이 숙이면 이마/눈썹/머리카락이 눈 영역을 덮어 어느 쪽 눈도 못 믿는데,
            # 그건 어느 눈을 고르든 해결이 안 되므로 pitch만 남긴다.
            eye_measure_reliable = pitch_ok

        # 눈 가림 원시 신호는 고개를 깊이 숙인 구간에서는 새로 측정하지 않고, 숙이기
        # 직전(마지막으로 믿을 수 있었던 순간)의 판정을 그대로 얼려서(freeze) 쓴다.
        # 깊이 숙이면 눈 영역 크롭이 이마/눈썹/머리카락/그림자로 덮여 밝기가 실제와 다르게
        # 나오는데(실측: 맨눈/투명 안경인데 고개를 깊이 숙이니 밝기 비율이 임계값 밑으로
        # 떨어져 오탐), 하필 occluded_head_drop이 보려는 "고개 숙인 상태"가 정확히 이 왜곡이
        # 심해지는 각도와 겹친다.
        #
        # 예전에는 좌우 회전(yaw)까지 이 freeze 조건에 넣었는데, 그러면 고개를 돌린 채로
        # 선글라스를 쓰거나 벗어도 정면으로 돌아올 때까지 전혀 반영되지 않았다. yaw로 인한
        # 왜곡은 이제 측정 단계에서 "덜 접힌 쪽 눈만 쓰는" 방식으로 처리하므로 여기서는 뺀다.
        if eye_measure_reliable:
            self._confirmed_eyes_occluded = eyes_occluded
        else:
            eyes_occluded = self._confirmed_eyes_occluded

        # 가림 원시 신호(프레임당 선명도/밝기)는 조명 흔들림·자동초점·랜드마크 미세 지터로
        # 프레임마다 값이 튀어서, 그대로 쓰면 가만히 있어도 가림이 껐다 켜졌다 한다.
        # 선글라스/마스크는 보통 순간적이지 않고 계속 쓰고 있는 상태이므로, 최소
        # occlusion_min_duration_sec 이상 연속으로 감지돼야 실제 가림으로 인정한다.
        eyes_occluded = self._eyes_occluded_tracker.update(eyes_occluded, now=now) >= self.occlusion_min_duration_sec
        mouth_occluded = self._mouth_occluded_tracker.update(mouth_occluded, now=now) >= self.occlusion_min_duration_sec

        # 눈감음: 머리가 신뢰 가능한 각도일 때만 갱신한다.
        # (숙인 동안은 판단을 보류할 뿐 초기화하지 않음 - 타임스탬프 기반이라 건너뛰어도 안전)
        # 단, 선글라스로 눈이 가려진 경우엔 "안 감음"으로 강제해서 즉시 리셋한다 - 가림은
        # 보통 짧게 스쳐가는 게 아니라 세션 내내 지속되므로, 얼어붙은 값이 계속 남는 걸 막는다.
        dynamic_ear_threshold = self._ear_threshold_for(pitch, yaw)
        if head_reliable:
            eye_closed_frame = (not eyes_occluded) and (ear < dynamic_ear_threshold)
            self._last_eye_closed_duration = self._eye_closed_tracker.update(eye_closed_frame, now=now)
        eye_closed_duration = self._last_eye_closed_duration

        eye_closed_long = eye_closed_duration >= self.eye_closed_immediate_sec
        eye_closed_slow = eye_closed_duration >= self.eye_closed_slow_sec

        # 전방 주시 이탈. 머리각도가 EAR 신뢰 범위를 벗어나면 눈 상태 판정은 보류되는데,
        # 그 보류가 계속된다는 건 "그동안 운전자가 전방을 안 보고 있다"는 뜻이기도 하다.
        # 눈을 감았는지 모른다는 사실 자체보다 전방을 안 본다는 것이 더 직접적인 위험이라,
        # 아무 신호 없이 지나가게 두지 않고 별도 경고로 올린다.
        # 사이드미러/블라인드스팟 확인은 보통 1~2초 안에 끝나므로 그보다 넉넉히 잡아서
        # 정상적인 주행 동작에는 걸리지 않게 한다.
        looking_away_duration = self._looking_away_tracker.update(not head_reliable, now=now)
        looking_away = looking_away_duration >= self.head_away_min_duration_sec
        self._last_looking_away_duration = looking_away_duration

        # 고개 끄덕임 상태(아래로 숙인 지속시간) 및 좌우 갸우뚱(roll)도 떨굼으로 간주
        nod_active = (pitch > self.head_pitch_down_deg) or (abs(roll) > 20.0)
        nod_duration = self._nod_tracker.update(nod_active, now=now)

        # 눈 가림 중 고개 떨굼 대체 신호: 반복을 기다리지 않고, 가려진 채로 고개를 떨군
        # 상태가 1초 넘게 지속되면 바로 활성화한다. 다시 든 상태가 0.5초 넘게 지속돼야만
        # 비활성화한다(히스테리시스) - 순간적으로 살짝 든 것만으로 바로 정상 처리되지 않게.
        drop_duration = self._occluded_drop_tracker.update(eyes_occluded and nod_active, now=now)
        up_duration = self._occluded_up_tracker.update(eyes_occluded and not nod_active, now=now)
        if not eyes_occluded:
            self._occluded_head_drop_active = False
        elif not self._occluded_head_drop_active and drop_duration >= self.occluded_head_drop_immediate_sec:
            self._occluded_head_drop_active = True
        elif self._occluded_head_drop_active and up_duration >= self.occluded_head_drop_recovery_sec:
            self._occluded_head_drop_active = False

        # 회복: 눈도 뜨고 있고(느린 깜빡임 아님) 고개도 안 숙인 "확실히 멀쩡한" 상태가
        # recovery_alert_sec 이상 이어지면, 반복 횟수 카운터를 지운다. 안 그러면 테스트하다
        # 몰아서 트리거한 기록이 최대 1분 가까이(윈도우 길이) 남아 계속 경고가 뜬다.
        currently_calm = head_reliable and not eye_closed_slow and not nod_active
        alert_duration = self._alert_tracker.update(currently_calm, now=now)
        if alert_duration >= self.recovery_alert_sec:
            self._slow_blink_rate.clear()
            self._nod_rate.clear()
            self._perclos.clear()
            # forecaster는 EMA를 통해 부드럽게 감소하므로 clear()하지 않는다

        # "느린 깜빡임"(0.5초+) 자체는 사람도 가끔 하므로, 1회성이 아니라 반복 횟수를 센다.
        # (edge trigger: 같은 감음이 계속되는 동안 매 프레임 카운트되지 않도록)
        if not eye_closed_slow:
            self._slow_blink_already_counted = False
        elif not self._slow_blink_already_counted:
            self._slow_blink_already_counted = True
            self._slow_blink_rate.add_event(now=now)
        slow_blink_rate = self._slow_blink_rate.count(now=now)

        # PERCLOS: 느린/지속적 감음 비율이지 깜빡임 비율이 아니므로, 원시 프레임 플래그가
        # 아니라 eye_closed_slow(최소지속시간 필터 통과)를 넣는다 - 안 그러면 평범한 깜빡임
        # 몇 번만으로도 비율이 튀어오른다. 세션 초반은 표본이 적어 비율이 쉽게 튀므로
        # (콜드스타트), 충분한 시간이 쌓이기 전엔 PERCLOS를 신뢰하지 않는다.
        if head_reliable:
            self._last_perclos = self._perclos.update(eye_closed_slow, now=now)
        perclos = self._last_perclos if (now - self._started_at) >= self._perclos_warmup_sec else 0.0

        # 시계열 예측 (30초 뒤의 PERCLOS)
        self._perclos_forecaster.add_point(perclos, now=now)
        forecasted_perclos = self._perclos_forecaster.forecast(future_seconds=30.0, now=now)

        # 하품 (마스크로 입이 가려지면 "하품 아님"으로 강제 - 이유는 위 눈감음과 동일)
        yawn_frame = (not mouth_occluded) and (mar > self.mar_threshold)
        yawn_duration = self._yawn_tracker.update(yawn_frame, now=now)
        yawning = yawn_duration >= self.yawn_min_duration_sec

        # 고개 끄덕임: 아래로 숙인 상태가 최소 지속시간을 넘기면 "1회 사건"으로 세고,
        # 그 사건이 최근 nod_window_seconds 안에 몇 번 있었는지를 본다.
        if not nod_active:
            self._nod_already_counted = False
        elif nod_duration >= self.nod_min_duration_sec and not self._nod_already_counted:
            self._nod_already_counted = True
            self._nod_rate.add_event(now=now)
        nod_rate = self._nod_rate.count(now=now)

        perclos_high = perclos >= self.perclos_drowsy_threshold
        nod_frequent = nod_rate >= self.nod_rate_threshold
        slow_blink_frequent = slow_blink_rate >= self.slow_blink_rate_threshold

        reasons = []
        if eye_closed_long:
            reasons.append("eyes_closed_long")
        if slow_blink_frequent:
            reasons.append("frequent_slow_blink")
        if perclos_high:
            reasons.append("perclos_high")
        if nod_frequent:
            reasons.append("frequent_head_nod")
        if yawning:
            reasons.append("yawning")
        if self._occluded_head_drop_active:
            reasons.append("occluded_head_drop")
        if looking_away:
            reasons.append("looking_away")

        brow_furrowing = (ebar > 0 and ebar < 0.28) # 찌푸림 감지 임계치
        if brow_furrowing:
            reasons.append("brow_furrowing")

        forecast_danger = forecasted_perclos >= self.perclos_drowsy_threshold
        if forecast_danger:
            reasons.append("forecasted_perclos_high")

        # Brow geometry and the forecast remain diagnostics, but neither may
        # independently trigger an intervention. Live logs showed single-frame
        # eyebrow threshold crossings and an FPS-dependent forecast repeatedly
        # opening warnings while the driver was alert.
        drowsy = (eye_closed_long or slow_blink_frequent or perclos_high or nod_frequent
                  or yawning or self._occluded_head_drop_active or looking_away)
                  
        drowsy_ratio = self._escalate(drowsy, now)

        # 히스테리시스 적용을 위해 현재보다 높은 단계로 갈지 낮은 단계로 갈지 결정
        # 기본적으로 단계 유지
        raw_escalation_level = self._last_escalation_level
        
        # 1. 상승 (Up) 조건 검사 (우선순위 높음)
        if drowsy_ratio >= self.escalation_level3_up_ratio or eye_closed_duration >= 3.0 or self._occluded_head_drop_active:
            raw_escalation_level = max(raw_escalation_level, 3)
        elif (drowsy_ratio >= self.escalation_level2_up_ratio or eye_closed_long or perclos_high
              or looking_away):
            # 전방 주시 이탈은 2단계. 마이크로슬립(3단계)만큼 급하진 않지만, 눈 상태를
            # 아예 못 재는 구간이므로 1단계로 두기엔 위험하다.
            raw_escalation_level = max(raw_escalation_level, 2)
        elif drowsy_ratio >= self.escalation_level1_up_ratio or yawning or slow_blink_frequent:
            raw_escalation_level = max(raw_escalation_level, 1)

        # 2. 하락 (Down) 조건 검사 (상승 조건이 없을 때만)
        # KSS 직접 상태가 하나도 활성화되어 있지 않고, drowsy_ratio가 해제(Down) 임계값 미만일 때만 단계를 내릴 수 있음
        is_kss_clear = not (eye_closed_duration >= 3.0 or self._occluded_head_drop_active or eye_closed_long or perclos_high or yawning or slow_blink_frequent or looking_away)
        
        if is_kss_clear and raw_escalation_level == self._last_escalation_level:
            if self._last_escalation_level == 3 and drowsy_ratio < self.escalation_level3_down_ratio:
                raw_escalation_level = 2
            if (raw_escalation_level == 2 or self._last_escalation_level == 2) and drowsy_ratio < self.escalation_level2_down_ratio:
                raw_escalation_level = 1
            if (raw_escalation_level == 1 or self._last_escalation_level == 1) and drowsy_ratio < self.escalation_level1_down_ratio:
                raw_escalation_level = 0

        # 3. 쿨다운 적용 (단계가 오를 때는 즉시, 내릴 때는 쿨다운 시간이 지나야 함)
        if raw_escalation_level > self._last_escalation_level:
            self._last_escalation_level = raw_escalation_level
            self._last_escalation_time = now
        elif raw_escalation_level < self._last_escalation_level:
            if now - self._last_escalation_time >= self.escalation_cooldown_sec:
                self._last_escalation_level = raw_escalation_level
                self._last_escalation_time = now
                
        escalation_level = self._last_escalation_level

        return DrowsinessStatus(
            ear=ear, mar=mar, ebar=ebar, perclos=perclos, forecasted_perclos=forecasted_perclos,
            eye_closed_duration=eye_closed_duration, eye_closed_long=eye_closed_long,
            slow_blink_rate=slow_blink_rate, yawning=yawning,
            head_pitch_deg=pitch, head_yaw_deg=yaw, head_roll_deg=roll,
            head_reliable=head_reliable,
            nod_rate=nod_rate, eyes_occluded=eyes_occluded, mouth_occluded=mouth_occluded,
            occluded_head_drop=self._occluded_head_drop_active,
            nod_active=nod_active, head_pitch_down_deg=self.head_pitch_down_deg,
            ear_threshold_now=dynamic_ear_threshold,
            looking_away=looking_away, looking_away_duration=looking_away_duration,
            head_away_min_duration_sec=self.head_away_min_duration_sec,
            occluded_drop_duration=drop_duration,
            occluded_head_drop_immediate_sec=self.occluded_head_drop_immediate_sec,
            face_found=True, no_face_duration=0.0,
            drowsy=drowsy,
            drowsy_ratio=drowsy_ratio, escalation_level=escalation_level, reasons=reasons,
        )
