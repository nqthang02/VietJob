"""Hiểu từ khóa người dùng gõ: sửa lỗi chính tả và gợi ý khi đang gõ.

Thuần Python, không phụ thuộc Discord/Trino -> dễ test. Từ điển lấy từ chính dữ liệu Gold,
nên chỉ gợi ý những từ khóa thật sự có tin đang tuyển.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from bot.roles import ROLE_GROUPS, role_group
from bot.text import resolve_cities, strip_accents

MAX_SUGGESTIONS = 25  # giới hạn của Discord cho danh sách gợi ý
# Tự sửa khi rất giống; giống vừa phải thì phải bỏ xa lựa chọn thứ hai; còn lại chỉ gợi ý
SURE, LIKELY, MARGIN, MAYBE = 0.85, 0.78, 0.08, 0.6
MIN_LENGTH_TO_CORRECT = 4  # từ quá ngắn ("go", "c#") rất dễ đoán sai

SKILL_SHORTCUTS = {
    "js": "JavaScript", "ts": "TypeScript", "k8s": "Kubernetes", "golang": "Go", "postgres": "PostgreSQL",
    "reactjs": "React", "nodejs": "Node.js", "ml": "Machine Learning", "dotnet": ".NET", "powerbi": "Power BI",
}


@dataclass
class Match:
    value: str | None                                       # từ khóa sẽ dùng để tìm; None = không hiểu
    corrected: bool = False                                 # đã sửa khác với chữ người dùng gõ
    suggestions: list[str] = field(default_factory=list)    # gợi ý khi không đủ chắc để tự sửa


def role_names(job_functions: list[str]) -> list[str]:
    """'Data Engineer/Data Analyst/AI' -> 'Data Engineer', 'Data Analyst'; bỏ phần trong ngoặc.

    Tên tách ra từ nhóm gộp phải có từ 2 chữ: 'System/Cloud/DevOps Engineer' cho ra 'System' là vô nghĩa.
    """
    names: dict[str, str] = {}
    for function in job_functions:
        parts = re.sub(r"\([^)]*\)", " ", function).split("/")
        for part in parts:
            name = " ".join(part.split())
            if name and (len(parts) == 1 or " " in name):
                names.setdefault(name.lower(), name)
    return list(names.values())


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def closest(text: str, options: list[str]) -> list[tuple[float, str]]:
    query = strip_accents(text)
    scored = ((similarity(query, strip_accents(o)), i, o) for i, o in enumerate(options))
    # Bằng điểm -> ưu tiên từ đứng trước (danh sách đã xếp theo độ phổ biến)
    return [(score, o) for score, _, o in sorted(scored, key=lambda x: (-x[0], x[1])) if score >= MAYBE]


def correct(text: str, options: list[str]) -> Match:
    ranked = closest(text, options)
    if ranked and len(strip_accents(text)) >= MIN_LENGTH_TO_CORRECT:
        best = ranked[0][0]
        runner_up = ranked[1][0] if len(ranked) > 1 else 0.0
        if best >= SURE or (best >= LIKELY and best - runner_up >= MARGIN):
            return Match(ranked[0][1], corrected=True)
    return Match(None, suggestions=[o for _, o in ranked[:5]])


def suggest(text: str, options: list[str], limit: int = MAX_SUGGESTIONS) -> list[str]:
    """Gợi ý khi đang gõ: đầu cụm -> đầu một từ -> ở giữa -> gần giống (gõ sai)."""
    query = strip_accents(text)
    if not query:
        return options[:limit]
    groups: tuple[list, list, list] = ([], [], [])
    for option in options:
        plain = strip_accents(option)
        if plain.startswith(query):
            groups[0].append(option)
        elif f" {query}" in plain:
            groups[1].append(option)
        elif query in plain:
            groups[2].append(option)
    found = [*groups[0], *groups[1], *groups[2]]
    if len(found) < 5 and len(query) >= MIN_LENGTH_TO_CORRECT:
        found += [o for _, o in closest(text, options)[:5] if o not in found]
    return found[:limit]


def suggest_in_list(current: str, options: list[str], max_length: int = 100) -> list[str]:
    """Gợi ý cho ô nhập nhiều giá trị: 'Python, SQ' -> 'Python, SQL'. Giữ nguyên phần đã gõ xong."""
    head, comma, last = current.rpartition(",")
    prefix = f"{head.strip()}, " if comma else ""
    chosen = {part.strip().lower() for part in head.split(",")}
    found = [o for o in suggest(last.strip(), options, limit=len(options)) if o.lower() not in chosen]
    return [value for value in (prefix + o for o in found) if len(value) <= max_length][:MAX_SUGGESTIONS]


@dataclass
class Vocabulary:
    skills: list[str] = field(default_factory=list)   # xếp theo số tin giảm dần
    roles: list[str] = field(default_factory=list)
    cities: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)    # tiêu đề + nhóm nghề của tin đang tuyển, viết thường

    latest: dict[str, date] = field(default_factory=dict)   # {nguồn: ngày dữ liệu gần nhất}

    @classmethod
    def build(cls, skills: list[str], titles: list[str], functions: list[str], cities: list[str],
              latest: dict[str, date] | None = None) -> Vocabulary:
        vocab = cls(skills=skills, cities=cities, latest=latest or {}, texts=[t.lower() for t in titles])
        known = {strip_accents(name): name for group in ROLE_GROUPS for name in group}
        names = known | {strip_accents(name): name for name in role_names(functions)}
        hits = {role: vocab.count(role) for role in names.values()}
        vocab.roles = sorted((r for r, n in hits.items() if n), key=lambda r: -hits[r])
        words = Counter(w for text in vocab.texts for w in re.findall(r"[^\W\d_]{4,}", text))
        vocab.words = [w for w, n in words.most_common() if n >= 3]
        return vocab

    words: list[str] = field(default_factory=list)    # từ thường gặp trong tiêu đề, để sửa từng từ

    def count(self, phrase: str) -> int:
        pattern = re.compile(rf"(?<![^\W_]){re.escape(phrase.strip().lower())}(?![^\W_]|[#+])")
        return sum(1 for text in self.texts if pattern.search(text))

    def _fix_words(self, text: str) -> str | None:
        """'senior data ennginer' -> 'senior data engineer': chỉ sửa từ lạ, và kết quả phải có tin thật."""
        fixed = []
        for word in text.lower().split():
            if word in self.words or len(word) < MIN_LENGTH_TO_CORRECT:
                fixed.append(word)
                continue
            match = correct(word, self.words)
            if not match.value:
                return None
            fixed.append(match.value)
        phrase = " ".join(fixed)
        return phrase if phrase != text.lower() and self.count(phrase) else None

    def understand_title(self, text: str) -> Match:
        text = " ".join(text.split())
        if group := role_group(text):  # tên nghề đã biết, kể cả gõ không dấu ("ky su du lieu")
            return Match(next(n for n in group if strip_accents(n) == strip_accents(text)))
        if self.count(text):
            return Match(text)
        match = correct(text, self.roles)
        if not match.value and (fixed := self._fix_words(text)):
            return Match(fixed, corrected=True)
        return match

    def understand_skill(self, text: str, skills_only: bool = False) -> Match:
        """Kỹ năng; chấp nhận cả chức danh vì nhiều người gõ 'Data Engineer' vào ô này."""
        text = " ".join(text.split())
        known = {s.lower(): s for s in self.skills}
        if text.lower() in known:
            return Match(known[text.lower()])
        # "Spark", "Kafka", "Airflow": gần như không ai gõ kèm chữ Apache
        shortcut = SKILL_SHORTCUTS.get(text.lower()) or known.get(f"apache {text.lower()}")
        if shortcut and shortcut.lower() in known:
            return Match(shortcut)
        if skills_only:
            return correct(text, self.skills)
        if role_group(text):
            return self.understand_title(text)
        if self.count(text):
            return Match(text)
        match = correct(text, [*self.skills, *self.roles])
        if not match.value and (fixed := self._fix_words(text)):
            return Match(fixed, corrected=True)
        return match

    def understand_city(self, text: str) -> tuple[list[str], Match]:
        cities = resolve_cities(text, self.cities)
        if cities:
            return cities, Match(text)
        match = correct(text, self.cities)
        return ([match.value] if match.value else []), match
