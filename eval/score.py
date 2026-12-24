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
import shlex
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # betik proje klasörü dışından da çalışsın

from eval.layouts import EVAL_TODAY, LAYOUTS, NORMAL
from eval.outcome import Scores, score_records, score_results
from eval.selection import missing_open, selection_section
from eval.tables import (checked_layout, checker_table, common_errors_table, complete_ids, general_tables, ids_of,
                         part_of, wrong_answers_table)
from text2sql.cli import TURKEY
from text2sql.values import Catalog


# --- Rapor ---

def compare_layouts(questions: list, scores: Scores, record_command: str) -> list[str]:
    """Kayıtlardan yazılan bölümler. Normal ve kontrollü düzenler ayrı tablodadır, çünkü ayrı adımlarda kaydedilir."""
    normal, ids = part_of(scores, NORMAL), ids_of(questions)
    complete = complete_ids(normal, ids) if len(normal) == len(NORMAL) else []
    status = f"11 normal düzenin hepsinde kaydı tam olan soru: {len(complete)}/{len(ids)}."
    if missing_open(questions, scores, NORMAL):
        status += " Kayıt eksik, henüz düzen seçilemez. Aşağıdaki tablolar yalnızca bilgi içindir."
    absent = [layout.name for layout in LAYOUTS if layout.name not in scores]
    if absent:
        status += f"\n\nHiç kaydedilmediği için tablolarda olmayan düzenler: {', '.join(absent)}"
    checked = part_of(scores, [checked_layout(layout) for layout in NORMAL])
    return [status, *general_tables(questions, normal), *general_tables(questions, checked, ", her soruda kontrol"),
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
