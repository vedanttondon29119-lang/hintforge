from typing import Annotated, Literal, get_args
from pydantic import BaseModel, Field, StringConstraints

NonEmptyUsername = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=40)]
NonEmptyPassword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=128)]
CleanEmail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=160)]

TopicType = Literal[
    "Arrays & Strings",
    "Binary Search",
    "Two Pointers / Sliding Window",
    "Hashing / Maps",
    "Sorting & Greedy",
    "Linked List",
    "Stacks & Queues",
    "Trees & Graphs",
    "Dynamic Programming",
    "Recursion & Backtracking",
    "Math & Number Theory",
    "Bit Manipulation",
    "Heap / Priority Queue",
    "Simulation / Implementation",
    "Core Language / Systems",
    "General / Other",
]

BugCategoryType = Literal[
    "Off-by-One / Boundary",
    "Infinite Loop",
    "Time Complexity / TLE",
    "Integer Overflow / Precision",
    "Null / Segfault / Out-of-Bounds",
    "Wrong Base Case / Init",
    "Mutation / Reference Bug",
    "Wrong State / Transition",
    "I/O or Parsing Bug",
    "Logic / Edge Case",
    "Syntax / Type Error",
    "Other",
]

LanguageType = Literal["C++", "Python"]

VERDICTS: list[str] = [
    "Wrong Output / WA",
    "Slow / TLE",
    "Crash / Runtime Error",
    "Compile / Syntax Error",
    "Memory Limit / MLE",
    "Logic / Edge Case Check",
    "Not Sure Yet",
]

TOPICS: list[str] = list(get_args(TopicType))
BUG_CATEGORIES: list[str] = list(get_args(BugCategoryType))
LANGUAGES: list[str] = list(get_args(LanguageType))

LEGACY_CATEGORY_MAP: dict[str, str] = {
    "Segfault / Pointer": "Null / Segfault / Out-of-Bounds",
    "Integer Overflow": "Integer Overflow / Precision",
    "Off-by-One": "Off-by-One / Boundary",
    "Wrong Base Case": "Wrong Base Case / Init",
    "Time Complexity": "Time Complexity / TLE",
}


class RevisionCard(BaseModel):
    problem_title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)] = Field(
        description="Concise title of the problem or task"
    )
    topic: TopicType = Field(description="Primary algorithm, data structure, or programming topic")
    bug_category: BugCategoryType = Field(description="Root-cause category of the mistake")
    language: LanguageType = Field(description="Programming language of the buggy code (C++ or Python)")
    buggy_snippet: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)] = Field(
        description="Minimal 2-12 line buggy code excerpt without boilerplate"
    )
    fixed_snippet: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)] = Field(
        description="Minimal 2-12 line corrected code excerpt"
    )
    killer_test_case: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)] = Field(
        description="Smallest concrete input or state that exposes the bug"
    )
    one_line_rule: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] = Field(
        description="Memorable 1-sentence takeaway to prevent repeating this bug"
    )
    complexity_note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = Field(
        default="", description="Time and space complexity if relevant, else brief perf note"
    )


def normalize_language(lang: str | None) -> str:
    """Map any legacy or alias language label cleanly onto C++ or Python."""
    raw = str(lang or "").strip()
    if raw in LANGUAGES:
        return raw
    low = raw.lower()
    if low in ("py", "python", "python3", "py3"):
        return "Python"
    return "C++"


def normalize_card_dict(row: dict) -> dict:
    """Map legacy DB enum labels cleanly onto current canonical literals."""
    out = dict(row)
    cat = out.get("bug_category", "")
    if cat in LEGACY_CATEGORY_MAP:
        out["bug_category"] = LEGACY_CATEGORY_MAP[cat]
    elif cat not in BUG_CATEGORIES:
        out["bug_category"] = "Other"

    if out.get("topic") not in TOPICS:
        out["topic"] = "General / Other"
    out["language"] = normalize_language(out.get("language"))
    return out
