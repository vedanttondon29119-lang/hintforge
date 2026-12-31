BUG_DRILLS: list[dict] = [
    {
        "id": "upper-bound-bs",
        "title": "Upper Bound Binary Search",
        "language": "C++",
        "verdict": "Slow / TLE",
        "constraints": "N <= 1e5, 0 <= a[i] <= 1e9",
        "problem_statement": "Given a sorted array a[0..n-1] and a target, print the largest index i such that a[i] <= target (assume a[0] <= target).",
        "code_snippet": (
            "#include <iostream>\n#include <vector>\nusing namespace std;\n\n"
            "int main() {\n"
            "    int n, target; cin >> n >> target;\n"
            "    vector<int> a(n);\n"
            "    for (int i = 0; i < n; i++) cin >> a[i];\n"
            "    int l = 0, r = n - 1;\n"
            "    while (l < r) {\n"
            "        int mid = l + (r - l) / 2;\n"
            "        if (a[mid] <= target) l = mid;\n"
            "        else r = mid - 1;\n"
            "    }\n"
            "    cout << l << \"\\n\";\n"
            "}\n"
        ),
        "test_cases": [
            {"stdin": "4 2\n1 3 5 7\n", "expected_output": "0"},
            {"stdin": "2 5\n5 10\n", "expected_output": "0"},
        ],
        "cached_hints": {
            1: "Look at how `[l, r]` shrinks when `a[mid] <= target` is true. If `r == l + 1`, what does `mid` evaluate to, and does the interval shrink?",
            2: "Trace `l = 0, r = 1` with `int mid = l + (r - l) / 2;` and `l = mid;` when `a[0] <= target`. What are `l` and `r` on the next iteration?",
            3: "**Killer Case:** `n = 2, target = 5, a = [5, 10]`. `mid` stays `0`, `l = mid = 0`, so `[0, 1]` loops forever (**TLE**). How should `mid` round when updating `l = mid`?",
            4: "**Buggy:** `int mid = l + (r - l) / 2;`\n**Fixed:** `int mid = l + (r - l + 1) / 2;`\n**Root Cause:** Floor division rounds down to `l` when `r = l + 1`. Rounding up guarantees progress. **Complexity:** `O(log N)` time, `O(1)` space.",
        },
    },
    {
        "id": "prefix-sum-overflow",
        "title": "Range Prefix Sum Queries",
        "language": "C++",
        "verdict": "Wrong Output / WA",
        "constraints": "N <= 1e5, 0 <= a[i] <= 1e9",
        "problem_statement": "Given an array of N non-negative integers and a 1-indexed query [l, r], output the sum of elements from l to r inclusive.",
        "code_snippet": (
            "#include <iostream>\n#include <vector>\nusing namespace std;\n\n"
            "int main() {\n"
            "    int n; cin >> n;\n"
            "    vector<int> pref(n + 1, 0);\n"
            "    for (int i = 1; i <= n; i++) { int x; cin >> x; pref[i] = pref[i - 1] + x; }\n"
            "    int l, r; cin >> l >> r;\n"
            "    cout << pref[r] - pref[l - 1] << \"\\n\";\n"
            "}\n"
        ),
        "test_cases": [
            {"stdin": "4\n10 20 30 40\n2 4\n", "expected_output": "90"},
            {"stdin": "3\n1000000000 1000000000 1000000000\n1 3\n", "expected_output": "3000000000"},
        ],
        "cached_hints": {
            1: "The prefix formula is fine—check `N <= 1e5` and `a[i] <= 1e9`. What is the maximum total sum, and what is the max value of a signed 32-bit `int`?",
            2: "Signed 32-bit `int` caps at `~2.14e9`, while `pref[i]` can reach `1e14`. Look at `vector<int> pref`—what happens once the sum crosses `2^31 - 1`?",
            3: "**Killer Case:** `n = 3, a = [1e9, 1e9, 1e9], query = [1, 3]`. Expected `3000000000`, but 32-bit `int` overflows to a negative number. Which 64-bit integer type fixes this?",
            4: "**Buggy:** `vector<int> pref(n + 1, 0);`\n**Fixed:** `vector<long long> pref(n + 1, 0);`\n**Root Cause:** Running sums up to `1e14` overflow 32-bit `int`. **Complexity:** `O(N)` build, `O(1)` query.",
        },
    },
    {
        "id": "dp-grid-reference",
        "title": "2D Grid DP Table Init",
        "language": "Python",
        "verdict": "Wrong Output / WA",
        "constraints": "1 <= R, C <= 500",
        "problem_statement": "Count the number of unique paths from (0, 0) to (R-1, C-1) moving only right or down.",
        "code_snippet": (
            "r, c = map(int, input().split())\n"
            "dp = [[0] * c] * r\n"
            "dp[0][0] = 1\n"
            "for i in range(r):\n"
            "    for j in range(c):\n"
            "        if i > 0: dp[i][j] += dp[i - 1][j]\n"
            "        if j > 0: dp[i][j] += dp[i][j - 1]\n"
            "print(dp[r - 1][c - 1])\n"
        ),
        "test_cases": [
            {"stdin": "1 4\n", "expected_output": "1"},
            {"stdin": "2 2\n", "expected_output": "2"},
        ],
        "cached_hints": {
            1: "The recurrence works on 1 row, but explodes on 2+ rows. In Python, do `dp[0]` and `dp[1]` point to independent lists?",
            2: "`[[0] * c] * r` duplicates references, not lists. Right after `dp[0][0] = 1`, what is `dp[1][0]`?",
            3: "**Killer Case:** `r = 2, c = 2` (expected `2`). Because `dp[0] is dp[1]`, every row mutates together and prints `4`. How do you allocate `r` distinct inner lists?",
            4: "**Buggy:** `dp = [[0] * c] * r`\n**Fixed:** `dp = [[0] * c for _ in range(r)]`\n**Root Cause:** List multiplication aliases the same inner list object. **Complexity:** `O(R * C)` time and space.",
        },
    },
]

_DRILLS_BY_ID = {d["id"]: d for d in BUG_DRILLS}


def get_public_drills() -> list[dict]:
    return [{k: v for k, v in d.items() if k != "cached_hints"} for d in BUG_DRILLS]


def get_cached_drill_hint(
    drill_id: str | None,
    hint_level: int,
    code_snippet: str,
    problem_statement: str = "",
) -> str | None:
    if not drill_id or drill_id not in _DRILLS_BY_ID:
        return None
    drill = _DRILLS_BY_ID[drill_id]
    if drill["code_snippet"].strip() != code_snippet.strip():
        return None
    if drill["problem_statement"].strip() != problem_statement.strip():
        return None
    return drill["cached_hints"].get(max(1, min(hint_level, 4)))
