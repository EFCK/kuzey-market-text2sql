"""Ortak test araçları. Testler asıl veritabanını yalnızca okur, yazma denemeleri kopyada yapılır."""

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

DEV_DB = Path(__file__).parent.parent / "CaseStudy" / "ecommerce_dev.db"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="session")
def dev_db() -> Path:
    return DEV_DB


@pytest.fixture
def db_copy(tmp_path) -> Path:
    return Path(shutil.copy(DEV_DB, tmp_path / "k.db"))


@pytest.fixture
def make_db(tmp_path):
    """Aynı şemada küçük bir veritabanı kurar. Yazılmayan zorunlu sütunlar boş değer alır."""

    def build(tables: dict[str, list[dict]]) -> Path:
        path = tmp_path / "small.db"
        path.unlink(missing_ok=True)
        with sqlite3.connect(DEV_DB) as dev:
            schema = [sql for (sql,) in dev.execute("SELECT sql FROM sqlite_master WHERE type = 'table'")]
        conn = sqlite3.connect(path)
        for statement in schema:
            conn.execute(statement)
        for table, rows in tables.items():
            info = conn.execute(f"PRAGMA table_info({table})").fetchall()
            required = {name: 0 if kind != "TEXT" else "" for _, name, kind, notnull, default, pk in info
                        if notnull and default is None and not pk}
            for row in rows:
                full = required | row
                marks = ", ".join("?" * len(full))
                conn.execute(f"INSERT INTO {table} ({', '.join(full)}) VALUES ({marks})", list(full.values()))
        conn.commit()
        conn.close()
        return path

    return build


@pytest.fixture(scope="session")
def dev_catalog():
    from text2sql.values import Catalog
    return Catalog.load(DEV_DB)


@pytest.fixture
def make_catalog(make_db):
    from text2sql.values import Catalog
    return lambda tables: Catalog.load(make_db(tables))
