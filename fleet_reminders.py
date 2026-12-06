#!/usr/bin/env python3
"""Fleet MOT and tax reminders using the Vardic UK vehicle data API.

Reads a CSV of registrations, looks up MOT expiry and tax due date for each,
and sends a digest of everything due within N days by email and/or Slack.

Standard library only. The API key is read from VARDIC_API_KEY.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import smtplib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any, Callable, Iterable, Optional

__version__ = "1.0.0"
API_BASE = "https://api.vardic.dev"
SIGNUP_URL = "https://vardic.dev/signup?utm_source=github&utm_medium=starter&utm_campaign=dec-push"


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(f"{code} (HTTP {status}){': ' + message if message else ''}")
        self.status = status
        self.code = code


@dataclass
class Vehicle:
    reg: str
    label: str = ""
    make: str = ""
    model: str = ""
    mot_expiry: Optional[dt.date] = None
    tax_due: Optional[dt.date] = None
    error: str = ""

    def title(self) -> str:
        car = " ".join(p for p in (self.make.title(), self.model.title()) if p)
        parts = [self.reg]
        if self.label:
            parts.append(self.label)
        if car:
            parts.append(car)
        return " - ".join(parts)


@dataclass
class Item:
    vehicle: Vehicle
    kind: str  # "MOT" or "Tax"
    due: dt.date
    days: int


@dataclass
class Digest:
    today: dt.date
    window: int
    items: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    checked: int = 0

    @property
    def empty(self) -> bool:
        return not self.items and not self.errors


def normalise_reg(reg: str) -> str:
    return "".join(reg.split()).upper()


def read_fleet(path: str) -> list[tuple[str, str]]:
    """Return (reg, label) pairs. Needs a 'reg' column; 'label' or 'driver' is optional."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"{path} is empty")
        cols = {(c or "").strip().lower(): c for c in reader.fieldnames}
        if "reg" not in cols:
            raise ValueError(f"{path} needs a 'reg' column (found: {', '.join(reader.fieldnames)})")
        label_col = cols.get("label") or cols.get("driver")
        out, seen = [], set()
        for row in reader:
            reg = normalise_reg(row.get(cols["reg"]) or "")
            if not reg or reg in seen:
                continue
            seen.add(reg)
            out.append((reg, (row.get(label_col) or "").strip() if label_col else ""))
        return out


def parse_date(value: Any) -> Optional[dt.date]:
    if not value or not isinstance(value, str):
        return None
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError:
        return None


def lookup(reg: str, api_key: str, base_url: str = API_BASE, timeout: float = 20.0, retries: int = 2) -> dict:
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/vehicles/" + urllib.parse.quote(reg, safe=""),
        headers={"x-api-key": api_key, "user-agent": f"fleet-mot-reminders/{__version__}"},
    )
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return json.load(res)["data"]
        except urllib.error.HTTPError as e:
            try:
                err = json.load(e).get("error", {})
            except Exception:
                err = {}
            if e.code in (502, 503) and attempt < retries:
                time.sleep(1 + attempt)
                continue
            raise ApiError(e.code, err.get("code") or "http_error", err.get("message") or "") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries:
                time.sleep(1 + attempt)
                continue
            raise ApiError(0, "network_error", str(getattr(e, "reason", e))) from None
    raise AssertionError("unreachable")


def fetch_vehicle(reg: str, label: str, api_key: str, base_url: str = API_BASE,
                  fetch: Callable[..., dict] = lookup) -> Vehicle:
    v = Vehicle(reg=reg, label=label)
    try:
        data = fetch(reg, api_key, base_url)
    except ApiError as e:
        v.error = "not found" if e.code == "vehicle_not_found" else str(e)
        return v
    v.make = data.get("make") or ""
    v.model = data.get("model") or ""
    v.mot_expiry = parse_date((data.get("mot") or {}).get("expiryDate"))
    v.tax_due = parse_date((data.get("tax") or {}).get("dueDate"))
    return v


def build_digest(vehicles: Iterable[Vehicle], days: int, today: Optional[dt.date] = None) -> Digest:
    today = today or dt.date.today()
    vehicles = list(vehicles)
    digest = Digest(today=today, window=days, checked=len(vehicles))
    for v in vehicles:
        if v.error:
            digest.errors.append(v)
            continue
        for kind, due in (("MOT", v.mot_expiry), ("Tax", v.tax_due)):
            if due is None:
                continue
            left = (due - today).days
            if left <= days:
                digest.items.append(Item(v, kind, due, left))
    digest.items.sort(key=lambda i: (i.days, i.vehicle.reg, i.kind))
    return digest


def when(days: int) -> str:
    if days < 0:
        n = -days
        return f"expired {n} day{'s' if n != 1 else ''} ago"
    if days == 0:
        return "expires today"
    if days == 1:
        return "expires tomorrow"
    return f"expires in {days} days"


def render_text(d: Digest) -> str:
    head = f"Fleet reminders for {d.today:%d %b %Y}: {len(d.items)} due within {d.window} days ({d.checked} vehicles checked)"
    lines = [head, ""]
    if not d.items:
        lines.append(f"Nothing due in the next {d.window} days.")
    for i in d.items:
        lines.append(f"- {i.vehicle.title()}: {i.kind} {when(i.days)} ({i.due:%d %b %Y})")
    if d.errors:
        lines += ["", "Could not check:"]
        lines += [f"- {v.reg}: {v.error}" for v in d.errors]
    return "\n".join(lines)


def render_slack(d: Digest) -> dict:
    blocks: list[dict] = [{"type": "header", "text": {"type": "plain_text", "text": f"Fleet reminders: {len(d.items)} due within {d.window} days"}}]
    if not d.items:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"Nothing due in the next {d.window} days."}})
    for i in d.items:
        mark = ":red_circle:" if i.days < 0 else ":large_orange_circle:" if i.days <= 7 else ":large_yellow_circle:"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"{mark} *{_esc(i.vehicle.title())}*\n{i.kind} {when(i.days)} ({i.due:%d %b %Y})"}})
    if d.errors:
        text = "\n".join(f"{v.reg}: {_esc(v.error)}" for v in d.errors)
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"Could not check:\n{text}"}]})
    return {"text": render_text(d).splitlines()[0], "blocks": blocks[:50]}


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def send_slack(d: Digest, webhook: str, timeout: float = 15.0) -> None:
    if not webhook.startswith("https://"):
        raise ValueError("SLACK_WEBHOOK_URL must be an https:// URL")
    req = urllib.request.Request(webhook, data=json.dumps(render_slack(d)).encode(),
                                 headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        res.read()


def build_email(d: Digest, sender: str, to: list[str]) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"Fleet reminders: {len(d.items)} MOT/tax dates within {d.window} days"
    msg["From"] = sender
    msg["To"] = ", ".join(to)
    msg.set_content(render_text(d))
    return msg


def send_email(d: Digest, env: dict, smtp_factory: Callable[..., Any] = smtplib.SMTP) -> None:
    host = env["SMTP_HOST"]
    port = int(env.get("SMTP_PORT") or 587)
    user, password = env.get("SMTP_USER"), env.get("SMTP_PASSWORD")
    to = [a.strip() for a in env["EMAIL_TO"].split(",") if a.strip()]
    msg = build_email(d, env.get("EMAIL_FROM") or user or "", to)
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=30) as s:
            if user and password:
                s.login(user, password)
            s.send_message(msg)
        return
    with smtp_factory(host, port, timeout=30) as s:
        s.starttls()
        if user and password:
            s.login(user, password)
        s.send_message(msg)


def main(argv: Optional[list[str]] = None, env: Optional[dict] = None) -> int:
    env = os.environ if env is None else env
    p = argparse.ArgumentParser(description="Email or Slack a digest of fleet MOT and tax dates due soon.")
    p.add_argument("csv", nargs="?", default="fleet.csv", help="CSV with a 'reg' column and optional 'label'/'driver' (default fleet.csv)")
    p.add_argument("--days", type=int, default=int(env.get("REMIND_DAYS") or 30), help="remind this many days ahead (default 30, or REMIND_DAYS)")
    p.add_argument("--email", action="store_true", help="send by email (SMTP_HOST, EMAIL_TO ...)")
    p.add_argument("--slack", action="store_true", help="send to Slack (SLACK_WEBHOOK_URL)")
    p.add_argument("--dry-run", action="store_true", help="print the digest and send nothing")
    p.add_argument("--always", action="store_true", help="send even when nothing is due")
    p.add_argument("--base-url", default=env.get("VARDIC_BASE_URL") or API_BASE, help=argparse.SUPPRESS)
    a = p.parse_args(argv)

    key = env.get("VARDIC_API_KEY")
    if not key:
        print(f"Set VARDIC_API_KEY. Get a free key: {SIGNUP_URL}", file=sys.stderr)
        return 2
    if a.days < 0:
        print("--days must be 0 or more", file=sys.stderr)
        return 2
    if not (a.email or a.slack or a.dry_run):
        # Pick channels from the environment when no flag is given.
        a.email = bool(env.get("SMTP_HOST") and env.get("EMAIL_TO"))
        a.slack = bool(env.get("SLACK_WEBHOOK_URL"))
        if not (a.email or a.slack):
            print("Nothing to send to. Use --dry-run, or set SLACK_WEBHOOK_URL / SMTP_HOST and EMAIL_TO.", file=sys.stderr)
            return 2
    try:
        fleet = read_fleet(a.csv)
    except (OSError, ValueError) as e:
        print(f"Cannot read fleet: {e}", file=sys.stderr)
        return 2

    vehicles = [fetch_vehicle(reg, label, key, a.base_url) for reg, label in fleet]
    digest = build_digest(vehicles, a.days)
    print(render_text(digest))
    if a.dry_run:
        return 0
    if digest.empty and not a.always:
        print("\nNothing to send.")
        return 0
    failed = False
    if a.email:
        try:
            send_email(digest, env)
            print("Email sent.")
        except (KeyError, OSError, smtplib.SMTPException, ValueError) as e:
            print(f"Email failed: {e!r}", file=sys.stderr)
            failed = True
    if a.slack:
        try:
            send_slack(digest, env["SLACK_WEBHOOK_URL"])
            print("Slack message sent.")
        except (KeyError, OSError, ValueError) as e:
            print(f"Slack failed: {type(e).__name__}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
