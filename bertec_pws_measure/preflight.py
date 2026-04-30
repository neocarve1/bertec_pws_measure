from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from .app_config import TreadmillConnectionConfig
from .treadmill import BertecControlPanelController, _build_packet


ProgressCallback = Callable[["PreflightStepResult"], None]
AbortCallback = Callable[[], bool]


@dataclass(frozen=True)
class PreflightStepResult:
    name: str
    passed: bool
    message: str
    fields: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class PreflightResult:
    passed: bool
    steps: list[PreflightStepResult]


def bytes_to_hex(data: bytes, max_bytes: Optional[int] = None) -> str:
    view = data if max_bytes is None else data[:max_bytes]
    suffix = "" if max_bytes is None or len(data) <= max_bytes else " ..."
    return view.hex(" ") + suffix


def run_packet_test(
    speed_mps: float,
    accel_mps2: float,
    incline_deg: float = 0.0,
) -> PreflightStepResult:
    packet = _build_packet(speed_mps, accel_mps2, incline_deg=incline_deg)
    errors: list[str] = []
    fields: dict[str, object] = {
        "packet_bytes": len(packet),
        "speed_mps": round(speed_mps, 4),
        "accel_mps2": round(accel_mps2, 4),
        "incline_deg": round(incline_deg, 2),
        "tx_hex": bytes_to_hex(packet, max_bytes=40),
    }

    if len(packet) != BertecControlPanelController._PACKET_SIZE:
        errors.append(f"packet length is {len(packet)}, expected 64")

    try:
        cmd, *values = struct.unpack(">B 4h 4h h 4h 4h h", packet[:37])
    except struct.error as exc:
        errors.append(f"packet unpack failed: {exc}")
    else:
        speeds = values[0:4]
        accels = values[4:8]
        incline = values[8]
        speed_comp = values[9:13]
        accel_comp = values[13:17]
        incline_comp = values[17]
        expected_speed_mm = int(round(speed_mps * 1000))
        expected_accel_mm = int(round(accel_mps2 * 1000))
        expected_accel_mm = max(
            BertecControlPanelController._MIN_ACCEL_MM,
            min(BertecControlPanelController._MAX_ACCEL_MM, expected_accel_mm),
        )
        expected_speed_mm = max(
            -BertecControlPanelController._MAX_SPEED_MM,
            min(BertecControlPanelController._MAX_SPEED_MM, expected_speed_mm),
        )
        expected_incline = max(0, min(1500, int(round(incline_deg * 100))))

        fields.update(
            {
                "cmd": cmd,
                "speeds_mm": speeds,
                "accels_mm": accels,
                "incline": incline,
                "speed_complement": speed_comp,
                "accel_complement": accel_comp,
                "incline_complement": incline_comp,
            }
        )
        if cmd != BertecControlPanelController._CMD_BYTE:
            errors.append(f"format byte is {cmd}, expected 0")
        if speeds != [expected_speed_mm, expected_speed_mm, 0, 0]:
            errors.append(f"speed slots are {speeds}, expected tied belts")
        if accels != [expected_accel_mm, expected_accel_mm, 0, 0]:
            errors.append(f"accel slots are {accels}, expected tied belts")
        if incline != expected_incline:
            errors.append(f"incline field is {incline}, expected {expected_incline}")
        if packet[19:37] != bytes((~b) & 0xFF for b in packet[1:19]):
            errors.append("complement bytes do not match byte-wise 1's complement")
        if any(packet[37:]):
            errors.append("padding bytes are not zero")

    if errors:
        return PreflightStepResult("Packet Test", False, "; ".join(errors), fields)
    return PreflightStepResult(
        "Packet Test",
        True,
        f"64-byte tied-belt packet OK; incline command={incline_deg:.2f} deg.",
        fields,
    )


def run_tcp_probe(
    config: TreadmillConnectionConfig,
    accel_mps2: float = 0.10,
    incline_deg: float = 0.0,
) -> PreflightStepResult:
    sock: Optional[socket.socket] = None
    try:
        sock = socket.create_connection((config.host, config.port), timeout=config.timeout_s)
        sock.settimeout(config.timeout_s)
        stop_packet = _build_packet(0.0, accel_mps2, incline_deg=incline_deg)
        before_feedback = _drain_feedback(sock, config.timeout_s, wait_s=0.15)
        sock.sendall(stop_packet)
        after_feedback = _drain_feedback(sock, config.timeout_s, wait_s=0.35)
        feedback = before_feedback + after_feedback
        return PreflightStepResult(
            "TCP Probe",
            True,
            "Connected and sent a zero-speed setpoint.",
            {
                "host": config.host,
                "port": config.port,
                "incline_deg": round(incline_deg, 2),
                "stop_tx_hex": bytes_to_hex(stop_packet, max_bytes=40),
                "feedback_packets": len(feedback),
                "feedback_hex": bytes_to_hex(feedback[-1]) if feedback else "",
            },
        )
    except OSError as exc:
        return PreflightStepResult(
            "TCP Probe",
            False,
            f"Bertec Control Panel TCP probe failed: {exc}",
            {"host": config.host, "port": config.port, "incline_deg": round(incline_deg, 2)},
        )
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def run_bench_test(
    config: TreadmillConnectionConfig,
    bench_speed_mps: float = 0.05,
    accel_mps2: float = 0.10,
    bench_duration_s: float = 3.0,
    incline_deg: float = 0.0,
    abort_requested: Optional[AbortCallback] = None,
) -> PreflightStepResult:
    sock: Optional[socket.socket] = None
    bench_started = False
    try:
        sock = socket.create_connection((config.host, config.port), timeout=config.timeout_s)
        sock.settimeout(config.timeout_s)
        stop_packet = _build_packet(0.0, accel_mps2, incline_deg=incline_deg)
        bench_packet = _build_packet(bench_speed_mps, accel_mps2, incline_deg=incline_deg)
        _drain_feedback(sock, config.timeout_s, wait_s=0.15)
        sock.sendall(stop_packet)
        _drain_feedback(sock, config.timeout_s, wait_s=0.20)
        if abort_requested is not None and abort_requested():
            return PreflightStepResult("Bench Test", False, "Bench test aborted before motion.")
        sock.sendall(bench_packet)
        bench_started = True
        deadline = time.monotonic() + bench_duration_s
        while time.monotonic() < deadline:
            if abort_requested is not None and abort_requested():
                raise RuntimeError("Bench test aborted by user.")
            time.sleep(0.05)
        sock.sendall(stop_packet)
        bench_started = False
        feedback = _drain_feedback(sock, config.timeout_s, wait_s=0.35)
        return PreflightStepResult(
            "Bench Test",
            True,
            "Low-speed tied-belt command sent and stop packet sent.",
            {
                "speed_mps": round(bench_speed_mps, 4),
                "duration_s": round(bench_duration_s, 2),
                "accel_mps2": round(accel_mps2, 4),
                "incline_deg": round(incline_deg, 2),
                "bench_tx_hex": bytes_to_hex(bench_packet, max_bytes=40),
                "feedback_packets": len(feedback),
                "feedback_hex": bytes_to_hex(feedback[-1]) if feedback else "",
            },
        )
    except (OSError, RuntimeError) as exc:
        stop_error = ""
        if bench_started and sock is not None:
            try:
                sock.sendall(_build_packet(0.0, accel_mps2, incline_deg=incline_deg))
            except OSError as stop_exc:
                stop_error = f" Stop packet also failed: {stop_exc}"
        return PreflightStepResult(
            "Bench Test",
            False,
            f"Bench test failed: {exc}.{stop_error}",
            {"speed_mps": round(bench_speed_mps, 4), "duration_s": round(bench_duration_s, 2)},
        )
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def run_preflight_sequence(
    config: TreadmillConnectionConfig,
    bench_speed_mps: float = 0.05,
    accel_mps2: float = 0.10,
    bench_duration_s: float = 3.0,
    incline_deg: float = 0.0,
    progress: Optional[ProgressCallback] = None,
    abort_requested: Optional[AbortCallback] = None,
) -> PreflightResult:
    results: list[PreflightStepResult] = []

    def record(result: PreflightStepResult) -> None:
        results.append(result)
        if progress is not None:
            progress(result)

    packet_result = run_packet_test(bench_speed_mps, accel_mps2, incline_deg=incline_deg)
    record(packet_result)
    if not packet_result.passed:
        return PreflightResult(False, results)

    if abort_requested is not None and abort_requested():
        record(PreflightStepResult("TCP Probe", False, "Preflight aborted before TCP connect."))
        return PreflightResult(False, results)

    tcp_result = run_tcp_probe(config, accel_mps2=accel_mps2, incline_deg=incline_deg)
    record(tcp_result)
    if not tcp_result.passed:
        return PreflightResult(False, results)

    if abort_requested is not None and abort_requested():
        record(PreflightStepResult("Bench Test", False, "Preflight aborted before bench motion."))
        return PreflightResult(False, results)
    record(
        run_bench_test(
            config,
            bench_speed_mps=bench_speed_mps,
            accel_mps2=accel_mps2,
            bench_duration_s=bench_duration_s,
            incline_deg=incline_deg,
            abort_requested=abort_requested,
        )
    )

    return PreflightResult(all(step.passed for step in results), results)


def _drain_feedback(sock: socket.socket, timeout_s: float, wait_s: float) -> list[bytes]:
    chunks: list[bytes] = []
    deadline = time.monotonic() + wait_s
    sock.setblocking(False)
    try:
        while time.monotonic() < deadline:
            try:
                chunk = sock.recv(BertecControlPanelController._FEEDBACK_PACKET_SIZE)
            except BlockingIOError:
                time.sleep(0.02)
                continue
            except OSError:
                break
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        sock.setblocking(True)
        sock.settimeout(timeout_s)
    return chunks
