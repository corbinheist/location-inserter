"""Shared logic for rendering signature templates and pushing them to Gmail."""

from __future__ import annotations

import html
import os
import tomllib
from dataclasses import dataclass

import gmail_signature
from location import format_coordinate

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
PLACEHOLDER = "{LOCATION_BLOCK}"


@dataclass
class Account:
    email: str
    auth_as: str
    template: str  # path relative to repo root


def load_accounts(path: str | None = None) -> list[Account]:
    path = path or os.path.join(REPO_DIR, "accounts.toml")
    if not os.path.exists(path):
        raise RuntimeError(f"Missing {path}. Copy accounts.toml.example to accounts.toml and edit.")
    with open(path, "rb") as f:
        data = tomllib.load(f)
    accounts = []
    for entry in data.get("account", []):
        accounts.append(
            Account(
                email=entry["email"],
                auth_as=entry.get("auth_as", entry["email"]),
                template=entry["template"],
            )
        )
    if not accounts:
        raise RuntimeError(f"No [[account]] entries in {path}.")
    return accounts


def render_location_block(lat: float, lon: float, alt: float | None, place: str) -> str:
    """Build the HTML fragment that replaces {LOCATION_BLOCK} in templates."""
    lat_str = format_coordinate(lat, "°N", "°S")
    lon_str = format_coordinate(lon, "°E", "°W")
    alt_str = f"{alt:.2f}m" if alt is not None else "N/A"
    line1 = html.escape(f"{lat_str}, {lon_str}, {alt_str}")
    line2 = html.escape(f"Location: {place}")
    return f"{line1}<br>{line2}"


def render_template(template_html: str, lat: float, lon: float, alt: float, place: str) -> str:
    if PLACEHOLDER not in template_html:
        raise RuntimeError(f"Template missing {PLACEHOLDER} placeholder.")
    return template_html.replace(PLACEHOLDER, render_location_block(lat, lon, alt, place))


def _read_template(account: Account) -> str:
    path = account.template
    if not os.path.isabs(path):
        path = os.path.join(REPO_DIR, path)
    if not os.path.exists(path):
        raise RuntimeError(
            f"Template not found for {account.email}: {path}. "
            "Run bootstrap_signature.py to seed it."
        )
    with open(path, encoding="utf-8") as f:
        return f.read()


def update_all(lat: float, lon: float, alt: float, place: str) -> list[tuple[str, str]]:
    """Update every configured account's signature. Returns [(email, status)]."""
    results: list[tuple[str, str]] = []
    creds_cache: dict[str, object] = {}

    for account in load_accounts():
        try:
            if account.auth_as not in creds_cache:
                _, creds = gmail_signature.get_credentials(account.auth_as)
                creds_cache[account.auth_as] = creds
            template = _read_template(account)
            rendered = render_template(template, lat, lon, alt, place)
            gmail_signature.set_signature(creds_cache[account.auth_as], account.email, rendered)
            results.append((account.email, "ok"))
        except Exception as e:  # surface per-account failure, keep going
            results.append((account.email, f"error: {e}"))
    return results
