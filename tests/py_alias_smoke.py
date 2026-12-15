"""A `py` snippet is served under the name its concept was read through (#24).

Run: uv run python tests/py_alias_smoke.py

corr-vars takes the function out of a served snippet by the name it requested the variable
under, so a concept reached through an alias must serve `def <alias>(...)`, not the name the
snippet was authored under. The rename is a property of the response only:

1. reached through the alias, the served `py` defines the alias, and a self-reference follows;
2. reached through the primary name (or by id, which presents the primary), it is unchanged;
3. the same holds on every read that serves `py`: `?v=`, `?date=`, `?draft=`;
4. the stored row is untouched — its text, and so its version, are what was published;
5. the rewrite itself keeps every other byte (comments, spacing) and refuses whatever it
   cannot do safely: unparsable code, a helper function, a name the snippet also binds.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

db_path = os.path.join(tempfile.mkdtemp(), "pyalias.db")
os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-bytes-long!!"
os.environ["APP_SHARED_SECRET"] = ""
os.environ["BOOTSTRAP_ADMIN_USERNAME"] = "admin"
os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = "admin"
os.environ.setdefault("SCHEMA_DIR", "reference/schema")
os.environ["IMPORT_REFERENCE_ON_FIRST_RUN"] = "false"
os.environ["FILE_DIR"] = tempfile.mkdtemp()

import warnings  # noqa: E402

warnings.filterwarnings("ignore")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from api.db import SessionLocal  # noqa: E402
from api.main import app  # noqa: E402
from api.models import Config  # noqa: E402
from api.pyname import rename_function  # noqa: E402

ND = {"type": "native_dynamic", "table_name": "d", "where_clause": "x = 1"}

# Comments, odd spacing and a non-ASCII byte before the name on a line, so a rewrite that
# re-renders the code, or counts characters where `ast` counts bytes, shows up as a diff.
CODE = (
    "# foo: the original  name\n"
    "import math\n"
    "\n"
    "\n"
    "def _helper(x):  # not foo\n"
    "    return x\n"
    "\n"
    "\n"
    "def   foo(var, cohort):\n"
    '    """Calls foo again."""\n'
    "    s = 'µ'; f = foo  # self-reference\n"
    "    return _helper(var.foo)\n"
)
AS_BAR = (
    "# foo: the original  name\n"
    "import math\n"
    "\n"
    "\n"
    "def _helper(x):  # not foo\n"
    "    return x\n"
    "\n"
    "\n"
    "def   bar(var, cohort):\n"
    '    """Calls foo again."""\n'
    "    s = 'µ'; f = bar  # self-reference\n"
    "    return _helper(var.foo)\n"
)

# --- (5) the rewrite, on its own ---------------------------------------------------------------
assert rename_function(CODE, "bar", ["foo", "bar"]) == AS_BAR
assert rename_function(CODE, "foo", ["foo", "bar"]) == CODE  # already the requested name
assert rename_function(CODE, "bar", ["bar"]) == CODE  # `foo` is no name of this concept
# A helper is never a candidate just because it matches: only the eligible def is renamed.
assert rename_function(CODE, "baz", ["foo", "baz"]) == AS_BAR.replace("bar", "baz")
crlf = CODE.replace("\n", "\r\n")
assert rename_function(crlf, "bar", ["foo"]) == AS_BAR.replace("\n", "\r\n")
assert rename_function("def foo(:\n", "bar", ["foo"]) == "def foo(:\n"  # does not parse
assert rename_function(None, "bar", ["foo"]) is None
assert rename_function("", "bar", ["foo"]) == ""
assert rename_function(CODE, "R03AC04.x", ["foo"]) == CODE  # not an identifier
assert rename_function(CODE, "class", ["foo"]) == CODE  # a keyword
# The new name is already used in the snippet: renaming would rebind it.
clash = "def foo(var, cohort):\n    bar = 1\n    return bar\n"
assert rename_function(clash, "bar", ["foo"]) == clash
# The old name is also bound some other way: which `foo` a reference means is not ours to guess.
shadow = "def foo(var, cohort):\n    return var\n\nfoo = foo\n"
assert rename_function(shadow, "bar", ["foo"]) == shadow
# Two eligible functions: no way to tell which one is meant.
two = "def foo(v, c):\n    pass\n\ndef baz(v, c):\n    pass\n"
assert rename_function(two, "bar", ["foo", "baz"]) == two
# Nested defs are not top-level and are not renamed.
nested = "def outer(v, c):\n    def foo():\n        pass\n"
assert rename_function(nested, "bar", ["foo"]) == nested
# An async def and a decorated def are found by their `def` keyword, not by the decorator.
assert rename_function("@d\nasync  def foo(v, c):\n    pass\n", "bar", ["foo"]) == (
    "@d\nasync  def bar(v, c):\n    pass\n"
)

with TestClient(app) as c:
    tok = c.post("/auth/login", json={"username": "admin", "password": "admin"}).json()
    c.headers["authorization"] = f"Bearer {tok['access_token']}"
    _raw_get = c.get
    c.get = lambda url, **kw: _raw_get(f"{url}{'&' if '?' in url else '?'}project=internal", **kw)

    def served(url: str) -> str:
        r = c.get(url)
        assert r.status_code == 200, r.text
        body = r.json()
        return (body[0] if isinstance(body, list) else body)["sources"]["cub_hdp"]["py"]

    assert c.post("/concepts", json={"name": "foo"}).status_code == 201
    draft = c.post(
        "/concept/corr_v1/foo/drafts",
        json={"source": "cub_hdp", "empty": True, "type": "native_dynamic", "json": ND,
              "py": CODE},
    ).json()
    pub = c.post(f"/concept/corr_v1/foo/drafts/{draft['id']}/publish", json={})
    assert pub.status_code == 200, pub.text

    concept_id = c.get("/concept/corr_v1/foo").json()[0]["id"]
    r = c.post(
        f"/concept/id/{concept_id}/pointers",
        json={"identifier": "bar", "relationship": "alias"},
    )
    assert r.status_code == 201, r.text

    # --- (1) through the alias the function is the alias ----------------------------------------
    assert served("/concept/corr_v1/bar") == AS_BAR

    # --- (2) through the primary name, and by id, it is what was stored -------------------------
    assert served("/concept/corr_v1/foo") == CODE
    assert served(f"/concept/id/{concept_id}") == CODE

    # --- (3) every selector that serves `py` does the same --------------------------------------
    assert served("/concept/corr_v1/bar?v=1") == AS_BAR
    assert served("/concept/corr_v1/foo?v=1") == CODE
    assert served("/concept/corr_v1/bar?date=2999-01-01T00:00:00") == AS_BAR
    open_draft = c.post(
        "/concept/corr_v1/foo/drafts",
        json={"source": "cub_hdp", "py": CODE + "# revised\n"},
    )
    assert open_draft.status_code == 201, open_draft.text
    did = open_draft.json()["id"]
    assert served(f"/concept/corr_v1/bar?draft={did}") == AS_BAR + "# revised\n"
    assert served(f"/concept/corr_v1/foo?draft={did}") == CODE + "# revised\n"
    # The draft routes are the editor's: they show what is stored, so saving never rewrites it.
    drafts = c.get("/concept/corr_v1/bar/drafts")
    assert drafts.status_code == 200, drafts.text
    assert [d["py"] for d in drafts.json()] == [CODE + "# revised\n"], drafts.text

    # --- (4) the stored rows were never touched -------------------------------------------------
    with SessionLocal() as db:
        rows = db.scalars(select(Config).where(Config.concept_id == concept_id)).all()
        assert sorted(r.python_code for r in rows) == [CODE, CODE + "# revised\n"], rows
        assert [r.version_no for r in rows if r.status == "published"] == [1], rows
    history = c.get("/concept/corr_v1/bar/history").json()
    assert [h["version"] for h in history] == [1], history

print("py alias smoke: OK")
