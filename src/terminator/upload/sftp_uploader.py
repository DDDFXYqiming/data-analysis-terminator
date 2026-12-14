from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from terminator.logger import get_logger

logger = get_logger()


class SFTPUploader:

    SOCKET_TIMEOUT = 30
    MAX_RETRIES = 3
    RETRY_DELAY = 2
    TEMP_SUFFIX = "sftptempfile"

    def __init__(self, host: str, port: int, user: str, password: str, remote_dir: str):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.remote_dir = remote_dir.rstrip("/")
        self._sftp = None
        self._transport = None

    def _connect(self) -> None:
        import socket

        import paramiko

        last_error: Exception | None = None
        for attempt in range(1, self.MAX_RETRIES + 1):
            sock = transport = sftp = None
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.SOCKET_TIMEOUT)
                transport = paramiko.Transport(sock)
                transport.connect(username=self.user, password=self.password)
                sftp = paramiko.SFTPClient.from_transport(transport)
                self._sftp = sftp
                self._transport = transport
                logger.info(
                    "SFTP uploader connected to %s:%s (attempt %d/%d)",
                    self.host,
                    self.port,
                    attempt,
                    self.MAX_RETRIES,
                )
                return
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "SFTP upload connect attempt %d/%d failed: %s",
                    attempt,
                    self.MAX_RETRIES,
                    exc,
                )
                for resource in (sftp, transport, sock):
                    if resource is not None:
                        try:
                            resource.close()
                        except Exception:
                            pass
                if attempt < self.MAX_RETRIES:
                    time.sleep(self.RETRY_DELAY)
        raise RuntimeError(f"SFTP 上传连接失败（{self.MAX_RETRIES} 次重试）: {last_error}") from last_error

    def _ensure_connected(self):
        if self._sftp is None:
            self._connect()
        assert self._sftp is not None
        return self._sftp

    def list_files(self) -> list[str]:
        try:
            return self._ensure_connected().listdir(self.remote_dir)
        except Exception as exc:
            logger.warning("listdir %s 失败: %s", self.remote_dir, exc)
            return []

    def upload(self, local_path: Path, remote_filename: str) -> str:
        local_path = Path(local_path)
        remote_final = f"{self.remote_dir}/{remote_filename}"

        last_error: Exception | None = None
        for attempt in range(1, self.MAX_RETRIES + 1):
            remote_temp = (
                f"{self.remote_dir}/{remote_filename}"
                f".{datetime.now().strftime('%Y%m%d%H%M%S')}.{self.TEMP_SUFFIX}"
            )
            logger.info("上传 %s -> %s (attempt %d/%d)", local_path, remote_final, attempt, self.MAX_RETRIES)
            try:
                sftp = self._ensure_connected()
                sftp.put(str(local_path), remote_temp)
                sftp.rename(remote_temp, remote_final)
                size = sftp.stat(remote_final).st_size
                logger.info("上传完成: %s (%s bytes)", remote_filename, size)
                return remote_final
            except Exception as exc:
                last_error = exc
                logger.warning("上传 attempt %d/%d 失败: %s", attempt, self.MAX_RETRIES, exc)
                try:
                    sftp.remove(remote_temp)
                except Exception:
                    pass
                self._sftp = None
                self._transport = None
                if attempt < self.MAX_RETRIES:
                    time.sleep(self.RETRY_DELAY)

        raise RuntimeError(f"SFTP 上传失败（{self.MAX_RETRIES} 次重试）: {last_error}") from last_error

    def close(self) -> None:
        for resource in (self._sftp, self._transport):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass
        self._sftp = None
        self._transport = None

