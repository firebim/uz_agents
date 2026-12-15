"""Entry point of ``python -m app.eval``."""

import sys

from app.eval.cli import main

if __name__ == "__main__":
    sys.exit(main())
