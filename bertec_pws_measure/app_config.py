from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Optional, Tuple


class ConditionFlag(str, Enum):
    LEVEL = "level"
    UPHILL = "uphill"
    DOWNHILL = "downhill"


@dataclass(frozen=True)
class ConditionSpec:
    flag: ConditionFlag
    label: str
    grade_label: str
    low_start_mps: float
    high_start_mps: float
    expected_range_mps: Tuple[float, float]


CONDITION_ORDER = [
    ConditionFlag.LEVEL,
    ConditionFlag.UPHILL,
    ConditionFlag.DOWNHILL,
]

CONDITION_SPECS: Dict[ConditionFlag, ConditionSpec] = {
    ConditionFlag.LEVEL: ConditionSpec(
        flag=ConditionFlag.LEVEL,
        label="평지",
        grade_label="평지",
        low_start_mps=0.70,
        high_start_mps=1.60,
        expected_range_mps=(1.10, 1.40),
    ),
    ConditionFlag.UPHILL: ConditionSpec(
        flag=ConditionFlag.UPHILL,
        label="오르막 15도",
        grade_label="오르막",
        low_start_mps=0.35,
        high_start_mps=0.90,
        expected_range_mps=(0.55, 0.80),
    ),
    ConditionFlag.DOWNHILL: ConditionSpec(
        flag=ConditionFlag.DOWNHILL,
        label="내리막 15도",
        grade_label="내리막",
        low_start_mps=0.40,
        high_start_mps=1.10,
        expected_range_mps=(0.65, 1.00),
    ),
}


@dataclass(frozen=True)
class MeasurementConfig:
    speed_step_mps: float = 0.03
    hold_seconds: int = 10
    transition_seconds: int = 3
    sweeps_per_direction: int = 3
    min_speed_mps: float = 0.0
    max_speed_mps: float = 2.0
    default_acceleration_mps2: float = 0.1
    max_acceleration_mps2: float = 1.0
    low_start_mps: Optional[float] = None
    high_start_mps: Optional[float] = None


@dataclass(frozen=True)
class TreadmillConnectionConfig:
    host: str = "127.0.0.1"
    port: int = 4000
    simulation_mode: bool = True
    timeout_s: float = 2.0
    encoding: str = "ascii"
    max_speed_mps: float = 2.0
    max_acceleration_mps2: float = 1.0
    max_incline_deg: float = 15.0
    default_incline_deg: float = 0.0
    default_acceleration_mps2: float = 0.1
    speed_command_template: str = "SET_SPEED {left:.3f} {right:.3f} {acceleration:.3f}\n"
    stop_command: str = "STOP\n"


def format_speed(speed_mps: float) -> str:
    return f"{speed_mps:.2f} m/s"


def format_acceleration(acceleration_mps2: float) -> str:
    return f"{acceleration_mps2:.2f} m/s^2"


def expected_range_text(spec: ConditionSpec) -> str:
    low, high = spec.expected_range_mps
    return f"{low:.2f}-{high:.2f} m/s"
