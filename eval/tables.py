"""Düzenler nasıl sonuç verdi? Puanlardan raporun tablolarını yazar. Karar vermez, seçim selection.py içindedir."""

from collections import Counter

from eval.layouts import NORMAL, SINGLES, Layout
from eval.outcome import OUTCOMES, RIGHT, WRONG_ROWS, Score, Scores
from text2sql.database import QueryResult
from text2sql.voting import same_result

LEVELS = ("kolay", "orta", "zor", "davranış")


# --- Ortak parçalar ---

def table(title: str, header: list[str], rows: list[list], note: str = "") -> str:
    lines = [f"## {title}", "", *([note, ""] if note else []), f"| {' | '.join(header)} |", "|---" * len(header) + "|"]
    return "\n".join([*lines, *(f"| {' | '.join(map(str, row))} |" for row in rows)])


def decimal(value: float | None, digits: int) -> str:
    return "bilinmiyor" if value is None else f"{value:.{digits}f}".replace(".", ",")


def mean(values: list) -> float | None:
    return None if not values or None in values else sum(values) / len(values)


def right_count(scores: dict[str, Score], ids: list[str]) -> str:
    """Doğru sayısı / puanlanan soru sayısı"""
    found = [scores[i].outcome == RIGHT for i in ids if i in scores]
    return f"{sum(found)}/{len(found)}"


def _retried(found: dict[str, Score]) -> int | str:
    """Kontrolcünün en az bir kez geri gönderdiği soruların sayısı"""
    retries = [score.retries for score in found.values()]
    return "bilinmiyor" if None in retries else sum(count > 0 for count in retries)


def _with_ids(ids: list[str]) -> str:
    return f"{len(ids)} ({', '.join(ids)})" if ids else "0"


def ids_of(questions: list, **fields) -> list[str]:
    """Verilen alanları bu değerlerde olan soruların kimlikleri, örneğin `blind=False`"""
    return [q["id"] for q in questions if all(q[name] == value for name, value in fields.items())]


def checked_layout(layout: Layout) -> Layout:
    """Aynı ajanlar, kontrolcü her soruda"""
    return Layout(layout.agents, "review")


def part_of(scores: Scores, layouts: list[Layout]) -> Scores:
    """Yalnızca bu düzenlerin puanları. Hiç kaydedilmemiş düzen atlanır."""
    return {layout.name: scores[layout.name] for layout in layouts if layout.name in scores}


def complete_ids(scores: Scores, ids: list[str]) -> list[str]:
    """Bütün düzenlerde puanı olan sorular. Bir tablodaki düzenler ancak aynı sorularla karşılaştırılabilir."""
    return [i for i in ids if all(i in found for found in scores.values())]


def coverage_note(counted: list[str], ids: list[str]) -> str:
    """Tablonun üstüne yazılır: kaç soru sayıldı, hangileri dışarıda kaldı?"""
    left_out = [i for i in ids if i not in counted]
    text = f"Bu tabloda {len(counted)}/{len(ids)} soru sayıldı."
    if not left_out:
        return text
    if counted and len(counted) < len(left_out):  # pilotta sayılanları yazmak daha kısadır
        return f"{text} Yalnızca şunların kaydı tam: {', '.join(counted)}."
    return f"{text} Kaydı eksik olduğu için sayılmayanlar: {', '.join(left_out)}."


# --- Tablolar ---

def general_tables(questions: list, all_scores: Scores, suffix: str = "") -> list[str]:
    """`all_scores` içindeki düzenlerin üç tablosu. Bir düzende bile eksik olan soru bu tablolarda sayılmaz."""
    if not all_scores:
        return []
    ids = complete_ids(all_scores, ids_of(questions))
    coverage = coverage_note(ids, ids_of(questions))
    scores = {name: {i: found[i] for i in ids} for name, found in all_scores.items()}
    layouts = [[name, right_count(found, ids_of(questions)), right_count(found, ids_of(questions, blind=False)),
                right_count(found, ids_of(questions, blind=True)), decimal(mean([s.calls for s in found.values()]), 2),
                decimal(mean([s.cost for s in found.values()]), 4), _retried(found)]
               for name, found in scores.items()]
    levels = [[name, *(right_count(found, ids_of(questions, level=level)) for level in LEVELS)]
              for name, found in scores.items()]
    counts = [(name, Counter(score.outcome for score in found.values())) for name, found in scores.items()]
    header = ["Düzen", "Doğru", "Açık", "Kör", "Ortalama çağrı", "Soru başına $", "Geri gönderilen soru"]
    return [
        table(f"Düzenler{suffix}", header, layouts,
              f"{coverage} Çağrı ve maliyet, düzenin tek başına yapacağı bütün çağrıları içerir."),
        table(f"Seviyelere göre doğru{suffix}", ["Düzen", *LEVELS], levels, coverage),
        table(f"Sonuç türleri{suffix}", ["Düzen", *OUTCOMES],
              [[name, *(found[o] for o in OUTCOMES)] for name, found in counts], coverage),
    ]


def checker_effect(without: dict[str, Score], checked: dict[str, Score], ids: list[str]) -> tuple[list, list]:
    """Kontrolcü her soruda çalışınca düzelen (yakaladığı) ve bozulan sorular. `ids` iki düzende de tam olmalıdır."""
    changed = [i for i in ids if (without[i].outcome == RIGHT) != (checked[i].outcome == RIGHT)]
    return [i for i in changed if checked[i].outcome == RIGHT], [i for i in changed if without[i].outcome == RIGHT]


def checker_table(questions: list, scores: Scores) -> str:
    rows, notes = [], []
    for layout in NORMAL:
        pair = part_of(scores, [layout, checked_layout(layout)])
        if checked_layout(layout).name not in pair:
            continue
        if layout.name not in pair:
            notes.append(f"{checked_layout(layout).name} kayıtlı, ama karşılaştırılacağı normal {layout.name} düzeni "
                         "kaydedilmemiş. Önce 1. adım gerekir.")
            continue
        without, checked = pair.values()
        row = [layout.name]
        for blind in (False, True):
            ids = complete_ids(pair, ids_of(questions, blind=blind))
            caught, broken = checker_effect(without, checked, ids)
            row += [right_count(without, ids), right_count(checked, ids), _with_ids(caught), _with_ids(broken)]
        complete = complete_ids(pair, ids_of(questions))
        rows.append([*row, ", ".join(i for i in ids_of(questions) if i not in complete)])
    if not rows:
        reason = "\n\n".join(notes) or "Hiçbir düzen, kontrolcü her soruda çalışarak kaydedilmedi."
        return f"## Kontrolcünün etkisi\n\n{reason}"
    header = [f"{part}: {name}" for part in ("Açık", "Kör")
              for name in ("doğru, normal", "doğru, kontrolle", "yakaladığı", "bozduğu")]
    notes.append("Yakaladığı: normal düzende yanlış, her soruda kontrolle doğru. Bozduğu: tersi. Kör sütunlar karara "
                 "girmez. Oylamada normal düzen, ajanlar anlaşamazsa kontrolcüyü zaten çağırır. İki düzenden birinde "
                 "kaydı eksik olan soru o satırda sayılmaz ve son sütunda yazar.")
    return table("Kontrolcünün etkisi", ["Ajanlar", *header, "Sayılmayan sorular"], rows, "\n\n".join(notes))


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
    singles, rows = part_of(scores, SINGLES), []
    ids = complete_ids(singles, ids_of(questions)) if len(singles) == len(SINGLES) else []
    for question_id in ids:
        wrong = {name: found[question_id] for name, found in singles.items() if found[question_id].outcome != RIGHT}
        if len(wrong) >= len(SINGLES) / 2:
            outcomes = ", ".join(f"{name}: {score.outcome}" for name, score in wrong.items())
            rows.append([question_id, len(wrong), outcomes, ", ".join(_same_wrong_rows(wrong)) or "yok"])
    header = ["Soru", "Yanlış ajan", "Sonuçlar", "Aynı yanlış satırları verenler"]
    note = f"{coverage_note(ids, ids_of(questions))} Altı tekli ajanın en az yarısının doğru cevaplamadığı sorular."
    return table("Tekli ajanların ortak yanlışları", header, rows, note)


def wrong_answers_table(questions: list, scores: Scores) -> str:
    rows = []
    for question_id in ids_of(questions):
        for outcome in OUTCOMES[1:]:
            names = [name for name, found in scores.items()
                     if question_id in found and found[question_id].outcome == outcome]
            if names:
                rows.append([question_id, outcome, ", ".join(names), ""])
    return table("Doğru olmayan cevaplar", ["Soru", "Sonuç", "Düzenler", "Hata nedeni (elle)"], rows,
                 "Kaydı olan her cevap sayılır, kaydı eksik olanlar burada görünmez. Son sütunu insan doldurur: "
                 "yanlış kural, yanlış tarih, yanlış birleştirme, yanlış yorum, teknik hata.")
