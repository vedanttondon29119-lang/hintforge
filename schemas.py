from typing import Literal

from pydantic import BaseModel, Field

TopicType = Literal["Binary Search","Sliding Window","Two Pointers","Linked List","DP","Trees","Graphs","Greedy","Sorting","Stack/Queue","Other"]

BugCategoryType = Literal["Off-by-One","Infinite Loop","Edge Case","Integer Overflow","Wrong State / Invariant","TLE / Complexity","Segfault / Pointer"]

LanguageType = Literal["C++", "C", "Python"]




class RevisionCard(BaseModel):
    problem_title: str = Field(description="Title of the problem")
    topic: TopicType = Field(description="Primary algorithmic topic or data structure")
    bug_category: BugCategoryType = Field(description="Category of the root bug")

    language: LanguageType = Field(description="Programming language of the solution")
    buggy_snippet: str = Field(description="Minimal snippet showing the buggy part of the user's code")
    
    fixed_snippet: str = Field(description="Corresponding minimal corrected snippet")
    killer_test_case: str = Field(description="Smallest input test case that exposes the bug")
    one_line_rule: str = Field(description="Single memorable rule or invariant to avoid this bug next time")
    complexity_note: str = Field(description="Time and space complexity comparison or takeaway")
    
