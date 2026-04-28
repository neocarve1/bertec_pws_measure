from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional

from qtpy.QtCore import QObject, QTimer, Signal

from .app_config import CONDITION_SPECS, ConditionFlag, ConditionSpec, MeasurementConfig


class SearchDirection(str, Enum):
    ASCENDING = "ascending"
    DESCENDING = "descending"

    @property
    def label(self) -> str:
        return {
            SearchDirection.ASCENDING: "상승 탐색",
            SearchDirection.DESCENDING: "하강 탐색",
        }[self]


class MeasurementPhase(str, Enum):
    IDLE = "idle"
    ASCENDING = "ascending"
    DESCENDING = "descending"
    TRANSITION = "transition"
    COMPLETE = "complete"


@dataclass(frozen=True)
class SelectionRecord:
    direction: str
    direction_label: str
    sweep_index: int
    speed_mps: float
    selected_at: str


class PwsMeasurementEngine(QObject):
    speed_requested = Signal(float)
    state_changed = Signal(object)
    selection_recorded = Signal(object)
    completed = Signal(object)
    stopped = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._advance_speed)

        self._transition_timer = QTimer(self)
        self._transition_timer.setSingleShot(True)
        self._transition_timer.timeout.connect(self._finish_transition)

        self._config = MeasurementConfig()
        self._condition: Optional[ConditionFlag] = None
        self._spec: Optional[ConditionSpec] = None
        self._phase = MeasurementPhase.IDLE
        self._current_speed_mps = 0.0
        self._low_start_mps = 0.0
        self._high_start_mps = 0.0
        self._next_direction: Optional[SearchDirection] = None
        self._selections: List[SelectionRecord] = []
        self._ascending_count = 0
        self._descending_count = 0

    @property
    def running(self) -> bool:
        return self._phase in {
            MeasurementPhase.ASCENDING,
            MeasurementPhase.DESCENDING,
            MeasurementPhase.TRANSITION,
        }

    @property
    def phase(self) -> MeasurementPhase:
        return self._phase

    @property
    def selections(self) -> List[Dict[str, object]]:
        return [asdict(item) for item in self._selections]

    def start(self, condition: ConditionFlag, config: MeasurementConfig) -> None:
        if self.running:
            raise RuntimeError("PWS measurement is already running.")
        self._config = config
        self._condition = condition
        self._spec = CONDITION_SPECS[condition]
        self._low_start_mps = (
            config.low_start_mps if config.low_start_mps is not None else self._spec.low_start_mps
        )
        self._high_start_mps = (
            config.high_start_mps if config.high_start_mps is not None else self._spec.high_start_mps
        )
        self._selections = []
        self._ascending_count = 0
        self._descending_count = 0
        self._begin_search(SearchDirection.ASCENDING)

    def cancel(self, reason: str = "PWS measurement cancelled.") -> None:
        if not self.running:
            return
        self._hold_timer.stop()
        self._transition_timer.stop()
        self._phase = MeasurementPhase.IDLE
        self.stopped.emit(reason)
        self._emit_state(reason)

    def select_current_speed(self) -> bool:
        if self._phase == MeasurementPhase.ASCENDING:
            self._record_selection(SearchDirection.ASCENDING)
            self._begin_transition(SearchDirection.DESCENDING)
            return True
        if self._phase == MeasurementPhase.DESCENDING:
            self._record_selection(SearchDirection.DESCENDING)
            if self._ascending_count >= self._config.sweeps_per_direction and (
                self._descending_count >= self._config.sweeps_per_direction
            ):
                self._complete()
            else:
                self._begin_transition(SearchDirection.ASCENDING)
            return True
        return False

    def _begin_search(self, direction: SearchDirection) -> None:
        if self._spec is None:
            return
        self._transition_timer.stop()
        self._hold_timer.stop()
        self._next_direction = None
        if direction == SearchDirection.ASCENDING:
            expected_phase = MeasurementPhase.ASCENDING
            self._phase = expected_phase
            self._current_speed_mps = self._clamp_speed(self._low_start_mps)
            sweep_index = self._ascending_count + 1
            message = (
                f"상승 탐색 {sweep_index}/{self._config.sweeps_per_direction} 시작: "
                f"{self._current_speed_mps:.2f} m/s에서 시작합니다."
            )
        else:
            expected_phase = MeasurementPhase.DESCENDING
            self._phase = expected_phase
            self._current_speed_mps = self._clamp_speed(self._high_start_mps)
            sweep_index = self._descending_count + 1
            message = (
                f"하강 탐색 {sweep_index}/{self._config.sweeps_per_direction} 시작: "
                f"{self._current_speed_mps:.2f} m/s에서 시작합니다."
            )
        self.speed_requested.emit(self._current_speed_mps)
        if self._phase != expected_phase:
            return
        self._emit_state(message)
        self._hold_timer.start(self._config.hold_seconds * 1000)

    def _advance_speed(self) -> None:
        if self._phase == MeasurementPhase.ASCENDING:
            self._current_speed_mps = self._clamp_speed(
                self._current_speed_mps + self._config.speed_step_mps
            )
            message = (
                f"상승 탐색 속도 변경: {self._current_speed_mps:.2f} m/s. "
                f"{self._config.hold_seconds}초 유지합니다."
            )
        elif self._phase == MeasurementPhase.DESCENDING:
            self._current_speed_mps = self._clamp_speed(
                self._current_speed_mps - self._config.speed_step_mps
            )
            message = (
                f"하강 탐색 속도 변경: {self._current_speed_mps:.2f} m/s. "
                f"{self._config.hold_seconds}초 유지합니다."
            )
        else:
            return
        self.speed_requested.emit(self._current_speed_mps)
        if self._phase not in {MeasurementPhase.ASCENDING, MeasurementPhase.DESCENDING}:
            return
        self._emit_state(message)
        self._hold_timer.start(self._config.hold_seconds * 1000)

    def _record_selection(self, direction: SearchDirection) -> None:
        self._hold_timer.stop()
        if direction == SearchDirection.ASCENDING:
            self._ascending_count += 1
            sweep_index = self._ascending_count
        else:
            self._descending_count += 1
            sweep_index = self._descending_count

        record = SelectionRecord(
            direction=direction.value,
            direction_label=direction.label,
            sweep_index=sweep_index,
            speed_mps=round(self._current_speed_mps, 4),
            selected_at=datetime.now().strftime("%H:%M:%S"),
        )
        self._selections.append(record)
        self.selection_recorded.emit(asdict(record))

    def _begin_transition(self, next_direction: SearchDirection) -> None:
        if self._spec is None:
            return
        self._phase = MeasurementPhase.TRANSITION
        self._next_direction = next_direction
        if next_direction == SearchDirection.DESCENDING:
            target_speed = self._high_start_mps
            message = (
                "선택 속도가 기록되었습니다. 하강 탐색으로 전환됩니다. "
                f"{self._config.transition_seconds}초 후 감소 시작 속도 "
                f"{target_speed:.2f} m/s로 증가합니다."
            )
        else:
            target_speed = self._low_start_mps
            message = (
                "선택 속도가 기록되었습니다. 상승 탐색으로 전환됩니다. "
                f"{self._config.transition_seconds}초 후 상승 탐색 기준 속도 "
                f"{target_speed:.2f} m/s로 전환됩니다."
            )
        self._emit_state(message)
        self._transition_timer.start(self._config.transition_seconds * 1000)

    def _finish_transition(self) -> None:
        if self._next_direction is None:
            return
        self._begin_search(self._next_direction)

    def _complete(self) -> None:
        self._hold_timer.stop()
        self._transition_timer.stop()
        self._phase = MeasurementPhase.COMPLETE
        selected_speeds = [item.speed_mps for item in self._selections]
        median_speed = float(statistics.median(selected_speeds))
        payload = {
            "condition": self._condition.value if self._condition else "",
            "median_speed_mps": round(median_speed, 4),
            "selections": self.selections,
        }
        self._emit_state(f"PWS 측정 완료: 중앙값 {median_speed:.2f} m/s")
        self.completed.emit(payload)
        self._phase = MeasurementPhase.IDLE

    def _clamp_speed(self, speed_mps: float) -> float:
        return min(max(speed_mps, self._config.min_speed_mps), self._config.max_speed_mps)

    def _emit_state(self, message: str) -> None:
        self.state_changed.emit(
            {
                "phase": self._phase.value,
                "message": message,
                "current_speed_mps": round(self._current_speed_mps, 4),
                "ascending_count": self._ascending_count,
                "descending_count": self._descending_count,
            }
        )
