#!/usr/bin/env python3
"""Receive router SMS JSON and forward the newest received SMS by email."""

from __future__ import annotations

import json
import argparse
import html as html_module
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Iterable

from flask import Flask, jsonify, request


@dataclass
class SmsMessage:
    sender: str
    content: str
    timestamp: str
    received: bool
    order: int


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def parse_timestamp(value: Any) -> float | None:
    if value is None or value == "":
        return None

    if isinstance(value, (int, float)):
        number = float(value)
        return number / 1000 if number > 10_000_000_000 else number

    text = str(value).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        number = float(text)
        return number / 1000 if number > 10_000_000_000 else number

    normalized = text.replace("Z", "+00:00")
    for candidate in (normalized, normalized.replace("/", "-")):
        try:
            parsed = datetime.fromisoformat(candidate)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except ValueError:
            pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
    ):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            pass

    return None


def is_received(value: Any) -> bool:
    return str(value or "").strip().lower() in {
        "recv",
        "receive",
        "received",
        "in",
        "incoming",
    }


def iter_messages(payload: Any) -> Iterable[SmsMessage]:
    order = 0

    def walk(node: Any, phone: str = "") -> Iterable[SmsMessage]:
        nonlocal order

        if isinstance(node, list):
            for item in node:
                yield from walk(item, phone)
            return

        if not isinstance(node, dict):
            return

        current_phone = as_text(
            node.get("session_phone")
            or node.get("send_number")
            or node.get("sender")
            or node.get("From")
            or phone
        )

        content = node.get("msg_content")
        timestamp = (
            node.get("time")
            or node.get("recv_time")
            or node.get("send_time")
            or node.get("timestamp")
        )
        direction = node.get("rcvorsend") or node.get("direction")

        if content is not None and timestamp is not None:
            order += 1
            yield SmsMessage(
                sender=current_phone,
                content=as_text(content),
                timestamp=as_text(timestamp),
                received=is_received(direction),
                order=order,
            )

        for key, value in node.items():
            if key in {"msg_content", "time", "recv_time", "send_time", "timestamp"}:
                continue
            yield from walk(value, current_phone)

    yield from walk(payload)


def newest_message(payload: Any) -> SmsMessage | None:
    messages = list(iter_messages(payload))
    if not messages:
        return None

    received = [message for message in messages if message.received]
    candidates = received or messages

    def sort_key(message: SmsMessage) -> tuple[int, float, int]:
        timestamp = parse_timestamp(message.timestamp)
        return (timestamp is not None, timestamp or 0, message.order)

    return max(candidates, key=sort_key)


def send_email(
    message: SmsMessage,
    smtp_config: dict[str, Any],
    mail_config: dict[str, Any],
) -> None:
    host = str(smtp_config["host"])
    username = str(smtp_config.get("username", ""))
    password = str(smtp_config.get("password", ""))
    sender = str(smtp_config.get("from", username))
    configured_recipients = smtp_config["to"]
    if isinstance(configured_recipients, str):
        recipients = [item.strip() for item in configured_recipients.split(",") if item.strip()]
    else:
        recipients = [str(item).strip() for item in configured_recipients if str(item).strip()]
    if not recipients:
        raise RuntimeError("smtp.to must contain at least one address")

    security = str(smtp_config.get("security", "ssl")).lower()
    if security in {"no", "none", "plain"}:
        security = "none"
    if security not in {"ssl", "starttls", "none"}:
        raise RuntimeError(f"Unsupported SMTP security mode: {security}")

    default_port = 465 if security == "ssl" else 587
    port = int(smtp_config.get("port", default_port))
    timeout = int(smtp_config.get("timeout", 20))
    verify_tls = bool(smtp_config.get("verify_tls", True))

    subject_sender = re.sub(r"[\r\n]+", " ", message.sender or "unknown")
    values = {
        "sender": message.sender or "unknown",
        "timestamp": message.timestamp or "unknown",
        "content": message.content,
    }
    subject_template = str(mail_config.get("subject", "New SMS from {sender}"))
    subject = subject_template.format(**values)
    mail_format = str(mail_config.get("format", "plain")).lower()

    mail = EmailMessage()
    mail["From"] = sender
    mail["To"] = ", ".join(recipients)
    mail["Subject"] = re.sub(r"[\r\n]+", " ", subject or subject_sender)

    if mail_format == "html":
        html_values = {key: html_module.escape(value) for key, value in values.items()}
        html_template = str(mail_config.get("html_body", "<p>{content}</p>"))
        plain_template = str(mail_config.get("body", "{content}"))
        mail.set_content(plain_template.format(**values))
        mail.add_alternative(html_template.format(**html_values), subtype="html")
    else:
        body_template = str(
            mail_config.get(
                "body",
                "Sender: {sender}\nTime: {timestamp}\nContent:\n{content}\n",
            )
        )
        mail.set_content(body_template.format(**values))

    tls_context = (
        ssl.create_default_context()
        if verify_tls
        else ssl._create_unverified_context()
    )
    client: smtplib.SMTP | None = None
    try:
        if security == "ssl":
            client = smtplib.SMTP_SSL(host, port, context=tls_context, timeout=timeout)
        else:
            client = smtplib.SMTP(host, port, timeout=timeout)

        client.ehlo()
        if security == "starttls":
            client.starttls(context=tls_context)
            client.ehlo()
        if username:
            client.login(username, password)
        client.send_message(mail, to_addrs=recipients)
    finally:
        if client is not None:
            try:
                client.quit()
            except smtplib.SMTPServerDisconnected:
                # Some SMTP servers close immediately after accepting DATA.
                pass


def load_config(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as config_file:
        config = json.load(config_file)

    server = config.get("server", {})
    smtp = config.get("smtp", {})
    for field in ("host", "port", "path"):
        if field not in server:
            raise RuntimeError(f"Missing server.{field} in {path}")
    for field in ("host", "port", "security", "from", "to"):
        if field not in smtp:
            raise RuntimeError(f"Missing smtp.{field} in {path}")
    return config


def create_app(config: dict[str, Any]) -> Flask:
    app = Flask(__name__)
    app.config["SMS_MAILER"] = config
    server_config = config["server"]

    def authorized() -> bool:
        expected = str(server_config.get("token", ""))
        if not expected:
            return True
        supplied = request.headers.get("X-Webhook-Token", "")
        if supplied == expected:
            return True
        return request.headers.get("Authorization", "") == f"Bearer {expected}"

    @app.post(server_config["path"])
    def webhook():
        if not authorized():
            return jsonify(ok=False, error="unauthorized"), 401

        try:
            length = request.content_length or 0
            if length <= 0 or length > 4 * 1024 * 1024:
                raise ValueError("invalid request size")

            payload = request.get_json(silent=True)
            if payload is None:
                raise ValueError("request body must be JSON")
            if isinstance(payload, str):
                payload = json.loads(payload)
            message = newest_message(payload)
            if message is None:
                raise ValueError("no SMS message found")

            send_email(message, config["smtp"], config.get("mail", {}))
            print(
                f"forwarded SMS from {message.sender or 'unknown'}: "
                f"{message.content[:80]}",
                flush=True,
            )
            return jsonify(ok=True)
        except Exception as error:
            print(f"request failed: {error}", flush=True)
            return jsonify(ok=False, error=str(error)), 400

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path(__file__).with_name("config.json"),
    )
    args = parser.parse_args()
    config = load_config(args.config)
    server = config["server"]
    print(
        f"listening on http://{server['host']}:{server['port']}{server['path']}",
        flush=True,
    )
    create_app(config).run(
        host=server["host"],
        port=int(server["port"]),
        threaded=True,
    )


if __name__ == "__main__":
    main()
