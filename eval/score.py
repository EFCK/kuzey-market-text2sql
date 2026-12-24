"""Ölçüm: kaydedilmiş model cevaplarını puanlar. Hiçbir model çağrısı yapmaz.

    python eval/score.py --db VERITABANI --questions eval/questions.json --records eval/records/dev.jsonl
    python eval/score.py --db VERITABANI --questions eval/questions.json --results sonuclar.json --today 2026-01-15

İlki kaydedilmiş ajan düzenlerini karşılaştırır ve düzeni iki adımda seçer (Architecture 11): önce 11 normal
düzenden biri, sonra kontrolcünün o düzende her soruda çalışıp çalışmayacağı.

İkincisi `ask.py --batch` çıktısını puanlar. O dosyada cevabın türü yoktur: SQL varsa sorgu, sabit ret metniyle
başlıyorsa ret, "bulunamadı" ya da hata metniyse cevapsız, gerisi netleştirme sayılır. Geçersiz girdi mesajı da
netleştirme sayılır, ama soru setinde geçersiz soru yoktur. `--today`, ask.py'nin çalıştığı gündür. Yazılmazsa bugün
alınır ve raporda belirtilir.
"""

import argparse
import json
import re
import shlex
import sys
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # betik proje klasörü dışından da çalışsın

from eval.layouts import EVAL_TODAY, LAYOUTS, NORMAL, SINGLES, Layout, NotRecorded, RecordedModel, run_layout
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
    retries: int | None = None  # kontrolcünün geri gönderme sayısı. None: bilinmiyor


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
    """Kayıttan tamamlanabilen her cevabın puanı. Hiç kaydedilmemiş düzen sonuçta yer almaz.

    Eksik cevap yanlış sayılmaz, burada hiç bulunmaz. Hangi soruların sayılacağına her tablo kendisi karar verir.
    """
    model = RecordedModel(records)
    layouts = [layout for layout in LAYOUTS if model.is_marked(layout, catalog)]
    scores: Scores = {layout.name: {} for layout in layouts}
    for question in questions:
        reference = reference_rows(question, db, catalog, EVAL_TODAY)
        for layout in layouts:
            try:
                scores[layout.name][question["id"]] = _score_layout(question, reference, layout, db, catalog, model)
            except NotRecorded:
                continue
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


def _retried(found: dict[str, Score]) -> int | str:
    """Kontrolcünün en az bir kez geri gönderdiği soruların sayısı"""
    retries = [score.retries for score in found.values()]
    return "bilinmiyor" if None in retries else sum(count > 0 for count in retries)


def _with_ids(ids: list[str]) -> str:
    return f"{len(ids)} ({', '.join(ids)})" if ids else "0"


def _ids(questions: list, **fields) -> list[str]:
    return [q["id"] for q in questions if all(q[name] == value for name, value in fields.items())]


def _checked(layout: Layout) -> Layout:
    return Layout(layout.agents, "review")


def _part(scores: Scores, layouts: list[Layout]) -> Scores:
    return {layout.name: scores[layout.name] for layout in layouts if layout.name in scores}


def _complete(scores: Scores, ids: list[str]) -> list[str]:
    """Bütün düzenlerde puanı olan sorular. Bir tablodaki düzenler ancak aynı sorularla karşılaştırılabilir."""
    return [i for i in ids if all(i in found for found in scores.values())]


def _coverage(counted: list[str], ids: list[str]) -> str:
    """Tablonun üstüne yazılır: kaç soru sayıldı, hangileri dışarıda kaldı?"""
    left_out = [i for i in ids if i not in counted]
    text = f"Bu tabloda {len(counted)}/{len(ids)} soru sayıldı."
    if not left_out:
        return text
    if counted and len(counted) < len(left_out):  # pilotta sayılanları yazmak daha kısadır
        return f"{text} Yalnızca şunların kaydı tam: {', '.join(counted)}."
    return f"{text} Kaydı eksik olduğu için sayılmayanlar: {', '.join(left_out)}."


def general_tables(questions: list, all_scores: Scores, suffix: str = "") -> list[str]:
    """`all_scores` içindeki düzenlerin üç tablosu. Bir düzende bile eksik olan soru bu tablolarda sayılmaz."""
    if not all_scores:
        return []
    ids = _complete(all_scores, _ids(questions))
    coverage = _coverage(ids, _ids(questions))
    scores = {name: {i: found[i] for i in ids} for name, found in all_scores.items()}
    layouts = [[name, _right(found, _ids(questions)), _right(found, _ids(questions, blind=False)),
                _right(found, _ids(questions, blind=True)), _decimal(_mean([s.calls for s in found.values()]), 2),
                _decimal(_mean([s.cost for s in found.values()]), 4), _retried(found)]
               for name, found in scores.items()]
    levels = [[name, *(_right(found, _ids(questions, level=level)) for level in LEVELS)]
              for name, found in scores.items()]
    counts = [(name, Counter(score.outcome for score in found.values())) for name, found in scores.items()]
    return [
        _table(f"Düzenler{suffix}", ["Düzen", "Doğru", "Açık", "Kör", "Ortalama çağrı", "Soru başına $", "Geri gönderilen soru"],
               layouts, f"{coverage} Çağrı ve maliyet, düzenin tek başına yapacağı bütün çağrıları içerir."),
        _table(f"Seviyelere göre doğru{suffix}", ["Düzen", *LEVELS], levels, coverage),
        _table(f"Sonuç türleri{suffix}", ["Düzen", *OUTCOMES],
               [[name, *(found[o] for o in OUTCOMES)] for name, found in counts], coverage),
    ]


def checker_effect(without: dict[str, Score], checked: dict[str, Score], ids: list[str]) -> tuple[list, list]:
    """Kontrolcü her soruda çalışınca düzelen (yakaladığı) ve bozulan sorular. `ids` iki düzende de tam olmalıdır."""
    changed = [i for i in ids if (without[i].outcome == RIGHT) != (checked[i].outcome == RIGHT)]
    return [i for i in changed if checked[i].outcome == RIGHT], [i for i in changed if without[i].outcome == RIGHT]


def checker_table(questions: list, scores: Scores) -> str:
    rows, notes = [], []
    for layout in NORMAL:
        pair = _part(scores, [layout, _checked(layout)])
        if _checked(layout).name not in pair:
            continue
        if layout.name not in pair:
            notes.append(f"{_checked(layout).name} kayıtlı, ama karşılaştırılacağı normal {layout.name} düzeni "
                         "kaydedilmemiş. Önce 1. adım gerekir.")
            continue
        without, checked = pair.values()
        row = [layout.name]
        for blind in (False, True):
            ids = _complete(pair, _ids(questions, blind=blind))
            row += [_right(without, ids), _right(checked, ids), *map(_with_ids, checker_effect(without, checked, ids))]
        complete = _complete(pair, _ids(questions))
        rows.append([*row, ", ".join(i for i in _ids(questions) if i not in complete)])
    if not rows:
        reason = "\n\n".join(notes) or "Hiçbir düzen, kontrolcü her soruda çalışarak kaydedilmedi."
        return f"## Kontrolcünün etkisi\n\n{reason}"
    header = [f"{part}: {name}" for part in ("Açık", "Kör")
              for name in ("doğru, normal", "doğru, kontrolle", "yakaladığı", "bozduğu")]
    notes.append("Yakaladığı: normal düzende yanlış, her soruda kontrolle doğru. Bozduğu: tersi. Kör sütunlar karara "
                 "girmez. Oylamada normal düzen, ajanlar anlaşamazsa kontrolcüyü zaten çağırır. İki düzenden birinde "
                 "kaydı eksik olan soru o satırda sayılmaz ve son sütunda yazar.")
    return _table("Kontrolcünün etkisi", ["Ajanlar", *header, "Sayılmayan sorular"], rows, "\n\n".join(notes))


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
    singles, rows = _part(scores, SINGLES), []
    ids = _complete(singles, _ids(questions)) if len(singles) == len(SINGLES) else []
    for question_id in ids:
        wrong = {name: found[question_id] for name, found in singles.items() if found[question_id].outcome != RIGHT}
        if len(wrong) >= len(SINGLES) / 2:
            outcomes = ", ".join(f"{name}: {score.outcome}" for name, score in wrong.items())
            rows.append([question_id, len(wrong), outcomes, ", ".join(_same_wrong_rows(wrong)) or "yok"])
    header = ["Soru", "Yanlış ajan", "Sonuçlar", "Aynı yanlış satırları verenler"]
    note = f"{_coverage(ids, _ids(questions))} Altı tekli ajanın en az yarısının doğru cevaplamadığı sorular."
    return _table("Tekli ajanların ortak yanlışları", header, rows, note)


def _missing_open(questions: list, scores: Scores, layouts: list[Layout]) -> list[str]:
    """Bu düzenlerin en az birinde kaydı eksik olan açık sorular. Hiç kaydedilmemiş düzende hepsi eksiktir."""
    return [i for i in _ids(questions, blind=False) if any(i not in scores.get(layout.name, {}) for layout in layouts)]


def _unfinished(verdict: str, missing: list[str], command: str) -> str:
    return (f"Kayıt eksik, {verdict}. Eksik açık sorular: {', '.join(missing)}\n\nKaydı tamamlayan komut (önce tahmini "
            f"gösterir, `--max-cost` ve `--yes` eklenince başlar):\n\n{command}")


def _checker_verdict(questions: list, scores: Scores, chosen: Layout, record_command: str) -> str:
    """2. adım: seçilen düzende kontrolcü her soruda çalışsın mı?"""
    missing = _missing_open(questions, scores, [_checked(chosen)])
    if missing:
        return "2. adım: " + _unfinished("karar verilemez", missing, f"{record_command} --check {chosen.name}")
    effect = checker_effect(scores[chosen.name], scores[_checked(chosen).name], _ids(questions, blind=False))
    caught, broken = map(len, effect)
    verdict = "çalışır" if caught > broken else "çalışmaz"
    return f"2. adım: yakaladığı {caught}, bozduğu {broken}. Teslim edilen sistemde kontrolcü her soruda {verdict}."


def selection_section(questions: list, scores: Scores, record_command: str) -> str:
    """Architecture 11'deki iki adım. İkisi de yalnızca açık sorulara dayanır ve kayıt tam değilse karar vermez.

    1. adım yalnızca 11 normal düzene bakar, bu yüzden yarım kalmış bir 2. adım onu değiştiremez.
    """
    open_ids, missing = _ids(questions, blind=False), _missing_open(questions, scores, NORMAL)
    if missing or not open_ids:
        reason = _unfinished("düzen seçilemez", missing, record_command) if missing else "Sette açık soru yok."
        return f"## Seçim\n\n{reason}"
    candidates = []
    for layout in NORMAL:
        opened = [scores[layout.name][i] for i in open_ids]
        candidates.append((layout.name, _mean([s.cost for s in opened]), sum(s.outcome == RIGHT for s in opened)))
    chosen = select(candidates)
    ids = _complete(_part(scores, NORMAL), _ids(questions))
    blind_ids = [i for i in ids if i not in open_ids]
    rows = [[f"**{name}**" if name == chosen else name, _decimal(cost, 4), _right(scores[name], open_ids),
             _right(scores[name], blind_ids)]
            for name, cost, _ in sorted(candidates, key=lambda c: (c[1] is None, c[1] or 0, -c[2]))]
    second = _checker_verdict(questions, scores, next(layout for layout in NORMAL if layout.name == chosen),
                              record_command)
    note = (f"1. adım: seçilen düzen {chosen}. En ucuz düzen varsayılandır. Daha pahalı bir düzen en az {MIN_GAIN} soru "
            f"fazla doğru yaparsa seçilir.\n\n{second}\n\n2. adımın kuralı: yakaladığı bozduğundan fazlaysa kontrolcü "
            "her soruda çalışmalıdır. İki adım da yalnızca açık sorulara dayanır, kör sonuç doğrulama içindir.\n\n"
            f"{_coverage(ids, _ids(questions))}")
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
                  "Kaydı olan her cevap sayılır, kaydı eksik olanlar burada görünmez. "
                  "Son sütunu insan doldurur: yanlış kural, yanlış tarih, yanlış birleştirme, yanlış yorum, teknik hata.")


def compare_layouts(questions: list, scores: Scores, record_command: str) -> list[str]:
    """Kayıtlardan yazılan bölümler. Normal ve kontrollü düzenler ayrı tablodadır, çünkü ayrı adımlarda kaydedilir."""
    normal, ids = _part(scores, NORMAL), _ids(questions)
    complete = _complete(normal, ids) if len(normal) == len(NORMAL) else []
    status = f"11 normal düzenin hepsinde kaydı tam olan soru: {len(complete)}/{len(ids)}."
    if _missing_open(questions, scores, NORMAL):
        status += " Kayıt eksik, henüz düzen seçilemez. Aşağıdaki tablolar yalnızca bilgi içindir."
    absent = [layout.name for layout in LAYOUTS if layout.name not in scores]
    if absent:
        status += f"\n\nHiç kaydedilmediği için tablolarda olmayan düzenler: {', '.join(absent)}"
    return [status, *general_tables(questions, normal),
            *general_tables(questions, _part(scores, [_checked(layout) for layout in NORMAL]), ", her soruda kontrol"),
            checker_table(questions, scores), common_errors_table(questions, scores),
            selection_section(questions, scores, record_command)]


def report(questions: list, scores: Scores, source: str, today: date, record_command: str | None) -> str:
    """`record_command` yalnızca kayıtlar puanlanırken verilir. Yoksa tek bir sonuç dosyası puanlanıyordur."""
    head = f"# Ölçüm: {source}\n\nBugünün tarihi: {today}."
    if record_command:
        parts = compare_layouts(questions, scores, record_command)
    else:
        parts = general_tables(questions, scores)
    return "\n\n".join([head, *parts, wrong_answers_table(questions, scores)]) + "\n"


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
    command = None
    if args.records:
        today, scores = EVAL_TODAY, score_records(questions, args.db, catalog, path)
        command = shlex.join(["python", "eval/record.py", "--db", str(args.db), "--questions", str(args.questions),
                              "--out", str(args.records)])
    else:
        today = args.today or datetime.now(TURKEY).date()
        scores = score_results(questions, args.db, catalog, path, today)
    text = report(questions, scores, path.name, today, command)
    print(text, end="")
    if args.markdown:
        args.markdown.write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
