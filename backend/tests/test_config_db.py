"""The database address is built safely from its separate parts."""

from saarthi.config import Settings


def test_database_url_built_from_rds_parts_and_escaped():
    s = Settings(db_host="db.internal", db_user="saarthi", db_password="p@ss:w/rd#1", _env_file=None)
    assert s.database_url == "postgresql+asyncpg://saarthi:p%40ss%3Aw%2Frd%231@db.internal:5432/saarthi?ssl=require"


def test_database_url_untouched_without_parts():
    assert Settings(_env_file=None).database_url.startswith("sqlite+aiosqlite")
