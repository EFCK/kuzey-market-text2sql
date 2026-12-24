"""Projenin ayarları. Sınırlar yalnızca burada değişir."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    question_chars: int = 1000      # sorunun en fazla uzunluğu
    timeout_s: float = 5.0          # bir sorgunun en fazla süresi
    max_rows: int = 1000            # bir sorgudan alınan en fazla satır
    sqlite_length: int = 1_000_000  # SQLite'ın üretebileceği en uzun metin (bayt)
    fixes: int = 2                  # bir ajanın SQL düzeltme hakkı
    checker_retries: int = 1        # kontrolcünün geri gönderme hakkı
    template_chars: int = 300       # cevap şablonunun en fazla uzunluğu
    shown_rows: int = 20            # cevap metninde gösterilen en fazla satır
    max_user_questions: int = 2     # kullanıcıya en fazla kaç kez soru sorulur


LIMITS = Limits()

OPUS = "claude-opus-5-6"
SONNET = "claude-sonnet-5-6"
CHECKER_MODEL = OPUS


@dataclass(frozen=True)
class AgentSpec:
    id: str
    model: str
    method: str  # direct, divide ya da plan (context.METHODS)


AGENTS: dict[str, AgentSpec] = {spec.id: spec for spec in (
    AgentSpec("A1", OPUS, "direct"),
    AgentSpec("A2", OPUS, "divide"),
    AgentSpec("A3", OPUS, "plan"),
    AgentSpec("A4", SONNET, "direct"),
    AgentSpec("A5", SONNET, "divide"),
    AgentSpec("A6", SONNET, "plan"),
)}
