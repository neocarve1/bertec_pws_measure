from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from qtpy.QtCore import Qt, QTimer
from qtpy.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .app_config import (
    CONDITION_ORDER,
    CONDITION_SPECS,
    ConditionFlag,
    MeasurementConfig,
    TreadmillConnectionConfig,
    expected_range_text,
    format_acceleration,
    format_speed,
)
from .logging_utils import configure_logging, log_event
from .pws_engine import MeasurementPhase, PwsMeasurementEngine
from .storage import (
    append_run,
    default_results_dir,
    load_subject_record,
    load_subject_record_from_path,
    save_subject_record,
    update_pws,
)
from .treadmill import BaseTreadmillController, TreadmillError, create_controller


class StatusLabel(QLabel):
    def __init__(self) -> None:
        super().__init__("DISCONNECTED")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumWidth(120)
        self.set_status("disconnected")

    def set_status(self, status: str) -> None:
        styles = {
            "connected": ("CONNECTED", "#18794e"),
            "running": ("RUNNING", "#0b63ce"),
            "error": ("ERROR", "#c4312b"),
            "disconnected": ("DISCONNECTED", "#6b7280"),
        }
        text, color = styles.get(status, styles["disconnected"])
        self.setText(text)
        self.setStyleSheet(
            "QLabel {"
            f"color: {color};"
            "background: #ffffff;"
            "border: 1px solid #d1d5db;"
            "border-radius: 6px;"
            "padding: 5px 8px;"
            "font-weight: 700;"
            "}"
        )


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Bertec PWS Measure")
        self.resize(1180, 820)

        self.base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.logger, self.log_emitter, self.log_path = configure_logging(self.base_dir)
        self.log_emitter.record_emitted.connect(self._append_log_record)

        self.controller: Optional[BaseTreadmillController] = None
        self.engine = PwsMeasurementEngine()
        self.engine.speed_requested.connect(self._set_treadmill_speed)
        self.engine.state_changed.connect(self._on_measurement_state_changed)
        self.engine.selection_recorded.connect(self._on_selection_recorded)
        self.engine.completed.connect(self._on_measurement_completed)
        self.engine.stopped.connect(self._on_measurement_stopped)

        self.data_dir = default_results_dir()
        self.subject_record: Dict[str, Any] = load_subject_record("unnamed_subject", self.data_dir)
        self.current_condition = ConditionFlag.LEVEL
        self._pending_remeasure_flag: Optional[ConditionFlag] = None
        self._run_flag: Optional[ConditionFlag] = None
        self._run_speed_mps = 0.0
        self._run_acceleration_mps2 = 0.1
        self._run_planned_s = 0
        self._run_elapsed_s = 0
        self._run_remaining_s = 0
        self._last_commanded_speed_mps = 0.0

        self.run_timer = QTimer(self)
        self.run_timer.setInterval(1000)
        self.run_timer.timeout.connect(self._tick_run)

        self.remeasure_timer = QTimer(self)
        self.remeasure_timer.setSingleShot(True)
        self.remeasure_timer.timeout.connect(self._start_pending_remeasurement)

        self._build_ui()
        self._connect_ui()
        self._load_subject_from_edit()
        self._apply_button_state()
        log_event(self.logger, logging.INFO, "APP", "Bertec PWS GUI started", log_path=self.log_path)

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("central")
        outer_layout = QVBoxLayout(root)
        outer_layout.setContentsMargins(14, 14, 14, 14)
        outer_layout.setSpacing(10)
        self.setCentralWidget(root)

        top_row = QHBoxLayout()
        title = QLabel("Bertec Treadmill PWS 측정")
        title.setStyleSheet("font-size: 22px; font-weight: 800; color: #111827;")
        top_row.addWidget(title)
        top_row.addStretch(1)

        self.main_page_button = QPushButton("Main")
        self.logs_page_button = QPushButton("Logs")
        self.main_page_button.setCheckable(True)
        self.logs_page_button.setCheckable(True)
        top_row.addWidget(self.main_page_button)
        top_row.addWidget(self.logs_page_button)
        outer_layout.addLayout(top_row)

        self.pages = QStackedWidget()
        outer_layout.addWidget(self.pages, stretch=1)

        main_content = QWidget()
        main_layout = QVBoxLayout(main_content)
        main_layout.setContentsMargins(2, 2, 8, 2)
        main_layout.setSpacing(10)
        main_layout.addWidget(self._build_connection_section())
        main_layout.addWidget(self._build_condition_section())
        main_layout.addWidget(self._build_measurement_section())
        main_layout.addWidget(self._build_run_section())
        main_layout.addStretch(1)

        self.main_scroll = QScrollArea()
        self.main_scroll.setWidgetResizable(True)
        self.main_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.main_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.main_scroll.setWidget(main_content)
        self.pages.addWidget(self.main_scroll)
        self.pages.addWidget(self._build_logs_page())
        self._set_current_page(0)

        self.setStyleSheet(
            """
            QWidget {
                font-family: Segoe UI, Malgun Gothic, Arial;
                font-size: 10.5pt;
                color: #111827;
            }
            QMainWindow, QWidget#central {
                background: #f3f4f6;
            }
            QGroupBox {
                background: #ffffff;
                border: 1px solid #d1d5db;
                border-radius: 8px;
                margin-top: 12px;
                padding: 10px 12px 6px 12px;
                font-weight: 700;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 4px;
            }
            QPushButton {
                background: #f9fafb;
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                padding: 6px 10px;
                min-height: 26px;
            }
            QPushButton:hover {
                background: #eef2ff;
            }
            QPushButton:disabled {
                color: #9ca3af;
                background: #f3f4f6;
            }
            QPushButton[primary="true"] {
                background: rgba(28, 100, 58, 0.96);
                color: white;
                border: 1px solid rgba(20, 75, 42, 1.0);
                font-weight: 700;
            }
            QPushButton[primary="true"]:hover {
                background: rgba(20, 78, 44, 1.0);
            }
            QPushButton[primary="true"]:disabled {
                background: rgba(28, 100, 58, 0.35);
                color: rgba(255, 255, 255, 0.60);
                border: 1px solid rgba(20, 75, 42, 0.35);
            }
            QPushButton[danger="true"] {
                background: rgba(140, 45, 45, 0.96);
                color: white;
                border: 1px solid rgba(110, 32, 32, 1.0);
                font-weight: 800;
            }
            QPushButton[stopButton="true"] {
                background: rgba(145, 50, 50, 0.96);
                color: white;
                border: 1px solid rgba(110, 36, 36, 1.0);
                font-weight: 900;
                min-height: 34px;
            }
            QPushButton[stopButton="true"]:hover {
                background: rgba(110, 36, 36, 1.0);
            }
            QPushButton[stopButton="true"]:disabled {
                background: rgba(145, 50, 50, 0.30);
                color: rgba(255, 255, 255, 0.55);
                border: 1px solid rgba(110, 36, 36, 0.30);
            }
            QPushButton#startRunBtn {
                font-size: 13pt;
                min-height: 44px;
                max-height: 44px;
                padding: 6px 12px;
            }
            QPushButton#stopRunBtn {
                background: rgba(118, 48, 48, 0.96);
                border: 1px solid rgba(88, 34, 34, 1.0);
                color: white;
                font-weight: 900;
                min-height: 44px;
                max-height: 44px;
                font-size: 10pt;
                padding: 6px 12px;
            }
            QPushButton#stopRunBtn:hover {
                background: rgba(88, 34, 34, 1.0);
            }
            QPushButton#stopRunBtn:disabled {
                background: rgba(118, 48, 48, 0.30);
                color: rgba(255, 255, 255, 0.55);
                border: 1px solid rgba(88, 34, 34, 0.30);
            }
            QPushButton[pageActive="true"] {
                background: #1f2937;
                color: white;
                border: 1px solid #1f2937;
                font-weight: 800;
            }
            QLineEdit, QSpinBox, QDoubleSpinBox {
                background: white;
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                padding: 4px 6px;
                min-height: 24px;
            }
            QTableWidget {
                background: white;
                border: 1px solid #d1d5db;
                gridline-color: #e5e7eb;
                selection-background-color: #dbeafe;
            }
            QHeaderView::section {
                background: #f9fafb;
                border: 1px solid #e5e7eb;
                padding: 5px;
                font-weight: 700;
            }
            QPlainTextEdit {
                background: #111827;
                color: #e5e7eb;
                border: 1px solid #374151;
                border-radius: 8px;
                padding: 8px;
                font-family: Consolas, D2Coding, monospace;
            }
            """
        )

    def _build_connection_section(self) -> QGroupBox:
        group = QGroupBox("1. Bertec 연결 및 피험자")
        grid = QGridLayout(group)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        self.subject_edit = QLineEdit()
        self.subject_edit.setPlaceholderText("예: S01")
        self.subject_edit.setText("unnamed_subject")

        self.data_folder_edit = QLineEdit(str(self.data_dir))
        self.data_folder_edit.setReadOnly(True)
        self.choose_folder_button = QPushButton("Folder...")
        self.choose_folder_button.setIcon(self.style().standardIcon(QStyle.SP_DirOpenIcon))
        self.load_record_button = QPushButton("Load...")
        self.load_record_button.setIcon(self.style().standardIcon(QStyle.SP_DialogOpenButton))

        self.host_edit = QLineEdit("127.0.0.1")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(4000)

        self.simulation_checkbox = QCheckBox("Simulation mode")
        self.simulation_checkbox.setChecked(True)

        self.max_speed_spin = QDoubleSpinBox()
        self.max_speed_spin.setRange(0.1, 5.0)
        self.max_speed_spin.setDecimals(2)
        self.max_speed_spin.setSingleStep(0.05)
        self.max_speed_spin.setValue(2.0)
        self.max_speed_spin.setSuffix(" m/s")

        self.max_acceleration_spin = QDoubleSpinBox()
        self.max_acceleration_spin.setRange(0.01, 10.0)
        self.max_acceleration_spin.setDecimals(2)
        self.max_acceleration_spin.setSingleStep(0.05)
        self.max_acceleration_spin.setValue(1.0)
        self.max_acceleration_spin.setSuffix(" m/s^2")

        self.manual_speed_spin = QDoubleSpinBox()
        self.manual_speed_spin.setRange(0.0, self.max_speed_spin.value())
        self.manual_speed_spin.setDecimals(2)
        self.manual_speed_spin.setSingleStep(0.03)
        self.manual_speed_spin.setValue(0.30)
        self.manual_speed_spin.setSuffix(" m/s")

        self.manual_acceleration_spin = QDoubleSpinBox()
        self.manual_acceleration_spin.setRange(0.01, self.max_acceleration_spin.value())
        self.manual_acceleration_spin.setDecimals(2)
        self.manual_acceleration_spin.setSingleStep(0.05)
        self.manual_acceleration_spin.setValue(0.10)
        self.manual_acceleration_spin.setSuffix(" m/s^2")

        self.manual_apply_button = QPushButton("Apply Test Speed")
        self.manual_apply_button.setProperty("primary", True)
        self.manual_apply_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.manual_stop_button = QPushButton("Test Stop")
        self.manual_stop_button.setProperty("stopButton", True)
        self.manual_stop_button.setMinimumWidth(112)
        self.manual_stop_button.setIcon(self.style().standardIcon(QStyle.SP_MediaStop))

        self.status_label = StatusLabel()
        self.connect_button = QPushButton("Connect")
        self.connect_button.setIcon(self.style().standardIcon(QStyle.SP_DialogApplyButton))
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.setIcon(self.style().standardIcon(QStyle.SP_DialogCancelButton))
        self.emergency_stop_button = QPushButton("EMERGENCY STOP")
        self.emergency_stop_button.setProperty("danger", True)
        self.emergency_stop_button.setIcon(self.style().standardIcon(QStyle.SP_MessageBoxCritical))

        grid.addWidget(QLabel("피험자"), 0, 0)
        grid.addWidget(self.subject_edit, 0, 1)
        grid.addWidget(QLabel("상태"), 0, 2)
        grid.addWidget(self.status_label, 0, 3)

        folder_buttons = QHBoxLayout()
        folder_buttons.addWidget(self.choose_folder_button)
        folder_buttons.addWidget(self.load_record_button)
        grid.addWidget(QLabel("저장 폴더"), 1, 0)
        grid.addWidget(self.data_folder_edit, 1, 1, 1, 2)
        grid.addLayout(folder_buttons, 1, 3)

        grid.addWidget(QLabel("Host"), 2, 0)
        grid.addWidget(self.host_edit, 2, 1)
        grid.addWidget(QLabel("Port"), 2, 2)
        grid.addWidget(self.port_spin, 2, 3)

        grid.addWidget(QLabel("Safety max speed"), 3, 0)
        grid.addWidget(self.max_speed_spin, 3, 1)
        grid.addWidget(QLabel("Safety max acceleration"), 3, 2)
        grid.addWidget(self.max_acceleration_spin, 3, 3)

        grid.addWidget(self.simulation_checkbox, 4, 0)

        manual_row = QHBoxLayout()
        manual_row.addWidget(QLabel("Test speed"))
        manual_row.addWidget(self.manual_speed_spin)
        manual_row.addWidget(QLabel("Acceleration"))
        manual_row.addWidget(self.manual_acceleration_spin)
        manual_row.addWidget(self.manual_apply_button)
        manual_row.addWidget(self.manual_stop_button)
        grid.addLayout(manual_row, 5, 0, 1, 4)

        button_row = QHBoxLayout()
        button_row.addWidget(self.connect_button)
        button_row.addWidget(self.disconnect_button)
        button_row.addStretch(1)
        button_row.addWidget(self.emergency_stop_button)
        grid.addLayout(button_row, 6, 0, 1, 4)
        return group

    def _build_condition_section(self) -> QGroupBox:
        group = QGroupBox("2. 조건별 PWS 설정")
        layout = QVBoxLayout(group)
        layout.setSpacing(4)

        self.condition_table = QTableWidget(len(CONDITION_ORDER), 7)
        self.condition_table.setHorizontalHeaderLabels(
            [
                "Flag",
                "조건",
                "상승 시작 속도",
                "하강 시작 속도",
                "예상 최종 선호 속도",
                "저장된 PWS",
                "측정",
            ]
        )
        self.condition_table.verticalHeader().setVisible(False)
        self.condition_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.condition_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.condition_table.setMinimumHeight(112)
        self.condition_table.setMaximumHeight(136)
        self.condition_table.verticalHeader().setDefaultSectionSize(32)
        self.condition_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        condition_header = self.condition_table.horizontalHeader()
        condition_header.setMinimumSectionSize(42)
        condition_header.setStretchLastSection(False)
        condition_widths = [48, 118, 130, 130, 154, 104, 122]
        self.condition_table.setMinimumWidth(sum(condition_widths) + 28)
        for column, width in enumerate(condition_widths):
            condition_header.setSectionResizeMode(column, QHeaderView.Fixed)
            self.condition_table.setColumnWidth(column, width)

        self.condition_group = QButtonGroup(self)
        self.condition_radios: Dict[ConditionFlag, QRadioButton] = {}
        self.low_start_spins: Dict[ConditionFlag, QDoubleSpinBox] = {}
        self.high_start_spins: Dict[ConditionFlag, QDoubleSpinBox] = {}
        self.pws_labels: Dict[ConditionFlag, QLabel] = {}
        self.measure_buttons: Dict[ConditionFlag, QPushButton] = {}

        for row, flag in enumerate(CONDITION_ORDER):
            spec = CONDITION_SPECS[flag]
            radio = QRadioButton()
            radio.setChecked(flag == self.current_condition)
            self.condition_group.addButton(radio)
            self.condition_radios[flag] = radio
            self.condition_table.setCellWidget(row, 0, self._centered_widget(radio))
            self.condition_table.setItem(row, 1, QTableWidgetItem(spec.label))

            low_spin = QDoubleSpinBox()
            low_spin.setRange(0.0, 5.0)
            low_spin.setDecimals(2)
            low_spin.setSingleStep(0.05)
            low_spin.setValue(spec.low_start_mps)
            low_spin.setSuffix(" m/s")
            low_spin.setFrame(False)
            self.low_start_spins[flag] = low_spin
            self.condition_table.setCellWidget(row, 2, low_spin)

            high_spin = QDoubleSpinBox()
            high_spin.setRange(0.0, 5.0)
            high_spin.setDecimals(2)
            high_spin.setSingleStep(0.05)
            high_spin.setValue(spec.high_start_mps)
            high_spin.setSuffix(" m/s")
            high_spin.setFrame(False)
            self.high_start_spins[flag] = high_spin
            self.condition_table.setCellWidget(row, 3, high_spin)

            self.condition_table.setItem(row, 4, QTableWidgetItem(expected_range_text(spec)))

            pws_label = QLabel("--")
            pws_label.setAlignment(Qt.AlignCenter)
            self.pws_labels[flag] = pws_label
            self.condition_table.setCellWidget(row, 5, pws_label)

            measure_button = QPushButton("PWS 측정")
            measure_button.setMinimumWidth(104)
            measure_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
            self.measure_buttons[flag] = measure_button
            self.condition_table.setCellWidget(row, 6, measure_button)

        layout.addWidget(self.condition_table)

        default_row = QHBoxLayout()
        default_row.addStretch(1)
        default_row.addWidget(QLabel("시작 속도:"))
        self.reset_start_speeds_button = QPushButton("Default")
        self.reset_start_speeds_button.setIcon(self.style().standardIcon(QStyle.SP_BrowserReload))
        self.reset_start_speeds_button.setToolTip("상승/하강 시작 속도를 기본값으로 초기화합니다.")
        default_row.addWidget(self.reset_start_speeds_button)
        layout.addLayout(default_row)

        return group

    def _build_measurement_section(self) -> QGroupBox:
        group = QGroupBox("3. PWS 측정 진행")
        layout = QGridLayout(group)
        layout.setColumnStretch(1, 1)

        self.measurement_state_label = QLabel("대기 중")
        self.measurement_state_label.setWordWrap(True)
        self.measurement_state_label.setStyleSheet("font-weight: 700; color: #0f172a;")

        self.current_speed_label = QLabel("--")
        self.current_speed_label.setAlignment(Qt.AlignCenter)
        self.current_speed_label.setStyleSheet("font-size: 22px; font-weight: 800; color: #0f766e;")

        self.selection_count_label = QLabel("상승 0/3, 하강 0/3")
        self.algorithm_label = QLabel()

        self.pws_speed_step_spin = QDoubleSpinBox()
        self.pws_speed_step_spin.setRange(0.01, 0.20)
        self.pws_speed_step_spin.setDecimals(2)
        self.pws_speed_step_spin.setSingleStep(0.01)
        self.pws_speed_step_spin.setValue(0.03)
        self.pws_speed_step_spin.setSuffix(" m/s")

        self.pws_hold_seconds_spin = QSpinBox()
        self.pws_hold_seconds_spin.setRange(1, 120)
        self.pws_hold_seconds_spin.setValue(10)
        self.pws_hold_seconds_spin.setSuffix(" s")

        self.pws_transition_seconds_spin = QSpinBox()
        self.pws_transition_seconds_spin.setRange(0, 60)
        self.pws_transition_seconds_spin.setValue(3)
        self.pws_transition_seconds_spin.setSuffix(" s")
        self._refresh_algorithm_label()

        self.select_speed_button = QPushButton("선택")
        self.select_speed_button.setProperty("primary", True)
        self.select_speed_button.setIcon(self.style().standardIcon(QStyle.SP_DialogApplyButton))
        self.cancel_measure_button = QPushButton("측정 중지")
        self.cancel_measure_button.setProperty("stopButton", True)
        self.cancel_measure_button.setMinimumWidth(112)
        self.cancel_measure_button.setIcon(self.style().standardIcon(QStyle.SP_BrowserStop))

        selection_layout = QHBoxLayout()
        selection_layout.setSpacing(10)

        descending_panel = QWidget()
        descending_layout = QVBoxLayout(descending_panel)
        descending_layout.setContentsMargins(0, 0, 0, 0)
        descending_title = QLabel("하강 탐색")
        descending_title.setAlignment(Qt.AlignCenter)
        descending_title.setStyleSheet("font-weight: 800; color: #0f172a;")
        self.descending_selection_table = self._make_selection_table()
        descending_layout.addWidget(descending_title)
        descending_layout.addWidget(self.descending_selection_table)

        ascending_panel = QWidget()
        ascending_layout = QVBoxLayout(ascending_panel)
        ascending_layout.setContentsMargins(0, 0, 0, 0)
        ascending_title = QLabel("상승 탐색")
        ascending_title.setAlignment(Qt.AlignCenter)
        ascending_title.setStyleSheet("font-weight: 800; color: #0f172a;")
        self.ascending_selection_table = self._make_selection_table()
        ascending_layout.addWidget(ascending_title)
        ascending_layout.addWidget(self.ascending_selection_table)

        selection_layout.addWidget(ascending_panel)
        selection_layout.addWidget(descending_panel)

        layout.addWidget(QLabel("상태"), 0, 0)
        layout.addWidget(self.measurement_state_label, 0, 1, 1, 3)
        layout.addWidget(QLabel("현재 명령 속도"), 1, 0)
        layout.addWidget(self.current_speed_label, 1, 1)
        layout.addWidget(self.selection_count_label, 1, 2)
        layout.addWidget(self.algorithm_label, 1, 3)
        layout.addWidget(QLabel("속도 변경 간격"), 2, 0)
        layout.addWidget(self.pws_speed_step_spin, 2, 1)
        layout.addWidget(QLabel("유지 시간"), 2, 2)
        layout.addWidget(self.pws_hold_seconds_spin, 2, 3)
        layout.addWidget(QLabel("전환 대기 시간"), 3, 0)
        layout.addWidget(self.pws_transition_seconds_spin, 3, 1)
        layout.addWidget(self.select_speed_button, 3, 2)
        layout.addWidget(self.cancel_measure_button, 3, 3)
        layout.addLayout(selection_layout, 4, 0, 1, 4)
        return group

    def _make_selection_table(self) -> QTableWidget:
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["회차", "선택 속도", "시각"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setMinimumHeight(30)
        table.setMaximumHeight(100)
        table.verticalHeader().setDefaultSectionSize(24)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return table

    def _build_run_section(self) -> QGroupBox:
        group = QGroupBox("4. 선택 조건 실행")
        layout = QGridLayout(group)
        layout.setColumnStretch(1, 1)

        self.selected_condition_label = QLabel(CONDITION_SPECS[self.current_condition].label)
        self.selected_pws_label = QLabel("--")
        self.run_duration_spin = QSpinBox()
        self.run_duration_spin.setRange(1, 7200)
        self.run_duration_spin.setValue(300)
        self.run_duration_spin.setSuffix(" s")

        self.run_acceleration_spin = QDoubleSpinBox()
        self.run_acceleration_spin.setRange(0.01, self.max_acceleration_spin.value())
        self.run_acceleration_spin.setDecimals(2)
        self.run_acceleration_spin.setSingleStep(0.05)
        self.run_acceleration_spin.setValue(0.10)
        self.run_acceleration_spin.setSuffix(" m/s^2")

        self.start_run_button = QPushButton("Start")
        self.start_run_button.setProperty("primary", True)
        self.start_run_button.setObjectName("startRunBtn")
        self.start_run_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.stop_run_button = QPushButton("Stop")
        self.stop_run_button.setProperty("stopButton", True)
        self.stop_run_button.setObjectName("stopRunBtn")
        self.stop_run_button.setIcon(self.style().standardIcon(QStyle.SP_MediaStop))

        self.run_elapsed_label = QLabel("경과 00:00")
        self.run_elapsed_label.setAlignment(Qt.AlignCenter)
        self.run_elapsed_label.setStyleSheet(
            "font-size: 30px; font-weight: 900; color: #dc2626;"
            "background: #fff7f7; border: 1px solid #fecaca; border-radius: 8px;"
            "padding: 8px 12px;"
        )

        self.run_status_label = QLabel("대기 중")
        self.run_status_label.setWordWrap(True)

        layout.addWidget(QLabel("선택 flag"), 0, 0)
        layout.addWidget(self.selected_condition_label, 0, 1)
        layout.addWidget(QLabel("적용 PWS"), 0, 2)
        layout.addWidget(self.selected_pws_label, 0, 3)
        layout.addWidget(QLabel("구동 시간"), 1, 0)
        layout.addWidget(self.run_duration_spin, 1, 1)
        layout.addWidget(QLabel("Acceleration"), 1, 2)
        layout.addWidget(self.run_acceleration_spin, 1, 3)
        run_btn_row = QHBoxLayout()
        run_btn_row.setSpacing(8)
        run_btn_row.addWidget(self.start_run_button, 3)
        run_btn_row.addWidget(self.stop_run_button, 1)
        layout.addLayout(run_btn_row, 2, 0, 1, 4)
        layout.addWidget(self.run_elapsed_label, 3, 0, 1, 2)
        layout.addWidget(QLabel("Walk 상태"), 4, 0)
        layout.addWidget(self.run_status_label, 4, 1, 1, 3)
        return group

    def _build_logs_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(8)

        header = QLabel("Log")
        header.setStyleSheet("font-size: 20px; font-weight: 800; color: #111827;")
        layout.addWidget(header)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        layout.addWidget(self.log_view, stretch=1)
        return page

    def _connect_ui(self) -> None:
        self.main_page_button.clicked.connect(lambda: self._set_current_page(0))
        self.logs_page_button.clicked.connect(lambda: self._set_current_page(1))
        self.subject_edit.editingFinished.connect(self._load_subject_from_edit)
        self.choose_folder_button.clicked.connect(self._choose_data_folder)
        self.load_record_button.clicked.connect(self._load_subject_record_dialog)
        self.connect_button.clicked.connect(self._connect_treadmill)
        self.disconnect_button.clicked.connect(self._disconnect_treadmill)
        self.emergency_stop_button.clicked.connect(self._emergency_stop)
        self.max_speed_spin.valueChanged.connect(self._sync_safety_limits)
        self.max_acceleration_spin.valueChanged.connect(self._sync_safety_limits)
        self.pws_speed_step_spin.valueChanged.connect(self._refresh_algorithm_label)
        self.pws_hold_seconds_spin.valueChanged.connect(self._refresh_algorithm_label)
        self.pws_transition_seconds_spin.valueChanged.connect(self._refresh_algorithm_label)
        self.manual_apply_button.clicked.connect(self._apply_manual_speed)
        self.manual_stop_button.clicked.connect(self._manual_stop)
        self.reset_start_speeds_button.clicked.connect(self._reset_start_speeds_to_default)
        self.select_speed_button.clicked.connect(self._select_current_speed)
        self.cancel_measure_button.clicked.connect(self._cancel_measurement)
        self.start_run_button.clicked.connect(self._start_run)
        self.stop_run_button.clicked.connect(self._stop_run_clicked)

        for flag, radio in self.condition_radios.items():
            radio.toggled.connect(lambda checked, flag=flag: self._on_condition_toggled(flag, checked))
        for flag, button in self.measure_buttons.items():
            button.clicked.connect(lambda checked=False, flag=flag: self._request_measurement(flag))

    def _sync_safety_limits(self) -> None:
        max_speed = self.max_speed_spin.value()
        self.manual_speed_spin.setMaximum(max_speed)
        if self.manual_speed_spin.value() > max_speed:
            self.manual_speed_spin.setValue(max_speed)

        max_acceleration = self.max_acceleration_spin.value()
        self.run_acceleration_spin.setMaximum(max_acceleration)
        if self.run_acceleration_spin.value() > max_acceleration:
            self.run_acceleration_spin.setValue(max_acceleration)
        self.manual_acceleration_spin.setMaximum(max_acceleration)
        if self.manual_acceleration_spin.value() > max_acceleration:
            self.manual_acceleration_spin.setValue(max_acceleration)

    def _refresh_algorithm_label(self, *args: object) -> None:
        speed_step = self.pws_speed_step_spin.value()
        hold_seconds = self.pws_hold_seconds_spin.value()
        transition_seconds = self.pws_transition_seconds_spin.value()
        self.algorithm_label.setText(
            f"{speed_step:.2f} m/s 변경, {hold_seconds}초 유지, "
            f"전환 대기 {transition_seconds}초, 상승/하강 각 3회"
        )

    def _set_current_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.main_page_button.setChecked(index == 0)
        self.logs_page_button.setChecked(index == 1)
        self.main_page_button.setProperty("pageActive", index == 0)
        self.logs_page_button.setProperty("pageActive", index == 1)
        for button in (self.main_page_button, self.logs_page_button):
            button.style().unpolish(button)
            button.style().polish(button)
            button.update()

    def _centered_widget(self, widget: QWidget) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        layout.addWidget(widget)
        layout.addStretch(1)
        return container

    def _choose_data_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "PWS 저장 폴더 선택",
            str(self.data_dir),
        )
        if not selected:
            return
        self.data_dir = Path(selected)
        self.data_folder_edit.setText(str(self.data_dir))
        self._load_subject_from_edit()
        log_event(self.logger, logging.INFO, "STORAGE", "Data folder selected", folder=str(self.data_dir))

    def _load_subject_record_dialog(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "피험자 PWS 파일 불러오기",
            str(self.data_dir),
            "PWS JSON (*.json);;All Files (*)",
        )
        if not selected:
            return
        try:
            record = load_subject_record_from_path(selected)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Load 실패", f"PWS 파일을 불러오지 못했습니다.\n{exc}")
            return
        self.data_dir = Path(selected).parent
        self.data_folder_edit.setText(str(self.data_dir))
        subject = str(record.get("subject_name", "")).strip() or "unnamed_subject"
        record["subject_name"] = subject
        self.subject_record = record
        self.subject_edit.setText(subject)
        save_subject_record(self.subject_record, self.data_dir)
        self._refresh_pws_labels()
        log_event(self.logger, logging.INFO, "STORAGE", "Subject record loaded", file=selected, subject=subject)

    def _load_subject_from_edit(self) -> None:
        subject = self.subject_edit.text().strip() or "unnamed_subject"
        self.subject_edit.setText(subject)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.subject_record = load_subject_record(subject, self.data_dir)
        self.subject_record["subject_name"] = subject
        save_subject_record(self.subject_record, self.data_dir)
        self._refresh_pws_labels()
        log_event(
            self.logger,
            logging.INFO,
            "SUBJECT",
            "Subject loaded",
            subject=subject,
            folder=str(self.data_dir),
        )

    def _connection_config(self) -> TreadmillConnectionConfig:
        return TreadmillConnectionConfig(
            host=self.host_edit.text().strip() or "127.0.0.1",
            port=int(self.port_spin.value()),
            simulation_mode=self.simulation_checkbox.isChecked(),
            max_speed_mps=float(self.max_speed_spin.value()),
            max_acceleration_mps2=float(self.max_acceleration_spin.value()),
            default_acceleration_mps2=min(0.1, float(self.max_acceleration_spin.value())),
        )

    def _measurement_config(self, flag: ConditionFlag) -> MeasurementConfig:
        return MeasurementConfig(
            speed_step_mps=float(self.pws_speed_step_spin.value()),
            hold_seconds=int(self.pws_hold_seconds_spin.value()),
            transition_seconds=int(self.pws_transition_seconds_spin.value()),
            max_speed_mps=float(self.max_speed_spin.value()),
            max_acceleration_mps2=float(self.max_acceleration_spin.value()),
            default_acceleration_mps2=min(0.1, float(self.max_acceleration_spin.value())),
            low_start_mps=float(self.low_start_spins[flag].value()),
            high_start_mps=float(self.high_start_spins[flag].value()),
        )

    def _reset_start_speeds_to_default(self) -> None:
        for flag in CONDITION_ORDER:
            self.low_start_spins[flag].setValue(CONDITION_SPECS[flag].low_start_mps)
            self.high_start_spins[flag].setValue(CONDITION_SPECS[flag].high_start_mps)

    def _default_command_acceleration(self) -> float:
        return min(0.1, float(self.max_acceleration_spin.value()))

    def _connect_treadmill(self) -> None:
        self._load_subject_from_edit()
        if self.controller is not None and self.controller.connected:
            return
        self.controller = create_controller(self._connection_config())
        try:
            self.controller.connect()
        except TreadmillError as exc:
            self.status_label.set_status("error")
            log_event(self.logger, logging.ERROR, "CONNECT", str(exc))
            QMessageBox.critical(self, "Bertec 연결 실패", str(exc))
            return
        self.status_label.set_status("connected")
        log_event(
            self.logger,
            logging.INFO,
            "CONNECT",
            "Treadmill connected",
            simulation=self.simulation_checkbox.isChecked(),
            host=self.host_edit.text().strip(),
            port=self.port_spin.value(),
        )
        self._apply_button_state()

    def _disconnect_treadmill(self) -> None:
        if self.engine.running:
            self.engine.cancel("연결 해제로 PWS 측정을 중지했습니다.")
        if self.run_timer.isActive():
            self._finish_run(completed=False)
        if self.controller is not None:
            self.controller.disconnect()
            self.controller = None
        self.status_label.set_status("disconnected")
        self.current_speed_label.setText("--")
        log_event(self.logger, logging.INFO, "CONNECT", "Treadmill disconnected")
        self._apply_button_state()

    def _controller_ready(self) -> bool:
        return self.controller is not None and self.controller.connected

    def _set_treadmill_speed(self, speed_mps: float) -> None:
        if not self._controller_ready():
            self.engine.cancel("연결된 treadmill이 없어 측정을 중지했습니다.")
            QMessageBox.warning(self, "Bertec 연결 필요", "먼저 Bertec treadmill에 연결하십시오.")
            return
        try:
            acceleration = self._default_command_acceleration()
            self.controller.set_speed(speed_mps, acceleration)  # type: ignore[union-attr]
        except TreadmillError as exc:
            self.status_label.set_status("error")
            self.engine.cancel(str(exc))
            QMessageBox.critical(self, "속도 명령 실패", str(exc))
            return
        self._last_commanded_speed_mps = speed_mps
        self.current_speed_label.setText(format_speed(speed_mps))
        log_event(
            self.logger,
            logging.INFO,
            "TREADMILL",
            "Speed command",
            speed_mps=round(speed_mps, 4),
            acceleration_mps2=round(acceleration, 4),
        )

    def _stop_treadmill(self) -> None:
        if not self._controller_ready():
            return
        try:
            self.controller.stop()  # type: ignore[union-attr]
        except TreadmillError as exc:
            self.status_label.set_status("error")
            log_event(self.logger, logging.ERROR, "TREADMILL", str(exc))
            QMessageBox.critical(self, "정지 명령 실패", str(exc))
        self._last_commanded_speed_mps = 0.0
        self.current_speed_label.setText(format_speed(0.0))
        log_event(self.logger, logging.INFO, "TREADMILL", "Stop command")

    def _apply_manual_speed(self) -> None:
        if not self._controller_ready():
            QMessageBox.warning(self, "Bertec 연결 필요", "먼저 Bertec treadmill에 연결하십시오.")
            return
        if self.engine.running or self.run_timer.isActive():
            QMessageBox.warning(self, "수동 적용 불가", "PWS 측정 또는 Walk 실행 중에는 수동 속도 테스트를 사용할 수 없습니다.")
            return
        speed = min(float(self.manual_speed_spin.value()), float(self.max_speed_spin.value()))
        acceleration = min(
            float(self.manual_acceleration_spin.value()),
            float(self.max_acceleration_spin.value()),
        )
        try:
            self.controller.set_speed(speed, acceleration)  # type: ignore[union-attr]
        except TreadmillError as exc:
            self.status_label.set_status("error")
            QMessageBox.critical(self, "수동 속도 적용 실패", str(exc))
            return
        self.current_speed_label.setText(format_speed(speed))
        self.run_status_label.setText(
            f"Manual test | {format_speed(speed)} | {format_acceleration(acceleration)}"
        )
        log_event(
            self.logger,
            logging.INFO,
            "MANUAL",
            "Manual speed applied",
            speed_mps=round(speed, 4),
            acceleration_mps2=round(acceleration, 4),
        )

    def _manual_stop(self) -> None:
        if self.run_timer.isActive():
            self._finish_run(completed=False)
            return
        self._stop_treadmill()
        self.status_label.set_status("connected" if self._controller_ready() else "disconnected")
        self.run_status_label.setText("Manual stop")
        self._apply_button_state()

    def _emergency_stop(self) -> None:
        if self.engine.running:
            self.engine.cancel("Emergency stop으로 PWS 측정을 중지했습니다.")
        if self.run_timer.isActive():
            self._finish_run(completed=False)
        self._stop_treadmill()
        self.status_label.set_status("connected" if self._controller_ready() else "disconnected")
        self.run_status_label.setText("Emergency stop")
        log_event(self.logger, logging.WARNING, "SAFETY", "Emergency stop pressed")
        self._apply_button_state()

    def _on_condition_toggled(self, flag: ConditionFlag, checked: bool) -> None:
        if not checked:
            return
        self.current_condition = flag
        spec = CONDITION_SPECS[flag]
        self.selected_condition_label.setText(spec.label)
        self._refresh_selected_pws_label()
        log_event(self.logger, logging.INFO, "CONDITION", "Condition selected", condition=flag.value)

    def _request_measurement(self, flag: ConditionFlag) -> None:
        self.condition_radios[flag].setChecked(True)
        if not self._controller_ready():
            QMessageBox.warning(self, "Bertec 연결 필요", "먼저 Bertec treadmill에 연결하십시오.")
            return
        if self.run_timer.isActive():
            QMessageBox.warning(self, "Run 진행 중", "조건 실행이 끝난 뒤 PWS를 측정하십시오.")
            return
        if self.engine.running:
            QMessageBox.warning(self, "PWS 측정 중", "현재 PWS 측정이 끝난 뒤 다시 시작하십시오.")
            return

        existing = self.subject_record.get("pws", {}).get(flag.value)
        if existing is not None:
            answer = QMessageBox.question(
                self,
                "PWS 재측정",
                f"{CONDITION_SPECS[flag].label} 조건의 PWS가 이미 저장되어 있습니다.\n재측정 하시겠습니까?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            self._pending_remeasure_flag = flag
            self.measurement_state_label.setText("재측정이 승인되었습니다. 3초 후 측정을 시작합니다.")
            self.remeasure_timer.start(3000)
            log_event(self.logger, logging.INFO, "PWS", "Remeasurement scheduled", condition=flag.value)
            return

        self._start_measurement(flag)

    def _start_pending_remeasurement(self) -> None:
        if self._pending_remeasure_flag is None:
            return
        flag = self._pending_remeasure_flag
        self._pending_remeasure_flag = None
        self._start_measurement(flag)

    def _start_measurement(self, flag: ConditionFlag) -> None:
        self.descending_selection_table.setRowCount(0)
        self.ascending_selection_table.setRowCount(0)
        self.measurement_state_label.setText("PWS 측정을 시작합니다.")
        self.engine.start(flag, self._measurement_config(flag))
        log_event(self.logger, logging.INFO, "PWS", "Measurement started", condition=flag.value)
        self._apply_button_state()

    def _select_current_speed(self) -> None:
        if not self.engine.select_current_speed():
            QMessageBox.information(self, "선택 불가", "상승 또는 하강 탐색 중에만 선택할 수 있습니다.")

    def _cancel_measurement(self) -> None:
        self.engine.cancel("사용자가 PWS 측정을 중지했습니다.")
        self._stop_treadmill()
        self._apply_button_state()

    def _on_measurement_state_changed(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        self.measurement_state_label.setText(str(payload.get("message", "")))
        speed = float(payload.get("current_speed_mps", 0.0))
        if payload.get("phase") != MeasurementPhase.IDLE.value:
            self.current_speed_label.setText(format_speed(speed))
        asc = int(payload.get("ascending_count", 0))
        desc = int(payload.get("descending_count", 0))
        self.selection_count_label.setText(f"상승 {asc}/3, 하강 {desc}/3")
        self._apply_button_state()

    def _on_selection_recorded(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        direction = str(payload.get("direction", ""))
        table = (
            self.descending_selection_table
            if direction == "descending"
            else self.ascending_selection_table
        )
        row = table.rowCount()
        table.insertRow(row)
        values = [
            payload.get("sweep_index", ""),
            format_speed(float(payload.get("speed_mps", 0.0))),
            payload.get("selected_at", ""),
        ]
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setTextAlignment(Qt.AlignCenter)
            table.setItem(row, column, item)
        log_event(
            self.logger,
            logging.INFO,
            "PWS",
            "Speed selected",
            direction=payload.get("direction"),
            sweep=payload.get("sweep_index"),
            speed_mps=payload.get("speed_mps"),
        )

    def _on_measurement_completed(self, payload: object) -> None:
        self._stop_treadmill()
        if not isinstance(payload, dict):
            return
        flag = ConditionFlag(str(payload.get("condition", self.current_condition.value)))
        median_speed = float(payload.get("median_speed_mps", 0.0))
        selections = list(payload.get("selections", []))
        spec = CONDITION_SPECS[flag]
        answer = QMessageBox.question(
            self,
            "PWS 설정 확인",
            (
                f"해당 상승-하강 탐색의 중앙값이 {median_speed:.2f} m/s로 산출되었습니다.\n"
                f"{spec.label} 조건의 PWS로 설정하겠습니까?"
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer == QMessageBox.Yes:
            path = update_pws(self.subject_record, flag, median_speed, selections, self.data_dir)
            self._refresh_pws_labels()
            log_event(
                self.logger,
                logging.INFO,
                "PWS",
                "PWS accepted and saved",
                condition=flag.value,
                speed_mps=round(median_speed, 4),
                path=str(path),
            )
        else:
            log_event(
                self.logger,
                logging.INFO,
                "PWS",
                "PWS rejected",
                condition=flag.value,
                speed_mps=round(median_speed, 4),
            )
        self._apply_button_state()

    def _on_measurement_stopped(self, reason: str) -> None:
        self.measurement_state_label.setText(reason)
        log_event(self.logger, logging.INFO, "PWS", reason)
        self._apply_button_state()

    def _refresh_pws_labels(self) -> None:
        for flag in CONDITION_ORDER:
            pws_item = self.subject_record.get("pws", {}).get(flag.value)
            text = "--" if not pws_item else format_speed(float(pws_item.get("speed_mps", 0.0)))
            self.pws_labels[flag].setText(text)
        self._refresh_selected_pws_label()

    def _refresh_selected_pws_label(self) -> None:
        pws_item = self.subject_record.get("pws", {}).get(self.current_condition.value)
        self.selected_pws_label.setText(
            "--" if not pws_item else format_speed(float(pws_item.get("speed_mps", 0.0)))
        )

    def _elapsed_text(self) -> str:
        minutes, seconds = divmod(max(self._run_elapsed_s, 0), 60)
        return f"경과 {minutes:02d}:{seconds:02d}"

    def _refresh_elapsed_label(self) -> None:
        self.run_elapsed_label.setText(self._elapsed_text())

    def _start_run(self) -> None:
        if not self._controller_ready():
            QMessageBox.warning(self, "Bertec 연결 필요", "먼저 Bertec treadmill에 연결하십시오.")
            return
        if self.engine.running:
            QMessageBox.warning(self, "PWS 측정 중", "PWS 측정이 끝난 뒤 Start를 누르십시오.")
            return
        pws_item = self.subject_record.get("pws", {}).get(self.current_condition.value)
        if pws_item is None:
            QMessageBox.warning(
                self,
                "PWS 없음",
                f"{CONDITION_SPECS[self.current_condition].label} 조건의 PWS를 먼저 측정하십시오.",
            )
            return
        self._run_flag = self.current_condition
        self._run_speed_mps = float(pws_item.get("speed_mps", 0.0))
        if self._run_speed_mps > float(self.max_speed_spin.value()):
            QMessageBox.warning(
                self,
                "Safety limit",
                "저장된 PWS가 Safety max speed보다 큽니다. Safety max speed를 확인하십시오.",
            )
            return
        self._run_acceleration_mps2 = min(
            float(self.run_acceleration_spin.value()),
            float(self.max_acceleration_spin.value()),
        )
        self._run_planned_s = int(self.run_duration_spin.value())
        self._run_elapsed_s = 0
        self._run_remaining_s = self._run_planned_s
        self._refresh_elapsed_label()
        try:
            self.controller.set_speed(self._run_speed_mps, self._run_acceleration_mps2)  # type: ignore[union-attr]
        except TreadmillError as exc:
            self.status_label.set_status("error")
            QMessageBox.critical(self, "Start 실패", str(exc))
            return
        self.status_label.set_status("running")
        self.current_speed_label.setText(format_speed(self._run_speed_mps))
        self.run_timer.start()
        self._update_run_status()
        log_event(
            self.logger,
            logging.INFO,
            "RUN",
            "Run started",
            condition=self.current_condition.value,
            speed_mps=round(self._run_speed_mps, 4),
            acceleration_mps2=round(self._run_acceleration_mps2, 4),
            duration_s=self._run_planned_s,
        )
        self._apply_button_state()

    def _tick_run(self) -> None:
        self._run_elapsed_s += 1
        self._run_remaining_s = max(self._run_planned_s - self._run_elapsed_s, 0)
        self._refresh_elapsed_label()
        self._update_run_status()
        if self._run_remaining_s <= 0:
            self._finish_run(completed=True)

    def _update_run_status(self) -> None:
        condition = CONDITION_SPECS[self._run_flag or self.current_condition].label
        self.run_status_label.setText(
            f"{condition} | {format_speed(self._run_speed_mps)} | "
            f"{format_acceleration(self._run_acceleration_mps2)} | "
            f"남은 시간 {self._run_remaining_s}s / 총 {self._run_planned_s}s"
        )

    def _stop_run_clicked(self) -> None:
        self._finish_run(completed=False)

    def _finish_run(self, completed: bool) -> None:
        if self.run_timer.isActive():
            self.run_timer.stop()
        self._stop_treadmill()
        flag = self._run_flag
        if flag is not None:
            path = append_run(
                self.subject_record,
                flag,
                self._run_speed_mps,
                self._run_acceleration_mps2,
                self._run_planned_s,
                self._run_elapsed_s,
                completed,
                self.data_dir,
            )
            log_event(
                self.logger,
                logging.INFO,
                "RUN",
                "Run finished",
                condition=flag.value,
                completed=completed,
                elapsed_s=self._run_elapsed_s,
                acceleration_mps2=round(self._run_acceleration_mps2, 4),
                path=str(path),
            )
        self.status_label.set_status("connected" if self._controller_ready() else "disconnected")
        self.run_status_label.setText("완료" if completed else "중지됨")
        self._run_flag = None
        self._apply_button_state()

    def _apply_button_state(self) -> None:
        connected = self._controller_ready()
        measuring = self.engine.running
        running = self.run_timer.isActive()

        self.connect_button.setEnabled(not connected)
        self.disconnect_button.setEnabled(connected and not running)
        self.select_speed_button.setEnabled(measuring and self.engine.phase in {
            MeasurementPhase.ASCENDING,
            MeasurementPhase.DESCENDING,
        })
        self.cancel_measure_button.setEnabled(measuring)
        self.start_run_button.setEnabled(connected and not measuring and not running)
        self.stop_run_button.setEnabled(running)
        self.manual_speed_spin.setEnabled(connected and not measuring and not running)
        self.manual_acceleration_spin.setEnabled(connected and not measuring and not running)
        self.manual_apply_button.setEnabled(connected and not measuring and not running)
        self.manual_stop_button.setEnabled(connected and not measuring)
        self.pws_speed_step_spin.setEnabled(not measuring and not running)
        self.pws_hold_seconds_spin.setEnabled(not measuring and not running)
        self.pws_transition_seconds_spin.setEnabled(not measuring and not running)
        for spin in self.low_start_spins.values():
            spin.setEnabled(not measuring and not running)
        for spin in self.high_start_spins.values():
            spin.setEnabled(not measuring and not running)
        self.reset_start_speeds_button.setEnabled(not measuring and not running)
        for button in self.measure_buttons.values():
            button.setEnabled(connected and not measuring and not running)

    def _append_log_record(self, record: object) -> None:
        if not isinstance(record, dict):
            return
        raw_line = (
            f"{record.get('timestamp', datetime.now().strftime('%H:%M:%S'))} "
            f"[{record.get('level', '')}] "
            f"[{record.get('stage', '')}] "
            f"{record.get('message', '')}"
        )
        fields = record.get("fields", {})
        if fields:
            raw_line += " | " + ", ".join(f"{key}={value}" for key, value in fields.items())
        traceback_text = record.get("traceback", "")
        if traceback_text:
            raw_line += "\n" + traceback_text
        self.log_view.appendPlainText(raw_line)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self.engine.running:
            self.engine.cancel("GUI 종료로 PWS 측정을 중지했습니다.")
        if self.run_timer.isActive():
            self._finish_run(completed=False)
        if self.controller is not None:
            self.controller.disconnect()
        self._shutdown_logging()
        super().closeEvent(event)

    def _shutdown_logging(self) -> None:
        for handler in list(self.logger.handlers):
            handler.flush()
            handler.close()
            self.logger.removeHandler(handler)


def launch() -> int:
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    return app.exec_()
