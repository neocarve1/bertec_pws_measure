from __future__ import annotations

import socket
from typing import Optional

from .app_config import TreadmillConnectionConfig


class TreadmillError(RuntimeError):
    """Raised when a treadmill command cannot be completed."""


class BaseTreadmillController:
    def __init__(self, config: TreadmillConnectionConfig) -> None:
        self.config = config
        self.connected = False
        self.current_speed_mps = 0.0
        self.current_acceleration_mps2 = config.default_acceleration_mps2

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False
        self.current_speed_mps = 0.0
        self.current_acceleration_mps2 = self.config.default_acceleration_mps2

    def set_speed(self, speed_mps: float, acceleration_mps2: Optional[float] = None) -> None:
        if not self.connected:
            raise TreadmillError("Treadmill is not connected.")
        self.current_speed_mps = self._clamp_speed(speed_mps)
        self.current_acceleration_mps2 = self._clamp_acceleration(acceleration_mps2)

    def stop(self) -> None:
        if self.connected:
            self.set_speed(0.0)

    def _clamp_speed(self, speed_mps: float) -> float:
        return min(max(speed_mps, 0.0), self.config.max_speed_mps)

    def _clamp_acceleration(self, acceleration_mps2: Optional[float]) -> float:
        requested = self.config.default_acceleration_mps2 if acceleration_mps2 is None else acceleration_mps2
        return min(max(requested, 0.0), self.config.max_acceleration_mps2)


class SimulatedTreadmillController(BaseTreadmillController):
    """Software-only treadmill used for GUI and algorithm validation."""


class TcpCommandTreadmillController(BaseTreadmillController):
    """Simple TCP command-template controller.

    The exact Bertec treadmill command protocol can differ by installation.
    This controller intentionally uses templates so the lab-specific command
    text can be configured without changing the PWS algorithm.
    """

    def __init__(self, config: TreadmillConnectionConfig) -> None:
        super().__init__(config)
        self._sock: Optional[socket.socket] = None

    def connect(self) -> None:
        try:
            self._sock = socket.create_connection(
                (self.config.host, self.config.port),
                timeout=self.config.timeout_s,
            )
        except OSError as exc:
            raise TreadmillError(f"Could not connect to treadmill: {exc}") from exc
        self.connected = True
        self.current_speed_mps = 0.0
        self.current_acceleration_mps2 = self.config.default_acceleration_mps2

    def disconnect(self) -> None:
        try:
            if self.connected:
                self.stop()
        finally:
            if self._sock is not None:
                try:
                    self._sock.close()
                finally:
                    self._sock = None
            self.connected = False
            self.current_speed_mps = 0.0
            self.current_acceleration_mps2 = self.config.default_acceleration_mps2

    def set_speed(self, speed_mps: float, acceleration_mps2: Optional[float] = None) -> None:
        if not self.connected or self._sock is None:
            raise TreadmillError("Treadmill is not connected.")
        safe_speed = self._clamp_speed(speed_mps)
        safe_acceleration = self._clamp_acceleration(acceleration_mps2)
        command = self.config.speed_command_template.format(
            speed=safe_speed,
            left=safe_speed,
            right=safe_speed,
            acceleration=safe_acceleration,
            accel=safe_acceleration,
        )
        self._send(command)
        self.current_speed_mps = safe_speed
        self.current_acceleration_mps2 = safe_acceleration

    def stop(self) -> None:
        if not self.connected or self._sock is None:
            return
        command = self.config.stop_command
        if command:
            self._send(command)
        self.current_speed_mps = 0.0
        self.current_acceleration_mps2 = self.config.default_acceleration_mps2

    def _send(self, command: str) -> None:
        if self._sock is None:
            raise TreadmillError("Treadmill socket is not open.")
        try:
            self._sock.sendall(command.encode(self.config.encoding))
        except OSError as exc:
            self.connected = False
            raise TreadmillError(f"Treadmill command failed: {exc}") from exc


def create_controller(config: TreadmillConnectionConfig) -> BaseTreadmillController:
    if config.simulation_mode:
        return SimulatedTreadmillController(config)
    return TcpCommandTreadmillController(config)
