"""Bir sorunun baştan sona akışı.

Soru temizlenir, ajanlar aynı anda çalışır, kod sonuçları oylar. Gerekirse kontrolcü seçer, geri gönderir, reddeder
ya da kullanıcıya sorulmasını ister. Sorgu sonucu, eşleşen değerler ve oy sayıları hiçbir model çağrısına girmez.
"""

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from text2sql.agent import Candidate, Deps, execute_answer, run_agent
from text2sql.answer import UNKNOWN_ASSUMPTION
from text2sql.config import AGENTS, LIMITS, SINGLE_AGENT, VOTE_AGENTS, AgentSpec
from text2sql.context import checker_prompt, data_field, question_message
from text2sql.database import QueryError
from text2sql.guards import InputError, clean_question, mask_emails, one_line, refusal_text
from text2sql.llm import MODEL_REFUSED, AccessDenied, CheckerDecision, ModelError, Usage
from text2sql.reply import (BLOCKED, FAILED, Reply, checked_assumption, checker_sources, clarification,
                            clarification_text, make_reply, not_found)
from text2sql.text import fold
from text2sql.voting import Vote, representative, vote

AskUser = Callable[[str, list[str]], str]


# --- Ajanlar ---

def _run_together(run: Callable[..., Candidate], items: list) -> list[Candidate]:
    """Adaylar, hangisi önce biterse bitsin `items` sırasıyla döner."""
    if len(items) < 2:  # tek ajan için iş parçacığı açılmaz, böylece Ctrl-C onu hemen durdurur
        return [run(item) for item in items]
    with ThreadPoolExecutor(len(items)) as pool:
        return list(pool.map(run, items))


def run_agents(specs: list[AgentSpec], question: str, deps: Deps, user_present: bool) -> list[Candidate]:
    return _run_together(lambda spec: run_agent(spec, question, deps, user_present), specs)


def needs_more_agents(candidates: list[Candidate], panel_size: int) -> bool:
    """Çoğunluk kesin değilse True. Ajanların yarısından fazlası aynı oyu verdiyse kalanlar sonucu değiştiremez."""
    largest = max(map(len, vote(candidates).groups), default=0)
    return len(candidates) < panel_size and largest <= panel_size // 2


def run_panel(specs: list[AgentSpec], question: str, deps: Deps, user_present: bool) -> list[Candidate]:
    """Önce çoğunluğa yetecek kadar ajan çalışır: 3 ajanda 2, 5 ajanda 3. Anlaşamazlarsa kalanlar da çalışır."""
    first = len(specs) // 2 + 1
    candidates = run_agents(specs[:first], question, deps, user_present)
    if needs_more_agents(candidates, len(specs)):
        candidates += run_agents(specs[first:], question, deps, user_present)
    return candidates


def _can_fix(candidate: Candidate) -> bool:
    return candidate.fixes_used < LIMITS.fixes


def _run_again(candidates: list[Candidate], question: str, deps: Deps, user_present: bool,
               note: str) -> list[Candidate]:
    """Kontrolcünün gerekçesini çalışmış ajanlara geri gönderir.

    Düzeltme hakkı kalmayan ajan için `run_agent` modeli çağırmaz ve hatalı aday döndürür. O aday oy vermez.
    """
    def run(candidate: Candidate) -> Candidate:
        return run_agent(AGENTS[candidate.agent_id], question, deps, user_present, note,
                         candidate.last_sql, candidate.fixes_used + 1)

    return _run_together(run, candidates)


# --- Kontrolcü ---

def _has_mixed_request(voted: Vote) -> bool:
    return any(candidate.answer.mixed_request for candidate in voted.shown)


def needs_checker(mode: str, voted: Vote) -> bool:
    if not voted.groups:
        return False  # gösterilecek aday yok
    if mode == "review" or voted.kind in ("clarify", "none"):
        return True
    return mode == "vote" and _has_mixed_request(voted)


def _candidate_lines(number: int, candidate: Candidate) -> list[str]:
    answer = candidate.answer
    if answer.type == "clarify":
        return [f"ADAY {number} (netleştirme isteği, seçilemez)", data_field("NETLESTIRME", answer.message),
                data_field("SECENEKLER", answer.options)]
    if answer.type == "refuse":
        return [f"ADAY {number} (ret)", data_field("RET_NEDENI", answer.refusal_reason),
                data_field("KARISIK_ISTEK", answer.mixed_request), data_field("ONERI", answer.message)]
    return [f"ADAY {number} (sorgu)", data_field("SQL", answer.sql),
            data_field("DEGERLER", [asdict(value_filter) for value_filter in answer.value_filters]),
            data_field("SABLON", answer.answer_template),
            data_field("SUTUNLAR", [asdict(column) for column in answer.columns]),
            data_field("VARSAYIMLAR", answer.assumptions)]


def checker_message(question: str, shown: list[Candidate], user_present: bool) -> str:
    """Kontrolcünün göreceği her şey. Sonuç, eşleşen ya da bulunamayan değer, oy sayısı, ajan ve model adı yazılmaz."""
    lines = [question_message(question, user_present)]
    for number, candidate in enumerate(shown, 1):
        lines += _candidate_lines(number, candidate)
    return "\n".join(lines)


def run_checker(question: str, voted: Vote, deps: Deps, user_present: bool,
                can_retry: bool = True) -> tuple[CheckerDecision, Usage]:
    return deps.model.review(checker_prompt(deps.catalog, deps.today),
                             checker_message(question, voted.shown, user_present), can_retry)


def _candidate_at(shown: list[Candidate], number: int | None) -> Candidate | None:
    """Modelin yazdığı aday numarası. Böyle bir aday yoksa None."""
    return shown[number - 1] if number and 1 <= number <= len(shown) else None


def is_usable(decision: CheckerDecision, voted: Vote, can_retry: bool) -> bool:
    """Karar uygulanabilir mi? Şema alanların türünü sağlar, birbirine uymasını sağlamaz."""
    if decision.decision == "pick":
        picked = _candidate_at(voted.shown, decision.pick)
        return picked is not None and picked.answer.type != "clarify"
    if decision.decision == "retry":
        return can_retry and bool(one_line(decision.reason or ""))
    if decision.decision == "ask":
        return bool(one_line(decision.question or ""))
    return decision.refusal_reason is not None


def fallback_decision(voted: Vote) -> CheckerDecision:
    """Kontrolcüden karar gelmezse: en kalabalık sorgu grubu, eşitlikte ilk ajanınki. Belirsizlik cevapta yazılır.

    Karışık istek gören bir ajan varsa mesajın tamamı reddedilir. Ret çoğunluğu varsa ya da hiç sorgu yoksa
    ajanların ret ya da netleştirme cevabı kullanılır.
    """
    wanted = "refuse" if voted.kind == "refuse" else "query"
    groups = ([group for group in voted.groups if representative(group).answer.mixed_request]
              or [group for group in voted.groups if group[0].answer.type == wanted] or voted.groups)
    number = voted.groups.index(max(groups, key=len)) + 1
    return CheckerDecision("pick", pick=number, reason=None, question=None, options=[],
                           assumption=UNKNOWN_ASSUMPTION, refusal_reason=None)


def _decide(question: str, voted: Vote, deps: Deps, user_present: bool, can_retry: bool,
            usages: list[Usage]) -> CheckerDecision:
    try:
        decision, usage = run_checker(question, voted, deps, user_present, can_retry)
    except AccessDenied:
        raise
    except ModelError as error:
        decision, usage = None, error.usage
    if usage:
        usages.append(usage)
    return decision if decision and is_usable(decision, voted, can_retry) else fallback_decision(voted)


# --- Kullanıcıya soru ---

class _User:
    """Bir soru boyunca kullanıcıya en fazla `LIMITS.max_user_questions` kez sorar."""

    def __init__(self, ask_user: AskUser | None):
        self._ask_user = ask_user
        self._left = LIMITS.max_user_questions if ask_user else 0
        self.present = ask_user is not None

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


def _is_wrong_number(reply: str, options: list[str]) -> bool:
    """Kullanıcı listede olmayan bir numara mı yazdı? Seçenek gösterilmediyse sayı olağan bir cevaptır.

    Yalnızca bir ya da iki basamaklı sayı numara sayılır: "2023" listede olmayan bir yıl olabilir.
    """
    is_number = re.fullmatch(r"-?\d{1,2}", reply.rstrip(".) "))
    return bool(options and is_number) and _chosen(reply, options) is None


def _choose_missing_values(candidate: Candidate, question: str, deps: Deps, user: _User) -> None:
    """Bulunamayan değerleri kullanıcıya seçtirir. Seçilen değer doğrudan SQL'e gider, modele gitmez."""
    while candidate.missing and user.can_be_asked():
        name, values = candidate.missing.name, deps.catalog.values[candidate.missing.column]
        if not values:
            return
        options = [one_line(mask_emails(value)) for value in values]
        reply = user.ask(f"{not_found(candidate, question, deps)} Hangisini kullanayım?", options)
        if not reply:
            return
        choice = _chosen(reply, options)
        if choice is None:
            continue
        candidate.matches[name] = [values[choice]]
        candidate.selected.add(name)
        try:
            execute_answer(candidate, deps)
        except QueryError as error:
            candidate.error = str(error)


@dataclass(frozen=True)
class _Step:
    """Kontrolcünün sorusundan sonra ne yapılacağı. Yalnızca bir yol doludur."""
    candidate: Candidate | None = None  # bu adayın sonucu gösterilir
    assumption: str | None = None       # adayla birlikte yazılır
    question: str | None = None         # ajanlar bu soruyla yeniden çalışır
    text: str | None = None             # program bu metinle biter
    kind: str = "clarify"               # `text` ile biten cevabın türü


def _ask(question: str, decision: CheckerDecision, shown: list[Candidate], deps: Deps, user: _User) -> _Step:
    """Kontrolcünün sorusunu sorar. Kullanıcı yoksa beklemez, netleştirme sorusuyla biter."""
    def query_of(option) -> Candidate | None:
        candidate = _candidate_at(shown, option.pick)
        return candidate if candidate and candidate.answer.type == "query" else None

    options = [option for option in decision.options if one_line(option.label)]
    asked, labels = clarification(decision.question, [option.label for option in options],
                                  checker_sources(question, shown, deps))
    reply = ""
    while user.can_be_asked():
        reply = user.ask(asked, labels)
        # Uzunluk sınırı ilk soruya ve cevaba ayrı uygulanır: kodun eklediği metin kullanıcının hatası değildir.
        if len(reply) > LIMITS.question_chars:
            text = f"Cevabınız çok uzun. Lütfen en fazla {LIMITS.question_chars} karakterle yazın."
            return _Step(text=text, kind="invalid_input")
        if not _is_wrong_number(reply, labels):
            break
        reply = ""  # listede olmayan numara seçim değildir: hak varsa yeniden sorulur, yoksa boş cevap sayılır
    if reply:
        choice = _chosen(reply, labels)
        candidate = None if choice is None else query_of(options[choice])
        if candidate:
            return _Step(candidate)
        meaning = reply if choice is None else labels[choice]
        # Sorulan soru da eklenir: "Evet" gibi bir cevap tek başına anlaşılmaz.
        return _Step(question=one_line(f"{question} Netleştirme sorusu: {asked} Cevap: {meaning}"))
    if user.present:  # boş cevap, yanlış numara ya da soru hakkının bitmesi
        for option in options:
            candidate = query_of(option)
            if candidate and candidate.result:
                return _Step(candidate, f'Soru netleştirilmedi, "{one_line(option.label)}" seçeneği kullanıldı.')
    return _Step(text=clarification_text(asked, labels))


# --- Akış ---

def _panel(deps: Deps) -> list[AgentSpec]:
    names = {"single": (SINGLE_AGENT,), "review": (SINGLE_AGENT,), "vote": VOTE_AGENTS}[deps.mode]
    return [AGENTS[name] for name in deps.agents or names]


@dataclass(frozen=True)
class _Round:
    candidates: list[Candidate]
    voted: Vote
    decision: CheckerDecision | None  # kontrolcü gerekmediyse None
    ambiguous: bool  # herhangi bir oylamada bir ajan netleştirme istedi ya da çoğunluk çıkmadı


def _run_round(question: str, deps: Deps, user_present: bool, usages: list[Usage]) -> _Round:
    """Ajanlar, oylama ve gerekiyorsa kontrolcü."""
    candidates = run_panel(_panel(deps), question, deps, user_present)
    retries = LIMITS.checker_retries
    ambiguous = False
    while True:
        usages += [usage for candidate in candidates for usage in candidate.usages]
        voted = vote(candidates)
        # Geri göndermeden sonraki oylama önceki belirsizliği bilmez, bu yüzden burada hatırlanır.
        ambiguous |= voted.kind == "none" or any(candidate.answer.type == "clarify" for candidate in voted.shown)
        if not needs_checker(deps.mode, voted):
            return _Round(candidates, voted, None, ambiguous)
        can_retry = retries > 0 and any(map(_can_fix, candidates))
        decision = _decide(question, voted, deps, user_present, can_retry, usages)
        if decision.decision != "retry":
            return _Round(candidates, voted, decision, ambiguous)
        retries -= 1
        candidates = _run_again(candidates, question, deps, user_present, decision.reason)


def answer_question(question: str, deps: Deps, ask_user: AskUser | None = None) -> Reply:
    """Soruyu cevaplar. `ask_user` yoksa kullanıcıya hiçbir şey sorulmaz."""
    user = _User(ask_user)
    usages: list[Usage] = []
    try:
        question = clean_question(question)
    except InputError as error:
        return Reply("invalid_input", None, None, str(error), usages)
    while True:  # her yeni tur kullanıcıya bir soru harcar, bu yüzden döngü sınırlıdır
        # Soru hakkı bitince modellere "kullanıcı yok" denir. Böylece soru sormak yerine varsayım yazarlar.
        current = _run_round(question, deps, user.can_be_asked(), usages)
        voted, decision, ambiguous = current.voted, current.decision, current.ambiguous
        if not voted.groups:
            errors = dict.fromkeys(candidate.error for candidate in current.candidates)
            text = BLOCKED if list(errors) == [MODEL_REFUSED] else FAILED
            return Reply("failed", None, None, text, usages, "; ".join(errors))
        mixed = _has_mixed_request(voted)
        candidate, assumption = voted.winner, None
        if decision and decision.decision == "refuse":
            return Reply("refuse", None, None, refusal_text(decision.refusal_reason, mixed, ""), usages)
        if decision and decision.decision == "pick":
            candidate, assumption = _candidate_at(voted.shown, decision.pick), decision.assumption
        if decision and decision.decision == "ask":
            step = _ask(question, decision, voted.shown, deps, user)
            if step.text:
                return Reply(step.kind, None, None, step.text, usages)
            if step.question:
                question = step.question
                continue
            candidate, assumption = step.candidate, step.assumption
            ambiguous = assumption is not None  # kullanıcı seçtiyse soru artık belirsiz değildir
        assumption = checked_assumption(assumption, checker_sources(question, voted.shown, deps))
        _choose_missing_values(candidate, question, deps, user)
        return make_reply(question, candidate, deps, usages, assumption, mixed, ambiguous)
