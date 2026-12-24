"""Web sayfasının girişi. Asıl iş `text2sql/web.py` içindedir."""

import sys

from text2sql.web import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
