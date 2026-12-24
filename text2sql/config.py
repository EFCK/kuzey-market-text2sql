"""Projenin ayarları. Sınırlar yalnızca burada değişir."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    question_chars: int = 1000      # sorunun en fazla uzunluğu
    timeout_s: float = 5.0          # bir sorgunun en fazla süresi
    max_rows: int = 1000            # bir sorgudan alınan en fazla satır
    result_chars: int = 10_000_000  # bir sonucun toplam uzunluğu, yaklaşık 10 MB
    sqlite_length: int = 100_000    # SQLite'ın üretebileceği en uzun metin (bayt)
    like_length: int = 200          # LIKE ile aranan en uzun kalıp (bayt)
    check_steps: int = 100          # süre, kaç SQLite adımında bir denetlenir
    fixes: int = 2                  # bir ajanın SQL düzeltme hakkı
    checker_retries: int = 1        # kontrolcünün geri gönderme hakkı
    search_roots: int = 5           # bir değer filtresinin en fazla arama kökü
    template_chars: int = 300       # cevap şablonunun en fazla uzunluğu
    shown_rows: int = 20            # cevap metninde gösterilen en fazla satır
    max_user_questions: int = 2     # kullanıcıya en fazla kaç kez soru sorulur


LIMITS = Limits()

OPUS = "claude-opus-5-6"
SONNET = "claude-sonnet-5-6"
CHECKER_MODEL = OPUS

EFFORT = "medium"      # modelin ne kadar düşüneceği, bütün çağrılarda aynıdır
MAX_TOKENS = 16_000    # bir cevabın en fazla token sayısı, düşünme dahil
API_TIMEOUT_S = 120    # bir API denemesinin en fazla süresi
API_RETRIES = 2        # geçici API hatasında SDK'nın yeniden deneme sayısı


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

DEFAULT_MODE = "vote"    # seçenek verilmezse çalışan düzen
SINGLE_AGENT = "A1"      # tek ajanlı düzenlerde çalışan ajan
VOTE_AGENTS = ("A4", "A5", "A6")  # oylamaya katılan ajanlar, sıra eşitliği bozar
