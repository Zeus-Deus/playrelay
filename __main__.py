"""Run the installed plugin directory directly, keeping the caller's project directory."""

from playrelay.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
