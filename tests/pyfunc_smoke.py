"""A draft's `py` must define the function corr_vars will call. Run: uv run python tests/pyfunc_smoke.py

corr_vars runs the snippet, takes the function out by the name the variable was requested
under and calls it as `func(var=…, cohort=…)`. The editor no longer locks the `def` line, so
the API is what keeps a saved snippet callable (#26):

1. the check itself (`api/pyfunc.py`): parses, a top-level `def` named after the concept,
   `var` and `cohort` passable by keyword, annotations allowed;
2. on the draft routes: create/update with a bad snippet is a 400 whose `errors` list is the
   `{path, message}` shape the draft editor renders, a good one saves, any active name of the
   concept counts (an alias too), a dropped name does not, and publish re-checks a draft that
   was copied rather than saved.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.pyfunc import entry_point_errors  # noqa: E402

# --- the check ---------------------------------------------------------------------------------
OK = "def hr(var, cohort):\n    return var.data\n"
assert entry_point_errors(OK, {"hr"}) == []
assert entry_point_errors(None, {"hr"}) == [] and entry_point_errors("  \n", {"hr"}) == []
# Annotations, a return type, defaults on extras, helpers around it: all fine.
assert entry_point_errors(
    "import polars as pl\n\n"
    "def _helper(x):\n    return x\n\n"
    "def hr(var: VariableContext, cohort: Cohort, *, scale: float = 1.0) -> pl.DataFrame:\n"
    "    return _helper(var.data)\n",
    {"hr"},
) == []
# Keyword-only `var`/`cohort` still take a keyword call.
assert entry_point_errors("def hr(*, var, cohort):\n    pass\n", {"hr"}) == []
# Any of the given names will do.
assert entry_point_errors("def heart_rate(var, cohort):\n    pass\n", {"hr", "heart_rate"}) == []


def one(py: str, names: set[str], needle: str) -> None:
    errs = entry_point_errors(py, names)
    assert any(needle in e for e in errs), (py, errs)


one("def hr(var, cohort:\n    pass\n", {"hr"}, "does not parse")
one("def other(var, cohort):\n    pass\n", {"hr"}, "found: other")
one("x = 1\n", {"hr"}, "found: none")
# Nested is not top-level; corr_vars only sees module globals.
one("def outer(var, cohort):\n    def hr(var, cohort):\n        pass\n", {"hr"}, "named after")
one("def hr(v, c):\n    pass\n", {"hr"}, "no parameter `var`")
one("def hr(var):\n    pass\n", {"hr"}, "no parameter `cohort`")
one("def hr(var, cohort, /):\n    pass\n", {"hr"}, "positional-only")
one("def hr(var, cohort, extra):\n    pass\n", {"hr"}, "extra")
one("def hr(var, cohort, *, flag):\n    pass\n", {"hr"}, "flag")
one("async def hr(var, cohort):\n    pass\n", {"hr"}, "async def")
# The last definition is the one that runs.
one("def hr(var, cohort):\n    pass\ndef hr(x):\n    pass\n", {"hr"}, "no parameter `var`")

# The editor's template for a new config passes as is (app/src/lib/editor/template.ts).
TEMPLATE = "def {n}(var, cohort):\n    # your code …\n    # Assign output to var.data\n    return var.data\n"
assert entry_point_errors(TEMPLATE.format(n="hr"), {"hr"}) == []
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "app/src/lib/editor/template.ts")) as fh:
    template_ts = fh.read()
assert "`def ${name}(var, cohort):\\n    # your code …\\n    # Assign output to var.data\\n    return var.data\\n`" in template_ts, (
    "template.ts changed: update TEMPLATE here"
)

# --- on the draft routes ----------------------------------------------------------------------
db_path = os.path.join(tempfile.mkdtemp(), "pyfunc.db")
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

from api.main import app  # noqa: E402

ND = {"type": "native_dynamic", "table_name": "d", "where_clause": "x = 1"}


def rejected(r, needle: str) -> None:
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "invalid_py_function", detail
    errs = detail["errors"]
    assert errs and all(e["path"] == "py" for e in errs), errs
    assert any(needle in e["message"] for e in errs), errs


with TestClient(app) as c:
    tok = c.post("/auth/login", json={"username": "admin", "password": "admin"}).json()
    c.headers["authorization"] = f"Bearer {tok['access_token']}"

    r = c.post("/concepts", json={"name": "pf_var"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    base = f"/concept/id/{cid}/drafts"

    def create(py: str | None):
        body = {"source": "cub_hdp", "empty": True, "type": "native_dynamic", "json": ND}
        if py is not None:
            body["py"] = py
        return c.post(base, json=body)

    # Create: refused before anything is stored.
    rejected(create("def pf_var(var, cohort:\n    pass\n"), "does not parse")
    rejected(create("def other(var, cohort):\n    pass\n"), "def pf_var(var, cohort)")
    rejected(create("def pf_var(cohort):\n    pass\n"), "no parameter `var`")
    assert c.get(base).json() == [], "a rejected create must not leave a draft"

    # The template the editor seeds, and an annotated signature, both save.
    r = create(TEMPLATE.format(n="pf_var"))
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    annotated = "def pf_var(var: VariableContext, cohort: Cohort) -> pl.DataFrame:\n    return var.data\n"
    r = c.put(f"{base}/{did}", json={"py": annotated})
    assert r.status_code == 200 and r.json()["py"] == annotated, r.text

    # Update: refused, and the stored snippet is left as it was.
    rejected(c.put(f"{base}/{did}", json={"py": "def pf_var(var, cohort)\n"}), "does not parse")
    rejected(c.put(f"{base}/{did}", json={"py": "def pf_vr(var, cohort):\n    pass\n"}), "found: pf_vr")
    rejected(c.put(f"{base}/{did}", json={"py": "def pf_var(var, cohort, x):\n    pass\n"}), "x")
    assert c.get(base).json()[0]["py"] == annotated
    # An update that does not touch `py` is not held up by it.
    assert c.put(f"{base}/{did}", json={"message": "m"}).status_code == 200

    # An alias is a name of the concept too: a snippet written under it saves.
    r = c.post(f"/concept/id/{cid}/pointers", json={"identifier": "pf_alias", "relationship": "alias"})
    assert r.status_code == 201, r.text
    alias_id = r.json()["id"]
    alias_py = "def pf_alias(var, cohort):\n    return var.data\n"
    assert c.put(f"{base}/{did}", json={"py": alias_py}).status_code == 200

    # Publish checks too, and passes here.
    r = c.post(f"{base}/{did}/publish", json={})
    assert r.status_code == 200, r.text

    # Retire the alias. A copy of the published version still carries `def pf_alias`: opening
    # the draft is allowed (there would be nowhere to fix it otherwise), publishing it is not,
    # and saving the fix clears it.
    assert c.post(f"/concept/id/{cid}/pointers/{alias_id}/deprecate", json={}).status_code == 200
    r = c.post(base, json={"source": "cub_hdp"})
    assert r.status_code == 201 and r.json()["py"] == alias_py, r.text
    copied = r.json()["id"]
    rejected(c.post(f"{base}/{copied}/publish", json={}), "found: pf_alias")
    rejected(c.put(f"{base}/{copied}", json={"py": alias_py}), "found: pf_alias")
    assert c.put(f"{base}/{copied}", json={"py": annotated}).status_code == 200
    assert c.post(f"{base}/{copied}/publish", json={}).status_code == 200

    # The name-addressed routes run the same check.
    rejected(
        c.put(
            f"/concept/corr_v1/pf_var/drafts/{c.post(base, json={'source': 'cub_hdp'}).json()['id']}",
            json={"py": "def nope(var, cohort):\n    pass\n"},
        ),
        "found: nope",
    )

print("PYFUNC SMOKE OK")
