import io
import logging
import logging.handlers
import os
import sys

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
SECTION_WIDTH = 60
SECTION_CHAR = "="


def setup_logger(log_dir="logs", log_prefix="terminator", log_level=logging.INFO):
    os.makedirs(log_dir, exist_ok=True)
    log_file_path = os.path.join(log_dir, f"{log_prefix}.log")

    logger = logging.getLogger("terminator")
    logger.setLevel(log_level)

    if logger.handlers:
        return logger

    file_handler = logging.handlers.TimedRotatingFileHandler(
        log_file_path, when="midnight", interval=1, backupCount=30, encoding="utf-8"
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    logger.addHandler(file_handler)

    if sys.platform == "win32":
        try:
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    console_handler = logging.StreamHandler(stream=sys.stdout)
    console_handler.setLevel(log_level)
    console_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    logger.addHandler(console_handler)

    logger.info(f"日志初始化完成: {log_file_path}")
    return logger


def get_logger(name="terminator"):
    return logging.getLogger(name)


def log_section(logger, title, char=SECTION_CHAR, width=SECTION_WIDTH):
    line = char * width
    logger.info(line)
    logger.info(title)
    logger.info(line)

