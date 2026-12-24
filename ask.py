"""Programın girişi. Asıl iş `text2sql/cli.py` içindedir."""

import sys

from text2sql.cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
