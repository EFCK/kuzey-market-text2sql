"""Hangi düzen teslim edilecek? Architecture 11'deki kuralı uygular: önce düzen, sonra kontrolcü seçilir."""

from eval.layouts import NORMAL, Layout
from eval.outcome import RIGHT, Scores
from eval.tables import (checked_layout, checker_effect, complete_ids, coverage_note, decimal, ids_of, mean, part_of,
                         right_count, table)

MIN_GAIN = 2  # daha pahalı bir düzen en az bu kadar fazla doğru yaparsa seçilir (Architecture 11)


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


def missing_open(questions: list, scores: Scores, layouts: list[Layout]) -> list[str]:
    """Bu düzenlerin en az birinde kaydı eksik olan açık sorular. Hiç kaydedilmemiş düzende hepsi eksiktir."""
    found = [scores.get(layout.name, {}) for layout in layouts]
    return [i for i in ids_of(questions, blind=False) if any(i not in answers for answers in found)]


def _unfinished(verdict: str, missing: list[str], command: str) -> str:
    return (f"Kayıt eksik, {verdict}. Eksik açık sorular: {', '.join(missing)}\n\nKaydı tamamlayan komut (önce tahmini "
            f"gösterir, `--max-cost` ve `--yes` eklenince başlar):\n\n{command}")


def _checker_verdict(questions: list, scores: Scores, chosen: Layout, record_command: str) -> str:
    """2. adım: seçilen düzende kontrolcü her soruda çalışsın mı?"""
    missing = missing_open(questions, scores, [checked_layout(chosen)])
    if missing:
        return "2. adım: " + _unfinished("karar verilemez", missing, f"{record_command} --check {chosen.name}")
    effect = checker_effect(scores[chosen.name], scores[checked_layout(chosen).name], ids_of(questions, blind=False))
    caught, broken = map(len, effect)
    verdict = "çalışır" if caught > broken else "çalışmaz"
    return f"2. adım: yakaladığı {caught}, bozduğu {broken}. Teslim edilen sistemde kontrolcü her soruda {verdict}."


def selection_section(questions: list, scores: Scores, record_command: str) -> str:
    """Architecture 11'deki iki adım. İkisi de yalnızca açık sorulara dayanır ve kayıt tam değilse karar vermez.

    1. adım yalnızca 11 normal düzene bakar, bu yüzden yarım kalmış bir 2. adım onu değiştiremez.
    """
    open_ids, missing = ids_of(questions, blind=False), missing_open(questions, scores, NORMAL)
    if missing or not open_ids:
        reason = _unfinished("düzen seçilemez", missing, record_command) if missing else "Sette açık soru yok."
        return f"## Seçim\n\n{reason}"
    candidates = []
    for layout in NORMAL:
        opened = [scores[layout.name][i] for i in open_ids]
        candidates.append((layout.name, mean([s.cost for s in opened]), sum(s.outcome == RIGHT for s in opened)))
    chosen = select(candidates)
    ids = complete_ids(part_of(scores, NORMAL), ids_of(questions))
    blind_ids = [i for i in ids if i not in open_ids]
    rows = [[f"**{name}**" if name == chosen else name, decimal(cost, 4), right_count(scores[name], open_ids),
             right_count(scores[name], blind_ids)]
            for name, cost, _ in sorted(candidates, key=lambda c: (c[1] is None, c[1] or 0, -c[2]))]
    second = _checker_verdict(questions, scores, next(layout for layout in NORMAL if layout.name == chosen),
                              record_command)
    note = (f"1. adım: seçilen düzen {chosen}. En ucuz düzen varsayılandır. Daha pahalı bir düzen en az {MIN_GAIN} soru "
            f"fazla doğru yaparsa seçilir.\n\n{second}\n\n2. adımın kuralı: yakaladığı bozduğundan fazlaysa kontrolcü "
            "her soruda çalışmalıdır. İki adım da yalnızca açık sorulara dayanır, kör sonuç doğrulama içindir.\n\n"
            f"{coverage_note(ids, ids_of(questions))}")
    return table("Seçim", ["Düzen", "Açık soru başına $", "Açık", "Kör"], rows, note)
