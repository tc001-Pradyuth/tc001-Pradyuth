import pytest

from fulfilment import create_app
from fulfilment.db import get_db


@pytest.fixture()
def app(tmp_path):
    database_path = tmp_path / "test.db"
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(database_path),
        }
    )
    yield app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def db_value(app):
    """Helper fixture to read a single scalar value from the test database."""

    def read_value(sql, parameters=()):
        with app.app_context():
            row = get_db().execute(sql, parameters).fetchone()
            return row[0] if row is not None else None

    return read_value
