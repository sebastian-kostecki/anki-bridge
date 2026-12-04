#!/usr/bin/env python3
"""Print the SYNC_USER1 line for .env, with the password hashed.

The sync server expects a PHC-format PBKDF2 hash when PASSWORDS_HASHED is set.
The password is read from a prompt (or one line of stdin), never from the
command line, and is never printed.
"""

import base64
import getpass
import hashlib
import os
import sys

ITERATIONS = 600_000
KEY_LENGTH = 32


def b64(data: bytes) -> str:
    """Base64 without padding, as used by the PHC string format."""
    return base64.b64encode(data).decode("ascii").rstrip("=")


def phc_hash(password: str) -> str:
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS, KEY_LENGTH)
    return f"$pbkdf2-sha256$i={ITERATIONS},l={KEY_LENGTH}${b64(salt)}${b64(key)}"


def read_password() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("Sync password: ")
    if getpass.getpass("Repeat password: ") != password:
        sys.exit("Passwords do not match.")
    return password


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1] or set(sys.argv[1]) & set(":' "):
        sys.exit("Usage: hash-password.py <user>  (no spaces, colons or quotes)")
    password = read_password()
    if not password:
        sys.exit("Empty password.")
    print(f"SYNC_USER1='{sys.argv[1]}:{phc_hash(password)}'")


if __name__ == "__main__":
    main()
