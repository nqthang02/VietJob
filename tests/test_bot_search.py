import pytest

from bot.search import Vocabulary, role_names, suggest, suggest_in_list

VOCAB = Vocabulary.build(
    skills=["Python", "SQL", "Java", "JavaScript", "C#", "React", "Kubernetes", "Docker"],
    titles=["Senior Data Engineer (AWS)", "Data Engineer", "Data Engineer | Fresher", "Senior Java Developer", "Senior Tester", "Data Analyst",
            "Java Developer", "Manual Tester", "Backend Developer", "Nhân viên kiểm thử phần mềm"],
    functions=["Data Engineer/Data Analyst/AI", "Backend Developer", "Manual Tester", "Game Designer"],
    cities=["Hà Nội", "Hồ Chí Minh", "Đà Nẵng", "Hải Phòng"],
)


def test_role_names_split_and_clean():
    assert role_names(["Data Engineer/Data Analyst", "Bridge System Engineer (BrSE)"]) == [
        "Data Engineer", "Data Analyst", "Bridge System Engineer"]


def test_roles_only_include_titles_with_real_jobs():
    assert VOCAB.roles[0] == "Data Engineer"        # nhiều tin nhất đứng đầu
    assert "Kiểm thử" in VOCAB.roles and "Kỹ sư cầu nối" not in VOCAB.roles
    assert "Game Designer" not in VOCAB.roles


@pytest.mark.parametrize("typed, value, corrected", [
    ("data engineer", "data engineer", False),
    ("data ennnginer", "Data Engineer", True),
    ("dta enginer", "Data Engineer", True),
    ("senior data ennginer", "senior data engineer", True),   # sửa từng từ
    ("kiểm thử", "kiểm thử", False),
    ("bác sĩ thú y", None, False),
])
def test_understand_title(typed, value, corrected):
    match = VOCAB.understand_title(typed)
    assert ((match.value or "").lower(), match.corrected) == ((value or "").lower(), corrected)


@pytest.mark.parametrize("typed, value, corrected", [
    ("PYTHON", "Python", False),
    ("pyhton", "Python", True),
    ("javascipt", "JavaScript", True),
    ("java", "Java", False),                 # không bị kéo sang JavaScript
    ("k8s", "Kubernetes", False),
    ("data ennnginer", "Data Engineer", True),
    ("sq", None, False),                     # quá ngắn -> không tự đoán
    ("zzzzzz", None, False),
])
def test_understand_skill(typed, value, corrected):
    match = VOCAB.understand_skill(typed)
    assert (match.value, match.corrected) == (value, corrected)


@pytest.mark.parametrize("typed, cities", [
    ("hcm", ["Hồ Chí Minh"]), ("ha nioi", ["Hà Nội"]), ("da nag", ["Đà Nẵng"]), ("paris", []),
])
def test_understand_city(typed, cities):
    assert VOCAB.understand_city(typed)[0] == cities


def test_suggest_while_typing():
    assert suggest("data en", VOCAB.roles)[0] == "Data Engineer"
    assert suggest("java", VOCAB.skills)[:2] == ["Java", "JavaScript"]
    assert suggest("pyhton", VOCAB.skills) == ["Python"]
    assert suggest("ha", VOCAB.cities) == ["Hà Nội", "Hải Phòng"]
    assert len(suggest("", [str(i) for i in range(100)])) == 25


def test_suggest_next_skill_in_list():
    assert suggest_in_list("Python, ja", VOCAB.skills)[:2] == ["Python, Java", "Python, JavaScript"]
    assert suggest_in_list("pyth", VOCAB.skills) == ["Python"]
    assert "Python, Python" not in suggest_in_list("Python, ", VOCAB.skills)
    assert suggest_in_list("x" * 99 + ", ja", VOCAB.skills) == []        # Discord giới hạn 100 ký tự
