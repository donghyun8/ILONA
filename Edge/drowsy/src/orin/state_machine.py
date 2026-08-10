from __future__ import annotations

"""YAML 정책으로 상태와 액션을 바꿀 수 있는 작은 개입 상태머신."""

import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any


ActionHandler = Callable[[dict[str, Any], str, dict[str, Any]], None]


@dataclass(frozen=True)
class Transition:
    source: str
    target: str
    reason: dict[str, Any]
    timestamp: float


class ConfigurableStateMachine:
    """상태 이름, 전환 조건, 진입/이탈 액션을 모두 설정에서 읽는다.

    조건 키는 ``risk_level_gte``, ``risk_stable_sec_gte``처럼
    ``<컨텍스트 키>_<연산자>`` 형식을 사용한다. 지원 연산자는
    gte/lte/gt/lt/eq/neq/in 이다.
    """

    _OPERATORS = {
        "gte": lambda actual, expected: actual >= expected,
        "lte": lambda actual, expected: actual <= expected,
        "gt": lambda actual, expected: actual > expected,
        "lt": lambda actual, expected: actual < expected,
        "eq": lambda actual, expected: actual == expected,
        "neq": lambda actual, expected: actual != expected,
        "in": lambda actual, expected: actual in expected,
    }

    def __init__(
        self,
        policy: dict[str, Any],
        action_handler: ActionHandler,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._policy = deepcopy(policy)
        self._states = self._policy["states"]
        self._initial_state = self._policy["initial_state"]
        if self._initial_state not in self._states:
            raise ValueError(f"initial_state가 states에 없습니다: {self._initial_state}")
        self._action_handler = action_handler
        self._clock = clock
        self._state = self._initial_state
        self._entered_at = self._clock()
        self._risk_level: int | None = None
        self._risk_changed_at = self._entered_at
        self._started = False
        self._last_transition: Transition | None = None

    @property
    def state(self) -> str:
        return self._state

    def start(self, context: dict[str, Any] | None = None) -> None:
        if self._started:
            return
        self._started = True
        now = self._clock()
        self._entered_at = now
        context = self._decorate_context(context or {}, now)
        self._run_actions("on_enter", context)

    def reset(self, context: dict[str, Any] | None = None) -> None:
        if self._started:
            self._run_actions("on_exit", self._decorate_context(context or {}, self._clock()))
        self._state = self._initial_state
        self._entered_at = self._clock()
        self._risk_level = None
        self._risk_changed_at = self._entered_at
        self._last_transition = None
        self._started = False
        self.start(context)

    def update(self, context: dict[str, Any]) -> dict[str, Any]:
        if not self._started:
            self.start(context)
        now = self._clock()
        risk_level = int(context.get("risk_level", 0))
        if self._risk_level != risk_level:
            self._risk_level = risk_level
            self._risk_changed_at = now

        decorated = self._decorate_context(context, now)
        state_config = self._states[self._state]
        for transition in state_config.get("transitions", []):
            conditions = transition.get("when", {})
            if self._matches(conditions, decorated):
                self._transition(transition["to"], conditions, decorated, now)
                break
        return self.snapshot(context)

    def snapshot(self, context: dict[str, Any] | None = None) -> dict[str, Any]:
        now = self._clock()
        decorated = self._decorate_context(context or {}, now)
        result = {
            "state": self._state,
            "state_elapsed_sec": round(decorated["state_elapsed_sec"], 3),
            "risk_stable_sec": round(decorated["risk_stable_sec"], 3),
        }
        if self._last_transition:
            result["last_transition"] = {
                "from": self._last_transition.source,
                "to": self._last_transition.target,
                "reason": self._last_transition.reason,
                "timestamp": self._last_transition.timestamp,
            }
        return result

    def _transition(
        self,
        target: str,
        reason: dict[str, Any],
        context: dict[str, Any],
        now: float,
    ) -> None:
        if target not in self._states:
            raise ValueError(f"전환 대상 상태가 states에 없습니다: {target}")
        source = self._state
        self._run_actions("on_exit", context)
        self._state = target
        self._entered_at = now
        self._last_transition = Transition(source, target, deepcopy(reason), time.time())
        entered_context = self._decorate_context(context, now)
        self._run_actions("on_enter", entered_context)

    def _run_actions(self, phase: str, context: dict[str, Any]) -> None:
        for action in self._states[self._state].get(phase, []):
            self._action_handler(deepcopy(action), self._state, context)

    def _decorate_context(self, context: dict[str, Any], now: float) -> dict[str, Any]:
        decorated = dict(context)
        decorated["state"] = self._state
        decorated["state_elapsed_sec"] = max(0.0, now - self._entered_at)
        decorated["risk_stable_sec"] = max(0.0, now - self._risk_changed_at)
        return decorated

    def _matches(self, conditions: dict[str, Any], context: dict[str, Any]) -> bool:
        if "all" in conditions:
            if not all(self._matches(item, context) for item in conditions["all"]):
                return False
        if "any" in conditions:
            if not any(self._matches(item, context) for item in conditions["any"]):
                return False

        for expression, expected in conditions.items():
            if expression in {"all", "any"}:
                continue
            key, operator = self._split_expression(expression)
            if key not in context:
                return False
            try:
                if not self._OPERATORS[operator](context[key], expected):
                    return False
            except (TypeError, ValueError):
                return False
        return True

    def _split_expression(self, expression: str) -> tuple[str, str]:
        for operator in sorted(self._OPERATORS, key=len, reverse=True):
            suffix = f"_{operator}"
            if expression.endswith(suffix):
                return expression[: -len(suffix)], operator
        return expression, "eq"
