"""Sonuç karşılaştırma ve oylama. Oylamayı model değil, kod yapar. Sonuçlar bilgisayardan çıkmaz."""

from dataclasses import dataclass

from text2sql.agent import Candidate
from text2sql.answer import clean_note
from text2sql.database import QueryResult

TOLERANCE = 0.01 + 1e-6  # fazlalık, ikilik sayı hatası içindir: 0.31 - 0.30 tam 0.01 çıkmaz
MAX_TRIES = 200          # sütunları eşleştirirken yapılan en fazla deneme


# --- Sonuç karşılaştırma ---

def _cell(value) -> tuple:
    """Değeri türüyle birlikte yazar. Böylece metin ile sayı eşit olmaz ve farklı türler sıralanabilir."""
    if value is None:
        return 0, 0
    if isinstance(value, (int, float)):
        return 1, value
    return (2 if isinstance(value, str) else 3), value


def _same_cell(a: tuple, b: tuple) -> bool:
    return a == b or (a[0] == b[0] == 1 and abs(a[1] - b[1]) <= TOLERANCE)


def _same_rows(rows: list[tuple], others: list[tuple]) -> bool:
    """Satırlar, sıraları dışında aynı mı? Her satır, sıralı listede kendine uyan ilk boş satırı alır.

    İki sayı sütununda birden 0,01'lik farklar varsa uygun satırı başkası almış olabilir. O zaman sonuç "farklı"
    çıkar. Bu güvenli yöndür: farklı sonuçlar aynı sayılmaz, yalnızca kontrolcü gereğinden sık çalışır.
    """
    left = sorted(others)
    for row in sorted(rows):
        for position, other in enumerate(left):
            if all(map(_same_cell, row, other)):
                del left[position]
                break
            if other[0] > row[0] and not _same_cell(row[0], other[0]):
                return False  # liste sıralı, sonraki satırlar daha da uzaktır
        else:
            return False
    return True


def same_result(a: QueryResult, b: QueryResult) -> bool:
    """İki sonuç aynı mı? Satır sırası, sütun sırası ve sütun adları önemsizdir.

    Sütunlar tek tek eşleştirilir ve her adımda satırlar yeniden karşılaştırılır. Böylece yanlış bir eşleşme hemen
    elenir, bütün sütun sıraları denenmez. Deneme sınırı aşılırsa sonuçlar farklı sayılır.
    """
    if a.truncated != b.truncated or len(a.rows) != len(b.rows):
        return False
    if a.rows == b.rows:
        return True
    if len(a.rows[0]) != len(b.rows[0]):
        return False
    left, right = ([tuple(map(_cell, column)) for column in zip(*result.rows)] for result in (a, b))
    left_sorted, right_sorted = ([sorted(column) for column in columns] for columns in (left, right))
    tries = 0

    def match_rest(chosen: tuple[int, ...]) -> bool:
        """`chosen`, `left` içindeki ilk sütunların `right` içindeki karşılıklarıdır."""
        nonlocal tries
        current = len(chosen)
        if current == len(left):
            return True
        for position, column in enumerate(right_sorted):
            if position in chosen or not all(map(_same_cell, left_sorted[current], column)):
                continue
            tries += 1
            if tries > MAX_TRIES:
                return False
            picked = (*chosen, position)
            rows, others = zip(*left[:current + 1]), zip(*(right[number] for number in picked))
            if _same_rows(list(rows), list(others)) and match_rest(picked):
                return True
        return False

    return match_rest(())


# --- Oylama ---

@dataclass(frozen=True)
class Vote:
    kind: str                      # query, refuse, clarify, missing (değer bulunamadı) ya da none (çoğunluk yok)
    winner: Candidate | None       # çoğunluk yoksa None
    groups: list[list[Candidate]]  # aynı oyu verenler, gruplar ilk ajanlarının sırasındadır

    @property
    def shown(self) -> list[Candidate]:
        """Kontrolcüye gösterilen adaylar: her gruptan bir tane."""
        return [representative(group) for group in self.groups]


def representative(group: list[Candidate]) -> Candidate:
    """Karışık istek gören, yoksa varsayım yazan, yoksa ilk ajan. Böylece fark edilen şey kaybolmaz."""
    def noticed(candidate: Candidate) -> tuple[bool, bool]:
        return candidate.answer.mixed_request, any(map(clean_note, candidate.answer.assumptions))

    return max(group, key=noticed)  # eşitlikte max ilk ajanı verir


def _same_vote(a: Candidate, b: Candidate) -> bool:
    if a.answer.type != b.answer.type:
        return False
    if a.answer.type == "refuse":
        return a.answer.refusal_reason == b.answer.refusal_reason
    if a.answer.type == "clarify":
        return True
    if a.missing or b.missing:
        return bool(a.missing and b.missing) and a.missing.column == b.missing.column
    return same_result(a.result, b.result)


def _group(voters: list[Candidate]) -> list[list[Candidate]]:
    # Tolerans zincirleme eşitlik vermez: 1,00 ile 1,01 ve 1,01 ile 1,02 aynıdır, 1,00 ile 1,02 farklıdır.
    # Bu yüzden her aday yalnızca grupların ilk üyesiyle karşılaştırılır ve uyduğu ilk gruba girer.
    groups: list[list[Candidate]] = []
    for candidate in voters:
        for group in groups:
            if _same_vote(group[0], candidate):
                group.append(candidate)
                break
        else:
            groups.append([candidate])
    return groups


def vote(candidates: list[Candidate]) -> Vote:
    """Geçerli oyların yarısından fazlasını alan kazanır. Cevabı kullanılamayan ajan oy vermez.

    Sorgularda aynı sonucun, ret ve netleştirmede yalnızca türün çoğunluğu gerekir. Ret nedenleri farklıysa
    en sık seçilen neden, eşitlikte ilk ajanınki kullanılır.
    """
    voters = [candidate for candidate in candidates if not candidate.error]
    groups = _group(voters)
    for kind in ("query", "clarify", "refuse"):
        same_kind = [group for group in groups if group[0].answer.type == kind]
        largest = max(same_kind, key=len, default=[])
        votes = len(largest) if kind == "query" else sum(map(len, same_kind))
        if votes > len(voters) / 2:
            winner = representative(largest)
            return Vote("missing" if winner.missing else kind, winner, groups)
    return Vote("none", None, groups)
