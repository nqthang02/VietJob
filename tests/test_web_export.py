import json

from tests.test_web import JOBS, TODAY, snapshot
from web.export import build, slug


def test_public_site_has_figures_but_no_job_listings(tmp_path):
    build(snapshot(), TODAY, tmp_path)
    assert {"overview.json", "system.json", "roles.json", "roles"} == {p.name for p in (tmp_path / "data").iterdir()}
    published = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "data").rglob("*.json"))
    for job in JOBS:
        assert job.url not in published and job.job_key not in published
    assert "Senior Data Engineer" not in published and "Backend Developer (Java)" not in published


def test_every_listed_role_has_its_file(tmp_path):
    build(snapshot(), TODAY, tmp_path)
    roles = json.loads((tmp_path / "data/roles.json").read_text(encoding="utf-8"))
    assert {"Data Engineer", "Tester"} <= {r["name"] for r in roles}
    for role in roles:
        data = json.loads((tmp_path / f"data/roles/{role['slug']}.json").read_text(encoding="utf-8"))
        assert data["title"] == role["name"] and data["jobs"] > 0


def test_page_is_marked_static_and_keeps_its_security_policy(tmp_path):
    build(snapshot(), TODAY, tmp_path)
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert 'data-mode="static"' in page and "Content-Security-Policy" in page and (tmp_path / ".nojekyll").exists()


def test_slug():
    assert slug("UX/UI Designer") == "ux-ui-designer" and slug("Kỹ sư dữ liệu") == "ky-su-du-lieu"
