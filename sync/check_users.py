"""Entrypoint: refuse to start on a malformed password hash, then run the command.

The sync server only parses the hash at the first login, where a bad value makes
it panic and fail later requests while the process keeps running. Values are
never printed.
"""

import os
import re
import sys

# PHC string: $algorithm[$params]$salt$hash
PHC = re.compile(
    r"\$pbkdf2-sha(256|512)"
    r"(\$[a-z]+=\d+(,[a-z]+=\d+)*)?"
    r"\$[A-Za-z0-9+/.-]{4,64}"
    r"\$[A-Za-z0-9+/]{14,86}"
)


def bad_users(env) -> list[str]:
    """Names of SYNC_USERn variables that are not user:phc_hash."""
    # Like the server: any value of PASSWORDS_HASHED, even empty, turns hashing on.
    if "PASSWORDS_HASHED" not in env:
        return []
    bad = []
    number = 1
    while (name := f"SYNC_USER{number}") in env:
        user, _, password_hash = env[name].partition(":")
        if not user or not PHC.fullmatch(password_hash):
            bad.append(name)
        number += 1
    return bad


def main() -> None:
    if bad := bad_users(os.environ):
        sys.exit(
            f"ERROR: {', '.join(bad)} is not in the form user:password_hash, "
            "but PASSWORDS_HASHED is set. Generate the line with "
            "scripts/hash-password.py and keep the single quotes in .env."
        )
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
