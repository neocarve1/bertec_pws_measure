from __future__ import annotations

import logging
import os
import traceback
from datetime import datetime
from typing import Any, Dict

from qtpy.QtCore import QObject, Signal


FIELDS_KEY = "_fields"
STAGE_KEY = "_stage"


class LogEmitter(QObject):
    record_emitted = Signal(object)


class QtSignalHandler(logging.Handler):
    def __init__(self, emitter: LogEmitter) -> None:
        super().__init__()
        self._emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        try:
            payload = {
                "timestamp": datetime.fromtimestamp(record.created).strftime("%H:%M:%S.%f")[:-3],
                "level": record.levelname,
                "logger": record.name,
                "stage": getattr(record, STAGE_KEY, ""),
                "message": record.getMessage(),
                "fields": getattr(record, FIELDS_KEY, {}),
                "traceback": "".join(traceback.format_exception(*record.exc_info)).strip()
                if record.exc_info
                else "",
            }
            self._emitter.record_emitted.emit(payload)
        except Exception:
            traceback.print_exc()


def _format_fields(fields: Dict[str, Any]) -> str:
    if not fields:
        return ""
    return " | " + ", ".join(f"{key}={value}" for key, value in fields.items())


class StructuredFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        stage = getattr(record, STAGE_KEY, "")
        fields = getattr(record, FIELDS_KEY, {})
        prefix = f"[{record.levelname:<7}]"
        logger_name = f"[{record.name}]"
        stage_name = f"[{stage}]" if stage else ""
        message = record.getMessage()
        base = " ".join(part for part in [prefix, logger_name, stage_name, message] if part)
        line = f"{self.formatTime(record, self.datefmt)} {base}{_format_fields(fields)}"
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def configure_logging(base_dir: str) -> tuple[logging.Logger, LogEmitter, str]:
    logs_dir = os.path.join(base_dir, "logs")
    os.makedirs(logs_dir, exist_ok=True)

    session_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(logs_dir, f"session_{session_stamp}.log")

    logger = logging.getLogger("bertec_pws_measure")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False

    formatter = StructuredFormatter(datefmt="%H:%M:%S")

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    emitter = LogEmitter()
    gui_handler = QtSignalHandler(emitter)
    gui_handler.setLevel(logging.INFO)
    gui_handler.setFormatter(formatter)
    logger.addHandler(gui_handler)

    return logger, emitter, log_path


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"bertec_pws_measure.{name}")


def log_event(
    logger: logging.Logger,
    level: int,
    stage: str,
    message: str,
    **fields: Any,
) -> None:
    logger.log(level, message, extra={STAGE_KEY: stage, FIELDS_KEY: fields})
