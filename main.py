"""Точка входа Photo Resizer.

Без аргументов открывается графический интерфейс, с аргументами —
командный режим (см. ``python main.py --help``).
"""

from __future__ import annotations

import sys

def main() -> int:
    if len(sys.argv) > 1:
        from photo_resizer.cli import main as cli_main

        return cli_main(sys.argv[1:])

    from photo_resizer.gui import run

    run()
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
