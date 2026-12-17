"""``python -m desalter`` entry point (SPEC §7)."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
