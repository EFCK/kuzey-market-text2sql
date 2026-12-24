"""Komut satırı: seçenekler, ekran çıktısı, sonuç dosyası ve günlük.

Çıkış kodları: 0 cevap yazıldı (ret de bir cevaptır), 1 model soruyu cevaplayamadı, 2 program başlayamadı ya da
sonuç dosyası yazılamadı, 130 kullanıcı durdurdu. Toplu çalıştırma, bazı sorular cevaplanamasa da 0 ile biter.
API anahtarı reddederse toplu çalıştırma o soruda durur ve 2 ile biter.
"""

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
import traceback
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import anthropic

from text2sql.config import DEFAULT_MODE
from text2sql.database import QueryError
from text2sql.guards import mask_emails, printable
from text2sql.llm import AccessDenied, AnthropicModel, Model, Usage
from text2sql.pipeline import FAILED, AskUser, Deps, Reply, answer_question
from text2sql.values import Catalog

TURKEY = timezone(timedelta(hours=3))  # Türkiye yıl boyunca UTC+3'tür
# Günlük her zaman proje klasöründedir, programın hangi klasörden çalıştırıldığı fark etmez.
LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "usage.jsonl"
SQLITE_SIDE_FILES = ("-journal", "-wal", "-shm")  # SQLite bunları veritabanının parçası olarak okur

NO_ACCESS = "no_access"  # API anahtarı reddettiğinde cevabın türü

USAGE = """
  python ask.py --db VERITABANI --question "SORU"
  python ask.py --db VERITABANI --batch SORULAR.json --out SONUCLAR.json"""
KEY_HELP = """Anahtarınızı ANTHROPIC_API_KEY ortam değişkenine yazıp yeniden deneyin:
  Linux ve macOS:      export ANTHROPIC_API_KEY="anahtarınız"
  Windows PowerShell:  $env:ANTHROPIC_API_KEY="anahtarınız\""""


def today() -> date:
    return datetime.now(TURKEY).date()


class CliError(Exception):
    """Program devam edemez. Mesaj kullanıcıya gösterilir, çıkış kodu 2 olur."""


# --- Ekran ---

def screen(text: str) -> str:
    """Gizli karakterleri siler. Sekme gibi boşluklar silinmez, tek boşluk olur: yoksa SQL'deki kelimeler birleşir."""
    return printable(re.sub(r"[^\S\n]", " ", text))


def warn(text: str) -> None:
    print(screen(text), file=sys.stderr)


def _has_terminal() -> bool:
    # Program giriş kapalıyken başlatılırsa sys.stdin None olur.
    return all(stream and stream.isatty() for stream in (sys.stdin, sys.stdout))


def _ask_user(question: str, options: list[str]) -> str:
    print(screen("\n".join([question, *(f"{number}) {option}" for number, option in enumerate(options, 1))])))
    try:
        return input("Cevabınız (boş bırakmak için Enter): ")
    except (EOFError, UnicodeDecodeError):  # Ctrl-D ya da okunamayan karakter
        print()
        return ""


# --- Seçenekler ---

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CliError(f"Komut satırı seçenekleri hatalı: {message}\nKullanım:{self.usage}")


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = Parser(prog="ask.py", usage=USAGE, description="Türkçe soruyu SQL'e çevirir, çalıştırır ve cevaplar.")
    parser.add_argument("--db", type=Path, required=True, help="SQLite veritabanı dosyası")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--question", help="tek soru")
    source.add_argument("--batch", type=Path, help="id ve question alanları olan JSON listesi")
    parser.add_argument("--out", type=Path, help="toplu çalıştırmanın sonuç dosyası")
    parser.add_argument("--mode", choices=["single", "review", "vote"], default=DEFAULT_MODE, help="ajan düzeni")
    args = parser.parse_args(argv)
    if (args.batch is None) != (args.out is None):
        parser.error("--batch ve --out birlikte kullanılır.")
    return args


def _same_file(first: Path, second: Path) -> bool:
    """Sembolik ve sabit bağlantıları da yakalar. Dosya henüz yoksa yollar karşılaştırılır."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.realpath(first) == os.path.realpath(second)


def check_targets(args: argparse.Namespace) -> None:
    """Programın yazacağı dosyalar, okuduğu dosyalar olamaz."""
    real_db = os.path.realpath(args.db)
    inputs = [args.db, *(Path(real_db + suffix) for suffix in SQLITE_SIDE_FILES)]
    if args.batch:
        inputs.append(args.batch)
    if any(_same_file(LOG_PATH, path) for path in inputs):
        raise CliError(f"Günlük dosyası ({LOG_PATH}) --db ya da --batch ile aynı dosya olamaz.")
    if args.out:
        if any(_same_file(args.out, path) for path in [*inputs, LOG_PATH]):
            raise CliError("--out; --db, --batch, günlük ya da veritabanının yan dosyalarından biriyle aynı olamaz.")
        if os.path.exists(args.out) and not os.path.isfile(args.out):
            raise CliError(f"--out bir dosya olmalı: {args.out}")


# --- Girdiler ---

def load_model() -> Model:
    """Kimlik bilgisi yoksa durur. SDK bunu ancak ilk istekte söyler, o zaman geç olur.

    Hangi kimlik bilgilerinin geçerli olduğuna SDK karar verir: anahtar, token, profil ya da özel başlık.
    """
    try:
        client = anthropic.Anthropic()
    except Exception as error:  # hata metni dosya yolu ya da ad içerebilir, bu yüzden yazılmaz
        raise CliError(f"API kimlik bilgisi okunamadı ({type(error).__name__}). {KEY_HELP}") from error
    headers = {name.lower() for name, value in client.default_headers.items() if value}
    if not client.credentials and not headers & {"authorization", "x-api-key"}:
        raise CliError(f"API anahtarı bulunamadı. {KEY_HELP}")
    return AnthropicModel()


def load_catalog(path: Path) -> Catalog:
    try:
        return Catalog.load(path)
    except FileNotFoundError as error:
        raise CliError(str(error)) from error
    except (OSError, sqlite3.Error, QueryError, TypeError) as error:  # TypeError: metin yerine ikili veri
        raise CliError(f"Veritabanı okunamadı: {path}\n{error}") from error


def _read_batch(path: Path) -> list:
    try:
        items = json.loads(path.read_bytes())
        _to_json(items, indent=2)  # sonuç dosyasına yazılamayacak bir değer (örneğin NaN) baştan bulunur
    except OSError as error:
        raise CliError(f"--batch dosyası okunamadı: {path} ({error.strerror})") from error
    except (ValueError, RecursionError) as error:
        raise CliError(f"--batch dosyası geçerli bir JSON değil: {path}") from error
    if not isinstance(items, list):
        raise CliError(f"--batch dosyası id ve question alanları olan bir liste olmalı: {path}")
    return items


# --- Dosyalar ---

def _to_json(value, indent: int | None = None) -> bytes:
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent)
    # Tek başına kalmış bir vekil karakter UTF-8 ile yazılamaz. JSON'un kendi kaçışıyla (\ud83d) aynen korunur.
    return text.encode("utf-8", "backslashreplace")


def _json_cell(value):
    """JSON'da karşılığı olmayan iki değer metne çevrilir: ikili veri ve sonsuz sayı."""
    if isinstance(value, bytes):
        return mask_emails(value.decode("utf-8", "replace"))
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def json_rows(rows: list | None) -> list | None:
    return None if rows is None else [[_json_cell(value) for value in row] for row in rows]


def _write_results(out: Path, results: list[dict]) -> None:
    """Önce geçici dosyaya yazar, sonra yerine taşır. Böylece sonuç dosyası hiçbir an yarım kalmaz."""
    out = Path(os.path.realpath(out))  # sembolik bağlantının kendisi değil, gösterdiği dosya değişir
    temp = out.with_name(f".ask-{uuid.uuid4().hex}.tmp")
    try:
        try:
            temp.write_bytes(_to_json(results, indent=2))
            os.replace(temp, out)
        finally:
            temp.unlink(missing_ok=True)
    except OSError as error:
        raise CliError(f"Sonuç dosyası yazılamadı: {out} ({error.strerror})") from error


def _write_log(question_id, mode: str, seconds: float, usages: list[Usage] | None, error: str | None) -> None:
    """Soru başına bir satır. Satır verisi, SQL, soru ve cevap metni yazılmaz.

    `usages` None ise harcama bilinmiyordur ve sayılar null yazılır. `calls`, cevabı gelen çağrıların sayısıdır.
    `seconds`, kullanıcının cevap yazdığı süreyi de içerir.
    """
    known = usages is not None
    costs = [usage.cost_usd for usage in usages or []]
    line = {
        "time": datetime.now(TURKEY).isoformat(timespec="seconds"),
        "id": question_id,
        "mode": mode,
        "seconds": round(seconds, 2),
        "calls": len(usages) if known else None,
        "input_tokens": sum(usage.input_tokens for usage in usages) if known else None,
        "output_tokens": sum(usage.output_tokens for usage in usages) if known else None,
        "cost_usd": round(sum(costs), 6) if known and None not in costs else None,
        "models": list(dict.fromkeys(usage.model for usage in usages or [])),
        "error": screen(error) if error else None,
    }
    try:
        LOG_PATH.parent.mkdir(exist_ok=True)
        with open(LOG_PATH, "ab") as file:
            file.write(_to_json(line) + b"\n")
    except OSError as problem:
        warn(f"Günlük yazılamadı: {LOG_PATH} ({problem.strerror})")


# --- Çalıştırma ---

def answer(question_id, question, deps: Deps, ask_user: AskUser | None = None) -> Reply:
    """Soruyu cevaplar ve günlüğe yazar. Beklenmeyen bir hata programı durdurmaz."""
    started = time.monotonic()
    try:
        reply = answer_question(question, deps, ask_user)
        usages = reply.usages
    except AccessDenied as error:
        reply, usages = Reply(NO_ACCESS, None, None, FAILED, [], str(error)), None
    except Exception as error:
        # Hatanın kendi metni yazılmaz: içinde satır verisi ya da anahtarın bir parçası olabilir.
        place = traceback.extract_tb(error.__traceback__)[-1]
        reason = f"Beklenmeyen hata: {type(error).__name__} ({Path(place.filename).name}, satır {place.lineno})"
        reply, usages = Reply("failed", None, None, FAILED, [], reason), None
    _write_log(question_id, deps.mode, time.monotonic() - started, usages, reply.error)
    return reply


def _run_question(question: str, deps: Deps) -> int:
    reply = answer(None, question, deps, _ask_user if _has_terminal() else None)
    print(screen(reply.text))
    if reply.sql:
        print(screen(f"\nSQL:\n{reply.sql}"))
    if reply.error:
        warn(f"Teknik neden: {reply.error}")
        return 1
    return 0


def _run_batch(items: list, out: Path, deps: Deps) -> int:
    results, reasons = [], []
    _write_results(out, results)  # yazılamayan bir hedef, ücretli çağrılardan önce belli olur
    for number, item in enumerate(items, 1):
        warn(f"Soru {number}/{len(items)}")
        fields = item if isinstance(item, dict) else {}
        question_id, question = fields.get("id"), fields.get("question")
        reply = answer(question_id, question, deps)
        if reply.kind == NO_ACCESS:
            raise CliError(f"{reply.error}. Kalan sorular sorulmadı. Anahtarı ve hesabı kontrol edin.")
        if reply.error:
            reasons.append(reply.error)
        results.append({"id": question_id, "question": question, "sql": reply.sql, "rows": json_rows(reply.rows),
                        "answer": reply.text})
        _write_results(out, results)
    if reasons:
        warn(f"{len(reasons)} soru cevaplanamadı. İlk neden: {reasons[0]}\nBütün nedenler: {LOG_PATH}")
    return 0


def _run(argv: list[str], model: Model | None) -> int:
    args = _parse(argv)
    check_targets(args)
    model = model or load_model()
    items = _read_batch(args.batch) if args.batch else None
    deps = Deps(args.db, load_catalog(args.db), model, today(), args.mode)
    if items is None:
        return _run_question(args.question, deps)
    return _run_batch(items, args.out, deps)


def run_safely(run: Callable[[list[str], Model | None], int], argv: list[str], model: Model | None) -> int:
    """`run` fonksiyonunu çalıştırır. Programı durduran hatayı mesaja ve çıkış koduna çevirir."""
    if sys.stdout:
        sys.stdout.reconfigure(errors="replace")  # Türkçe harf tanımayan ekranda program çökmez, "?" yazar
    try:
        return run(argv, model)
    except CliError as error:
        warn(str(error))
        return 2
    except KeyboardInterrupt:
        warn("\nProgram durduruldu.")
        return 130


def main(argv: list[str], model: Model | None = None) -> int:
    """Programı çalıştırır ve çıkış kodunu döndürür. `model` verilmezse Anthropic API kullanılır."""
    return run_safely(_run, argv, model)
