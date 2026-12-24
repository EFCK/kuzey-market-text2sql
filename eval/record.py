"""Ölçüm için model cevaplarını bir kez alır ve dosyaya yazar. Puanlama (score.py) bu dosyadan ücretsiz yapılır.

    python eval/record.py --db VERITABANI --questions eval/questions.json --out eval/records/dev.jsonl
    python eval/record.py --db … --questions … --out … --max-cost 5.00 --yes

`--yes` yoksa hiçbir çağrı yapılmaz, yalnızca eksik çağrılar ve tahmini tutar yazılır. Aynı komut yeniden
çalıştırılırsa kaldığı yerden sürer. Kaydın anahtarında prompt da vardır: prompt değişirse çağrılar yeniden ücretlidir.
Sorular sırayla ve bütün düzenlerle çalışır. Böylece harcama sınırında duran bir kayıtta biten sorular tamdır.
"""

import argparse
import json
import sys
import threading
from pathlib import Path

import anthropic

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # betik proje klasörü dışından da çalışsın

from eval.layouts import ALWAYS_CHECKED, EVAL_TODAY, LAYOUTS, SINGLES, Layout, NotRecorded, RecordedModel, run_layout
from text2sql.config import AGENTS, API_TIMEOUT_S, CHECKER_MODEL, MAX_TOKENS
from text2sql.context import agent_prompt, checker_prompt
from text2sql.llm import CACHE_WRITE, PRICES, AnthropicModel, Model, ModelError
from text2sql.values import Catalog

# Tahmin için. 1 milyon token yaklaşık 2,5 milyon karakterdir (platform.claude.com, Claude Opus 5.6 sayfası).
CHARS_PER_TOKEN = 2.5
OUTPUT_TOKENS = 1_000  # Architecture 11'deki varsayım, düşünme dahil
# En yüksek fiyat için. Güvenlik sınıflandırıcısı ilk modeli geri çevirirse API ikinci bir model dener.
ATTEMPTS = 2
FORMAT_TOKENS = 3_000  # JSON şeması ve API'nin eklediği metin için pay


# --- Harcama sınırı ---

class LimitReached(Exception):
    """Sıradaki çağrı harcama sınırını aşabilir. ModelError değildir, bu yüzden akış bunu yutmaz ve kayıt durur."""


def upper_price(system: str, message: str) -> float:
    """Bir çağrının en yüksek tutarı. Bir token en az bir bayttır, bu yüzden girdi bayt sayısını aşamaz."""
    input_price = max(prices[0] for prices in PRICES.values()) * CACHE_WRITE
    output_price = max(prices[1] for prices in PRICES.values())
    input_tokens = len((system + message).encode("utf-8", "replace")) + FORMAT_TOKENS
    return ATTEMPTS * (input_tokens * input_price + MAX_TOKENS * output_price) / 1_000_000


def _was_rejected(error: ModelError) -> bool:
    """İstek model çalışmadan mı reddedildi? 4xx (hatalı anahtar, hız sınırı) ve 529 (yoğunluk) ücretsiz kabul edilir."""
    status = getattr(error.__cause__, "status_code", None)
    return status is not None and (status < 500 or status == 529)


class LimitedModel:
    """Toplam harcamayı `max_cost` altında tutan model.

    Her çağrıdan önce en yüksek tutarı ayırır, cevap gelince gerçek tutarı yazar. Aynı anda çalışan çağrıların
    ayırdığı para da sayılır. Ücreti bilinmeyen çağrı, ayrılan en yüksek tutarla sayılır.
    """

    def __init__(self, model: Model, max_cost: float):
        self._model, self._max_cost = model, max_cost
        self._lock = threading.Lock()
        self._reserved = 0.0
        self.spent = 0.0

    def write_sql(self, spec, system, messages):
        text = "".join(message["content"] for message in messages)
        return self._pay(upper_price(system, text), lambda: self._model.write_sql(spec, system, messages))

    def review(self, system, message, can_retry=True):
        return self._pay(upper_price(system, message), lambda: self._model.review(system, message, can_retry))

    def _pay(self, price: float, call):
        with self._lock:
            if self.spent + self._reserved + price > self._max_cost:
                raise LimitReached(f"Harcama {self.spent:.2f} $, sınır {self._max_cost:.2f} $. "
                                   f"Sıradaki çağrı en fazla {price:.2f} $ tutabilir.")
            self._reserved += price
        cost = price
        try:
            answer, usage = call()
            cost = price if usage.cost_usd is None else usage.cost_usd
            return answer, usage
        except ModelError as error:
            if error.usage and error.usage.cost_usd is not None:
                cost = error.usage.cost_usd
            elif _was_rejected(error):
                cost = 0.0
            raise
        finally:
            with self._lock:
                self._reserved -= price
                self.spent += cost


# --- Tahmin ---

def _missing(questions: list, layouts: list[Layout], db: Path, catalog: Catalog, records: Path) -> list[str]:
    """Kayıttan tamamlanamayan her soru ve düzen için düzenin (tek) ajanı."""
    model, agents = RecordedModel(records), []
    for question in questions:
        for layout in layouts:
            try:
                run_layout(question, layout, db, catalog, model)
            except NotRecorded:
                agents.append(layout.agents[0])
    return agents


def _estimate(model: str, prompt: str, calls: int) -> tuple[float, float]:
    """Tahmini tutar: önbelleksiz ve önbellekle. Önbelleğe ilk çağrı yazar, diğerleri oradan okur."""
    if not calls:
        return 0.0, 0.0
    input_price, output_price, read_price = PRICES[model]
    tokens, output = len(prompt) / CHARS_PER_TOKEN, calls * OUTPUT_TOKENS * output_price
    cached = tokens * (input_price * CACHE_WRITE + (calls - 1) * read_price)
    return (calls * tokens * input_price + output) / 1_000_000, (cached + output) / 1_000_000


def print_estimate(questions: list, db: Path, catalog: Catalog, records: Path) -> None:
    writes = _missing(questions, SINGLES, db, catalog, records)
    checks = _missing(questions, [layout for layout in ALWAYS_CHECKED if len(layout.agents) == 1], db, catalog, records)
    agents = [_estimate(spec.model, agent_prompt(catalog, spec.method, EVAL_TODAY), writes.count(spec.id))
              for spec in AGENTS.values()]
    checker = _estimate(CHECKER_MODEL, checker_prompt(catalog, EVAL_TODAY), len(checks))
    for name, calls, prices in (("Ajan", writes, agents), ("Kontrolcü", checks, [checker])):
        full, cached = (sum(price) for price in zip(*prices))
        print(f"{name} çağrısı: en az {len(calls)}, önbelleksiz yaklaşık {full:.2f} $, önbellekle {cached:.2f} $")
    print("Bu sayılar altı tekli ajan ve onların kontrolü içindir. Düzeltmeler, geri göndermeler ve ajanların\n"
          "anlaşamadığı sorulardaki ek kontroller dahil değildir. Çağrı yapılmadı. Başlatmak için: --max-cost ve --yes")


# --- Çalıştırma ---

def live_model() -> Model:
    # SDK kendiliğinden yeniden denemez: süresi dolan her deneme ücretli olabilir ve sınırda sayılmalıdır.
    return AnthropicModel(anthropic.Anthropic(timeout=API_TIMEOUT_S, max_retries=0))


def record_all(questions: list, db: Path, catalog: Catalog, records: Path, model: LimitedModel) -> int:
    """Bütün düzenleri çalıştırır. Kayıt tamamlandıysa 0, eksik kaldıysa 1 döndürür."""
    recorded, lost = RecordedModel(records, model), 0
    for number, question in enumerate(questions, 1):
        failed = 0
        for layout in LAYOUTS:
            try:
                run_layout(question, layout, db, catalog, recorded)
            except NotRecorded as error:
                failed += 1
                print(f"{question['id']}, {layout.name}: {error}", file=sys.stderr)
            except LimitReached as error:
                print(f"Harcama sınırı nedeniyle durdu. {error}", file=sys.stderr)
                return 1
        lost += failed
        print(f"Soru {number}/{len(questions)} ({question['id']}), harcama {model.spent:.2f} $", file=sys.stderr)
        if failed == len(LAYOUTS):  # büyük olasılıkla anahtar ya da bağlantı sorunu
            print("Bu soru için hiçbir düzen cevap alamadı, kayıt durdu.", file=sys.stderr)
            return 1
    if lost:
        print(f"{lost} düzen tamamlanamadı. Aynı komut yalnızca eksikleri yeniden sorar.", file=sys.stderr)
    return 1 if lost else 0


def _parse(argv: list[str]) -> tuple[argparse.Namespace, list]:
    parser = argparse.ArgumentParser(description="Model cevaplarını ölçüm için kaydeder.")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="kayıt dosyası (.jsonl)")
    parser.add_argument("--max-cost", type=float, help="bu çalıştırmada harcanabilecek en yüksek tutar, dolar")
    parser.add_argument("--only", help="yalnızca bu sorular, örneğin S01,S02")
    parser.add_argument("--yes", action="store_true", help="ücretli çağrıları başlatır")
    args = parser.parse_args(argv)
    if args.out.suffix != ".jsonl":  # kayıtlar dosyanın sonuna eklenir, başka bir dosya bozulmasın
        parser.error("--out .jsonl ile bitmeli.")
    if args.yes and not (args.max_cost and 0 < args.max_cost < float("inf")):
        parser.error("--yes için sıfırdan büyük bir --max-cost gerekir.")
    questions = json.loads(args.questions.read_text("utf-8"))
    if args.only:
        wanted = args.only.split(",")
        unknown = set(wanted) - {question["id"] for question in questions}
        if unknown:
            parser.error(f"--only içinde bilinmeyen soru: {', '.join(sorted(unknown))}")
        questions = [question for question in questions if question["id"] in wanted]
    return args, questions


def main(argv: list[str], live: Model | None = None) -> int:
    """`live` yalnızca testler içindir. Verilmezse gerçek istemci, ancak `--yes` ile kurulur."""
    args, questions = _parse(argv)
    catalog = Catalog.load(args.db)
    if not args.yes:
        print_estimate(questions, args.db, catalog, args.out)
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    model = LimitedModel(live or live_model(), args.max_cost)
    return record_all(questions, args.db, catalog, args.out, model)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
