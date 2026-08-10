from __future__ import annotations

"""휴게소 추천을 실제로 안내해도 되는지 판정하는 단일 기준.

ADR-021 §3-4: 추천 API가 진행 방향을 적용하지 못한 결과는 휴게소가 운전자
뒤에 있을 수 있다. 음성으로 이름을 부르는 것과 내비게이션 목적지로 넘기는 것은
같은 기준을 써야 하므로, 두 경로가 이 함수 하나만 참조한다.
"""

import os
from typing import Any

# EC2가 stale로 표시한 추천을 안내에 쓸지. 기본은 쓰지 않는다.
#
# EC2는 우리가 보낸 recordedAt을 기준으로 신선도를 판정한다. Orin의 RTC가 죽어
# 시계가 하루 뒤로 밀리면(실측 2026-08-06: 우리 09:17:45Z / EC2 09:17:53Z, 정확히
# 24시간 차) EC2가 모든 좌표를 하루 전 것으로 보고 stale=true와 30분 전 캐시를
# 돌려준다. 그러면 진행 방향이 확인됐고 우리 GPS가 신선해도 안내가 막힌다
# (실측: rest_stop_guidance_started 3회 전부 blocked_reason=stale_recommendation).
#
# 근본 해결은 시계다(sudo timedatectl set-ntp true). 이 스위치는 그것을 못 고치는
# 자리에서 시연을 하기 위한 우회이고, 방향이 확인된 추천에만 적용된다. 방향
# 미확인은 휴게소가 뒤에 있을 수 있어 여전히 막는다(ADR-021 §3-4).
ALLOW_STALE_ENV = "ILONA_REST_AREA_ALLOW_STALE"


def allow_stale_enabled() -> bool:
    return os.environ.get(ALLOW_STALE_ENV, "0").strip().lower() not in (
        "",
        "0",
        "false",
        "no",
    )


# 안내가 막힌 이유. 앱과 로그가 함께 읽는 값이므로 문자열을 바꾸지 않는다.
BLOCKED_MISSING = "rest_area_missing"
BLOCKED_UNAVAILABLE = "unavailable"
BLOCKED_DIRECTION = "direction_not_confirmed"
BLOCKED_STALE = "stale_recommendation"
BLOCKED_NO_NAME = "name_missing"
BLOCKED_NO_COORDS = "coordinates_missing"


def rest_area_block_reason(
    rest_area: Any, *, allow_stale: bool | None = None
) -> str | None:
    """안내 불가 사유를 돌려준다. 안내해도 되면 None."""
    if not isinstance(rest_area, dict):
        return BLOCKED_MISSING
    if not rest_area.get("available"):
        # available은 direction_applied까지 반영된 값이지만, 추천 API가
        # available만 내리고 방향 플래그를 남겨두는 경우를 구분해서 남긴다.
        if rest_area.get("direction_confirmed") is False:
            return BLOCKED_DIRECTION
        return BLOCKED_UNAVAILABLE
    if rest_area.get("stale"):
        if allow_stale is None:
            allow_stale = allow_stale_enabled()
        # 방향이 확인되지 않은 추천은 우회 대상이 아니다. 오래된 데다 뒤에 있을
        # 수 있는 목적지로 안내하는 것이 가장 나쁜 실패다.
        if not (allow_stale and rest_area.get("direction_confirmed")):
            return BLOCKED_STALE
    if not str(rest_area.get("name") or "").strip():
        return BLOCKED_NO_NAME
    return None


def rest_area_speakable(rest_area: Any) -> bool:
    """휴게소 이름을 발화해도 되는가. 좌표는 필요하지 않다."""
    return rest_area_block_reason(rest_area) is None


def map_search_name(place: Any, siblings: Any) -> str | None:
    """지도 검색에 쓸 이름을 고른다. 없으면 None.

    한국도로공사는 같은 지점을 두 이름으로 준다 - 예: `기흥복합휴게소`(placeId 37)와
    `기흥(부산)휴게소`(placeId 3)는 좌표가 1.5m 차이다. 고속도로 휴게소는 방향별로
    별개 POI라서, 방향이 괄호로 명시된 이름이 지도 검색에 훨씬 잘 맞는다. 방향이 없는
    이름으로 검색하면 반대편 휴게소가 나올 수 있다.

    directionBand REAR은 이미 걸러진 목록이므로, 여기 남은 후보는 모두 진행 방향
    앞쪽이다. 즉 괄호 안 방향이 주행 방향과 어긋날 수 없다.

    발화 이름은 바꾸지 않는다 - TTS가 괄호를 "기흥 부산 휴게소"로 읽어 어색해진다.
    """
    if not isinstance(place, dict) or not isinstance(siblings, list):
        return None
    name = str(place.get("name") or "").strip()
    if not name:
        return None
    if "(" in name:
        return name

    latitude = place.get("latitude")
    longitude = place.get("longitude")
    if not isinstance(latitude, (int, float)) or not isinstance(
        longitude, (int, float)
    ):
        return None

    for candidate in siblings:
        if not isinstance(candidate, dict):
            continue
        other = str(candidate.get("name") or "").strip()
        if "(" not in other or other == name:
            continue
        lat = candidate.get("latitude")
        lng = candidate.get("longitude")
        if not isinstance(lat, (int, float)) or not isinstance(
            lng, (int, float)
        ):
            continue
        # ~150m. Same physical rest area, not the one across the median.
        if (
            abs(float(lat) - float(latitude)) < 0.0015
            and abs(float(lng) - float(longitude)) < 0.0015
        ):
            return other
    return None


def navigation_payload(rest_area: Any) -> dict[str, Any]:
    """앱이 내비게이션을 띄울 때 읽는 블록.

    막혀 있으면 좌표와 이름을 아예 담지 않는다. 앱이 allowed를 확인하지 않아도
    잘못된 목적지로 안내할 수단 자체가 없도록 만드는 것이 목적이다.
    """
    reason = rest_area_block_reason(rest_area)
    if reason is not None:
        return {"allowed": False, "blocked_reason": reason}

    latitude = rest_area.get("latitude")
    longitude = rest_area.get("longitude")
    if not isinstance(latitude, (int, float)) or not isinstance(
        longitude, (int, float)
    ):
        # 이름은 말할 수 있지만 목적지로 넘길 좌표가 없는 상태.
        return {"allowed": False, "blocked_reason": BLOCKED_NO_COORDS}

    spoken = str(rest_area.get("name")).strip()
    # The app puts this in the map's destination/search field, so prefer the
    # direction-qualified sibling when the recommendation API offered one.
    search = str(rest_area.get("map_name") or "").strip() or spoken
    payload = {
        "allowed": True,
        "name": search,
        "spoken_name": spoken,
        "latitude": float(latitude),
        "longitude": float(longitude),
        "eta_min": rest_area.get("eta_min"),
    }
    if rest_area.get("stale"):
        # 우회로 통과한 건이다. 로그와 앱이 이것을 구분할 수 있어야 한다.
        payload["stale_override"] = True
        payload["snapshot_age_sec"] = rest_area.get("snapshot_age_sec")
    return payload
