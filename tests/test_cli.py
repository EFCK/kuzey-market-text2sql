"""Komut satırı testleri. Bütün dosyalar geçici klasöre yazılır, model sahtedir."""

import importlib
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from conftest import sha256
from fakes import USAGE, FakeModel, agent_answer, decide

import text2sql
from text2sql import cli, config
from text2sql.answer import ColumnFormat
from text2sql.guards import REFUSALS
from text2sql.llm import AccessDenied, ModelError
from text2sql.pipeline import FAILED
from text2sql.values import ValueFilter

ASK_PY = Path(__file__).parent.parent / "ask.py"
TABLES = {
    "customers": [{"customer_id": 1, "full_name": "Deneme Kişi", "email": "deneme@ornek.com", "city": "Ankara"}],
    "orders": [{"order_id": 1, "customer_id": 1, "order_ts": "2025-01-01 09:00:00", "status": "delivered"},
               {"order_id": 2, "customer_id": 1, "order_ts": "2025-12-31 09:00:00", "status": "shipped"}],
}
COUNT = agent_answer(sql="SELECT COUNT(*) AS adet FROM v_orders", answer_template="{adet} sipariş verildi.",
                     columns=[ColumnFormat("adet", "Sipariş sayısı", "adet")])
CLARIFY = agent_answer("clarify", message="Hangi ölçü?", options=["Ciro", "Adet"])
ASK = decide("ask", question="Hangi ölçü?", options=[("Ciro", None), ("Adet", None)])
QUESTION = "Kaç sipariş var?"


def select(expression: str):
    return agent_answer(sql=f"SELECT {expression} AS deger FROM v_orders LIMIT 1")


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Testler geliştiricinin kimlik bilgilerini görmez ve günlüğü proje klasörüne yazmaz."""
    for name in [name for name in os.environ if name.startswith("ANTHROPIC_")]:
        monkeypatch.delenv(name)
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE", "APPDATA"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setattr(cli, "LOG_PATH", tmp_path / "logs" / "usage.jsonl")
    monkeypatch.setattr(cli, "DEFAULT_MODE", "single")  # çoğu test tek cevapla çalışır, düzeni denemez


@pytest.fixture
def db(make_db):
    return make_db(TABLES)


@pytest.fixture
def ask(db):
    """Tek soru çalıştırır, çıkış kodunu döndürür."""
    return lambda *script, question=QUESTION: cli.main(["--db", str(db), "--question", question], FakeModel(script))


@pytest.fixture
def batch(db, tmp_path):
    """Toplu dosyayı yazar ve çalıştırır. Çıkış kodunu ve sonuç dosyasının içeriğini döndürür."""

    def run(items, *script):
        source, out = tmp_path / "questions.json", tmp_path / "results.json"
        source.write_text(items if isinstance(items, str) else json.dumps(items), encoding="utf-8")
        code = cli.main(["--db", str(db), "--batch", str(source), "--out", str(out)], FakeModel(script))
        return code, json.loads(out.read_text(encoding="utf-8")) if out.exists() else None

    return run


@pytest.fixture
def terminal(monkeypatch):
    """Giriş ve çıkış terminalmiş gibi davranır. Verilen cevaplar sırayla yazılır, hata verilirse fırlatılır."""

    def build(*replies, stdin=True, stdout=True):
        waiting, prompts = list(replies), []

        def fake_input(prompt=""):
            prompts.append(prompt)
            reply = waiting.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            return reply

        monkeypatch.setattr(sys.stdin, "isatty", lambda: stdin, raising=False)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: stdout, raising=False)
        monkeypatch.setattr("builtins.input", fake_input)
        return prompts

    return build


def items(count):
    return [{"id": f"Q{number}", "question": QUESTION} for number in range(1, count + 1)]


def log_lines():
    return [json.loads(line) for line in cli.LOG_PATH.read_text(encoding="utf-8").splitlines()]


# --- Tek soru ---

def test_answer_comes_before_sql(ask, capsys):
    assert ask(COUNT) == 0
    out, err = capsys.readouterr()
    assert out.startswith("2 sipariş verildi.")
    assert out.index("2 sipariş verildi.") < out.index("SELECT COUNT(*) AS adet FROM v_orders")
    assert err == ""


def test_refusal_is_an_answer(ask, capsys):
    assert ask(agent_answer("refuse", refusal_reason="override")) == 0
    out = capsys.readouterr().out
    assert REFUSALS["override"] in out
    assert "SQL" not in out


def test_empty_question_gets_an_answer_without_a_model_call(ask, capsys):
    assert ask(question="  ") == 0
    assert "Soru boş" in capsys.readouterr().out


def test_model_failure_has_its_own_exit_code(ask, capsys):
    assert ask(ModelError("API süresinde \x1b[31mcevap vermedi.")) == 1
    out, err = capsys.readouterr()
    assert out.strip() == FAILED
    assert "API süresinde [31mcevap vermedi." in err


def test_unexpected_error_shows_no_traceback_and_no_error_text(ask, capsys):
    assert ask(RuntimeError("gizli-metin")) == 1
    out, err = capsys.readouterr()
    assert out.strip() == FAILED
    assert "RuntimeError" in err
    assert "gizli-metin" not in out + err + cli.LOG_PATH.read_text(encoding="utf-8")
    assert "Traceback" not in err


def test_screen_output_has_no_control_chars(make_db, capsys):
    city = "An\x1b]0;x\x07ka\u202era"
    path = make_db({"customers": [{"customer_id": 1, "full_name": "Deneme Kişi", "city": city}]})
    answer = agent_answer(sql="SELECT\tcity\r\nFROM v_customers WHERE city IN (:deger1)",
                          value_filters=[ValueFilter("deger1", "city", ["an"])])
    assert cli.main(["--db", str(path), "--question", "Şehir?"], FakeModel([answer])) == 0
    out = capsys.readouterr().out
    assert not set(out) & set("\x1b\x07\u202e\t\r")
    assert "SELECT city \nFROM v_customers" in out  # sekme silinirse kelimeler birleşirdi


def test_screen_encoding_without_turkish_letters_does_not_crash(ask, monkeypatch):
    screen = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    monkeypatch.setattr(sys, "stdout", screen)
    assert ask(COUNT) == 0
    screen.flush()
    assert b"2 sipari? verildi." in screen.buffer.getvalue()


def test_today_is_the_date_in_turkey(ask, capsys, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, 21, 30, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(cli, "datetime", Clock)
    assert ask(select(":bugun")) == 0
    assert "2027-01-01" in capsys.readouterr().out


# --- Kullanıcıya soru ---

def test_user_sees_numbered_options(ask, terminal, capsys):
    prompts = terminal("2")
    assert ask(CLARIFY, ASK, COUNT) == 0
    assert "Hangi ölçü?\n1) Ciro\n2) Adet\n" in capsys.readouterr().out
    assert len(prompts) == 1


@pytest.mark.parametrize("reply", ["", EOFError(), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bozuk")])
def test_no_reply_ends_with_the_question(reply, ask, terminal, capsys):
    terminal(reply)
    assert ask(CLARIFY, ASK) == 0
    assert capsys.readouterr().out.count("Hangi ölçü?") == 2  # biri sorulan soru, biri cevap


def test_ctrl_c_stops_without_traceback(ask, terminal, capsys):
    terminal(KeyboardInterrupt())
    assert ask(CLARIFY, ASK) == 130
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("stdin, stdout", [(False, True), (True, False), (False, False)])
def test_no_prompt_without_terminal(stdin, stdout, ask, terminal, capsys):
    prompts = terminal(stdin=stdin, stdout=stdout)
    assert ask(CLARIFY, ASK) == 0
    assert prompts == []
    assert "Hangi ölçü?" in capsys.readouterr().out


def test_closed_stdin_is_not_a_terminal(ask, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", None)
    assert ask(CLARIFY, ASK) == 0
    assert "Hangi ölçü?" in capsys.readouterr().out


def test_batch_never_prompts(batch, terminal):
    prompts = terminal()
    code, results = batch(items(1), CLARIFY, ASK)
    assert (code, prompts) == (0, [])
    assert results[0]["answer"] == "Hangi ölçü?\n1) Ciro\n2) Adet"
    assert results[0]["sql"] is results[0]["rows"] is None


# --- Toplu çalıştırma ---

def test_batch_output_fields(batch, tmp_path, capsys):
    code, results = batch([{"id": "Q1", "question": QUESTION, "level": "kolay"}], COUNT)
    assert code == 0
    assert list(results[0]) == ["id", "question", "sql", "rows", "answer"]
    assert (results[0]["id"], results[0]["question"]) == ("Q1", QUESTION)
    assert results[0]["rows"] == [[2]]
    assert results[0]["answer"] == "2 sipariş verildi."
    assert "SELECT COUNT(*) AS adet FROM v_orders" in results[0]["sql"]
    assert "2 sipariş verildi." in (tmp_path / "results.json").read_text(encoding="utf-8")  # \u kaçışı yok
    out, err = capsys.readouterr()
    assert out == ""
    assert "1/1" in err and "sipariş verildi" not in err and QUESTION not in err


@pytest.mark.parametrize("error", [ModelError("API'ye bağlanılamadı."), RuntimeError("beklenmeyen")])
def test_model_failure_keeps_batch_going(error, batch):
    code, results = batch(items(3), COUNT, error, COUNT)
    assert code == 0
    assert [result["id"] for result in results] == ["Q1", "Q2", "Q3"]
    assert results[1] == {"id": "Q2", "question": QUESTION, "sql": None, "rows": None, "answer": FAILED}
    assert results[2]["rows"] == [[2]]


@pytest.mark.parametrize("mode", ["single", "vote"])
def test_rejected_key_stops_batch(mode, batch, monkeypatch, capsys):
    """Yoksa hatalı bir anahtarla bütün sorular "cevaplayamadım" olur ve program başarılı görünür."""
    monkeypatch.setattr(cli, "DEFAULT_MODE", mode)
    denied = AccessDenied("API isteği kabul etmedi: HTTP 401, authentication_error")
    script = [COUNT, denied, COUNT] if mode == "single" else [denied, denied]
    code, results = batch(items(3), *script)
    assert (code, len(results)) == (2, 1 if mode == "single" else 0)
    assert "HTTP 401" in capsys.readouterr().err
    assert "HTTP 401" in log_lines()[-1]["error"]


def test_rejected_key_in_checker_stops_batch(batch, monkeypatch):
    monkeypatch.setattr(cli, "DEFAULT_MODE", "review")
    assert batch(items(2), COUNT, AccessDenied("HTTP 403")) == (2, [])


def test_batch_shows_the_first_reason(batch, capsys):
    batch(items(3), COUNT, ModelError("API'ye bağlanılamadı."), ModelError("Başka neden"))
    err = capsys.readouterr().err
    assert "2 soru cevaplanamadı" in err and "API'ye bağlanılamadı." in err and "Başka neden" not in err


def test_old_python_gets_a_message(monkeypatch, capsys):
    monkeypatch.setattr(sys, "version_info", (3, 11, 9))
    with pytest.raises(SystemExit) as stop:
        importlib.reload(text2sql)
    assert stop.value.code == 2 and "3.12" in capsys.readouterr().err


def test_bad_items_do_not_stop_batch(batch):
    bad = [{"id": 7, "question": 5}, {"id": 8}, {"id": 9, "question": ""}, "metin", {"question": QUESTION}]
    code, results = batch(bad, COUNT)
    assert code == 0
    assert [(result["id"], result["question"]) for result in results] == [
        (7, 5), (8, None), (9, ""), (None, None), (None, QUESTION)]
    assert all(result["sql"] is result["rows"] is None and result["answer"].startswith("Soru ")
               for result in results[:4])
    assert results[4]["rows"] == [[2]]


def test_empty_batch_writes_empty_list(batch):
    assert batch([]) == (0, [])


def test_question_is_copied_unchanged(batch):
    question = "  Kaç\u200b sipariş\n var? \ud83d "  # sonda tek başına kalmış bir vekil karakter var
    _, results = batch([{"id": {"no": [1, None]}, "question": question}], COUNT)
    assert (results[0]["id"], results[0]["question"]) == ({"no": [1, None]}, question)


def test_batch_file_can_start_with_bom(batch):
    code, results = batch("\ufeff" + json.dumps(items(1)), COUNT)
    assert (code, len(results)) == (0, 1)


@pytest.mark.parametrize("expression, expected", [
    ("9e999", "inf"), ("-9e999", "-inf"), ("CAST('ğ' AS BLOB)", "ğ"), ("x'ff'", "\ufffd"),
    ("CAST('deneme@ornek.com' AS BLOB)", "[gizli e-posta]"), ("NULL", None), ("1.5", 1.5)])
def test_cells_that_json_cannot_hold(expression, expected, batch):
    code, results = batch(items(1), select(expression))
    assert code == 0
    assert results[0]["rows"] == [[expected]]


@pytest.mark.parametrize("text", ["[{", '{"id": 1}', "", '[{"id": NaN, "question": "a"}]', '[{"id": 1e999}]',
                                  "[" * 100_000, '[{"id": ' + "[" * 100_000 + "]" * 100_000 + "}]"])
def test_broken_json_exits_with_message(text, batch, capsys):
    assert batch(text) == (2, None)
    err = capsys.readouterr().err
    assert "--batch" in err and "Traceback" not in err


def test_missing_batch_file_exits_with_message(db, tmp_path, capsys):
    argv = ["--db", str(db), "--batch", str(tmp_path / "yok.json"), "--out", str(tmp_path / "results.json")]
    assert cli.main(argv, FakeModel([])) == 2
    assert "yok.json" in capsys.readouterr().err


# --- Sonuç dosyası ---

def test_file_is_written_after_each_question(db, tmp_path):
    source, out = tmp_path / "questions.json", tmp_path / "results.json"
    source.write_text(json.dumps(items(3)), encoding="utf-8")
    out.write_text("eski sonuç", encoding="utf-8")
    seen = []

    class Watching(FakeModel):
        def write_sql(self, *args):
            seen.append(len(json.loads(out.read_text(encoding="utf-8"))))
            if not self.script:
                raise KeyboardInterrupt
            return super().write_sql(*args)

    argv = ["--db", str(db), "--batch", str(source), "--out", str(out)]
    assert cli.main(argv, Watching([COUNT, COUNT])) == 130
    assert seen == [0, 1, 2]
    assert len(json.loads(out.read_text(encoding="utf-8"))) == 2  # yarıda kesilince biten cevaplar kalır
    assert not list(tmp_path.glob(".ask-*"))


@pytest.mark.parametrize("out", ["same_db", "symlink_to_db", "hardlink_to_db", "same_as_batch", "wal", "journal",
                                 "symlink_to_wal", "log", "folder"])
def test_out_cannot_overwrite_inputs(out, db, tmp_path, capsys):
    source, link = tmp_path / "questions.json", tmp_path / "link.json"
    source.write_text(json.dumps(items(1)), encoding="utf-8")
    wal = tmp_path / f"{db.name}-wal"
    if out == "symlink_to_db":
        link.symlink_to(db)
    elif out == "hardlink_to_db":
        link.hardlink_to(db)
    elif out == "symlink_to_wal":
        link.symlink_to(wal)
    target = {"same_db": db, "same_as_batch": source, "wal": wal, "journal": tmp_path / f"{db.name}-journal",
              "log": cli.LOG_PATH, "folder": tmp_path}.get(out, link)
    before = sha256(db), sha256(source), sorted(tmp_path.iterdir())
    model = FakeModel([COUNT])
    assert cli.main(["--db", str(db), "--batch", str(source), "--out", str(target)], model) == 2
    assert (sha256(db), sha256(source), sorted(tmp_path.iterdir())) == before
    assert model.calls == []
    assert "--out" in capsys.readouterr().err


def test_side_files_belong_to_the_real_database(db, tmp_path):
    """SQLite yan dosyaları sembolik bağlantının değil, asıl dosyanın yanına yazar."""
    folder = tmp_path / "links"
    folder.mkdir()
    link, source = folder / "link.db", tmp_path / "questions.json"
    link.symlink_to(db)
    source.write_text("[]", encoding="utf-8")
    argv = ["--db", str(link), "--batch", str(source), "--out", str(tmp_path / f"{db.name}-wal")]
    assert cli.main(argv, FakeModel([])) == 2


@pytest.mark.parametrize("out", ["yok/results.json", "locked/results.json"])
def test_unwritable_out_stops_before_the_model(out, db, tmp_path, capsys):
    (tmp_path / "locked").mkdir(mode=0o500)
    if out.startswith("locked") and os.access(tmp_path / "locked", os.W_OK):
        pytest.skip("Bu kullanıcı her klasöre yazabiliyor.")
    source = tmp_path / "questions.json"
    source.write_text(json.dumps(items(1)), encoding="utf-8")
    model = FakeModel([COUNT])
    assert cli.main(["--db", str(db), "--batch", str(source), "--out", str(tmp_path / out)], model) == 2
    assert model.calls == []
    assert "yazılamadı" in capsys.readouterr().err


# --- Günlük ---

def test_log_has_no_rows(batch):
    batch([{"id": "Q1", "question": QUESTION}, {"id": 2, "question": QUESTION}], select("'gizli' || 'satır'"),
          ModelError("API süresinde cevap vermedi."))
    first, second = log_lines()
    assert list(first) == ["time", "id", "mode", "seconds", "calls", "input_tokens", "output_tokens", "cost_usd",
                           "models", "error"]
    assert datetime.fromisoformat(first["time"]).utcoffset().total_seconds() == 3 * 3600
    assert first["seconds"] >= 0
    assert [first[key] for key in list(first) if key not in ("time", "seconds")] == [
        "Q1", "single", 1, USAGE.input_tokens, USAGE.output_tokens, USAGE.cost_usd, [USAGE.model], None]
    assert (second["id"], second["calls"], second["error"]) == (2, 0, "API süresinde cevap vermedi.")
    text = cli.LOG_PATH.read_text(encoding="utf-8")
    assert not any(part in text for part in ("gizli", "SELECT", QUESTION, FAILED))


def test_unexpected_agent_error_shows_no_other_answer(db, capsys):
    model = FakeModel({"A4": [COUNT], "A5": [RuntimeError("gizli metin")]})
    assert cli.main(["--db", str(db), "--question", QUESTION, "--mode", "vote"], model) == 1
    out, err = capsys.readouterr()
    assert out == f"{FAILED}\n"
    assert "RuntimeError" in err and not any(part in err for part in ("gizli", "SELECT", "sipariş verildi", "Traceback"))


def test_log_does_not_invent_cost(batch):
    """Beklenmeyen hatada harcanan token bilinmez. Günlük bunu 0 olarak yazmaz."""
    batch(items(1), RuntimeError("beklenmeyen"))
    (line,) = log_lines()
    assert line["calls"] is line["input_tokens"] is line["cost_usd"] is None


def test_unwritable_log_does_not_stop_answers(ask, tmp_path, monkeypatch, capsys):
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "LOG_PATH", tmp_path / "file" / "usage.jsonl")
    assert ask(COUNT) == 0
    out, err = capsys.readouterr()
    assert "2 sipariş verildi." in out
    assert "Günlük" in err


def test_log_cannot_change_the_database(db, tmp_path, monkeypatch, capsys):
    log = tmp_path / "usage.jsonl"
    log.symlink_to(db)
    monkeypatch.setattr(cli, "LOG_PATH", log)
    before = sha256(db)
    assert cli.main(["--db", str(db), "--question", QUESTION], FakeModel([COUNT])) == 2
    assert sha256(db) == before
    assert "usage.jsonl" in capsys.readouterr().err


# --- Seçenekler, veritabanı ve kimlik bilgisi ---

@pytest.mark.parametrize("argv", [
    [], ["--db", "k.db"], ["--question", "a"], ["--db", "k.db", "--question", "a", "--batch", "b.json"],
    ["--db", "k.db", "--batch", "b.json"], ["--db", "k.db", "--question", "a", "--out", "c.json"],
    ["--db", "k.db", "--question", "a", "--mode", "yok"]])
def test_wrong_options_exit_with_message(argv, capsys):
    assert cli.main(argv, FakeModel([])) == 2
    out, err = capsys.readouterr()
    assert out == "" and err and "Traceback" not in err


@pytest.mark.parametrize("mode,script", [
    ("review", [COUNT, decide("pick", pick=1)]), ("vote", {"A4": [COUNT], "A5": [COUNT]})])
def test_every_mode_answers(mode, script, db, capsys):
    assert cli.main(["--db", str(db), "--question", QUESTION, "--mode", mode], FakeModel(script)) == 0
    assert "2 sipariş verildi." in capsys.readouterr().out


def test_without_mode_the_delivered_setup_runs(db, monkeypatch, capsys):
    monkeypatch.setattr(cli, "DEFAULT_MODE", config.DEFAULT_MODE)
    model = FakeModel({"A4": [COUNT], "A5": [COUNT]})
    assert cli.main(["--db", str(db), "--question", QUESTION], model) == 0
    assert sorted(model.callers) == ["A4", "A5"] and "2 sipariş verildi." in capsys.readouterr().out


@pytest.mark.parametrize("name", ["yok.db", "metin.db"])
def test_unreadable_database_exits_with_message(name, tmp_path, capsys):
    (tmp_path / "metin.db").write_text("Bu bir veritabanı değil. " * 100, encoding="utf-8")
    assert cli.main(["--db", str(tmp_path / name), "--question", QUESTION], FakeModel([])) == 2
    assert "Veritabanı" in capsys.readouterr().err
    assert not (tmp_path / "yok.db").exists()


def test_binary_city_exits_with_message(make_db, capsys):
    path = make_db({"customers": [{"city": b"\xff"}]})
    assert cli.main(["--db", str(path), "--question", QUESTION], FakeModel([])) == 2
    assert "Veritabanı okunamadı" in capsys.readouterr().err


def test_missing_credentials_exit_before_any_work(tmp_path, capsys):
    # Veritabanı da yok: önce kimlik bilgisine bakıldığı böyle görülür.
    assert cli.main(["--db", str(tmp_path / "yok.db"), "--question", QUESTION]) == 2
    err = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY" in err and "Veritabanı" not in err


@pytest.mark.parametrize("env", [
    {"ANTHROPIC_API_KEY": "sahte"}, {"ANTHROPIC_AUTH_TOKEN": "sahte"},
    {"ANTHROPIC_CUSTOM_HEADERS": "X-Api-Key: sahte"},
    {"ANTHROPIC_FEDERATION_RULE_ID": "sahte", "ANTHROPIC_ORGANIZATION_ID": "sahte", "ANTHROPIC_IDENTITY_TOKEN": "sahte"}])
def test_credentials_that_the_sdk_supports_are_accepted(env, db, monkeypatch, capsys):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(cli, "AnthropicModel", lambda: FakeModel([COUNT]))  # istek gönderilmez
    assert cli.main(["--db", str(db), "--question", QUESTION]) == 0
    assert "2 sipariş verildi." in capsys.readouterr().out


def test_broken_credentials_exit_with_message(db, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_PROFILE", "gizli-ad")
    assert cli.main(["--db", str(db), "--question", QUESTION]) == 2
    err = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY" in err and "gizli-ad" not in err


def test_ask_py_passes_the_exit_code(tmp_path):
    done = subprocess.run([sys.executable, str(ASK_PY), "--db", str(tmp_path / "yok.db"), "--question", QUESTION],
                          capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)
    assert done.returncode == 2
    assert "ANTHROPIC_API_KEY" in done.stderr
    assert done.stdout == ""
