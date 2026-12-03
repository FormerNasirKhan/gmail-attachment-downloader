import os
import tempfile

os.environ["GAD_DATA_DIR"] = tempfile.mkdtemp(prefix="gad-test-")  # before app imports

import pytest  # noqa: E402

from app import database  # noqa: E402
from app.utils import retry  # noqa: E402


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(retry, "sleep", lambda s: None)  # no real backoff delays in tests
    database.init_db(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    yield
    database.engine.dispose()
