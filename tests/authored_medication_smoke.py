"""Hand-authored medication/laboratory variables. Run: uv run python tests/authored_medication_smoke.py

`medication` and `laboratory` are the types the deployment generates from its mapping files,
and those generated variables are read-only. The types themselves are not: a drug class such as
``med_vasopressors`` (several drugs, some routes) is something only an author can write, and
corr_vars reads it with the same MedicationDynamic. What stays off limits is the generated set:
editing one, or reusing its name for another concept (which would make the name ambiguous and
freeze the generated variable at the next import).

Generated variables come from a stand-in for the deployment's ``special_vars`` overlay, imported
through ``api/importer.py`` exactly as in tests/upsert_smoke.py.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_ref = tempfile.mkdtemp()
VARS = os.path.join(_ref, "vars.json")

db_path = os.path.join(tempfile.mkdtemp(), "authored_med.db")
os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-bytes-long!!"
os.environ["APP_SHARED_SECRET"] = ""
os.environ["BOOTSTRAP_ADMIN_USERNAME"] = "admin"
os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = "admin"
os.environ.setdefault("SCHEMA_DIR", "reference/schema")
os.environ["REFERENCE_VARS_FILE"] = VARS
os.environ["REFERENCE_PYTHON_FILE"] = os.path.join(_ref, "variables.py")
os.environ["REFERENCE_DATASETS"] = "[]"
os.environ["IMPORT_REFERENCE_ON_FIRST_RUN"] = "false"
os.environ["FILE_DIR"] = tempfile.mkdtemp()

import warnings

warnings.filterwarnings("ignore")

from fastapi.testclient import TestClient

from api import importer
from api.config import settings
from api.main import app

GENERATED = {
    "med_norepinephrine": {"type": "medication", "drug": "norepinephrine"},
    "lab_sodium": {"type": "laboratory", "lab": "sodium"},
}
# The definition from issue #8, as corr_vars' MedicationDynamic takes it.
VASOPRESSORS = {
    "type": "medication",
    "drug": ["norepinephrine", "phenylephrine", "dopamine", "epinephrine", "vasopressin",
             "terlipressin"],
    "route": ["iv", "systemic"],
}

with open(VARS, "w") as f:
    json.dump({"variables": {}}, f)
importer.load_special_variables = lambda: (GENERATED, {})

with TestClient(app) as c:
    tok = c.post("/auth/login", json={"username": "admin", "password": "admin"}).json()
    c.headers["authorization"] = f"Bearer {tok['access_token']}"
    _raw_get = c.get
    c.get = lambda url, **kw: _raw_get(f"{url}{'&' if '?' in url else '?'}project=internal", **kw)

    def one(url: str) -> dict:
        body = c.get(url).json()
        assert isinstance(body, list) and len(body) == 1, body
        return body[0]

    def listed() -> dict[str, dict]:
        return {x["name"]: x for x in c.get("/concepts").json()}

    settings.import_reference_on_first_run = True
    stats = importer.import_reference()
    assert stats is not None and stats.imported == 2, stats

    # --- the generated variables stay read-only -------------------------------------------------
    assert listed()["med_norepinephrine"]["read_only"] is True
    assert listed()["lab_sodium"]["read_only"] is True
    vi = one("/concept/corr_v1/med_norepinephrine")["sources"]["cub_hdp"]["version_info"]
    assert vi["read_only"] is True, vi
    for name in GENERATED:
        r = c.post(f"/concept/corr_v1/{name}/drafts", json={"source": "cub_hdp"})
        assert r.status_code == 409 and "auto-generated" in r.json()["detail"], r.text
        # ...also when the draft would start over with a fresh definition
        r = c.post(f"/concept/corr_v1/{name}/drafts", json={
            "source": "cub_hdp", "empty": True, "type": "medication",
            "json": {"type": "medication", "drug": "x"}})
        assert r.status_code == 409, r.text

    # --- a generated name cannot be reused, not even as a confirmed group -----------------------
    r = c.post("/concepts", json={"name": "med_norepinephrine"})
    assert r.status_code == 409 and "auto-generated medication" in r.json()["detail"], r.text
    r = c.post("/concepts", json={"name": "med_norepinephrine", "confirm_group": True})
    assert r.status_code == 409 and "auto-generated medication" in r.json()["detail"], r.text
    r = c.post("/concepts", json={"name": "lab_sodium", "confirm_group": True})
    assert r.status_code == 409 and "auto-generated laboratory" in r.json()["detail"], r.text

    # --- a hand-authored drug class: created, drafted, published, editable ----------------------
    r = c.post("/concepts", json={"name": "med_vasopressors", "display_name": "Vasopressors"})
    assert r.status_code == 201, r.text
    vaso_id = r.json()["id"]
    # nor may the generated name be added to another concept as a second name
    r = c.post(f"/concept/id/{vaso_id}/pointers", json={
        "taxonomy": "corr_v1", "identifier": "med_norepinephrine", "confirm_group": True})
    assert r.status_code == 409 and "auto-generated" in r.json()["detail"], r.text

    r = c.post("/concept/corr_v1/med_vasopressors/drafts", json={
        "source": "cub_hdp", "empty": True, "type": "medication", "json": VASOPRESSORS,
        "message": "drug class"})
    assert r.status_code == 201, r.text
    assert r.json()["validation_status"] == "passed", r.json()
    r = c.post(f"/concept/corr_v1/med_vasopressors/drafts/{r.json()['id']}/publish", json={})
    assert r.status_code == 200 and r.json()["version_no"] == 1, r.text

    vaso = one("/concept/corr_v1/med_vasopressors")
    assert vaso["sources"]["cub_hdp"]["json"] == VASOPRESSORS, vaso
    assert vaso["sources"]["cub_hdp"]["version_info"]["read_only"] is False, vaso
    assert listed()["med_vasopressors"]["read_only"] is False
    assert listed()["med_vasopressors"]["types"] == ["medication"]

    # a second version: copy, narrow the routes, publish
    r = c.post("/concept/corr_v1/med_vasopressors/drafts", json={"source": "cub_hdp"})
    assert r.status_code == 201 and r.json()["type"] == "medication", r.text
    r = c.put(f"/concept/corr_v1/med_vasopressors/drafts/{r.json()['id']}",
              json={"json": {**VASOPRESSORS, "route": "iv"}})
    assert r.status_code == 200, r.text
    r = c.post(f"/concept/corr_v1/med_vasopressors/drafts/{r.json()['id']}/publish", json={})
    assert r.status_code == 200 and r.json()["version_no"] == 2, r.text

    # an ATC prefix list and a single drug both validate; a field corr_vars does not read doesn't
    r = c.post("/concepts", json={"name": "med_beta_blockers"})
    assert r.status_code == 201, r.text
    for good in ({"type": "medication", "drug": "x", "atc": ["C07A"]},
                 {"type": "medication", "drug": "x", "route": "oral"},
                 {"type": "medication", "atc": "C07A", "route": "oral"}):  # ATC alone
        r = c.post("/concept/corr_v1/med_beta_blockers/drafts", json={
            "source": "cub_hdp", "empty": True, "type": "medication", "json": good})
        assert r.status_code == 201, r.text
    for bad in ({"type": "medication", "drug": "x", "atc": "c07"},      # ATC is upper case
                {"type": "medication", "drug": "x", "dose": 5},          # not a field
                {"type": "medication", "route": "iv"},                   # neither drug nor ATC
                {"type": "medication"}):
        r = c.post("/concept/corr_v1/med_beta_blockers/drafts", json={
            "source": "cub_hdp", "empty": True, "type": "medication", "json": bad})
        assert r.status_code == 400, (bad, r.text)
        assert r.json()["detail"]["error"] == "schema_validation_failed", r.text

    # --- a hand-authored laboratory panel -------------------------------------------------------
    assert c.post("/concepts", json={"name": "lab_electrolytes"}).status_code == 201
    r = c.post("/concept/corr_v1/lab_electrolytes/drafts", json={
        "source": "cub_hdp", "empty": True, "type": "laboratory",
        "json": {"type": "laboratory", "lab": ["sodium", "potassium"]}})
    assert r.status_code == 201, r.text
    r = c.post(f"/concept/corr_v1/lab_electrolytes/drafts/{r.json()['id']}/publish", json={})
    assert r.status_code == 200, r.text
    lytes = one("/concept/corr_v1/lab_electrolytes")
    assert lytes["sources"]["cub_hdp"]["version_info"]["read_only"] is False, lytes

    # --- the next import leaves authored variables alone ---------------------------------------
    stats = importer.import_reference()
    assert (stats.imported, stats.updated, stats.unchanged) == (0, 0, 2), stats
    assert stats.missing_upstream == [], stats
    assert one("/concept/corr_v1/med_vasopressors")["version"] == 2

    # Should the generator one day produce the same name, the author's version still stands:
    # the import reports a conflict rather than publishing over it.
    importer.load_special_variables = lambda: (
        {**GENERATED, "med_vasopressors": {"type": "medication", "drug": "vasopressin"}}, {}
    )
    stats = importer.import_reference()
    assert stats.conflicts == ["med_vasopressors"], stats
    vaso = one("/concept/corr_v1/med_vasopressors")
    assert vaso["version"] == 2 and vaso["sources"]["cub_hdp"]["json"]["route"] == "iv", vaso
    assert vaso["sources"]["cub_hdp"]["version_info"]["read_only"] is False, vaso

print("authored medication smoke OK")
