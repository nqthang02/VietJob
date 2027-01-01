"""Quy đổi lương: mọi định dạng đã gặp trong dữ liệu thật -> VND/tháng."""

from tests.spark.conftest import careerlink, careerviet, vietnamworks

TR = 1_000_000
RATE = 26_000

# tên ca: (min, max, tiền, kỳ hạn, hiện lương) -> (min, max) mong đợi
VIETNAMWORKS_CASES = {
    "VND thường": ((15 * TR, 25 * TR, "VND", 1, True), (15 * TR, 25 * TR)),
    "USD quy đổi": ((1000, 2000, "USD", 1, True), (1000 * RATE, 2000 * RATE)),
    "chỉ có trần: Tới 30tr": ((0, 30 * TR, "VND", 1, True), (None, 30 * TR)),
    "chỉ có sàn: Từ $700": ((700, 0, "USD", 1, True), (700 * RATE, None)),
    "lương năm chia 12": ((240 * TR, 480 * TR, "VND", 2, True), (20 * TR, 40 * TR)),
    "kỳ hạn 0 là tháng": ((28 * TR, 42 * TR, "VND", 0, True), (28 * TR, 42 * TR)),
    "chọn nhầm USD: $ 30tr-50tr": ((30 * TR, 50 * TR, "USD", 1, True), (30 * TR, 50 * TR)),
    "gõ theo triệu: 18-30 đ": ((18, 30, "VND", 1, True), (18 * TR, 30 * TR)),
    "giá trị giữ chỗ $1-1": ((1, 1, "USD", 1, True), (None, None)),
    "phi lý: 5 tỷ/tháng": ((5000 * TR, 6000 * TR, "VND", 1, True), (None, None)),
    "min lớn hơn max": ((50 * TR, 20 * TR, "VND", 1, True), (None, None)),
    "thương lượng": ((0, 0, "USD", 1, False), (None, None)),
    "bị ẩn thì không dùng dù có số": ((20 * TR, 30 * TR, "VND", 1, False), (None, None)),
}

CAREERVIET_CASES = {
    "Cạnh tranh": (None, None),
    "Lương: 20 - 50 Triệu VND": (20 * TR, 50 * TR),
    "Lương: Lên đến 45 Triệu VND": (None, 45 * TR),
    "Lương: Trên 12 Triệu VND": (12 * TR, None),
    "Lương: 1.550 - 2.000 USD": (1550 * RATE, 2000 * RATE),
    "Lương: 12,5 - 20 Triệu VND": (12.5 * TR, 20 * TR),
}


def test_vietnamworks_salary(by_id):
    records, names = [], {}
    for i, (name, ((low, high, currency, period, visible), _)) in enumerate(VIETNAMWORKS_CASES.items(), 1):
        names[str(i)] = name
        records.append(vietnamworks(i, salaryMin=low, salaryMax=high, salaryCurrency=currency,
                                    salaryPeriodId=period, isSalaryVisible=visible))
    rows = by_id("vietnamworks", records)
    actual = {names[k]: (r["salary_min_vnd"], r["salary_max_vnd"]) for k, r in rows.items()}
    assert actual == {name: expected for name, (_, expected) in VIETNAMWORKS_CASES.items()}


def test_careerviet_salary_text(by_id):
    texts = list(CAREERVIET_CASES)
    rows = by_id("careerviet", [careerviet(f"ABC{i:03d}", salary_text=t) for i, t in enumerate(texts)])
    actual = {texts[int(k[3:])]: (r["salary_min_vnd"], r["salary_max_vnd"]) for k, r in rows.items()}
    assert actual == CAREERVIET_CASES
    assert not rows["ABC000"]["is_salary_visible"] and rows["ABC001"]["is_salary_visible"]


CAREERLINK_CASES = {
    "Thương lượng": (None, None), "10 - 30 triệu": (10 * TR, 30 * TR), "20 triệu": (20 * TR, 20 * TR),
    "Trên 60 triệu": (60 * TR, None), "1,000 USD - 2,000 USD": (1000 * RATE, 2000 * RATE), "3.8 triệu": (3.8 * TR, 3.8 * TR),
}


def test_careerlink_salary_text(by_id):
    texts = list(CAREERLINK_CASES)
    rows = by_id("careerlink", [careerlink(str(i), salary_text=t) for i, t in enumerate(texts)])
    assert {texts[int(k)]: (r["salary_min_vnd"], r["salary_max_vnd"]) for k, r in rows.items()} == CAREERLINK_CASES
