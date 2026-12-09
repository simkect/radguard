"""Isolated docx parser used when ``RADGUARD_SANDBOX=1``.

The worker applies RLIMIT_AS/RLIMIT_CPU before importing the parser, reads the
container from stdin and emits JSON on stdout.  It has no network or filesystem
access in the deployment sandbox (gVisor + NetworkPolicy); the limits here are
the second line of defence.
"""
from __future__ import annotations

import json
import resource
import sys


def _limit() -> None:
    try:
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
    except (ValueError, OSError):  # pragma: no cover - platform dependent
        pass


def main() -> int:
    _limit()
    from .ingestion import parse_docx

    blob = sys.stdin.buffer.read()
    result = parse_docx(blob)
    sys.stdout.write(
        json.dumps(
            {
                "fields": result.fields,
                "provenance": result.provenance,
                "anomalies": result.anomalies,
            },
            default=str,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
