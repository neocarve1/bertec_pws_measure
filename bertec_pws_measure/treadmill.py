from __future__ import annotations

import socket
import struct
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


class BertecControlPanelController(BaseTreadmillController):
    """Bertec Treadmill Control Panel (legacy) controller.

    Communicates via TCP on port 4000 using a 64-byte binary packet.

    Packet layout (little-endian, 64 bytes total):
      Byte  0      : uint8   command byte (0x01)
      Bytes 1–8    : int16×4 belt speeds [L, R, L, R] in mm/s
      Bytes 9–16   : int16×4 accelerations [×4] in mm/s²
      Bytes 17–18  : int16   incline (unused, 0)
      Bytes 19–26  : int16×4 speed complements (bitwise NOT of each speed)
      Bytes 27–34  : int16×4 accel complements (bitwise NOT of each accel)
      Bytes 35–36  : int16   incline complement (bitwise NOT of incline)
      Bytes 37–63  : uint8×27 zero padding

    Speed unit  : mm/s  (multiply m/s × 1000)
    Accel unit  : mm/s² (multiply m/s² × 1000)
    """

    _CMD_BYTE = 0x01
    _PACKET_SIZE = 64
    # struct format: 1B + 4h speeds + 4h accels + 1h incline +
    #                4h speed_comp + 4h accel_comp + 1h incline_comp = 37 bytes
    # then 27 bytes zero-padding appended manually
    _STRUCT_FMT = "<B 4h 4h h 4h 4h h"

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
            raise TreadmillError(f"Bertec Control Panel 연결 실패: {exc}") from exc
        self.connected = True
        self.current_speed_mps = 0.0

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

    def set_speed(self, speed_mps: float, acceleration_mps2: Optional[float] = None) -> None:
        if not self.connected or self._sock is None:
            raise TreadmillError("Treadmill이 연결되지 않았습니다.")
        safe_speed = self._clamp_speed(speed_mps)
        safe_accel = self._clamp_acceleration(acceleration_mps2)
        self._send(_build_packet(safe_speed, safe_accel))
        self.current_speed_mps = safe_speed
        self.current_acceleration_mps2 = safe_accel

    def stop(self) -> None:
        if not self.connected or self._sock is None:
            return
        self._send(_build_packet(0.0, self.config.default_acceleration_mps2))
        self.current_speed_mps = 0.0

    def _send(self, data: bytes) -> None:
        if self._sock is None:
            raise TreadmillError("소켓이 열려 있지 않습니다.")
        try:
            self._sock.sendall(data)
        except OSError as exc:
            self.connected = False
            raise TreadmillError(f"명령 전송 실패: {exc}") from exc


def _build_packet(speed_mps: float, accel_mps2: float) -> bytes:
    """Build a 64-byte Bertec Control Panel command packet.

    Both belts (left/right) receive the same speed and acceleration.
    Speed and acceleration are converted from m/s → mm/s (×1000).
    Complement fields are bitwise NOT of the original int16 values.
    """
    speed_mm = int(round(speed_mps * 1000))
    accel_mm = int(round(accel_mps2 * 1000))

    # Clamp to int16 range
    speed_mm = max(-32768, min(32767, speed_mm))
    accel_mm = max(-32768, min(32767, accel_mm))

    speeds = [speed_mm, speed_mm, speed_mm, speed_mm]   # L, R, L, R
    accels = [accel_mm, accel_mm, accel_mm, accel_mm]
    incline = 0

    # Bitwise NOT reinterpreted as signed int16
    speed_comp = [~s for s in speeds]
    accel_comp = [~a for a in accels]
    incline_comp = ~incline

    header = struct.pack(
        BertecControlPanelController._STRUCT_FMT,
        BertecControlPanelController._CMD_BYTE,
        *speeds,
        *accels,
        incline,
        *speed_comp,
        *accel_comp,
        incline_comp,
    )
    # struct.calcsize("<B 4h 4h h 4h 4h h") == 37, pad to 64
    return header + b"\x00" * (BertecControlPanelController._PACKET_SIZE - len(header))


def create_controller(config: TreadmillConnectionConfig) -> BaseTreadmillController:
    if config.simulation_mode:
        return SimulatedTreadmillController(config)
    return BertecControlPanelController(config)
