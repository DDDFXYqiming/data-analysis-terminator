"""独立的本机邮件订阅服务。仅在显式启动的进程中调度。"""
from __future__ import annotations

import argparse
import html
import json
import mimetypes
import os
import re
import smtplib
import sqlite3
import ssl
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIRequestHandler, make_server

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from terminator.config.profile import clear_profile_caches
from terminator.sdk import open_profile


class MailConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = Field(default=587, ge=1, le=65535)
    sender: str
    recipients: dict[str, list[str]]

    @model_validator(mode="after")
    def validate_targets(self):
        if not self.recipients or not self.host.strip():
            raise ValueError("需要邮件服务器和允许的订阅范围")
        for profile, addresses in self.recipients.items():
            if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", profile) or not addresses:
                raise ValueError("请检查方案目录名和收件人列表")
            for address in [self.sender, *addresses]:
                if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", address):
                    raise ValueError("仅接受单个邮箱地址")
        return self


def deliver(config: MailConfig, profile: str, recipient: str, root: Path) -> str:
    if not config.enabled or recipient not in config.recipients.get(profile, []):
        return "已取消，目标不在允许范围内"
    try:
        clear_profile_caches()
        directory = (root / uuid.uuid4().hex).resolve()
        with open_profile(profile) as report:
            if report.path.resolve() != report.path or report.path.is_symlink():
                return "生成失败，方案目录不能是链接"
            files = report.generate_report(directory)
        if not files:
            return "生成失败，没有可用产物"
        mail = EmailMessage()
        mail["Subject"] = f"报告订阅 · {profile}"
        mail["From"], mail["To"] = config.sender, recipient
        mail.set_content(f"方案 {profile}\n生成时间 {datetime.now().astimezone():%Y-%m-%d %H:%M %z}\n"
                         "如需退订，请联系报告管理员在本机订阅页移除对应邮箱。")
        for file in files.values():
            path = Path(file).resolve(strict=True)
            if not path.is_relative_to(directory) or not path.is_file():
                return "生成失败，附件不在本次报告目录"
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            major, minor = mime.split("/", 1)
            mail.add_attachment(path.read_bytes(), maintype=major, subtype=minor, filename=path.name)
    except Exception as exc:
        return f"生成失败（{type(exc).__name__}），请检查方案、数据源和生成日志"
    try:
        with smtplib.SMTP(config.host, config.port, timeout=30) as smtp:
            if config.host != "127.0.0.1":
                smtp.starttls(context=ssl.create_default_context())
                user = os.getenv("DAT_SMTP_USER")
                if user:
                    smtp.login(user, os.environ["DAT_SMTP_PASSWORD"])
            smtp.send_message(mail)
    except smtplib.SMTPAuthenticationError:
        return "投递失败，SMTP 认证未通过"
    except smtplib.SMTPRecipientsRefused:
        return "投递失败，邮件服务器拒收该地址"
    except (ssl.SSLError, smtplib.SMTPNotSupportedError):
        return "投递失败，请检查 STARTTLS 和服务器证书"
    except (ConnectionRefusedError, TimeoutError) as exc:
        return f"投递失败（{type(exc).__name__}），请检查 SMTP 主机与端口"
    except Exception as exc:
        return f"投递未确认（{type(exc).__name__}），请核对邮件服务器记录"
    return f"已交给邮件服务器 · {len(files)} 个附件"


PERIODS = {"daily": "每天", "weekday": "周一至周五", **{str(i): f"每周{d}" for i, d in enumerate("一二三四五六日")}}


class Subscriptions:
    def __init__(self, config: MailConfig, db: sqlite3.Connection, pool: ThreadPoolExecutor, root: Path):
        self.config, self.db, self.pool, self.root = config, db, pool, root
        self.pending = {}
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT, email TEXT, period TEXT,
                at TEXT, paused INTEGER DEFAULT 0, UNIQUE(profile, email, period, at));
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY, sub INTEGER, profile TEXT, email TEXT, started TEXT,
                slot TEXT, result TEXT, elapsed REAL, UNIQUE(sub, slot));
        """)

    def allowed(self, row):
        return row["email"] in self.config.recipients.get(row["profile"], ())

    def start(self, row, now: datetime, slot: str | None = None):
        if not self.allowed(row) or row["id"] in self.pending:
            return False
        with self.db:
            run = self.db.execute(
                "INSERT OR IGNORE INTO runs(sub,profile,email,started,slot,result) VALUES(?,?,?,?,?,?)",
                (row["id"], row["profile"], row["email"], now.strftime("%Y-%m-%d %H:%M:%S %z"), slot, "执行中"),
            )
        if not run.rowcount:
            return False
        future = self.pool.submit(deliver, self.config, row["profile"], row["email"], self.root)
        self.pending[row["id"]] = (future, run.lastrowid, time.monotonic())
        return True

    def finish_pending(self):
        for key, (future, run, start) in list(self.pending.items()):
            if future.done():
                with self.db:
                    self.db.execute("UPDATE runs SET result=?, elapsed=? WHERE id=?",
                                    (future.result(), round(time.monotonic() - start, 2), run))
                del self.pending[key]

    def tick(self):
        self.finish_pending()
        now = datetime.now().astimezone()
        for row in self.db.execute("SELECT * FROM subscriptions WHERE paused=0 AND at=?", (now.strftime("%H:%M"),)):
            if row["period"] in ("daily", str(now.weekday())) or (row["period"] == "weekday" and now.weekday() < 5):
                self.start(row, now, now.strftime("%Y-%m-%d %H:%M"))

    def change(self, fields):
        action = fields.get("action")
        if action == "create":
            pair = fields.get("target", "").split("|", 1)
            at, period = fields.get("at", ""), fields.get("period", "")
            if (len(pair) != 2 or pair[1] not in self.config.recipients.get(pair[0], ())
                    or period not in PERIODS or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", at)):
                return "请选择已允许的方案、邮箱、周期和时间"
            with self.db:
                cur = self.db.execute("INSERT OR IGNORE INTO subscriptions(profile,email,period,at) VALUES(?,?,?,?)",
                                      (*pair, period, at))
            return "已创建订阅" if cur.rowcount else "该订阅已存在"
        row = self.db.execute("SELECT * FROM subscriptions WHERE id=?", (fields.get("id"),)).fetchone()
        if not row:
            return "订阅不存在"
        if row["id"] in self.pending:
            return "该任务正在执行，请完成后再操作"
        if action == "send":
            return "已提交" if self.start(row, datetime.now().astimezone()) else "该订阅已不在允许范围内"
        if action == "resume" and not self.allowed(row):
            return "收件人或方案已停用"
        with self.db:
            if action == "delete":
                self.db.execute("DELETE FROM subscriptions WHERE id=?", (row["id"],))
                return "已退订，历史记录保留"
            if action in ("pause", "resume"):
                self.db.execute("UPDATE subscriptions SET paused=? WHERE id=?", (action == "pause", row["id"]))
                return "已暂停" if action == "pause" else "已恢复"
        return "未知操作"

    def snapshot(self):
        entries = [dict(row, allowed=self.allowed(row), busy=row["id"] in self.pending)
                   for row in self.db.execute("SELECT * FROM subscriptions ORDER BY id DESC")]
        history = [dict(row) for row in self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 50")]
        return {"subscriptions": entries, "history": history, "time": datetime.now().astimezone().strftime("%H:%M:%S %z")}

    def web(self, environ, respond):
        host = f"127.0.0.1:{environ['SERVER_PORT']}"
        method, path = environ["REQUEST_METHOD"], environ["PATH_INFO"]
        kind = "text/plain"
        status, body = "404 Not Found", "无此页面"
        if environ.get("HTTP_HOST") != host:
            status, body = "403 Forbidden", "请用本机地址访问"
        elif method == "GET" and path == "/":
            kind, status = "text/html", "200 OK"
            options = "".join(f'<option>{html.escape(name)}|{html.escape(address)}</option>'
                              for name, addresses in self.config.recipients.items() for address in addresses)
            choices = "".join(f'<option value="{k}">{v}</option>' for k, v in PERIODS.items())
            body = Path(__file__).with_name("subscriptions.html").read_text(encoding="utf-8")
            body = body.replace("{{targets}}", options).replace("{{periods}}", choices)
        elif method == "GET" and path == "/state":
            kind, status, body = "application/json", "200 OK", json.dumps(self.snapshot())
        elif method == "POST" and path == "/change":
            if environ.get("HTTP_ORIGIN") != f"http://{host}" or environ.get("HTTP_X_DAT") != "subscriptions":
                status, body = "403 Forbidden", "仅允许本机管理页操作"
            else:
                size = int(environ.get("CONTENT_LENGTH") or 0)
                if 0 < size <= 4096:
                    raw = environ["wsgi.input"].read(size).decode("utf-8", "replace")
                    fields = {k: v[-1] for k, v in parse_qs(raw).items()}
                    status, body = "200 OK", self.change(fields)
        respond(status, [("Content-Type", kind + "; charset=utf-8"), ("Cache-Control", "no-store"),
                         ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff")])
        return [body.encode()]


class LocalHandler(WSGIRequestHandler):
    # 浏览器预建的空连接不能长期阻塞调度。
    timeout = 3


def main():
    parser = argparse.ArgumentParser(description="本机报告邮件订阅")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8176)
    args = parser.parse_args()
    raw = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("enabled") is not True:
        raise SystemExit("订阅未启用")
    config = MailConfig.model_validate(raw)
    home = args.config.resolve().with_suffix(".subscriptions")
    home.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(home / "subscriptions.db")) as db, ThreadPoolExecutor(max_workers=1) as pool:
        app = Subscriptions(config, db, pool, home / "reports")
        with make_server("127.0.0.1", args.port, app.web, handler_class=LocalHandler) as server:
            server.timeout = 1
            with db:
                db.execute("UPDATE runs SET result='上次进程中断，发送结果未知' WHERE result='执行中'")
            print(f"订阅管理 http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                while True:
                    app.tick()
                    server.handle_request()
            except KeyboardInterrupt:
                pool.shutdown(wait=True)
                app.finish_pending()


if __name__ == "__main__":
    main()
