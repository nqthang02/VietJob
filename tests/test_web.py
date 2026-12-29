from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from bot.text import today
from web import app as web_app
from web import insights
from web.jobs import find_jobs
from web.snapshot import RECHECK_SECONDS, Job, Snapshot, SnapshotStore

TODAY = today()


def job(key: str, title: str, **values) -> Job:
    defaults = dict(job_key=key, canonical_job_key=key, source="vietnamworks", title=title, company="ACME",
                    job_function=None, level=None, posted=TODAY, salary_min=None, salary_max=None, salary_mid=None,
                    url=f"https://example.com/{key}")
    return Job(**{**defaults, **values})


JOBS = [
    job("de1", "Senior Data Engineer", skills=("Python", "Apache Spark"), cities=("Hà Nội",), salary_mid=40e6,
        salary_min=30e6, salary_max=50e6, level="Experienced"),
    job("de2", "Kỹ sư dữ liệu", source="careerviet", cities=("Hồ Chí Minh",), posted=TODAY - timedelta(days=10),
        salary_mid=20e6, salary_min=20e6, salary_max=20e6),
    job("de3", "ETL Developer", source="itviec", skills=("Python", "Data Engineer"), posted=None),
    job("be1", "Backend Developer (Java)", skills=("Java",), cities=("Hà Nội",)),
    job("js1", "JavaScript Developer", skills=("JavaScript",)),
    job("in1", "Thực tập sinh Tester", source="itviec"),
]


def snapshot(jobs=JOBS, **values) -> Snapshot:
    skills = [{"skill_name": s, "active_jobs": 5, "jobs_with_salary": 0, "median_salary_vnd": None}
              for s in ("Python", "Java", "JavaScript", "Apache Spark")]
    cities = [{"city": c, "active_jobs": 2, "entry_level_jobs": 0} for c in ("Hà Nội", "Hồ Chí Minh")]
    key = int(f"{TODAY:%Y%m%d}")
    defaults = dict(
        as_of=TODAY, published_at=datetime(2026, 12, 27, tzinfo=timezone.utc), active_slot="serving_blue",
        row_counts={"fact_job_posting": 9}, jobs=jobs, skills=skills, cities=cities,
        overview=dict(unique_active_jobs=6, companies_hiring=1, median_salary_vnd=25e6, jobs_with_salary=2, active_jobs=6),
        sources=[dict(source="itviec", active_jobs=2, jobs_with_salary=0, jobs_with_skills=1, also_on_other_sources=0,
                      median_salary_vnd=None, latest_key=key)],
        daily=[dict(posting_date=TODAY, source="itviec", jobs_posted=3)])
    return Snapshot(**{**defaults, **values})


def keys(found) -> list[str]:
    return [f.job.job_key for f in found]


@pytest.fixture
def client(monkeypatch):
    data = snapshot()
    monkeypatch.setattr(web_app, "store", SnapshotStore(loader=lambda: data, current_version=lambda: data.published_at))
    return TestClient(web_app.app)


# --- Tìm việc: cùng quy tắc với bot

def test_title_finds_every_name_of_the_role_newest_first():
    assert keys(find_jobs(JOBS, title="Data Engineer")) == ["de1", "de2", "de3"]


def test_with_a_title_skills_only_rank():
    assert keys(find_jobs(JOBS, title="Data Engineer", skills=["Python"])) == ["de1", "de3", "de2"]


def test_without_a_title_one_skill_must_match():
    assert keys(find_jobs(JOBS, skills=["Java"])) == ["be1"]


@pytest.mark.parametrize("filters, expected", [
    (dict(cities=["Hồ Chí Minh"]), ["de2"]), (dict(level="Intern"), ["in1"]), (dict(source="careerviet"), ["de2"]),
    (dict(with_salary=True), ["de1", "de2"]), (dict(title="Data Engineer", posted_since=TODAY), ["de1"]),
])
def test_filters(filters, expected):
    assert keys(find_jobs(JOBS, **filters)) == expected


def test_the_same_job_on_two_sites_is_shown_once_with_salary():
    copies = [job("a", "Tester", canonical_job_key="x"), job("b", "Tester", canonical_job_key="x", salary_mid=10e6)]
    assert keys(find_jobs(copies, title="Tester")) == ["b"]


# --- Số liệu

def test_percentile_picks_a_real_value_like_spark():
    assert [insights.percentile([10, 20, 30, 40], p) for p in (0.25, 0.5, 0.75)] == [10, 20, 30]


def test_salary_needs_enough_samples():
    few = insights.salary_stats([job("a", "x", salary_mid=10e6), job("b", "x", salary_mid=20e6)])
    assert few["median"] is None and few["samples"] == 2


def test_every_job_with_salary_is_one_dot_tagged_with_its_roles():
    data = insights.overview(snapshot(), TODAY)
    names = [r["name"] for r in data["roles"]]
    assert [(d["salary"], [names[i] for i in d["roles"]]) for d in data["dots"]] == [
        (20e6, ["Data Engineer"]), (40e6, ["Data Engineer"])]


def test_role_does_not_list_its_own_name_as_a_skill():
    data = insights.role(snapshot(), "Data Engineer")
    assert data["jobs_with_skills"] == 2
    assert [(s["name"], s["share"]) for s in data["skills"]] == [("Python", 1.0), ("Apache Spark", 0.5)]


def test_daily_chart_keeps_days_without_postings():
    days = insights.daily_postings(snapshot())
    assert len(days) == insights.CHART_DAYS and days[0]["counts"] == {} and days[-1]["counts"] == {"itviec": 3}


def test_old_source_is_marked_stale():
    assert not insights.source_status(snapshot(), TODAY)[0]["stale"]
    assert insights.source_status(snapshot(), TODAY + timedelta(days=2))[0]["stale"]


def test_system_shows_latest_checks_failures_first():
    def check(day, name, passed, severity="ERROR"):
        return dict(as_of_date=day, check_name=name, severity=severity, passed=passed, bad_rows=0, total_rows=1, max_ratio=0.0)
    old = TODAY - timedelta(days=1)
    data = insights.system(snapshot(quality=[check(old, "a", False), check(TODAY, "a", True),
                                             check(TODAY, "b", False, "WARN")]), TODAY)
    assert [c["name"] for c in data["checks"]] == ["b", "a"]
    assert [(h["passed"], h["errors"]) for h in data["history"]] == [(0, 1), (1, 0)]


# --- API

@pytest.mark.parametrize("path", ["overview", "role?title=Data Engineer", "system", "options", "jobs", "suggest?field=title"])
def test_every_endpoint_answers(client, path):
    assert client.get(f"/api/{path}").status_code == 200


def test_misspelled_title_is_corrected_and_reported(client):
    data = client.get("/api/jobs", params={"title": "data ennnginer"}).json()
    assert data["title"] == "Data Engineer" and data["total"] == 3
    assert data["notes"][0]["typed"] == "data ennnginer"


@pytest.mark.parametrize("params", [{"title": "zzzzqqq"}, {"skill": "zzzzqqq"}, {"city": "zzzzqqq"}])
def test_unknown_condition_returns_nothing_instead_of_everything(client, params):
    data = client.get("/api/jobs", params=params).json()
    assert data["total"] == 0 and data["notes"][0]["used"] is None


def test_apache_prefix_is_optional(client):
    assert client.get("/api/jobs", params={"skill": "spark"}).json()["skills"] == ["Apache Spark"]


def test_page_past_the_end_shows_the_last_page(client):
    data = client.get("/api/jobs", params={"page": 99}).json()
    assert data["page"] == data["pages"] == 1 and len(data["jobs"]) == len(JOBS)


def test_pages_do_not_repeat_jobs(monkeypatch):
    data = snapshot([job(str(i), "Tester") for i in range(45)])
    monkeypatch.setattr(web_app, "store", SnapshotStore(loader=lambda: data, current_version=lambda: data.published_at))
    pages = [TestClient(web_app.app).get("/api/jobs", params={"page": p}).json()["jobs"] for p in (1, 2, 3)]
    assert [len(p) for p in pages] == [20, 20, 5]
    assert len({j["url"] for p in pages for j in p}) == 45


def test_unchanged_data_is_not_sent_again(client):
    first = client.get("/api/overview")
    again = client.get("/api/overview", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and not again.content


def test_site_is_read_only_and_sends_security_headers(client):
    assert client.post("/api/jobs").status_code == 405
    response = client.get("/")
    assert "script-src 'self'" in response.headers["content-security-policy"] and "VietJob" in response.text


def test_no_data_gives_503_but_the_site_stays_alive(monkeypatch):
    def broken():
        raise ConnectionError("Postgres tắt")
    monkeypatch.setattr(web_app, "store", SnapshotStore(loader=broken))
    client = TestClient(web_app.app)
    assert client.get("/api/overview").status_code == 503
    assert client.get("/healthz").status_code == 200


# --- Nạp lại dữ liệu

def test_store_reloads_only_after_a_new_publish():
    now, loads = [0.0], []
    versions = [datetime(2026, 12, day, tzinfo=timezone.utc) for day in (26, 27)]
    current = [versions[0]]

    def loader():
        loads.append(current[0])
        return snapshot(published_at=current[0], as_of=date(2026, 12, 26))
    store = SnapshotStore(loader=loader, current_version=lambda: current[0], clock=lambda: now[0])
    store.get()
    now[0] += RECHECK_SECONDS
    store.get()
    assert len(loads) == 1                 # chưa có bản mới
    current[0] = versions[1]
    assert store.get().published_at == versions[0]   # chưa tới lúc hỏi lại
    now[0] += RECHECK_SECONDS
    assert store.get().published_at == versions[1]


def test_store_keeps_serving_when_postgres_goes_down():
    now = [0.0]

    def down():
        raise ConnectionError
    store = SnapshotStore(loader=snapshot, current_version=down, clock=lambda: now[0])
    first = store.get()
    now[0] += RECHECK_SECONDS
    assert store.get() is first
