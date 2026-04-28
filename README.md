# Bertec PWS Measure

QtPy 기반 Bertec treadmill PWS 측정 GUI입니다.

## 실행

```powershell
python CODE/Bertec_PWS_Measure/main.py
```

기본값은 `Simulation mode`입니다. 실제 Bertec treadmill 통신은 연구실 장비의 제어 프로토콜을 확인한 뒤 GUI의 TCP command template 또는 `bertec_pws_measure/treadmill.py` 컨트롤러를 맞춰야 합니다.

## 구현 범위

- 피험자 이름과 Bertec 연결 설정
- 평지, 오르막 15도, 내리막 15도 flag별 PWS 측정
- 상승/하강 탐색 3회씩, 0.03 m/s 변경, 변경 후 10초 유지
- 선택된 6개 속도의 중앙값으로 PWS 산출
- flag별 PWS 저장 및 정해진 시간 treadmill 구동
- GUI log와 파일 log 저장

PWS 결과는 기본적으로 `results/<subject>_pws.json`에 저장됩니다. GUI의 `저장 폴더`에서 다른 폴더를 선택하거나 기존 `*_pws.json` 파일을 불러올 수 있습니다.

`EMERGENCY STOP`은 현재 소프트웨어 세션에서 treadmill speed를 0으로 보내고 측정/실행 상태를 해제합니다. TCP 연결이 유지되어 있으면 추가 연결 작업 없이 다음 PWS 측정이나 Walk 실행을 바로 시작할 수 있습니다. 실제 장비의 물리 E-stop이 눌린 경우에는 Bertec 장비 쪽 reset 절차가 별도로 필요할 수 있습니다.
