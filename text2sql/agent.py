"""Tek bir ajanın çalışması: model SQL yazar, kod denetler, gerçek değerleri yerleştirir ve çalıştırır.

Kullanılamayan cevap, hata metniyle ajana geri gönderilir. Sorgu sonucu ve eşleşen değerler modele gitmez.
"""

import re
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from text2sql.config import LIMITS, AgentSpec
from text2sql.context import agent_prompt, data_field, question_message
from text2sql.database import QueryError, QueryResult, execute, open_readonly
from text2sql.guards import PLACEHOLDER, check_fixed_values, check_sql, one_line
from text2sql.llm import AccessDenied, AgentAnswer, Model, ModelError, OutputError, Usage
from text2sql.values import Catalog, ValueFilter, fill, resolve
from text2sql.views import attach_views


@dataclass(frozen=True)
class Deps:
    db_path: Path
    catalog: Catalog
    model: Model
    today: date
    mode: str
    agents: tuple[str, ...] | None = None  # verilirse düzenin kendi ajanları yerine bunlar çalışır (ölçüm için)


@dataclass
class Candidate:
    """Bir ajanın cevabı ve kodun ondan ürettikleri."""
    agent_id: str
    answer: AgentAnswer | None = None   # son çağrıdan okunabilir bir cevap gelmediyse None
    last_sql: str | None = None         # modelin yazdığı son SQL, `:deger1` ile. Düzeltme isterken modele gider
    sql: str | None = None              # çalışan SQL, view'lar ve gerçek değerlerle
    result: QueryResult | None = None
    error: str | None = None            # teknik metin, kullanıcıya gösterilmez
    matches: dict[str, list[str]] = field(default_factory=dict)
    selected: set[str] = field(default_factory=set)  # değerini kullanıcının seçtiği filtrelerin adları
    missing: ValueFilter | None = None  # değeri bulunamayan filtre, hata sayılmaz
    usages: list[Usage] = field(default_factory=list)
    fixes_used: int = 0


def used_placeholders(sql: str) -> set[str]:
    return {part[1:] for part in PLACEHOLDER.findall(sql) if part.startswith(":")}


def _find_problem(answer: AgentAnswer) -> str | None:
    """Cevap kullanılabilir mi? Değilse modele gidecek düzeltme metnini döndürür. SQL burada çalışmaz."""
    if answer.type == "refuse":
        return None if answer.refusal_reason else "refuse cevabında refusal_reason boş olamaz."
    if answer.mixed_request:
        return "mixed_request yalnızca refuse cevabında true olabilir. Mesajda yasak bir istek varsa tamamını reddet."
    if answer.type == "clarify":
        return None if one_line(answer.message or "") else "clarify cevabında message boş olamaz."
    if not (answer.sql or "").strip():
        return "query cevabında sql boş olamaz."
    names = [value_filter.name for value_filter in answer.value_filters]
    for name in names:
        if not re.fullmatch(r"deger\d+", name):
            return f"value_filters içindeki {name} adı geçersiz. Adlar deger1, deger2 biçiminde olmalı."
        if names.count(name) > 1:
            return f"value_filters içinde {name} birden çok kez var. Her adın tek kaydı olmalı."
    if any(len(value_filter.roots) > LIMITS.search_roots for value_filter in answer.value_filters):
        return f"Bir filtrenin roots listesinde en fazla {LIMITS.search_roots} kök olabilir."
    problem = check_sql(answer.sql, set(names)) or check_fixed_values(answer.sql)
    unused = set(names) - used_placeholders(answer.sql)
    if not problem and unused:
        return f"value_filters içindeki {', '.join(sorted(unused))} SQL'de kullanılmıyor."
    return problem


def _check_and_run(candidate: Candidate, deps: Deps) -> str | None:
    """Ajanın cevabını denetler, sorguysa çalıştırır. Sorun varsa hata metnini döndürür."""
    candidate.matches = {}
    problem = _find_problem(candidate.answer)
    if problem or candidate.answer.type != "query":
        return problem
    try:
        execute_answer(candidate, deps)
    except QueryError as error:
        return str(error)
    return None


def execute_answer(candidate: Candidate, deps: Deps) -> None:
    """Değerleri eşleştirir ve SQL'i çalıştırır. Bulunamayan değer varsa `missing` alanına yazıp durur.

    Kullanıcı o değeri seçince yeniden çağrılır ve kaldığı yerden devam eder.
    """
    answer = candidate.answer
    candidate.missing = None
    for value_filter in answer.value_filters:
        if value_filter.name in candidate.matches:
            continue
        found = resolve(value_filter, deps.catalog)
        if not found:
            candidate.missing = value_filter
            return
        candidate.matches[value_filter.name] = found
    sql = attach_views(fill(answer.sql, candidate.matches, deps.today), deps.catalog.views)
    with closing(open_readonly(deps.db_path)) as conn:
        candidate.result = execute(conn, sql)
    candidate.sql = sql


def _with_sql(message: str, sql: str | None) -> str:
    """Önceki SQL'i mesaja ekler. SQL'de gerçek değerler değil, `:deger1` ve `:bugun` bulunur."""
    return f"{message}\n{data_field('ONCEKI_SQL', sql)}" if sql else message


def _correction(message: str, last_sql: str | None, error: str) -> str:
    request = "Önceki cevabın kullanılamadı. HATA alanındaki sorunu düzelt ve cevabın tamamını yeniden yaz."
    message = _with_sql(f"{message}\n{request}", last_sql)
    return f"{message}\n{data_field('HATA', error)}"


def run_agent(spec: AgentSpec, question: str, deps: Deps, user_present: bool, note: str | None = None,
              previous_sql: str | None = None, fixes_used: int = 0) -> Candidate:
    """Ajanı çalıştırır. Kullanılamayan cevap, hata metniyle geri gönderilir.

    `note`, kontrolcünün gerekçesidir ve `previous_sql` için yazılmıştır. Geri gönderme de bir düzeltme sayılır:
    `fixes_used`, bu çalıştırmaya kadar harcanan haktır. Toplam `LIMITS.fixes` sayısını geçemez.
    """
    system = agent_prompt(deps.catalog, spec.method, deps.today)
    first_message = question_message(question, user_present, note)
    message = _with_sql(first_message, previous_sql)
    candidate = Candidate(spec.id, last_sql=previous_sql, error="Düzeltme hakkı kalmadı.", fixes_used=fixes_used)
    for used in range(fixes_used, LIMITS.fixes + 1):
        candidate.fixes_used = used
        can_fix = True
        try:
            candidate.answer, usage = deps.model.write_sql(spec, system, [{"role": "user", "content": message}])
            candidate.last_sql = candidate.answer.sql or candidate.last_sql
            candidate.error = _check_and_run(candidate, deps)
        except AccessDenied:
            raise
        except ModelError as error:
            candidate.answer, usage, candidate.error = None, error.usage, str(error)
            can_fix = isinstance(error, OutputError)
        if usage:
            candidate.usages.append(usage)
        if not candidate.error or not can_fix:
            return candidate
        message = _correction(first_message, candidate.last_sql, candidate.error)
    return candidate
