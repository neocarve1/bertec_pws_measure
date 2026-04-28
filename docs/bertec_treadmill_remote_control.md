# Bertec Instrumented Treadmill — Remote Control 정리

본 문서는 구형 Bertec instrumented treadmill (FIT5 이전 세대)의 원격 제어
구조, 알려진 문제, 실제 동작하는 패킷 사양과 본 프로젝트 구현/수정 이력을
정리한 기록입니다. 이후 PWS 측정 GUI(`bertec_pws_measure`)를 새 장비·새
환경에서 검증할 때 가장 먼저 참고할 자료로 사용합니다.

작성: 2026-04-29

---

## 1. 신형(FIT5) vs 구형 — Python 사용 가능 여부

| 항목 | 신형 FIT5 / Kinamoto | 구형 Treadmill Control Panel (1.x) |
|------|----------------------|-------------------------------------|
| 공식 “Python API” 명시 | O ([Bertec FIT5 블로그](https://bertec.com/blog/the-bertec-fit5-advanced-instrumented-treadmill-for-precise-gait-analysis-and-biomechanics-research), [Bertec Software 페이지](https://www.bertec.com/software)) | X (공식 Python SDK 없음) |
| 통신 수단 | Remote Control API (Workspace 통합) | TCP/IP 4000 포트 + 64 byte setpoint 패킷 |
| Python 구현 가능성 | 공식 지원 | **가능** — 패킷 규격을 직접 직렬화/역직렬화하면 됨 |
| 실제 사용 사례 | Shih (2023), Bertec 공식 예시 | [PMC — Novel velocity estimation... J Neuroeng Rehabil 2021](https://pmc.ncbi.nlm.nih.gov/articles/PMC7866478/) "We wrote custom **Python 2.7** code using the equipment’s API" + ROS |
| MATLAB 사례 | — | [willpower2727/HMRL-Matlab-Treadmill-Functions](https://github.com/willpower2727/HMRL-Matlab-Treadmill-Functions), [smsong/self-paced-treadmill](https://github.com/smsong/self-paced-treadmill) |
| LabVIEW 사례 | — | [NI Community — Bertec Force Treadmill Remote Control](https://forums.ni.com/t5/LabVIEW/Bertec-Force-Treadmill-Remote-Control/td-p/3776869) |

**결론**: “구형은 MATLAB만 / 신형만 Python”은 **부분적으로만** 맞습니다. 공식
Python SDK는 FIT5에만 있지만, **구형도 TCP 패킷 규격이 공개되어** Python·
LabVIEW·MATLAB 어디서든 구현 가능하고 학술적으로 검증된 사례가 있습니다.

---

## 2. 이론·배경 — 구형 Treadmill Control Panel 통신 구조

- Bertec PC에서 **Treadmill Control Panel** 프로그램이 **TCP 서버** 역할.
- 외부 클라이언트(어떤 언어든)가 **Control Panel과 TCP/4000으로 연결**해서
  64 byte setpoint 패킷을 보내고, 32 byte feedback 패킷을 읽음.
- 패킷 규격은 **언어와 무관**하므로 같은 byte 열만 만들 수 있으면 호환됨.

### 2.1 PC 측(장비측) 사전 설정

1. Treadmill ON
2. **Treadmill Control Panel** 실행
3. `Settings…` → `Remote Control` / `TCP/IP` 활성화
4. **포트 4000** 열기 (`Enable Remote Control`)

출처:
- [willpower2727/HMRL-Matlab-Treadmill-Functions README](https://github.com/willpower2727/HMRL-Matlab-Treadmill-Functions)
- [smsong/self-paced-treadmill README](https://github.com/smsong/self-paced-treadmill)
- [NI Community — Bertec Force Treadmill Remote Control](https://forums.ni.com/t5/LabVIEW/Bertec-Force-Treadmill-Remote-Control/td-p/3776869)

### 2.2 Setpoint Packet (PC → Bertec, 64 bytes, **big-endian**)

```c
uint8_t  format = 0;                                 //   1 byte
int16_t  belt_speed[4]                = { 0x7D0, 0x3E8, 0, 0 };   // 8  (right=2.0 m/s, left=1.0 m/s 예)
int16_t  belt_acceleration[4]         = { 0xFA,  0x1F4, 0, 0 };   // 8  (right=0.25, left=0.5 m/s^2 예)
int16_t  incline_angle                = 0;                        // 2
int16_t  belt_speed_complement[4]     = { 0xF82F, 0xFC17, 0xFFFF, 0xFFFF };  // 8
int16_t  belt_acceleration_complement[4] = { 0xFF05, 0xFE0B, 0xFFFF, 0xFFFF }; // 8
int16_t  incline_angle_complement     = 0xFFFF;                   // 2
uint8_t  padding[27];                                             // 27
```

- **단위**: speed `mm/s`, accel `mm/s²`, incline `1/100°` (200 = 2.00°).
- **인덱스 의미**: `[0] = right`, `[1] = left`, `[2], [3] = 0`.
- **Complement**: 본체 9개 int16(18 byte) 영역에 대한 **byte-wise 1’s
  complement** (`(~b) & 0xFF`).
- **Endianness**: **big-endian / network byte order (MSB first)**.
- **Range** (MATLAB 툴박스 `getPayload.m` 검증):
  - speed: `±6500 mm/s`
  - accel: `1 ~ 3000 mm/s²` (아래로 saturate, 위로도 saturate)
  - incline: `0 ~ 1500` (0~15°, 음수 거부)

### 2.3 Feedback Packet (Bertec → PC, 32 bytes)

```
uint8  format
int16  speeds[4]    // 현재 측정된 좌우 벨트 속도 (mm/s)
int16  incline      // 현재 incline (1/100°)
uint8  padding[21]
```

- 가속도는 회신에 포함되지 않음.
- Bertec은 일정 주기로 feedback을 송신. **OS recv 버퍼를 비우지 않으면
  다음 setpoint를 거부할 수 있음** (NI 포럼 보고).

---

## 3. 알려진 핵심 문제

| 문제 | 원인 | 대응 |
|------|------|------|
| Setpoint가 무시됨 | `format` byte 오류 | 반드시 `0x00` (setpoint) |
| 명령이 임의로 깨짐 | endianness 오류 | **big-endian** (`>` in `struct.pack`) |
| 일정 시간 후 명령 거부 | feedback 버퍼 누적 | 매 명령 전·후 32-byte 단위 **non-blocking drain** |
| 가속도 명령 무시 | `accel < 1 mm/s²` | `[1, 3000] mm/s²` saturation |
| 좌·우 비대칭 시 인덱스 혼동 | `[L, R, …]` 으로 잘못 둠 | **`[right, left, 0, 0]`** 표준 사용 |
| 동시에 패킷 송수신 충돌 | 장비가 송신 중 들어온 패킷 거부 | 명령 간 짧은 간격(예 ≥ 5–10 ms) + drain |

---

## 4. 실무적 구현 방법 (Python)

### 4.1 가장 단순한 흐름

1. Bertec PC에서 Control Panel을 켜고 TCP/4000 활성화.
2. Python에서 `socket.create_connection((host, 4000), timeout=…)`.
3. setpoint 패킷을 **big-endian**으로 직렬화하여 `sendall()`.
4. 매 명령 전·후로 32 byte 단위 `recv` non-blocking drain (feedback 정리).
5. 종료 시 `0.0 m/s` setpoint 후 `close()`.

### 4.2 패킷 빌더 (참고 코드 구조)

```python
import struct

CMD_BYTE        = 0x00      # setpoint
PACKET_SIZE     = 64
MAX_SPEED_MM    = 6500
MIN_ACCEL_MM    = 1
MAX_ACCEL_MM    = 3000

def build_packet(speed_mps: float, accel_mps2: float) -> bytes:
    speed_mm = max(-MAX_SPEED_MM, min(MAX_SPEED_MM, int(round(speed_mps * 1000))))
    accel_mm = max(MIN_ACCEL_MM, min(MAX_ACCEL_MM, int(round(accel_mps2 * 1000))))

    speeds  = [speed_mm, speed_mm, 0, 0]   # [right, left, 0, 0]
    accels  = [accel_mm, accel_mm, 0, 0]
    incline = 0

    body = struct.pack(">B 4h 4h h", CMD_BYTE, *speeds, *accels, incline)
    complement = bytes((~b) & 0xFF for b in body[1:])  # byte-wise 1's complement
    packet = body + complement
    return packet + b"\x00" * (PACKET_SIZE - len(packet))
```

### 4.3 검증 — Bertec 공식 예시와 byte 단위 일치

`speed = 2.0 m/s, accel = 0.5 m/s²` 입력 시 본 구조로 만든 패킷을 `struct`로
역직렬화하면 다음 값이 나오며, NI 포럼에 첨부된 Bertec 공식 doc 예시와
정확히 일치한다.

```
format    : 0x00
speeds    : ['0x7d0', '0x7d0', '0x0', '0x0']
accels    : ['0x1f4', '0x1f4', '0x0', '0x0']
incline   : 0x0
speed_comp: ['0xf82f', '0xf82f', '0xffff', '0xffff']
accel_comp: ['0xfe0b', '0xfe0b', '0xffff', '0xffff']
incl_comp : 0xffff
padding   : 27 × 0x00
```

---

## 5. 본 프로젝트(`bertec_pws_measure`)에서의 적용

### 5.1 적용 위치

- `bertec_pws_measure/treadmill.py` — `BertecControlPanelController`
  - 시뮬레이션 (`SimulatedTreadmillController`)과는 별개로, 실 장비 연결
    시에만 위 패킷을 사용.

### 5.2 수정 이력 (2026-04-29)

| 항목 | 수정 전 | 수정 후 |
|------|---------|---------|
| `format` byte | `0x01` | `0x00` (Bertec setpoint 사양) |
| 직렬화 | `<` little-endian | `>` **big-endian** |
| 슬롯 의미 | `[s, s, s, s]` | `[right, left, 0, 0]` |
| Complement | int16 단위 `~` (LE 직렬화) | **byte-wise** `(~b) & 0xFF` (BE) |
| Feedback 처리 | 없음 | 매 명령 전·후 32 byte non-blocking **drain** |
| Saturation | int16 한계만 | speed `±6500 mm/s`, accel `[1, 3000] mm/s²` |

### 5.3 실 장비 사용 전 체크리스트

1. Bertec PC: Treadmill Control Panel 실행 → Settings → Remote Control /
   TCP/IP 활성 → **포트 4000 enable**.
2. GUI: `Simulation mode` 체크 해제 → host/port 입력 → `Connect`.
3. **첫 명령은 매우 낮은 가속도**(예 `0.1 m/s² = 100 mm/s²`)로 0.5 m/s 정도부터.
4. 이상 시: Wireshark로 4000 포트를 캡처하여 위 §2.2의 byte 패턴과 비교.
   다르다면 Bertec에 사용 중인 Control Panel 버전의 doc을 요청.

---

## 6. 참고 문헌 / 공식 자료

- [Bertec Software 페이지 (Kinamoto / FIT5 Python API)](https://www.bertec.com/software)
- [Bertec FIT5 블로그 — Python 통합 강조](https://bertec.com/blog/the-bertec-fit5-advanced-instrumented-treadmill-for-precise-gait-analysis-and-biomechanics-research)
- [Bertec Instrumented Treadmill (구형 페이지)](http://www.bertec.com/products/instrumented-treadmills-old2)
- [NI Community — Bertec Force Treadmill Remote Control (LabVIEW + Bertec 공식 help doc 첨부)](https://forums.ni.com/t5/LabVIEW/Bertec-Force-Treadmill-Remote-Control/td-p/3776869)
- [GitHub — willpower2727/HMRL-Matlab-Treadmill-Functions (TCP/4000, byte-wise complement, BE)](https://github.com/willpower2727/HMRL-Matlab-Treadmill-Functions)
- [GitHub — smsong/self-paced-treadmill (Bertec instrumented + Matlab/Speedgoat)](https://github.com/smsong/self-paced-treadmill)
- [GitHub — ttfake/TreadmillAutomation-Perturbation (Bertec split-belt + Qualisys)](https://github.com/ttfake/TreadmillAutomation-Perturbation)
- [PMC — *Novel velocity estimation for symmetric and asymmetric self-paced treadmill training* (J Neuroeng Rehabil, 2021)](https://pmc.ncbi.nlm.nih.gov/articles/PMC7866478/) — “We wrote custom Python 2.7 code using the equipment’s API”
