"""Metin yardımcıları."""

import unicodedata

# Türkçe harfler ve küçük-büyük harfte farklı davranan I/İ. Python'un lower() işlevi "I" harfini "i" yapar.
TURKISH = {"İ": "i", "ı": "i", "Ş": "s", "ş": "s", "Ğ": "g", "ğ": "g", "Ü": "u", "ü": "u", "Ö": "o", "ö": "o",
           "Ç": "c", "ç": "c", "Â": "a", "â": "a", "Î": "i", "î": "i", "Û": "u", "û": "u"}
_TABLE = str.maketrans(TURKISH)


def fold(text: str) -> str:
    """Karşılaştırma için: küçük harf, Türkçe karaktersiz, tek boşluklu metin."""
    # NFC, iki parçalı yazılan harfleri ("i" + nokta) tek harfe çevirir. Kalan nokta işareti silinir.
    text = unicodedata.normalize("NFC", text).translate(_TABLE).lower().replace("\u0307", "")
    return " ".join(text.split())


def quote(value: str) -> str:
    """Değeri SQL metni yapar. İçindeki tek tırnak çiftlenir, böylece değer SQL'e karışamaz."""
    return "'" + value.replace("'", "''") + "'"
