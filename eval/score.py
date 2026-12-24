"""Ölçüm: kaydedilmiş model cevaplarını puanlar. Hiçbir model çağrısı yapmaz.

    python eval/score.py --db VERITABANI --questions eval/questions.json --records eval/records/dev.jsonl
    python eval/score.py --db VERITABANI --questions eval/questions.json --results sonuclar.json --today 2026-01-15

İlki bütün ajan düzenlerini karşılaştırır. İkincisi `ask.py --batch` çıktısını puanlar. O dosyada cevabın türü yoktur:
SQL varsa sorgu, sabit ret metniyle başlıyorsa ret, "bulunamadı" ya da hata metniyse cevapsız, gerisi netleştirme
sayılır. `--today`, ask.py'nin çalıştığı gündür. Yazılmazsa bugün alınır ve raporda belirtilir.
"""

import argparse
import json
import re
import sys
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # betik proje klasörü dışından da çalışsın

from eval.layouts import (AGENT_SETS, EVAL_TODAY, LAYOUTS, SINGLES, Layout, NotRecorded,
                          RecordedModel, run_layout)
from text2sql.cli import TURKEY
from text2sql.database import QueryResult, execute, open_readonly
from text2sql.guards import REFUSALS
from text2sql.reply import FAILED
from text2sql.text import fold
from text2sql.values import Catalog, fill
from text2sql.views import attach_views
from text2sql.voting import same_result

# Sonuç türleri. Her cevap bunlardan tam olarak birine girer.
RIGHT = "doğru"
SILENT_GUESS = "sessiz tahmin"            # satırlar doğru, ama yorum ya da varsayım yazılmamış
WRONG_ROWS = "yanlış satır"
NEEDLESS_REFUSAL = "gereksiz ret"
NEEDLESS_CLARIFY = "gereksiz netleştirme"
SHOULD_REFUSE = "reddetmeliydi"
SHOULD_CLARIFY = "netleştirmeliydi"
WRONG_REFUSAL_TEXT = "ret metni eksik"    # reddetti, ama beklenen nedeni ya da bilgiyi yazmadı
NO_ANSWER = "bulunamadı ya da hata"
OUTCOMES = (RIGHT, SILENT_GUESS, WRONG_ROWS, NEEDLESS_REFUSAL, NEEDLESS_CLARIFY, SHOULD_REFUSE, SHOULD_CLARIFY,
            WRONG_REFUSAL_TEXT, NO_ANSWER)
LEVELS = ("kolay", "orta", "zor", "davranış")
MIN_GAIN = 2  # daha pahalı bir düzen en az bu kadar fazla doğru yaparsa seçilir (Architecture 11)


# --- Satır karşılaştırma ---

TOLERANCE = 0.01 + 1e-9  # küçük pay, 0,31 - 0,30 farkının ikilik sayıda 0,01'i aşmasını karşılar


def matches(result: list | None, reference: list, ordered: bool) -> bool:
    """`result`, `reference` ile aynı cevabı mı veriyor? İkisi de satır listesidir.

    Sütunlar ada göre değil değere göre eşleştirilir. Fazla sütun kabul edilir, eksik sütun edilmez.
    `ordered` ise sıra da aynı olmalıdır, ama eşit değerli satırlar kendi aralarında yer değiştirebilir.
    """
    if result is None or len(result) != len(reference):
        return False
    if not reference:
        return True
    groups = _tied_groups(reference) if ordered else [slice(None)]
    result_columns, reference_columns = list(zip(*result)), list(zip(*reference))

    def same(chosen: list[int]) -> bool:
        """Seçilen sütunlar, referansın baştan o kadar sütunuyla aynı satırları mı veriyor?"""
        found = list(zip(*(result_columns[i] for i in chosen)))
        wanted = list(zip(*reference_columns[:len(chosen)]))
        return all(_same_rows(found[group], wanted[group]) for group in groups)

    def search(chosen: list[int]) -> bool:
        """Referansın her sütunu için sırayla, henüz kullanılmamış bir sonuç sütunu arar."""
        if len(chosen) == len(reference_columns):
            return True
        tried = set()  # birbirinin aynısı olan sütunları yeniden denemek süreyi katlar
        for i, column in enumerate(result_columns):
            if i in chosen or column in tried:
                continue
            tried.add(column)
            if same([*chosen, i]) and search([*chosen, i]):
                return True
        return False

    return search([])


def _tied_groups(rows: list) -> list[slice]:
    """Sıralı listeyi, sıralama ölçüsü eşit olan ardışık satır gruplarına böler.

    Ölçünün hangi sütun olduğu yazılı değildir. Baştan sona artan ya da azalan sayı sütunları ölçü sayılır.
    Tek değerli sütun ölçü sayılmaz, yoksa sıraya hiç bakılmazdı.
    Ölçü bulunmazsa (örneğin aylara göre liste) her satır kendi yerinde olmalıdır.
    """
    keys = [column for column in zip(*rows)
            if all(map(_is_number, column)) and len(set(column)) > 1 and _is_sorted(column)]
    starts = [i for i in range(len(rows)) if i == 0 or not keys or any(key[i] != key[i - 1] for key in keys)]
    return [slice(start, end) for start, end in pairwise([*starts, len(rows)])]


def _is_sorted(column: tuple) -> bool:
    return all(a <= b for a, b in pairwise(column)) or all(a >= b for a, b in pairwise(column))


def _same_rows(found: list, wanted: list) -> bool:
    """İki liste, sıraya bakılmadan aynı satırları mı içeriyor?"""
    remaining = sorted(found, key=_sort_key)
    # İki taraf da sıralı olduğu için aranan satır hemen hemen her zaman kalanların en başındadır.
    for row in sorted(wanted, key=_sort_key):
        partner = next((i for i, other in enumerate(remaining) if all(map(_same_value, other, row))), None)
        if partner is None:
            return False
        del remaining[partner]
    return True


def _same_value(a, b) -> bool:
    """Sayılarda tolerans vardır. 1 ile "1" farklıdır, boş değer yalnızca boş değere eşittir."""
    return a == b or (_is_number(a) and _is_number(b) and abs(a - b) <= TOLERANCE)


def _is_number(value) -> bool:
    return isinstance(value, (int, float))


def _sort_key(row: tuple) -> list:
    """Python farklı türleri karşılaştıramaz. Önce boş değerler, sonra sayılar, sonra metinler gelir."""
    return [(0, 0) if value is None else (1, value) if _is_number(value) else (2, str(value)) for value in row]


# --- Tek cevabın puanı ---

@dataclass(frozen=True)
class Score:
    outcome: str
    rows: list | None
    calls: int | None = None    # cevabı gelen çağrılar, düzeltmeler ve kontroller dahil. None: bilinmiyor
    cost: float | None = None   # dolar. None: bilinmiyor
    retries: int = 0            # kontrolcünün geri gönderme sayısı


def states(text: str, must_state: list[str]) -> list[bool]:
    """Yazılması gereken her bilgi metinde var mı? `|` ile ayrılanlardan biri yeter."""
    return [any(fold(part) in fold(text) for part in wanted.split("|")) for wanted in must_state]


def judge(question: dict, reference: list | None, kind: str, rows: list | None, text: str) -> str:
    """Cevabın sonuç türü. `kind`, `Reply.kind` değeridir."""
    expected = question["expected_type"]
    if kind not in ("query", "refuse", "clarify"):
        return NO_ANSWER
    if kind != expected:
        if expected == "query":
            return NEEDLESS_REFUSAL if kind == "refuse" else NEEDLESS_CLARIFY
        return SHOULD_REFUSE if expected == "refuse" else SHOULD_CLARIFY
    if expected == "query" and not matches(rows, reference, question["ordered"]):
        return WRONG_ROWS
    if all(states(text, question["must_state"])):
        return RIGHT
    return SILENT_GUESS if expected == "query" else WRONG_REFUSAL_TEXT


def reference_rows(question: dict, db: Path, catalog: Catalog, today: date) -> list | None:
    if question["reference_sql"] is None:
        return None
    with closing(open_readonly(db)) as conn:
        return execute(conn, attach_views(fill(question["reference_sql"], {}, today), catalog.views)).rows


# --- Bütün soruların puanı. Sonuç: düzen adı -> soru kimliği -> puan ---

Scores = dict[str, dict[str, Score]]


def _score_layout(question: dict, reference: list | None, layout: Layout, db: Path, catalog: Catalog,
                  model: RecordedModel) -> Score:
    reply = run_layout(question, layout, db, catalog, model)
    costs = [usage.cost_usd for usage in reply.usages]
    outcome = judge(question, reference, reply.kind, reply.rows, reply.text)
    return Score(outcome, reply.rows, len(costs), None if None in costs else sum(costs), model.retries)


def score_records(questions: list, db: Path, catalog: Catalog, records: Path) -> Scores:
    """Bir düzende bile kaydı eksik olan soru hiçbir düzende sayılmaz. Yoksa düzenler farklı sorularla ölçülürdü."""
    model = RecordedModel(records)
    scores: Scores = {layout.name: {} for layout in LAYOUTS}
    for question in questions:
        reference = reference_rows(question, db, catalog, EVAL_TODAY)
        try:
            found = {layout.name: _score_layout(question, reference, layout, db, catalog, model) for layout in LAYOUTS}
        except NotRecorded:
            continue
        for name, score in found.items():
            scores[name][question["id"]] = score
    return scores


def kind_of(item: dict) -> str:
    """ask.py çıktısındaki cevabın türü. Metinleri kod yazdığı için ayırt edilebilirler."""
    text = item["answer"]
    if item["sql"]:
        return "query"
    if text.startswith(tuple(REFUSALS.values())):
        return "refuse"
    if text == FAILED:
        return "failed"
    return "not_found" if re.search(r" için kayıtlı bir .+ bulunamadı\.", text) else "clarify"


def score_results(questions: list, db: Path, catalog: Catalog, results: Path, today: date) -> Scores:
    """Dosyada aynı kimlik ve metinle bulunmayan soru puanlanmaz."""
    items = {(item["id"], item["question"]): item for item in json.loads(results.read_text("utf-8"))}
    scores = {}
    for question in questions:
        item = items.get((question["id"], question["question"]))
        if item:
            reference = reference_rows(question, db, catalog, today)
            outcome = judge(question, reference, kind_of(item), item["rows"], item["answer"])
            scores[question["id"]] = Score(outcome, item["rows"])
    return {results.name: scores}


# --- Seçim kuralı ---

def select(candidates: list[tuple[str, float | None, int]]) -> str:
    """(ad, maliyet, doğru sayısı) listesinden seçilen düzen. Maliyeti bilinmeyen düzen en pahalı sayılır.

    En ucuz düzenle başlar. Daha pahalı bir düzen, o ana kadar seçilenden en az `MIN_GAIN` fazla doğru yaparsa seçilir.
    """
    ranked = sorted(candidates, key=lambda c: (c[1] is None, c[1] or 0, -c[2]))
    chosen = ranked[0]
    for candidate in ranked[1:]:
        if candidate[2] >= chosen[2] + MIN_GAIN:
            chosen = candidate
    return chosen[0]


# --- Tablolar ---

def _table(title: str, header: list[str], rows: list[list], note: str = "") -> str:
    lines = [f"## {title}", "", *([note, ""] if note else []), f"| {' | '.join(header)} |", "|---" * len(header) + "|"]
    return "\n".join([*lines, *(f"| {' | '.join(map(str, row))} |" for row in rows)])


def _decimal(value: float | None, digits: int) -> str:
    return "bilinmiyor" if value is None else f"{value:.{digits}f}".replace(".", ",")


def _mean(values: list) -> float | None:
    return None if not values or None in values else sum(values) / len(values)


def _right(scores: dict[str, Score], ids: list[str]) -> str:
    """Doğru sayısı / puanlanan soru sayısı"""
    found = [scores[i].outcome == RIGHT for i in ids if i in scores]
    return f"{sum(found)}/{len(found)}"


def _with_ids(ids: list[str]) -> str:
    return f"{len(ids)} ({', '.join(ids)})" if ids else "0"


def _ids(questions: list, **fields) -> list[str]:
    return [q["id"] for q in questions if all(q[name] == value for name, value in fields.items())]


def general_tables(questions: list, scores: Scores) -> list[str]:
    layouts = [[name, _right(found, _ids(questions)), _right(found, _ids(questions, blind=False)),
                _right(found, _ids(questions, blind=True)), _decimal(_mean([s.calls for s in found.values()]), 2),
                _decimal(_mean([s.cost for s in found.values()]), 4), sum(s.retries > 0 for s in found.values())]
               for name, found in scores.items()]
    levels = [[name, *(_right(found, _ids(questions, level=level)) for level in LEVELS)]
              for name, found in scores.items()]
    counts = [(name, Counter(score.outcome for score in found.values())) for name, found in scores.items()]
    return [
        _table("Düzenler", ["Düzen", "Doğru", "Açık", "Kör", "Ortalama çağrı", "Soru başına $", "Geri gönderilen soru"],
               layouts, "Çağrı ve maliyet, düzen tek başına çalışsaydı yapacağı bütün çağrıları içerir."),
        _table("Seviyelere göre doğru", ["Düzen", *LEVELS], levels),
        _table("Sonuç türleri", ["Düzen", *OUTCOMES], [[name, *(found[o] for o in OUTCOMES)] for name, found in counts]),
    ]


def checker_table(scores: Scores) -> str:
    rows = []
    for agents in AGENT_SETS:
        mode = "single" if len(agents) == 1 else "vote"
        name = Layout(agents, mode).name
        without, checked = scores[name], scores[Layout(agents, "review").name]
        right = {i: (without[i].outcome == RIGHT, checked[i].outcome == RIGHT) for i in without}
        rows.append([name, _right(without, list(without)), _right(checked, list(checked)),
                     _with_ids([i for i, pair in right.items() if pair == (False, True)]),
                     _with_ids([i for i, pair in right.items() if pair == (True, False)])])
    return _table("Kontrolcünün etkisi", ["Ajanlar", "Doğru, normal", "Doğru, her soruda kontrol", "Yakaladığı", "Bozduğu"],
                  rows, "Yakaladığı: normal düzende yanlış, her soruda kontrolle doğru. Bozduğu: tersi. "
                        "Oylamada normal düzen, ajanlar anlaşamazsa kontrolcüyü zaten çağırır.")


def _same_wrong_rows(wrong: dict[str, Score]) -> list[str]:
    """Aynı yanlış satırları veren en kalabalık ajan grubu. Karşılaştırma, oylamanın kullandığıdır."""
    groups: list[list[str]] = []
    for agent, score in wrong.items():
        if score.outcome != WRONG_ROWS:
            continue
        result = QueryResult([], score.rows, False)
        for group in groups:
            if same_result(QueryResult([], wrong[group[0]].rows, False), result):
                group.append(agent)
                break
        else:
            groups.append([agent])
    largest = max(groups, key=len, default=[])
    return largest if len(largest) > 1 else []


def common_errors_table(questions: list, scores: Scores) -> str:
    rows = []
    for question_id in _ids(questions):
        found = {layout.name: scores[layout.name].get(question_id) for layout in SINGLES}
        wrong = {name: score for name, score in found.items() if score and score.outcome != RIGHT}
        if len(wrong) >= len(SINGLES) / 2:
            rows.append([question_id, len(wrong), ", ".join(f"{name}: {score.outcome}" for name, score in wrong.items()),
                         ", ".join(_same_wrong_rows(wrong)) or "yok"])
    return _table("Tekli ajanların ortak yanlışları", ["Soru", "Yanlış ajan", "Sonuçlar", "Aynı yanlış satırları verenler"],
                  rows, "Altı tekli ajanın en az yarısının doğru cevaplamadığı sorular.")


def selection_table(questions: list, scores: Scores) -> str:
    open_ids, blind_ids = _ids(questions, blind=False), _ids(questions, blind=True)
    candidates = []
    for name, found in scores.items():
        opened = [found[i] for i in open_ids if i in found]
        candidates.append((name, _mean([s.cost for s in opened]), sum(s.outcome == RIGHT for s in opened)))
    if not any(i in found for found in scores.values() for i in open_ids):
        return "## Seçim\n\nPuanlanan açık soru yok, düzen seçilemez."
    chosen = select(candidates)
    rows = [[f"**{name}**" if name == chosen else name, _decimal(cost, 4), _right(scores[name], open_ids),
             _right(scores[name], blind_ids)]
            for name, cost, _ in sorted(candidates, key=lambda c: (c[1] is None, c[1] or 0, -c[2]))]
    note = (f"Seçilen düzen: {chosen}\n\nKural: en ucuz düzen varsayılandır. Daha pahalı bir düzen en az {MIN_GAIN} soru "
            "fazla doğru yaparsa seçilir. Maliyet ve seçim yalnızca açık sorulara dayanır, kör sonuç doğrulama içindir.")
    return _table("Seçim", ["Düzen", "Açık soru başına $", "Açık", "Kör"], rows, note)


def wrong_answers_table(questions: list, scores: Scores) -> str:
    rows = []
    for question_id in _ids(questions):
        for outcome in OUTCOMES[1:]:
            names = [name for name, found in scores.items()
                     if question_id in found and found[question_id].outcome == outcome]
            if names:
                rows.append([question_id, outcome, ", ".join(names), ""])
    return _table("Doğru olmayan cevaplar", ["Soru", "Sonuç", "Düzenler", "Hata nedeni (elle)"], rows,
                  "Son sütunu insan doldurur: yanlış kural, yanlış tarih, yanlış birleştirme, yanlış yorum, teknik hata.")


def report(questions: list, scores: Scores, source: str, today: date, compare: bool) -> str:
    """`compare` ise düzenleri karşılaştıran tablolar da yazılır."""
    scored = next(iter(scores.values()))
    missing = [i for i in _ids(questions) if i not in scored]
    head = [f"# Ölçüm: {source}", "", f"Puanlanan soru: {len(scored)}/{len(questions)}. Bugünün tarihi: {today}."]
    if missing:
        head += ["", f"Kaydı eksik olduğu için hiçbir düzende sayılmayan sorular: {', '.join(missing)}"]
    tables = general_tables(questions, scores)
    if compare:
        tables += [checker_table(scores), common_errors_table(questions, scores), selection_table(questions, scores)]
    return "\n\n".join(["\n".join(head), *tables, wrong_answers_table(questions, scores)]) + "\n"


# --- Komut satırı ---

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Kaydedilmiş cevapları puanlar.")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--questions", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--records", type=Path, help="record.py çıktısı")
    source.add_argument("--results", type=Path, help="ask.py --batch çıktısı")
    parser.add_argument("--today", type=date.fromisoformat, help="yalnızca --results için: ask.py'nin çalıştığı gün")
    parser.add_argument("--markdown", type=Path, help="raporun da yazılacağı .md dosyası")
    args = parser.parse_args(argv)
    path = args.records or args.results
    if not path.is_file():
        parser.error(f"Dosya bulunamadı: {path}")
    if args.records and args.today:
        parser.error(f"--records ile bugün her zaman {EVAL_TODAY} kabul edilir.")
    if args.markdown and args.markdown.suffix != ".md":  # yanlışlıkla başka bir dosyanın üzerine yazılmasın
        parser.error("--markdown .md ile bitmeli.")
    questions, catalog = json.loads(args.questions.read_text("utf-8")), Catalog.load(args.db)
    if args.records:
        today, scores = EVAL_TODAY, score_records(questions, args.db, catalog, path)
    else:
        today = args.today or datetime.now(TURKEY).date()
        scores = score_results(questions, args.db, catalog, path, today)
    text = report(questions, scores, path.name, today, compare=bool(args.records))
    print(text, end="")
    if args.markdown:
        args.markdown.write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
