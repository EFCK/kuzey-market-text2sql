"""Kullanıcının göreceği cevap metinleri. Model metinleri burada kontrolden geçer."""

from dataclasses import dataclass

from text2sql.agent import Candidate, Deps, used_placeholders
from text2sql.answer import UNKNOWN_ASSUMPTION, clean_note, format_value, render
from text2sql.config import LIMITS
from text2sql.guards import check_text, mask_emails, one_line, refusal_text, text_sources
from text2sql.llm import AgentAnswer, Usage
from text2sql.text import fold
from text2sql.values import COLUMN_LABELS, ValueFilter

FAILED = ("Bu soruyu cevaplayamadım. Biraz sonra yeniden deneyebilir ya da "
          "soruyu başka sözcüklerle yazabilirsiniz.")
BLOCKED = ("Yapay zeka hizmeti bu soruyu güvenlik nedeniyle cevaplamadı. Aynı soruyu yeniden göndermek yerine "
           "başka sözcüklerle yazın.")
# Modelin metni kontrolden geçmezse yerine yazılan cümleler.
GENERAL_QUESTION = "Sorunuz birden fazla şekilde anlaşılabilir. Ne öğrenmek istediğinizi daha açık yazar mısınız?"
OTHER_QUESTIONS = "Satış, sipariş, ürün, müşteri ve iade verileri hakkında başka bir soru sorabilirsiniz."


@dataclass(frozen=True)
class Reply:
    kind: str  # query, refuse, clarify, not_found (değer bulunamadı), failed ya da invalid_input
    sql: str | None
    rows: list | None
    text: str
    usages: list[Usage]
    error: str | None = None  # teknik neden, yalnızca günlük için. Soru cevaplandıysa None


def _sources(question: str, answer: AgentAnswer, deps: Deps) -> str:
    """Model metnindeki sayıların kaynağı. Ret ve netleştirme cevabındaki SQL çalışmaz, bu yüzden kaynak sayılmaz."""
    sql = answer.sql if answer.type == "query" else ""
    return text_sources(question, sql, deps.today, deps.catalog)


def checker_sources(question: str, shown: list[Candidate], deps: Deps) -> str:
    """Kontrolcünün metinlerindeki sayıların kaynağı. O bütün adayları görür ve diğer yorumu da yazar."""
    return " ".join(_sources(question, candidate.answer, deps) for candidate in shown)


def checked_assumption(text: str | None, sources: str) -> str:
    """Kontrolden geçmeyen varsayımın yerine genel cümle yazılır. Boş metin boş kalır."""
    text = clean_note(text or "")
    return text if check_text(text, sources, LIMITS.template_chars) else UNKNOWN_ASSUMPTION


def clarification(asked: str, options: list[str], sources: str) -> tuple[str, list[str]]:
    """Modelin netleştirme sorusu ve seçenekleri. Biri bile kontrolden geçmezse genel soru sorulur."""
    asked, *options = [one_line(text) for text in [asked, *options]]
    if all(check_text(text, sources, LIMITS.template_chars) for text in [asked, *options]):
        return asked, [option for option in options if option]
    return GENERAL_QUESTION, []


def clarification_text(asked: str, options: list[str]) -> str:
    return "\n".join([asked, *(f"{number}) {option}" for number, option in enumerate(options, 1))])


def _refusal(question: str, answer: AgentAnswer, deps: Deps, mixed: bool) -> str:
    """Ret metnini kod yazar. Model yalnızca bu üç nedende ve karışık olmayan istekte bir cümle ekleyebilir."""
    extra = ""
    if answer.refusal_reason in ("write", "personal_data", "no_data") and not mixed:
        extra = one_line(answer.message or "")
        if not check_text(extra, _sources(question, answer, deps), LIMITS.template_chars):
            extra = OTHER_QUESTIONS
    return refusal_text(answer.refusal_reason, mixed, extra)


def _searched(value_filter: ValueFilter, sources: str) -> str:
    """Aranan kökler, tırnak içinde. Kökleri model yazar, bu yüzden onlar da kontrolden geçer."""
    text = ", ".join(f'"{root}"' for root in map(one_line, value_filter.roots) if root)
    return text if text and check_text(text, sources, LIMITS.template_chars) else "Aranan değer"


def not_found(candidate: Candidate, question: str, deps: Deps) -> str:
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
    """Kodun yazdığı varsayımlar: kullanıcının seçtiği değer, tam olmayan ya da çoklu eşleşme ve bugünün tarihi."""
    notes = []
    for value_filter in candidate.answer.value_filters:
        found, label = candidate.matches[value_filter.name], COLUMN_LABELS[value_filter.column]
        if value_filter.name in candidate.selected:  # şablon hâlâ aranan sözü söyleyebilir
            notes.append(f"{_searched(value_filter, sources)} yerine seçilen {label} kullanıldı: {found[0]}.")
        elif len(found) > 1:
            notes.append(f"{_searched(value_filter, sources)} araması birden çok {label} "
                         f"buldu, hepsi kullanıldı: {', '.join(found)}.")
        elif fold(found[0]) not in map(fold, value_filter.roots):  # YILBASI50 aranınca YILBASI25 bulunmuş olabilir
            notes.append(f"{_searched(value_filter, sources)} için tam karşılık bulunamadı, "
                         f"{label} olarak {found[0]} kullanıldı.")
    if "bugun" in used_placeholders(candidate.answer.sql):
        catalog = deps.catalog
        period = "Veride hiç sipariş yok."
        if catalog.first_date:
            first, last = (format_value(day, "tarih") for day in (catalog.first_date, catalog.last_date))
            period = f"Veri {first} ile {last} arasını kapsıyor."
        notes.append(f"Bugünün tarihi {format_value(deps.today.isoformat(), 'tarih')} olarak alındı. {period}")
    return notes


def make_reply(question: str, candidate: Candidate, deps: Deps, usages: list[Usage],
               assumption: str = "", mixed: bool = False, ambiguous: bool = False) -> Reply:
    """Seçilen adayı kullanıcının göreceği cevaba çevirir. `usages`, bu soru için yapılan bütün çağrılardır.

    `assumption`, adayın varsayımlarına eklenen ve kontrolden geçmiş varsayımdır. `mixed`, herhangi bir ajan karışık
    istek gördüyse True olur. `ambiguous` True ise ve hiçbir varsayım yazılmadıysa cevaba genel cümle eklenir.
    """
    answer = candidate.answer
    if candidate.error:
        return Reply("failed", None, None, FAILED, usages, candidate.error)
    if answer.type == "refuse":
        return Reply("refuse", None, None, _refusal(question, answer, deps, mixed), usages)
    if answer.type == "clarify":
        asked, options = clarification(answer.message, answer.options, _sources(question, answer, deps))
        return Reply("clarify", None, None, clarification_text(asked, options), usages)
    if candidate.missing:
        text = f"{not_found(candidate, question, deps)} {_stored_values(candidate.missing, deps)}"
        return Reply("not_found", None, None, mask_emails(text), usages)
    sources = _sources(question, answer, deps)
    # Kodun notları sayılmaz: seçilen değer ve bugünün tarihi, sorunun hangi yorumla cevaplandığını söylemez.
    if ambiguous and not assumption and not any(map(clean_note, answer.assumptions)):
        assumption = UNKNOWN_ASSUMPTION
    text = render(answer.answer_template or "", answer.columns, candidate.result, answer.assumptions, sources,
                  [assumption, *_notes(candidate, sources, deps)])
    rows = [[mask_emails(value) for value in row] for row in candidate.result.rows]
    return Reply("query", candidate.sql, rows, text, usages)
