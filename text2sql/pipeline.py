"""Bir sorunun baştan sona akışı.

Soru temizlenir, ajan SQL yazar, kod SQL'i denetler, gerçek değerleri yerleştirir, çalıştırır ve cevabı kurar.
Sorgu sonucu ve eşleşen değerler hiçbir model çağrısına girmez.
"""

import re
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from text2sql.answer import format_value, render
from text2sql.config import AGENTS, LIMITS, SINGLE_AGENT, AgentSpec
from text2sql.context import agent_prompt, data_field, question_message
from text2sql.database import QueryError, QueryResult, execute, open_readonly
from text2sql.guards import (PLACEHOLDER, InputError, check_sql, check_text, clean_question, mask_emails, one_line,
                             refusal_text, text_sources)
from text2sql.llm import AgentAnswer, Model, ModelError, Usage
from text2sql.text import fold
from text2sql.values import COLUMN_LABELS, Catalog, ValueFilter, fill, resolve
from text2sql.views import attach_views

FAILED = ("Bu soruyu cevaplayamadım. Biraz sonra yeniden deneyebilir ya da "
          "soruyu başka sözcüklerle yazabilirsiniz.")
# Modelin metni kontrolden geçmezse yerine yazılan cümleler.
GENERAL_QUESTION = "Sorunuz birden fazla şekilde anlaşılabilir. Ne öğrenmek istediğinizi daha açık yazar mısınız?"
OTHER_QUESTIONS = "Satış, sipariş, ürün, müşteri ve iade verileri hakkında başka bir soru sorabilirsiniz."

AskUser = Callable[[str, list[str]], str]


@dataclass(frozen=True)
class Deps:
    db_path: Path
    catalog: Catalog
    model: Model
    today: date
    mode: str


@dataclass
class Candidate:
    """Bir ajanın cevabı ve kodun ondan ürettikleri."""
    agent_id: str
    answer: AgentAnswer | None = None   # model hiç cevap vermediyse None
    sql: str | None = None              # çalışan SQL, view'lar ve gerçek değerlerle
    result: QueryResult | None = None
    error: str | None = None            # teknik metin, kullanıcıya gösterilmez
    matches: dict[str, list[str]] = field(default_factory=dict)
    missing: ValueFilter | None = None  # değeri bulunamayan filtre, hata sayılmaz
    usages: list[Usage] = field(default_factory=list)
    fixes_used: int = 0


@dataclass(frozen=True)
class Reply:
    sql: str | None
    rows: list | None
    text: str
    usages: list[Usage]


# --- Ajan ---

def _used_placeholders(sql: str) -> set[str]:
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
    problem = check_sql(answer.sql, set(names))
    unused = set(names) - _used_placeholders(answer.sql)
    if not problem and unused:
        return f"value_filters içindeki {', '.join(sorted(unused))} SQL'de kullanılmıyor."
    return problem


def _execute_answer(candidate: Candidate, deps: Deps) -> None:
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


def _correction(message: str, answer: AgentAnswer, error: str) -> str:
    """Düzeltme mesajı. SQL'de gerçek değerler değil, `:deger1` ve `:bugun` bulunur."""
    return "\n".join([
        message,
        "Önceki cevabın kullanılamadı. HATA alanındaki sorunu düzelt ve cevabın tamamını yeniden yaz.",
        data_field("ONCEKI_SQL", answer.sql),
        data_field("HATA", error),
    ])


def run_agent(spec: AgentSpec, question: str, deps: Deps, user_present: bool, note: str | None = None) -> Candidate:
    """Ajanı çalıştırır. Kullanılamayan cevap, hata metniyle en fazla `LIMITS.fixes` kez geri gönderilir."""
    system = agent_prompt(deps.catalog, spec.method, deps.today)
    first_message = message = question_message(question, user_present, note)
    candidate = Candidate(spec.id)
    for fixes_used in range(LIMITS.fixes + 1):
        candidate.fixes_used = fixes_used
        try:
            answer, usage = deps.model.write_sql(spec, system, [{"role": "user", "content": message}])
        except ModelError as error:
            candidate.error = str(error)
            if error.usage:
                candidate.usages.append(error.usage)
            return candidate
        candidate.usages.append(usage)
        candidate.answer, candidate.matches = answer, {}
        candidate.error = _find_problem(answer)
        if not candidate.error and answer.type == "query":
            try:
                _execute_answer(candidate, deps)
            except QueryError as error:
                candidate.error = str(error)
        if not candidate.error:
            return candidate
        message = _correction(first_message, answer, candidate.error)
    return candidate


# --- Kullanıcıya soru ---

class _User:
    """Bir soru boyunca kullanıcıya en fazla `LIMITS.max_user_questions` kez sorar."""

    def __init__(self, ask_user: AskUser | None):
        self._ask_user = ask_user
        self._left = LIMITS.max_user_questions if ask_user else 0

    def can_be_asked(self) -> bool:
        return self._left > 0

    def ask(self, question: str, options: list[str]) -> str:
        self._left -= 1
        return one_line(self._ask_user(question, options))


def _chosen(reply: str, options: list[str]) -> int | None:
    """Kullanıcının seçtiği seçeneğin sırası. Seçeneğin metni ya da numarası yazılabilir."""
    keys = [fold(option) for option in options]
    if fold(reply) in keys:
        return keys.index(fold(reply))
    number = reply.rstrip(".) ")
    if number.isdecimal() and 1 <= int(number) <= len(options):
        return int(number) - 1
    return None


def _choose_missing_values(candidate: Candidate, question: str, deps: Deps, user: _User) -> None:
    """Bulunamayan değerleri kullanıcıya seçtirir. Seçilen değer doğrudan SQL'e gider, modele gitmez."""
    while candidate.missing and user.can_be_asked():
        name, values = candidate.missing.name, deps.catalog.values[candidate.missing.column]
        if not values:
            return
        options = [one_line(mask_emails(value)) for value in values]
        reply = user.ask(f"{_not_found(candidate, question, deps)} Hangisini kullanayım?", options)
        if not reply:
            return
        choice = _chosen(reply, options)
        if choice is None:
            continue
        candidate.matches[name] = [values[choice]]
        try:
            _execute_answer(candidate, deps)
        except QueryError as error:
            candidate.error = str(error)


# --- Cevap metni ---

def _sources(question: str, answer: AgentAnswer, deps: Deps) -> str:
    """Model metnindeki sayıların kaynağı. Ret ve netleştirme cevabındaki SQL çalışmaz, bu yüzden kaynak sayılmaz."""
    sql = answer.sql if answer.type == "query" else ""
    return text_sources(question, sql, deps.today, deps.catalog)


def _clarification(question: str, answer: AgentAnswer, deps: Deps) -> tuple[str, list[str]]:
    """Ajanın netleştirme sorusu ve seçenekleri. Biri bile kontrolden geçmezse genel soru sorulur."""
    sources = _sources(question, answer, deps)
    asked, *options = [one_line(text) for text in [answer.message, *answer.options]]
    if all(check_text(text, sources, LIMITS.template_chars) for text in [asked, *options]):
        return asked, [option for option in options if option]
    return GENERAL_QUESTION, []


def _refusal(question: str, answer: AgentAnswer, deps: Deps) -> str:
    """Ret metnini kod yazar. Model yalnızca bu üç nedende ve karışık olmayan istekte bir cümle ekleyebilir."""
    extra = ""
    if answer.refusal_reason in ("write", "personal_data", "no_data") and not answer.mixed_request:
        extra = one_line(answer.message or "")
        if not check_text(extra, _sources(question, answer, deps), LIMITS.template_chars):
            extra = OTHER_QUESTIONS
    return refusal_text(answer.refusal_reason, answer.mixed_request, extra)


def _searched(value_filter: ValueFilter, sources: str) -> str:
    """Aranan kökler, tırnak içinde. Kökleri model yazar, bu yüzden onlar da kontrolden geçer."""
    text = ", ".join(f'"{root}"' for root in map(one_line, value_filter.roots) if root)
    return text if text and check_text(text, sources, LIMITS.template_chars) else "Aranan değer"


def _not_found(candidate: Candidate, question: str, deps: Deps) -> str:
    searched = _searched(candidate.missing, _sources(question, candidate.answer, deps))
    return f"{searched} için kayıtlı bir {COLUMN_LABELS[candidate.missing.column]} bulunamadı."


def _stored_values(value_filter: ValueFilter, deps: Deps) -> str:
    values = [one_line(value) for value in deps.catalog.values[value_filter.column]]
    if not values:
        return "Kayıtlı değer yok."
    shown = ", ".join(values[:LIMITS.shown_rows])
    if len(values) > LIMITS.shown_rows:
        return f"Kayıtlı {len(values)} değerden ilk {LIMITS.shown_rows} tanesi: {shown}."
    return f"Kayıtlı değerler: {shown}."


def _notes(candidate: Candidate, sources: str, deps: Deps) -> list[str]:
    """Kodun yazdığı varsayımlar: birden çok eşleşen değer ve bugünün tarihi."""
    notes = []
    for value_filter in candidate.answer.value_filters:
        found = candidate.matches[value_filter.name]
        if len(found) > 1:
            notes.append(f"{_searched(value_filter, sources)} araması birden çok {COLUMN_LABELS[value_filter.column]} "
                         f"buldu, hepsi kullanıldı: {', '.join(found)}.")
    if "bugun" in _used_placeholders(candidate.answer.sql):
        catalog = deps.catalog
        period = "Veride hiç sipariş yok."
        if catalog.first_date:
            first, last = (format_value(day, "tarih") for day in (catalog.first_date, catalog.last_date))
            period = f"Veri {first} ile {last} arasını kapsıyor."
        notes.append(f"Bugünün tarihi {format_value(deps.today.isoformat(), 'tarih')} olarak alındı. {period}")
    return notes


def make_reply(question: str, candidate: Candidate, deps: Deps, usages: list[Usage]) -> Reply:
    """Seçilen adayı kullanıcının göreceği cevaba çevirir. `usages`, bu soru için yapılan bütün çağrılardır."""
    answer = candidate.answer
    if candidate.error:
        return Reply(None, None, FAILED, usages)
    if answer.type == "refuse":
        return Reply(None, None, _refusal(question, answer, deps), usages)
    if answer.type == "clarify":
        asked, options = _clarification(question, answer, deps)
        lines = [asked, *(f"{number}) {option}" for number, option in enumerate(options, 1))]
        return Reply(None, None, "\n".join(lines), usages)
    if candidate.missing:
        text = f"{_not_found(candidate, question, deps)} {_stored_values(candidate.missing, deps)}"
        return Reply(None, None, mask_emails(text), usages)
    sources = _sources(question, answer, deps)
    text = render(answer.answer_template or "", answer.columns, candidate.result, answer.assumptions, sources,
                  _notes(candidate, sources, deps))
    rows = [[mask_emails(value) for value in row] for row in candidate.result.rows]
    return Reply(candidate.sql, rows, text, usages)


# --- Akış ---

def answer_question(question: str, deps: Deps, ask_user: AskUser | None = None) -> Reply:
    """Soruyu cevaplar. `ask_user` yoksa kullanıcıya hiçbir şey sorulmaz."""
    if deps.mode != "single":
        raise ValueError(f"Bu düzen henüz yok: {deps.mode}")
    user = _User(ask_user)
    usages: list[Usage] = []
    while True:  # her yeni tur kullanıcıya bir soru harcar, bu yüzden döngü sınırlıdır
        try:
            question = clean_question(question)
        except InputError as error:
            return Reply(None, None, str(error), usages)
        candidate = run_agent(AGENTS[SINGLE_AGENT], question, deps, user_present=ask_user is not None)
        usages += candidate.usages
        if not candidate.error and candidate.answer.type == "clarify" and user.can_be_asked():
            asked, options = _clarification(question, candidate.answer, deps)
            reply = user.ask(asked, options)
            if reply:
                choice = _chosen(reply, options)
                meaning = reply if choice is None else options[choice]
                # Sorulan soru da eklenir: "Evet" gibi bir cevap tek başına anlaşılmaz.
                question = f"{question} Netleştirme sorusu: {asked} Cevap: {meaning}"
                continue
        _choose_missing_values(candidate, question, deps, user)
        return make_reply(question, candidate, deps, usages)
