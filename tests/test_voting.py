"""Sonuç karşılaştırması ve oylama. Model ve veritabanı kullanılmaz."""

import itertools
import random
import time

import pytest
from fakes import agent_answer

from text2sql.config import LIMITS
from text2sql.agent import Candidate
from text2sql.database import QueryResult
from text2sql.pipeline import fallback_decision, needs_more_agents
from text2sql.values import ValueFilter
from text2sql.voting import representative, same_result, vote


def result(rows, truncated=False, columns=None):
    return QueryResult(columns or [f"s{n}" for n in range(len(rows[0]) if rows else 1)], rows, truncated)


def found(agent_id, value, *assumptions):
    """Sorgusu tek değer döndüren aday."""
    return Candidate(agent_id, agent_answer(sql="SELECT 1", assumptions=list(assumptions)), result=result([[value]]))


def missing(agent_id, column):
    return Candidate(agent_id, agent_answer(sql="SELECT 1"), missing=ValueFilter("deger1", column, ["yok"]))


def refused(agent_id, reason="write", mixed=False):
    return Candidate(agent_id, agent_answer("refuse", refusal_reason=reason, mixed_request=mixed))


def clarify(agent_id):
    return Candidate(agent_id, agent_answer("clarify", message="Hangi ölçü?"))


def invalid(agent_id):
    return Candidate(agent_id, error="Cevap okunamadı.")


def ids(groups):
    return [[candidate.agent_id for candidate in group] for group in groups]


# --- same_result ---

def test_same_result_ignores_order_and_names():
    first = result([["Bahçe", 2, 10.0], ["Oyuncak", 3, 20.5]], columns=["ad", "adet", "ciro"])
    second = result([[20.5, "Oyuncak", 3], [10, "Bahçe", 2.0]], columns=["x", "y", "z"])
    assert same_result(first, second) and same_result(second, first)


@pytest.mark.parametrize("a,b,same", [
    (100.00, 100.01, True), (0.3, 0.31, True), (612534.41, 612534.42, True), (5, 5.004, True),
    (100.00, 100.02, False), (100.00, 100.015, False), (1, 2, False), (-1, 1, False),
    (float("inf"), float("inf"), True), (float("inf"), 1.0, False),
    ("1", 1, False), ("a", "A", False), (None, 0, False), (None, "", False), (None, None, True), (b"a", "a", False),
])
def test_values_are_compared_with_tolerance(a, b, same):
    assert same_result(result([[a]]), result([[b]])) is same
    assert same_result(result([["x", b]]), result([[a, "x"]])) is same


@pytest.mark.parametrize("a,b,same", [
    ([], [], True),
    ([[1]], [], False),
    ([[1], [1], [2]], [[1], [2], [2]], False),
    ([[1], [1], [2]], [[2], [1], [1]], True),
    ([[1, 2]], [[1]], False),
    ([["a", 1], ["b", 2]], [["a", 2], ["b", 1]], False),       # sütunlar tek tek aynı, satırlar değil
    ([[1, 2], [2, 1]], [[1, 1], [2, 2]], False),
    ([[1, 1, 2]], [[1, 2, 2]], False),
    ([[1.004, "x"], [1.0, "y"]], [[1.0, "x"], [1.004, "y"]], True),  # tolerans içindeki fark sırayı değiştirir
])
def test_rows_are_a_multiset(a, b, same):
    assert same_result(result(a), result(b)) is same
    assert same_result(result(b), result(a)) is same


def test_truncated_result_equals_only_truncated():
    rows = [[1], [2]]
    assert same_result(result(rows, truncated=True), result(rows[::-1], truncated=True))
    assert not same_result(result(rows, truncated=True), result(rows))
    assert not same_result(result(rows, truncated=True), result([[1], [3]], truncated=True))


def shuffled(rows, seed=1):
    """Satırların ve sütunların sırası değişmiş hali."""
    rng = random.Random(seed)
    order = rng.sample(range(len(rows[0])), len(rows[0]))
    return rng.sample([[row[position] for position in order] for row in rows], len(rows))


def wide_rows():
    rng = random.Random(7)
    return [[rng.randint(0, 1) for _ in range(12)] for _ in range(LIMITS.max_rows)]


def one_hot(size):
    return [[int(row == column) for column in range(size)] for row in range(size)]


BROKEN_WIDE = [[1 - cell if number == 0 and position < 2 else cell for position, cell in enumerate(row)]
               for number, row in enumerate(wide_rows())]
TWICE = [row[:-1] + [row[-2]] for row in one_hot(14)]  # son iki sütun aynı, tek tek bakınca hepsi eşleşir


@pytest.mark.parametrize("a,b,same", [
    ([[number, f"Ad {number % 7}", number * 1.5] for number in range(LIMITS.max_rows)], None, True),
    ([["Aynı", 1.0, 5]] * LIMITS.max_rows, None, True),
    ([[0] * 40] * LIMITS.max_rows, None, True),
    (wide_rows(), None, True),
    (wide_rows(), BROKEN_WIDE, False),
    (one_hot(14), None, True),
    (one_hot(14), TWICE, False),
])
def test_large_results_are_compared_quickly(a, b, same):
    started = time.monotonic()
    assert same_result(result(a), result(shuffled(b or a))) is same
    assert time.monotonic() - started < 2


# --- vote ---

def test_majority_first_agent_wins():
    voted = vote([found("A1", 5), found("A2", 7), found("A6", 7)])
    assert (voted.kind, voted.winner.agent_id, ids(voted.groups)) == ("query", "A2", [["A1"], ["A2", "A6"]])


def test_winner_states_assumption():
    voted = vote([found("A1", 7), found("A2", 7.0, "Adede göre."), found("A6", 7, "Ciroya göre.")])
    assert (voted.kind, voted.winner.agent_id) == ("query", "A2")


def test_blank_assumption_is_not_an_assumption():
    assert representative([found("A1", 7), found("A2", 7, " ", "-", "Yok")]).agent_id == "A1"


def test_missing_value_majority():
    voted = vote([missing("A1", "city"), found("A2", 0), missing("A6", "city")])
    assert (voted.kind, voted.winner.agent_id) == ("missing", "A1")
    assert vote([missing("A1", "city"), missing("A2", "reason"), found("A6", 0)]).kind == "none"


@pytest.mark.parametrize("candidates", [
    [found("A1", 1), found("A2", 2), found("A6", 3)],
    [found("A1", 1), found("A2", 1), found("A3", 2), found("A4", 2), found("A5", 3)],
    [found("A1", 1), clarify("A2"), refused("A6")],
    [found("A1", 1), found("A2", 2)],
])
def test_no_majority(candidates):
    voted = vote(candidates)
    assert (voted.kind, voted.winner) == ("none", None)
    assert [group[0].agent_id for group in voted.groups] == sorted(group[0].agent_id for group in voted.groups)


def test_invalid_candidates_do_not_vote():
    voted = vote([invalid("A1"), found("A2", 1), found("A6", 1)])
    assert (voted.kind, voted.winner.agent_id, ids(voted.groups)) == ("query", "A2", [["A2", "A6"]])
    assert vote([invalid("A1"), found("A2", 1), found("A6", 2)]).kind == "none"
    assert vote([invalid("A1"), invalid("A2"), found("A6", 1)]).kind == "query"
    nobody = vote([invalid("A1"), invalid("A2")])
    assert (nobody.kind, nobody.winner, nobody.groups) == ("none", None, [])


@pytest.mark.parametrize("reasons,winner", [
    (["write", "personal_data", "personal_data"], "A2"), (["override", "write", "no_data"], "A1")])
def test_refusal_uses_the_most_common_reason(reasons, winner):
    voted = vote([refused(name, reason) for name, reason in zip(["A1", "A2", "A6"], reasons)])
    assert (voted.kind, voted.winner.agent_id) == ("refuse", winner)


def test_mixed_request_is_not_lost_in_its_group():
    assert vote([refused("A1"), refused("A2", mixed=True)]).winner.agent_id == "A2"
    noted = Candidate("A1", agent_answer("refuse", refusal_reason="write", assumptions=["Silme isteği."]))
    assert vote([noted, refused("A2", mixed=True)]).winner.agent_id == "A2"


def test_clarify_majority():
    voted = vote([found("A1", 1), clarify("A2"), clarify("A6")])
    assert (voted.kind, voted.winner.agent_id) == ("clarify", "A2")


@pytest.mark.parametrize("candidates,pick", [
    ([found("A1", 1), refused("A2"), refused("A3"), refused("A4", "override", mixed=True)], 3),
    ([found("A1", 1), refused("A2"), refused("A6")], 2),
    ([clarify("A1"), clarify("A2"), found("A6", 1)], 2),
])
def test_fallback_order(candidates, pick):
    """Kontrolcü yoksa: önce karışık istek, sonra ret çoğunluğu, sonra sorgu."""
    assert fallback_decision(vote(candidates)).pick == pick


# --- Erken durdurma ---

VOTES = [lambda name: found(name, 1), lambda name: found(name, 2), lambda name: missing(name, "city"), clarify,
         refused, lambda name: refused(name, "no_data"), invalid]


def outcome(voted):
    winner = voted.winner
    return voted.kind, winner and (winner.answer.refusal_reason, winner.missing, winner.result)


@pytest.mark.parametrize("panel", [3, 5])
def test_early_stop_equals_full_vote(panel):
    """Cevap türü ve sonuç aynıdır. Çalışmayan ajanın yazacağı varsayım ve karışık istek işareti ise görülmez."""
    stopped = 0
    for pattern in itertools.product(VOTES, repeat=panel):
        candidates = [make(f"A{number}") for number, make in enumerate(pattern, 1)]
        first = candidates[:panel // 2 + 1]
        if not needs_more_agents(first, panel):
            stopped += 1
            assert outcome(vote(first)) == outcome(vote(candidates))
    assert stopped == 6 * len(VOTES) ** (panel // 2)  # ilk ajanların aynı geçerli oyu verdiği bütün desenler


def test_no_more_agents_after_the_whole_panel():
    assert not needs_more_agents([found("A1", 1), found("A2", 2), found("A6", 3)], 3)
    assert not needs_more_agents([invalid("A1")], 1)
