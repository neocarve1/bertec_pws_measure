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

    구형 Bertec instrumented treadmill의 ``Treadmill Control Panel``과
    TCP/4000 으로 통신한다. 패킷 사양(64 byte setpoint)은 NI 포럼에 첨부된
    Bertec 공식 help 문서와 willpower2727 MATLAB 툴박스에서 검증되었다.

    Setpoint packet (PC → Bertec, 64 bytes, **big-endian / network byte order**):
      Byte  0      : uint8   format byte (0x00 = setpoint)
      Bytes 1–8    : int16×4 belt speeds        [right, left, 0, 0]   (mm/s)
      Bytes 9–16   : int16×4 belt accelerations [right, left, 0, 0]   (mm/s²)
      Bytes 17–18  : int16   incline (1/100°, ≥0)
      Bytes 19–26  : int16×4 speed complement   (byte-wise 1's complement)
      Bytes 27–34  : int16×4 accel complement   (byte-wise 1's complement)
      Bytes 35–36  : int16   incline complement (byte-wise 1's complement)
      Bytes 37–63  : uint8×27 zero padding

    Feedback packet (Bertec → PC, 32 bytes):
      uint8 format + int16×4 belt speeds + int16 incline + 21 byte padding.
    송신 후에는 OS recv 버퍼가 차지 않도록 32 byte 단위로 비워준다.
    """

    _CMD_BYTE = 0x00  # Bertec spec: setpoint format = 0
    _PACKET_SIZE = 64
    _FEEDBACK_PACKET_SIZE = 32
    # `>` = big-endian (네트워크 바이트 순서)
    _STRUCT_FMT = ">B 4h 4h h 4h 4h h"

    # mm/s, mm/s² 단위 한계 (Bertec 사양 + MATLAB getPayload.m 검증)
    _MAX_SPEED_MM = 6500
    _MIN_ACCEL_MM = 1
    _MAX_ACCEL_MM = 3000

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
        self._drain_feedback()
        self._send(_build_packet(safe_speed, safe_accel))
        self._drain_feedback()
        self.current_speed_mps = safe_speed
        self.current_acceleration_mps2 = safe_accel

    def stop(self) -> None:
        if not self.connected or self._sock is None:
            return
        self._drain_feedback()
        self._send(_build_packet(0.0, self.config.default_acceleration_mps2))
        self._drain_feedback()
        self.current_speed_mps = 0.0

    def _send(self, data: bytes) -> None:
        if self._sock is None:
            raise TreadmillError("소켓이 열려 있지 않습니다.")
        try:
            self._sock.sendall(data)
        except OSError as exc:
            self.connected = False
            raise TreadmillError(f"명령 전송 실패: {exc}") from exc

    def _drain_feedback(self) -> None:
        # Bertec이 32 byte feedback을 반복 송신하므로 OS 버퍼를 비우지 않으면
        # 다음 setpoint가 거부될 수 있다. non-blocking으로 수신 버퍼를 비운다.
        if self._sock is None:
            return
        try:
            self._sock.setblocking(False)
            while True:
                try:
                    chunk = self._sock.recv(self._FEEDBACK_PACKET_SIZE)
                except (BlockingIOError, OSError):
                    break
                if not chunk:
                    break
        finally:
            try:
                self._sock.setblocking(True)
                self._sock.settimeout(self.config.timeout_s)
            except OSError:
                pass


def _build_packet(speed_mps: float, accel_mps2: float) -> bytes:
    """Build a 64-byte Bertec Control Panel setpoint packet (big-endian)."""

    # m/s → mm/s, m/s² → mm/s² 로 환산
    speed_mm = int(round(speed_mps * 1000))
    accel_mm = int(round(accel_mps2 * 1000))

    # 장비 사양 한계로 saturation
    max_speed = BertecControlPanelController._MAX_SPEED_MM
    speed_mm = max(-max_speed, min(max_speed, speed_mm))
    if accel_mm < BertecControlPanelController._MIN_ACCEL_MM:
        accel_mm = BertecControlPanelController._MIN_ACCEL_MM
    accel_mm = min(accel_mm, BertecControlPanelController._MAX_ACCEL_MM)

    # 슬롯 의미: [right, left, 0, 0]. 본 GUI는 좌우 동일 속도이므로 두 자리에 같은 값.
    speeds = [speed_mm, speed_mm, 0, 0]
    accels = [accel_mm, accel_mm, 0, 0]
    incline = 0

    # 본체 9개 int16 (4 speeds + 4 accels + 1 incline)
    body = struct.pack(
        ">B 4h 4h h",
        BertecControlPanelController._CMD_BYTE,
        *speeds,
        *accels,
        incline,
    )
    # complement는 본체의 9개 int16 영역(18 byte)에 대한 byte-wise 1's complement
    body_int16 = body[1:]  # format byte 제외
    complement = bytes((~b) & 0xFF for b in body_int16)

    packet = body + complement
    return packet + b"\x00" * (BertecControlPanelController._PACKET_SIZE - len(packet))


def create_controller(config: TreadmillConnectionConfig) -> BaseTreadmillController:
    if config.simulation_mode:
        return SimulatedTreadmillController(config)
    return BertecControlPanelController(config)
