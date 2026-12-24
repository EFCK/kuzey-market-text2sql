"""Türkçe soruyu SQL'e çeviren ve cevaplayan paket."""

import sys

# Veritabanı kilitlerinden biri (setconfig) Python 3.12 ile geldi. Bu kontrol, eski sürümde anlaşılır bir mesaj verir.
if sys.version_info < (3, 12):
    print("Bu program Python 3.12 ya da daha yeni bir sürüm ister. Bu sürüm: "
          + ".".join(map(str, sys.version_info[:3])), file=sys.stderr)
    sys.exit(2)
