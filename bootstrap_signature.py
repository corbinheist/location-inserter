#!/usr/bin/env python3
"""Authenticate with Gmail and dump current signatures to signatures/<email>.html.

Usage:
    bootstrap_signature.py              # interactive OAuth + dump every sendAs
    bootstrap_signature.py <email>      # dump just that sendAs alias

After running, edit each signatures/<email>.html and replace the location lines
with the literal placeholder {LOCATION_BLOCK} (no surrounding tags — the updater
will substitute an HTML block in its place).
"""

from __future__ import annotations

import os
import sys

import gmail_signature

SIGNATURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "signatures")


def dump(send_as_email: str, html: str) -> str:
    os.makedirs(SIGNATURES_DIR, exist_ok=True)
    path = os.path.join(SIGNATURES_DIR, f"{send_as_email}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path


def main(argv: list[str]) -> int:
    target = argv[1] if len(argv) > 1 else None

    auth_email, creds = gmail_signature.get_credentials()
    print(f"Authenticated as {auth_email}")

    aliases = gmail_signature.list_send_as(creds)
    if not aliases:
        print("No sendAs aliases found.", file=sys.stderr)
        return 1

    matched = [a for a in aliases if not target or a["sendAsEmail"] == target]
    if target and not matched:
        print(
            f"No sendAs alias {target!r} on this account. Available: "
            + ", ".join(a["sendAsEmail"] for a in aliases),
            file=sys.stderr,
        )
        return 1

    for alias in matched:
        email = alias["sendAsEmail"]
        signature = alias.get("signature", "") or ""
        path = dump(email, signature)
        marker = "(empty)" if not signature else f"{len(signature)} chars"
        print(f"  {email} -> {path}  [{marker}]")

    print()
    print("Edit each file: replace the location lines with the literal text")
    print("  {LOCATION_BLOCK}")
    print("(no surrounding tags). The updater will substitute the HTML block there.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
