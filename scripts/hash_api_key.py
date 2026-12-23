#!/usr/bin/env python3
"""Print a SHA-256 hash suitable for AGENT_API_KEYS.

The key is read from a hidden prompt (or stdin when piped), never from argv,
so it cannot leak into shell history or the process list. SHA-256 is only
safe here because API keys must be high-entropy random strings; do not hash
a human password with this.
"""

import argparse
import getpass
import hashlib
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()  # no positional args: the key must not be in argv
    if sys.stdin.isatty():
        api_key = getpass.getpass("API key: ")
    else:
        api_key = sys.stdin.read().rstrip("\r\n")
    if not api_key:
        print("error: empty API key", file=sys.stderr)
        return 2
    print(hashlib.sha256(api_key.encode()).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
