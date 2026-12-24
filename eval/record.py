"""Ölçüm için model cevaplarını bir kez alır ve dosyaya yazar. Puanlama (score.py) bu dosyadan ücretsiz yapılır.

    1. adım, 11 normal düzen:
    python eval/record.py --db VERITABANI --questions eval/questions.json --out eval/records/dev.jsonl
    2. adım, seçilen ajanlarla kontrolcü her soruda:
    python eval/record.py --db … --questions … --out … --check A1+A2+A6

Bu komutlar çağrı yapmaz, yalnızca eksik çağrıları ve tahmini tutarı yazar. Kayıt, sonlarına `--max-cost 5.00 --yes`
eklenince başlar. `--max-cost` tek bir çalıştırmanın sınırıdır ve bütün adım bu örnekten pahalı olabilir. Aynı komut
yeniden çalıştırılırsa kaldığı yerden sürer. Prompt değişirse eski kayıtlar kullanılmaz ve çağrılar yeniden ücretlidir.
Düzenler sırayla, her biri bütün sorularla çalışır. Böylece aynı ajanın çağrıları art arda gelir ve 5 dakika yaşayan
prompt önbelleği kullanılır.
"""

import argparse
import json
import sys
import threading
from collections import Counter
from pathlib import Path

import anthropic

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # betik proje klasörü dışından da çalışsın

from eval.layouts import CHECKER, EVAL_TODAY, NORMAL, Layout, NotRecorded, RecordedModel, run_layout
from text2sql.config import AGENTS, API_TIMEOUT_S, CHECKER_MODEL, MAX_TOKENS
from text2sql.context import agent_prompt, checker_prompt
from text2sql.llm import CACHE_WRITE, PRICES, AnthropicModel, Model, ModelError
from text2sql.values import Catalog

# Tahmin için. 1 milyon token yaklaşık 2,5 milyon karakterdir (platform.claude.com, Claude Opus 5.6 sayfası).
CHARS_PER_TOKEN = 2.5
OUTPUT_TOKENS = (1_000, 2_000)  # bir cevabın olası uzunluğu, düşünme dahil. İlk değer Architecture 11'dendir
# En yüksek fiyat için. Güvenlik sınıflandırıcısı ilk modeli geri çevirirse API ikinci bir model dener.
ATTEMPTS = 2
FORMAT_TOKENS = 3_000  # JSON şeması ve API'nin eklediği metin için pay
MAX_FAILURES = 3       # art arda bu kadar çağrı cevapsız kalırsa kayıt durur


# --- Harcama sınırı ---

class LimitReached(Exception):
    """Sıradaki çağrı harcama sınırını aşabilir. ModelError değildir, bu yüzden akış bunu yutmaz ve kayıt durur."""


def upper_price(system: str, message: str) -> float:
    """Bir çağrının en yüksek tutarı. Bir token en az bir bayttır, bu yüzden girdi bayt sayısını aşamaz."""
    input_price = max(prices[0] for prices in PRICES.values()) * CACHE_WRITE
    output_price = max(prices[1] for prices in PRICES.values())
    input_tokens = len((system + message).encode("utf-8", "replace")) + FORMAT_TOKENS
    return ATTEMPTS * (input_tokens * input_price + MAX_TOKENS * output_price) / 1_000_000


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
            raise
        finally:
            with self._lock:
                self._reserved -= price
                self.spent += cost


# --- Tahmin ---

def _missing(questions: list, layouts: list[Layout], db: Path, catalog: Catalog, records: Path) -> Counter:
    """Ajan (ya da kontrolcü) -> kayıtta olmadığı şimdiden belli olan çağrı sayısı.

    Ajan cevapları kayıtlı değilse oylamaların kontrolcüyü kaç kez çağıracağı bilinemez, bu yüzden sayı en azdır.
    """
    model, missing = RecordedModel(records), set()  # düzenler çağrıları paylaşır, küme her çağrıyı bir kez sayar
    for layout in layouts:
        first_agents = layout.agents[:len(layout.agents) // 2 + 1]  # bunlar her soruda çalışır (pipeline.run_panel)
        for question in questions:
            for agent_id in first_agents:
                try:
                    run_layout(question, Layout((agent_id,), "single"), db, catalog, model)
                except NotRecorded as error:
                    if error.agent_id == agent_id:
                        missing.add((agent_id, error.key))
            try:
                run_layout(question, layout, db, catalog, model)
            except NotRecorded as error:
                missing.add((error.agent_id, error.key))
                if layout.mode == "review" and error.agent_id != CHECKER:  # ajandan sonra kontrol de gerekir
                    missing.add((CHECKER, (layout, question["id"])))
    return Counter(agent_id for agent_id, _ in missing)


def _estimate(model: str, prompt: str, calls: int, output_tokens: int) -> float:
    """Tahmini tutar, dolar. Prompt'u ilk çağrı önbelleğe yazar, diğerleri oradan okur."""
    if not calls:
        return 0.0
    input_price, output_price, read_price = PRICES[model]
    prompt_price = input_price * CACHE_WRITE + (calls - 1) * read_price
    return (len(prompt) / CHARS_PER_TOKEN * prompt_price + calls * output_tokens * output_price) / 1_000_000


def print_estimate(questions: list, layouts: list[Layout], db: Path, catalog: Catalog, records: Path) -> None:
    missing = _missing(questions, layouts, db, catalog, records)
    prompts = {spec.id: (spec.model, agent_prompt(catalog, spec.method, EVAL_TODAY)) for spec in AGENTS.values()}
    prompts[CHECKER] = CHECKER_MODEL, checker_prompt(catalog, EVAL_TODAY)
    low, high = (sum(_estimate(*prompts[name], calls, tokens) for name, calls in missing.items())
                 for tokens in OUTPUT_TOKENS)
    print(f"Ajan çağrısı: en az {missing.total() - missing[CHECKER]}\n"
          f"Kontrolcü çağrısı: en az {missing[CHECKER]}\n"
          f"Tahmini tutar: {low:.2f} $ ile {high:.2f} $ arası (cevap başına {OUTPUT_TOKENS[0]} ile {OUTPUT_TOKENS[1]} "
          "token)\n"
          "Düzeltmeler, geri göndermeler ve ajanların anlaşamadığı yeni sorulardaki kontroller dahil değildir.\n"
          "Çağrı yapılmadı. Başlatmak için --max-cost ve --yes ekleyin.")


# --- Çalıştırma ---

def live_model() -> Model:
    # SDK kendiliğinden yeniden denemez: süresi dolan her deneme ücretli olabilir ve sınırda sayılmalıdır.
    return AnthropicModel(anthropic.Anthropic(timeout=API_TIMEOUT_S, max_retries=0))


def record_all(questions: list, layouts: list[Layout], db: Path, catalog: Catalog, records: Path,
               model: LimitedModel) -> int:
    """Düzenleri sırayla çalıştırır. Kayıt tamamlandıysa 0, eksik kaldıysa 1 döndürür."""
    recorded, incomplete = RecordedModel(records, model), 0
    for number, layout in enumerate(layouts, 1):
        for done, question in enumerate(questions, 1):
            try:
                run_layout(question, layout, db, catalog, recorded)
                recorded.mark(layout, catalog)
            except NotRecorded as error:
                incomplete += 1
                print(f"{layout.name}, {question['id']}: {error}", file=sys.stderr)
                if recorded.failures_in_a_row >= MAX_FAILURES:
                    print(f"Art arda {recorded.failures_in_a_row} çağrı cevapsız kaldı, kayıt durdu. {error}",
                          file=sys.stderr)
                    return 1
            except LimitReached as error:
                print(f"Harcama sınırı nedeniyle durdu. {error}", file=sys.stderr)
                return 1
            if done % 10 == 0 or done == len(questions):
                print(f"Düzen {number}/{len(layouts)} ({layout.name}), soru {done}/{len(questions)}, "
                      f"harcama {model.spent:.2f} $", file=sys.stderr)
    if incomplete:
        print(f"{incomplete} yerde bir düzen soruyu tamamlayamadı. Aynı komut yalnızca eksik çağrıları sorar.", file=sys.stderr)
    return 1 if incomplete else 0


def _parse(argv: list[str]) -> tuple[argparse.Namespace, list]:
    parser = argparse.ArgumentParser(description="Model cevaplarını ölçüm için kaydeder.")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="kayıt dosyası (.jsonl)")
    parser.add_argument("--max-cost", type=float, help="yalnızca bu çalıştırmanın sınırı, dolar")
    parser.add_argument("--only", help="yalnızca bu sorular, örneğin S01,S02")
    parser.add_argument("--check", action="append", choices=[layout.name for layout in NORMAL], metavar="AJANLAR",
                        help="2. adım: bu ajanlarla kontrolcü her soruda çalışır, örneğin A1+A2+A6. Yinelenebilir")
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
    layouts = NORMAL
    if args.check:
        layouts = [Layout(tuple(name.split("+")), "review") for name in dict.fromkeys(args.check)]
    if not args.yes:
        print_estimate(questions, layouts, args.db, catalog, args.out)
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    model = LimitedModel(live or live_model(), args.max_cost)
    return record_all(questions, layouts, args.db, catalog, args.out, model)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
