"""Zero-LLM mistake-driven lecture catalog with strict precision matching."""
from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class LectureResource:
    title: str
    channel: str
    url: str
    why: str
    canonical_topics: tuple[str, ...]
    bug_categories: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    cross_topic_bug: bool = False


# Maps exact /api/meta UI topics & common aliases -> one or more canonical domains
TOPIC_ALIASES: dict[str, tuple[str, ...]] = {
    # Exact /api/meta UI topics
    "arrays & strings": ("arrays_hashing", "strings", "prefix_sum", "hashing"),
    "binary search": ("binary_search",),
    "two pointers / sliding window": ("sliding_window",),
    "hashing / maps": ("hashing", "arrays_hashing", "prefix_sum", "design"),
    "sorting & greedy": ("intervals_greedy",),
    "linked list": ("linked_list", "design"),
    "stacks & queues": ("stack_queue",),
    "trees & graphs": ("trees", "bst", "trie", "graphs", "shortest_path", "dsu_mst", "range_queries"),
    "dynamic programming": ("dp",),
    "recursion & backtracking": ("backtracking",),
    "math & number theory": ("math_number_theory",),
    "bit manipulation": ("bit_manipulation",),
    "heap / priority queue": ("heaps",),
    "simulation / implementation": ("fundamentals",),
    "core language / systems": ("fundamentals",),
    # Common short / LLM / legacy aliases
    "binary search on answer": ("binary_search",),
    "bs": ("binary_search",),
    "sliding window": ("sliding_window",),
    "two pointers": ("sliding_window",),
    "two pointer": ("sliding_window",),
    "prefix sum": ("prefix_sum",),
    "prefix sums": ("prefix_sum",),
    "difference array": ("prefix_sum",),
    "hashing": ("hashing",),
    "hash map": ("hashing",),
    "hashmap": ("hashing",),
    "hash table": ("hashing",),
    "arrays": ("arrays_hashing",),
    "arrays / hashing": ("arrays_hashing",),
    "data structure design": ("design",),
    "lru cache": ("design",),
    "intervals": ("intervals_greedy",),
    "greedy": ("intervals_greedy",),
    "sorting": ("intervals_greedy",),
    "linked lists": ("linked_list",),
    "stack": ("stack_queue",),
    "stacks": ("stack_queue",),
    "queue": ("stack_queue",),
    "queues": ("stack_queue",),
    "stack / queue": ("stack_queue",),
    "monotonic stack": ("stack_queue",),
    "monotonic queue": ("stack_queue",),
    "deque": ("stack_queue",),
    "heap": ("heaps",),
    "heaps": ("heaps",),
    "priority queue": ("heaps",),
    "trees": ("trees",),
    "tree": ("trees",),
    "binary tree": ("trees",),
    "binary search tree": ("bst",),
    "bst": ("bst",),
    "trie": ("trie",),
    "prefix tree": ("trie",),
    "graphs": ("graphs",),
    "graph": ("graphs",),
    "bfs": ("graphs",),
    "dfs": ("graphs",),
    "bfs / dfs": ("graphs",),
    "topological sort": ("graphs",),
    "bipartite": ("graphs",),
    "shortest path": ("shortest_path",),
    "shortest paths": ("shortest_path",),
    "dijkstra": ("shortest_path",),
    "bellman ford": ("shortest_path",),
    "floyd warshall": ("shortest_path",),
    "dsu": ("dsu_mst",),
    "union find": ("dsu_mst",),
    "disjoint set": ("dsu_mst",),
    "mst": ("dsu_mst",),
    "minimum spanning tree": ("dsu_mst",),
    "dp": ("dp",),
    "knapsack": ("dp",),
    "lcs": ("dp",),
    "lis": ("dp",),
    "recursion": ("backtracking",),
    "backtracking": ("backtracking",),
    "recursion / backtracking": ("backtracking",),
    "strings": ("strings",),
    "string": ("strings",),
    "string matching": ("strings",),
    "kmp": ("strings",),
    "segment tree": ("range_queries",),
    "fenwick tree": ("range_queries",),
    "binary indexed tree": ("range_queries",),
    "sparse table": ("range_queries",),
    "rmq": ("range_queries",),
    "range queries": ("range_queries",),
    "math": ("math_number_theory",),
    "number theory": ("math_number_theory",),
    "math / number theory": ("math_number_theory",),
    "modular arithmetic": ("math_number_theory",),
    "primes": ("math_number_theory",),
    "bitwise": ("bit_manipulation",),
    "bitsets": ("bit_manipulation",),
    "complexity": ("fundamentals",),
    "time complexity": ("fundamentals",),
    "implementation": ("fundamentals",),
}


# Canonical bug-class normalization covering all 12 /api/meta bug categories
BUG_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("off_by_one", ("off-by-one", "off by one", "boundary")),
    ("infinite_loop", ("infinite loop",)),
    ("tle", ("tle", "time complexity", "time limit")),
    ("overflow", ("overflow", "precision")),
    ("re_null", ("null", "segfault", "out-of-bounds", "out of bounds", "runtime error", "index")),
    ("base_case", ("base case", "init")),
    ("mutation", ("mutation", "reference")),
    ("state_transition", ("state", "transition")),
    ("mle", ("memory limit", "mle")),
    ("recursion_stack", ("recursion", "stack")),
    ("logic", ("logic", "edge case", "wrong output", "wa")),
)


CATALOG: tuple[LectureResource, ...] = (
    # ---------------- BINARY SEARCH ----------------
    LectureResource(
        title="Binary Search Tutorial (Bounds, Invariants & Precision in C++ and Python)",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=GU7DpgHINWQ",
        why="Eliminates infinite loops, lo < hi vs lo <= hi bugs, and mid overflow across C++ & Python.",
        canonical_topics=("binary_search",),
        bug_categories=("off_by_one", "infinite_loop", "overflow", "tle", "logic"),
        keywords=("lo < hi", "lo <= hi", "mid", "lower_bound", "upper_bound", "first true", "binary search"),
        languages=("c++", "python"),
    ),
    LectureResource(
        title="BS-4: Search Element in Rotated Sorted Array I",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=5qGrJbHhqFs",
        why="Fixes the classic sorted-half check and the 2-element nums[lo] <= nums[mid] trap.",
        canonical_topics=("binary_search",),
        bug_categories=("off_by_one", "logic", "infinite_loop"),
        keywords=("rotated", "pivot", "sorted half", "nums[lo] <= nums[mid]", "lc 33"),
    ),
    LectureResource(
        title="Koko Eating Bananas — Binary Search on Answer (LC 875)",
        channel="Greg Hogg",
        url="https://www.youtube.com/watch?v=ceYZ5RgwQwQ",
        why="Teaches how to define monotonic search bounds and feasibility checks on answer spaces.",
        canonical_topics=("binary_search",),
        bug_categories=("off_by_one", "tle", "logic", "base_case"),
        keywords=("koko", "bananas", "binary search on answer", "monotonic", "feasible", "predicate", "minimize maximum"),
        languages=("python",),
    ),

    # ---------------- SLIDING WINDOW & TWO POINTERS ----------------
    LectureResource(
        title="L1: Introduction to Sliding Window & Two Pointers (Templates & Patterns)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=9kdHxplyl5I",
        why="Clarifies fixed vs variable window shrinking and when negative values break monotonicity.",
        canonical_topics=("sliding_window",),
        bug_categories=("off_by_one", "logic", "tle", "infinite_loop"),
        keywords=("sliding window", "two pointer", "subarray", "shrink", "expand", "at most k"),
    ),
    LectureResource(
        title="Longest Substring Without Repeating Characters (LC 3)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=wiGpQwVHdE0",
        why="Walks through maintaining a duplicate-free hash-set window invariant in O(N).",
        canonical_topics=("sliding_window", "strings"),
        bug_categories=("logic", "tle", "off_by_one"),
        keywords=("longest substring", "repeating", "distinct", "char", "set", "window"),
        languages=("python",),
    ),
    LectureResource(
        title="Minimum Window Substring (LC 76)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=jSto0O4AJbM",
        why="Fixes frequency-count tracking (have vs need) when shrinking minimum valid windows.",
        canonical_topics=("sliding_window", "strings", "hashing"),
        bug_categories=("logic", "off_by_one", "state_transition"),
        keywords=("minimum window", "substring", "have", "need", "frequency", "anagram"),
        languages=("python",),
    ),
    LectureResource(
        title="L16: Sliding Window Maximum (Monotonic Deque)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=NwBvene4Imo",
        why="Fixes O(N*K) TLE and stale front-index eviction in fixed-size sliding window maximums.",
        canonical_topics=("sliding_window", "stack_queue"),
        bug_categories=("tle", "off_by_one", "logic"),
        keywords=("window maximum", "deque", "monotonic queue", "stale", "dq.front"),
    ),

    # ---------------- PREFIX SUMS & HASHING ----------------
    LectureResource(
        title="Subarray Sum Equals K — Prefix Sums + HashMap (LC 560)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=fFVZt-6sgyo",
        why="Explains why sliding window fails on negative numbers and how prefix-sum + hashmap fixes it.",
        canonical_topics=("prefix_sum", "hashing", "sliding_window", "arrays_hashing"),
        bug_categories=("logic", "tle", "base_case"),
        keywords=("subarray sum", "negative", "prefix", "cur - k", "seen = {0: 1}", "zero sum"),
        languages=("python",),
    ),
    LectureResource(
        title="Prefix Sums — Problems & Code in C++ and Python",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=PhgtNY_-CiY",
        why="Eliminates 1-indexed vs 0-indexed prefix off-by-one bugs and slow O(N*Q) range loops.",
        canonical_topics=("prefix_sum", "arrays_hashing"),
        bug_categories=("off_by_one", "tle", "logic", "re_null"),
        keywords=("prefix sum", "range sum", "difference array", "1-indexed", "2d prefix"),
        languages=("c++", "python"),
    ),
    LectureResource(
        title="Pre-Computation Techniques Basics & Hashing",
        channel="Luv",
        url="https://www.youtube.com/watch?v=efET3lxYCkM",
        why="Fixes repeated-query TLE via precomputation arrays, hashing, and complement-before-insert logic.",
        canonical_topics=("hashing", "arrays_hashing", "prefix_sum"),
        bug_categories=("tle", "logic", "base_case"),
        keywords=("hash", "frequency", "precomputation", "two sum", "complement", "seen", "count"),
        languages=("c++",),
    ),
    LectureResource(
        title="LRU Cache — HashMap + Doubly Linked List (LC 146)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=7ABFKPK2hD4",
        why="Prevents dangling pointer bugs and O(N) eviction errors in custom cache data structures.",
        canonical_topics=("design", "hashing", "linked_list"),
        bug_categories=("re_null", "mutation", "logic", "tle"),
        keywords=("lru", "lfu", "cache", "doubly linked", "evict", "capacity"),
        languages=("python",),
    ),

    # ---------------- INTERVALS & GREEDY ----------------
    LectureResource(
        title="Merge Intervals — Sorting & Overlap Invariants (LC 56)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=44H3cEC2fFM",
        why="Fixes wrong sort comparators and boundary overlap checks (<= vs <) in interval greedy problems.",
        canonical_topics=("intervals_greedy",),
        bug_categories=("logic", "off_by_one", "base_case"),
        keywords=("interval", "merge", "overlap", "meeting", "greedy", "comparator", "sort"),
        languages=("python",),
    ),

    # ---------------- LINKED LISTS ----------------
    LectureResource(
        title="Reverse Linked List — Iterative & Recursive Pointer Safety (LC 206)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=G0_I-ZF0S38",
        why="Prevents lost next pointers, cycles after reversal, and null dereferences on empty/1-node lists.",
        canonical_topics=("linked_list",),
        bug_categories=("re_null", "mutation", "logic", "base_case"),
        keywords=("reverse", "linked list", "prev", "curr", "next", "dummy", "head"),
        languages=("python",),
    ),
    LectureResource(
        title="Linked List Cycle — Floyd's Tortoise & Hare (LC 141)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=gBTe7lFR3vc",
        why="Fixes fast.next null checks and O(1)-space cycle detection / middle-node finding.",
        canonical_topics=("linked_list",),
        bug_categories=("re_null", "infinite_loop", "mle", "tle"),
        keywords=("cycle", "floyd", "tortoise", "hare", "fast", "slow", "middle"),
        languages=("python",),
    ),

    # ---------------- STACK, QUEUE & MONOTONIC STACK ----------------
    LectureResource(
        title="Daily Temperatures — Monotonic Stack Pattern (LC 739)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=cTBiBSnjO3c",
        why="Teaches storing indices in a monotonic stack to turn O(N^2) next-greater scans into O(N).",
        canonical_topics=("stack_queue",),
        bug_categories=("tle", "logic", "re_null"),
        keywords=("monotonic", "next greater", "daily temperatures", "stack", "index", "span"),
        languages=("python",),
    ),
    LectureResource(
        title="L12: Largest Rectangle in Histogram (Monotonic Stack Boundaries)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=Bzat9vgD0fs",
        why="Fixes left/right smaller boundary off-by-one errors and flushing remaining stack elements.",
        canonical_topics=("stack_queue",),
        bug_categories=("off_by_one", "logic", "re_null"),
        keywords=("histogram", "rectangle", "smaller", "boundary", "monotonic stack", "subarray minimum"),
    ),

    # ---------------- HEAPS / PRIORITY QUEUES ----------------
    LectureResource(
        title="2.6.3 Heap, Heap Sort, Heapify & Priority Queues",
        channel="Abdul Bari",
        url="https://www.youtube.com/watch?v=HqPJF2L5h9U",
        why="Explains O(N) heapify vs O(N log N) build and min-heap vs max-heap invariants.",
        canonical_topics=("heaps",),
        bug_categories=("tle", "logic", "re_null"),
        keywords=("heap", "heapify", "priority_queue", "heapq", "min-heap", "max-heap", "median"),
    ),
    LectureResource(
        title="Kth Largest Element in an Array — Heap & QuickSelect (LC 215)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=XEmy13g1Qxc",
        why="Clarifies maintaining a size-K min-heap and avoiding QuickSelect worst-case O(N^2) TLE.",
        canonical_topics=("heaps",),
        bug_categories=("tle", "off_by_one", "logic"),
        keywords=("kth", "top k", "largest", "smallest", "quickselect", "heap"),
        languages=("python",),
    ),

    # ---------------- TREES, BST & TRIE ----------------
    LectureResource(
        title="L27: Lowest Common Ancestor in a Binary Tree",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=_-QHfMDde90",
        why="Fixes post-order DFS return logic when nodes sit in different subtrees or one is an ancestor.",
        canonical_topics=("trees",),
        bug_categories=("re_null", "base_case", "logic"),
        keywords=("lca", "lowest common ancestor", "binary tree", "subtree", "postorder", "diameter"),
    ),
    LectureResource(
        title="L47: Lowest Common Ancestor in a Binary Search Tree",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=cX_kPV_foZc",
        why="Uses BST ordering to find LCA in O(H) time and O(1) iterative space.",
        canonical_topics=("bst", "trees"),
        bug_categories=("logic", "tle", "re_null"),
        keywords=("bst", "lca", "split point", "binary search tree"),
    ),
    LectureResource(
        title="Validate Binary Search Tree — Min/Max Bounds DFS (LC 98)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=s6ATEkipzow",
        why="Fixes the classic bug of checking only immediate children instead of full (low, high) subtree bounds.",
        canonical_topics=("bst", "trees"),
        bug_categories=("logic", "overflow", "off_by_one"),
        keywords=("validate bst", "bst", "bounds", "inorder", "strictly", "int_min", "int_max"),
        languages=("python",),
    ),
    LectureResource(
        title="Binary Lifting — Kth Ancestor & O(log N) Tree LCA",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=oib-XsjFa-M",
        why="Fixes O(N*Q) tree-query TLE using 2^j jump tables and depth alignment.",
        canonical_topics=("trees",),
        bug_categories=("tle", "off_by_one", "re_null"),
        keywords=("binary lifting", "kth ancestor", "jump pointer", "lca", "tree queries"),
        languages=("c++",),
    ),
    LectureResource(
        title="Implement Trie / Prefix Tree (LC 208)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=oobqoCJlHA0",
        why="Fixes missing end-of-word flags (search vs startsWith) and Trie node memory layout.",
        canonical_topics=("trie", "strings"),
        bug_categories=("logic", "mle", "base_case"),
        keywords=("trie", "prefix tree", "startswith", "word search", "autocomplete", "is_end"),
        languages=("python",),
    ),

    # ---------------- GRAPHS ----------------
    LectureResource(
        title="Graph Theory Full Course (BFS, DFS, DAGs, Shortest Paths & MST)",
        channel="William Fiset",
        url="https://www.youtube.com/watch?v=09_LlHjoEiY",
        why="Comprehensive reference for adjacency lists, visited invariants, and picking the right graph algorithm.",
        canonical_topics=("graphs",),
        bug_categories=("re_null", "logic", "tle"),
        keywords=("graph", "adjacency", "connected component", "bfs", "dfs", "grid"),
    ),
    LectureResource(
        title="G-11: Detect a Cycle in an Undirected Graph using BFS",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=BPlrALf1LDU",
        why="Fixes false cycle detection on undirected edges by tracking (node, parent) in the BFS queue.",
        canonical_topics=("graphs",),
        bug_categories=("logic", "tle", "infinite_loop"),
        keywords=("undirected", "cycle", "bfs", "parent", "visited"),
    ),
    LectureResource(
        title="G-12: Detect a Cycle in an Undirected Graph using DFS",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=zQ3zgFypzX4",
        why="Fixes parent-edge checks and disconnected component loops in recursive DFS.",
        canonical_topics=("graphs",),
        bug_categories=("logic", "recursion_stack", "infinite_loop"),
        keywords=("undirected", "cycle", "dfs", "parent", "component"),
    ),
    LectureResource(
        title="G-17: Bipartite Graph Coloring (BFS)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=-vu34sct1g8",
        why="Explains 2-coloring invariants, odd-cycle detection, and checking every disconnected component.",
        canonical_topics=("graphs",),
        bug_categories=("logic", "base_case"),
        keywords=("bipartite", "2-color", "odd cycle", "coloring", "two groups"),
    ),
    LectureResource(
        title="G-21: Topological Sort Algorithm (DFS Post-Order)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=5lZ0iJMrUMk",
        why="Explains why nodes must be pushed on DFS exit (post-order), not entry, to produce a valid DAG order.",
        canonical_topics=("graphs",),
        bug_categories=("logic", "state_transition"),
        keywords=("topological", "topo", "dag", "postorder", "stack", "dependency"),
    ),
    LectureResource(
        title="G-23: Cycle in Directed Graph & Kahn's Algorithm (BFS Topo Sort)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=iTBaI90lpDQ",
        why="Fixes directed cycle detection using indegrees (Kahn's BFS) without DFS recursion depth limits.",
        canonical_topics=("graphs",),
        bug_categories=("logic", "re_null", "recursion_stack"),
        keywords=("directed", "cycle", "kahn", "indegree", "topological", "course"),
    ),
    LectureResource(
        title="Course Schedule — Directed Graph Cycle Detection (LC 207)",
        channel="NeetCode",
        url="https://www.youtube.com/watch?v=EgI5nU9etnU",
        why="Clarifies 3-state DFS (unvisited / visiting / visited) so cross-edges aren't mistaken for cycles.",
        canonical_topics=("graphs",),
        bug_categories=("logic", "tle", "infinite_loop"),
        keywords=("course schedule", "prerequisite", "visiting", "path visited", "3-state", "directed cycle"),
        languages=("python",),
    ),

    # ---------------- SHORTEST PATHS ----------------
    LectureResource(
        title="3.6 Dijkstra's Algorithm — Single Source Shortest Path",
        channel="Abdul Bari",
        url="https://www.youtube.com/watch?v=XB4MIexjvY0",
        why="Explains greedy relaxation, stale priority-queue entries, and why negative edges break Dijkstra.",
        canonical_topics=("shortest_path", "graphs"),
        bug_categories=("tle", "logic", "overflow"),
        keywords=("dijkstra", "shortest path", "weighted", "relax", "priority queue", "non-negative"),
    ),
    LectureResource(
        title="G-41: Bellman-Ford Algorithm (Negative Weights & Negative Cycles)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=0vVofAhAYjc",
        why="Covers relaxing all edges V-1 times and running the V-th pass to detect negative cycles.",
        canonical_topics=("shortest_path", "graphs"),
        bug_categories=("logic", "overflow", "off_by_one"),
        keywords=("bellman", "negative weight", "negative cycle", "v-1", "flights"),
    ),
    LectureResource(
        title="G-42: Floyd-Warshall All-Pairs Shortest Path",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=YbY8cVwWAvw",
        why="Fixes the classic loop-order bug: intermediate node k MUST be the outermost loop.",
        canonical_topics=("shortest_path", "graphs", "dp"),
        bug_categories=("logic", "overflow", "state_transition"),
        keywords=("floyd", "warshall", "all pairs", "k outermost", "inf + inf"),
    ),

    # ---------------- DSU & MST ----------------
    LectureResource(
        title="G-46: Disjoint Set Union (Union by Rank/Size & Path Compression)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=aBxjDBC4M1U",
        why="Fixes O(N) DSU TLE and clarifies connecting ultimate parents rather than raw nodes.",
        canonical_topics=("dsu_mst", "graphs"),
        bug_categories=("tle", "logic", "re_null"),
        keywords=("dsu", "union find", "disjoint set", "path compression", "rank", "ultimate parent"),
    ),
    LectureResource(
        title="3.5 Prim's & Kruskal's Minimum Spanning Tree Algorithms",
        channel="Abdul Bari",
        url="https://www.youtube.com/watch?v=4ZlRH0eK-qQ",
        why="Compares edge-sorting (Kruskal + DSU) vs heap-based (Prim) MSTs and disconnected graph checks.",
        canonical_topics=("dsu_mst", "graphs"),
        bug_categories=("logic", "tle"),
        keywords=("mst", "spanning tree", "kruskal", "prim", "minimum cost"),
    ),
    LectureResource(
        title="Data Structures Easy to Advanced Course (DSU, Fenwick, Heap, BST, Hash Table)",
        channel="William Fiset",
        url="https://www.youtube.com/watch?v=RBSGKlAvoiM",
        why="Clean implementation reference for core data structure invariants and amortized bounds.",
        canonical_topics=("design", "heaps", "dsu_mst"),
        bug_categories=("re_null", "mle", "tle"),
        keywords=("data structure", "amortized", "invariant", "implementation"),
    ),

    # ---------------- DYNAMIC PROGRAMMING ----------------
    LectureResource(
        title="Dynamic Programming Lecture #1 — Iteration vs Recursion + Memoization",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=YBSt1jYwVfU",
        why="Fixes exponential TLE, state-definition ambiguity, and recursion-depth stack overflows.",
        canonical_topics=("dp",),
        bug_categories=("tle", "recursion_stack", "mle", "state_transition", "base_case", "logic"),
        keywords=("dp", "memo", "tabulation", "state", "transition", "fibonacci", "coin change"),
        languages=("c++", "python"),
    ),
    LectureResource(
        title="4. Principle of Optimality — Greedy vs Dynamic Programming",
        channel="Abdul Bari",
        url="https://www.youtube.com/watch?v=5dRGRueKU3M",
        why="Explains when greedy fails and why optimal substructure + overlapping subproblems require DP.",
        canonical_topics=("dp", "intervals_greedy"),
        bug_categories=("logic", "state_transition"),
        keywords=("optimal substructure", "greedy fails", "overlapping", "principle of optimality"),
    ),
    LectureResource(
        title="DP 8: Grid Unique Paths — All 2D Grid DP Techniques",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=sdE0A2Oxofw",
        why="Fixes grid boundary base cases, obstacle cells, and 2D -> 1D space optimization bugs.",
        canonical_topics=("dp",),
        bug_categories=("off_by_one", "base_case", "mle", "logic", "re_null"),
        keywords=("grid", "matrix", "unique paths", "min path", "obstacle", "2d dp"),
    ),
    LectureResource(
        title="DP 19: 0/1 Knapsack — Recursion to 1D Space-Optimized DP",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=GqOmJHQZivw",
        why="Fixes the reverse-weight loop invariant (why 0/1 iterates w backwards while unbounded iterates forwards).",
        canonical_topics=("dp",),
        bug_categories=("logic", "state_transition", "mle", "tle"),
        keywords=("knapsack", "subset sum", "partition", "take", "not take", "weight", "0/1"),
    ),
    LectureResource(
        title="DP 25: Longest Common Subsequence (DP on Strings)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=NPZn9jBrX8U",
        why="Fixes 1-based index shifting in string DP tables (LCS, edit distance, palindrome subsequence).",
        canonical_topics=("dp", "strings"),
        bug_categories=("off_by_one", "base_case", "state_transition", "logic"),
        keywords=("lcs", "subsequence", "edit distance", "palindrome", "string dp", "shift index"),
    ),
    LectureResource(
        title="DP 41: Longest Increasing Subsequence (State & Transitions)",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=ekcwMsSIzVc",
        why="Clarifies prev-index shifting (avoiding -1 index errors) and O(N log N) patience sorting.",
        canonical_topics=("dp",),
        bug_categories=("off_by_one", "tle", "state_transition", "logic"),
        keywords=("lis", "increasing subsequence", "prev", "patience", "strictly increasing"),
    ),

    # ---------------- RECURSION & BACKTRACKING ----------------
    LectureResource(
        title="L13: Permutations & Backtracking State Rollback",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=f2ic2Rsc9pU",
        why="Fixes missing un-choose / swap-back steps and shared-list mutation bugs in backtracking.",
        canonical_topics=("backtracking",),
        bug_categories=("mutation", "base_case", "logic", "recursion_stack", "tle"),
        keywords=("backtrack", "permutation", "subset", "combination", "n-queens", "undo", "swap", "copy"),
    ),

    # ---------------- STRINGS & PATTERN MATCHING ----------------
    LectureResource(
        title="9.1 Knuth-Morris-Pratt (KMP) String Matching Algorithm",
        channel="Abdul Bari",
        url="https://www.youtube.com/watch?v=V5-7GzOfADQ",
        why="Explains prefix-function fallback transitions to eliminate O(N*M) naive string-search TLE.",
        canonical_topics=("strings",),
        bug_categories=("tle", "off_by_one", "logic"),
        keywords=("kmp", "lps", "prefix function", "pattern matching", "needle", "haystack"),
    ),
    LectureResource(
        title="KMP Pattern Matching & LPS Array Walkthrough",
        channel="Tushar Roy",
        url="https://www.youtube.com/watch?v=GTJr8OvyEVQ",
        why="Step-by-step dry run of building the LPS array without off-by-one fallback loops.",
        canonical_topics=("strings",),
        bug_categories=("off_by_one", "logic", "infinite_loop"),
        keywords=("lps", "kmp", "longest prefix suffix", "border", "substring search"),
    ),

    # ---------------- RANGE QUERIES ----------------
    LectureResource(
        title="Segment Tree: Build, Point Update & Range Query",
        channel="take U forward (Striver)",
        url="https://www.youtube.com/watch?v=-dUiRtJ8ot0",
        why="Fixes 4*N array sizing, mid-split bounds, and partial vs complete overlap conditions.",
        canonical_topics=("range_queries",),
        bug_categories=("re_null", "off_by_one", "tle", "logic"),
        keywords=("segment tree", "seg tree", "lazy", "range query", "4*n", "point update"),
    ),
    LectureResource(
        title="Segment Tree Implementation (CSES Range Queries)",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=2FShdqn-Oz8",
        why="Clean iterative/recursive C++ segment tree template avoiding slow recursion overhead.",
        canonical_topics=("range_queries",),
        bug_categories=("tle", "off_by_one", "re_null"),
        keywords=("segment tree", "iterative segtree", "cses", "range sum", "range min"),
        languages=("c++",),
    ),
    LectureResource(
        title="Fenwick Tree / Binary Indexed Tree (BIT)",
        channel="Tushar Roy",
        url="https://www.youtube.com/watch?v=CWDQJGaN1gY",
        why="Fixes the classic 0-index infinite loop (i += i & -i requires 1-based indexing).",
        canonical_topics=("range_queries",),
        bug_categories=("tle", "infinite_loop", "off_by_one", "logic"),
        keywords=("fenwick", "binary indexed tree", "bit", "i & -i", "inversion count"),
    ),
    LectureResource(
        title="Sparse Table & RMQ (O(1) Static Range Minimum Query)",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=0jWeUdxrGm4",
        why="Fixes log2 table sizing and overlapping power-of-2 intervals for static RMQ / GCD queries.",
        canonical_topics=("range_queries",),
        bug_categories=("tle", "off_by_one", "re_null"),
        keywords=("sparse table", "rmq", "range minimum", "idempotent", "log2"),
        languages=("c++",),
    ),

    # ---------------- NUMBER THEORY, MODULO & BITSETS ----------------
    LectureResource(
        title="Computations Modulo P (10^9 + 7) in Competitive Programming",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=-OPohCQqi_E",
        why="Fixes negative modulo in C++ ((a - b) % M + M) % M and intermediate multiplication overflow.",
        canonical_topics=("math_number_theory",),
        bug_categories=("overflow", "logic"),
        keywords=("mod", "modulo", "1e9+7", "1000000007", "998244353", "negative mod"),
        languages=("c++",),
        cross_topic_bug=True,
    ),
    LectureResource(
        title="Binary Exponentiation — Computing a^b mod m in O(log b)",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=L-Wzglnm4dM",
        why="Replaces O(b) loops and imprecise pow() floats with exact integer modular exponentiation.",
        canonical_topics=("math_number_theory",),
        bug_categories=("tle", "overflow", "logic"),
        keywords=("binary exponentiation", "power", "pow", "fast power", "modpow", "a^b"),
        languages=("c++",),
    ),
    LectureResource(
        title="Binary Exponentiation: Iterative Method (CP Course)",
        channel="Luv",
        url="https://www.youtube.com/watch?v=K8mJ27S72v0",
        why="Shows bit-by-bit iterative exponentiation avoiding recursion overhead and 32-bit overflow.",
        canonical_topics=("math_number_theory", "bit_manipulation"),
        bug_categories=("overflow", "tle"),
        keywords=("iterative power", "binary exponentiation", "1ll", "a*a % m"),
        languages=("c++",),
    ),
    LectureResource(
        title="Modular Division & Fermat's Little Theorem (Modular Inverse)",
        channel="Luv",
        url="https://www.youtube.com/watch?v=Gd9w8m-klho",
        why="Fixes wrong (a / b) % M bugs by multiplying with b^(M-2) % M for prime modulus M.",
        canonical_topics=("math_number_theory",),
        bug_categories=("logic", "overflow"),
        keywords=("modular inverse", "fermat", "division", "ncr", "combinatorics", "binomial"),
        languages=("c++",),
    ),
    LectureResource(
        title="Sieve of Eratosthenes & Prime Factorization Patterns",
        channel="Luv",
        url="https://www.youtube.com/watch?v=Dg5D-k1rUgY",
        why="Replaces O(Q * sqrt(N)) prime checks with O(N log log N) sieve & smallest prime factor (SPF).",
        canonical_topics=("math_number_theory",),
        bug_categories=("tle", "mle", "off_by_one"),
        keywords=("sieve", "prime", "spf", "divisor", "factorization", "gcd"),
        languages=("c++",),
    ),
    LectureResource(
        title="C++ Bitsets & Bitwise Speedups in Competitive Programming",
        channel="Errichto",
        url="https://www.youtube.com/watch?v=jqJ5s077OKo",
        why="Explains bitset/64-word speedups (O(N^2 / 64)) and bitwise pitfalls like 1LL << i.",
        canonical_topics=("bit_manipulation",),
        bug_categories=("tle", "overflow", "logic"),
        keywords=("bitset", "bitwise", "xor", "shift", "mask", "1ll", "popcount"),
        languages=("c++",),
    ),

    # ---------------- UNIVERSAL BUG GUIDES (CROSS-TOPIC SAFE) ----------------
    LectureResource(
        title="Overflow, Precision Errors & Calculation Order in C++",
        channel="Luv",
        url="https://www.youtube.com/watch?v=9S-b52CSCbQ",
        why="Fixes silent 32-bit int overflow (int * int before assigning to long long) and double precision bugs.",
        canonical_topics=("fundamentals", "math_number_theory"),
        bug_categories=("overflow",),
        keywords=("overflow", "long long", "1ll", "int32", "double", "precision", "10^9", "1000000000"),
        languages=("c++",),
        cross_topic_bug=True,
    ),
    LectureResource(
        title="1.5.1 Time Complexity Analysis (Fixing TLE from Constraints)",
        channel="Abdul Bari",
        url="https://www.youtube.com/watch?v=9TlHvipP5yA",
        why="Shows how to compute exact loop complexity and map N constraints to O(N) / O(N log N) targets.",
        canonical_topics=("fundamentals",),
        bug_categories=("tle",),
        keywords=("tle", "time complexity", "big o", "nested loop", "n^2", "10^5"),
        cross_topic_bug=True,
    ),
)


def _norm(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _canonicalize_topics(raw_topic: str | None) -> set[str]:
    """Resolve raw UI/LLM topic string to canonical domain ID(s) without loose substring leaks."""
    t = _norm(raw_topic)
    if not t or t in ("general / other", "general", "other"):
        return set()
    if t in TOPIC_ALIASES:
        return set(TOPIC_ALIASES[t])
    matched: set[str] = set()
    for alias in sorted(TOPIC_ALIASES, key=len, reverse=True):
        if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", t):
            matched.update(TOPIC_ALIASES[alias])
            break
    return matched


def _canonicalize_bugs(raw_bug: str | None) -> set[str]:
    b = _norm(raw_bug)
    if not b:
        return set()
    tags: set[str] = set()
    for tag, needles in BUG_PATTERNS:
        if any(n in b for n in needles):
            tags.add(tag)
    return tags


def _keyword_hit(keyword: str, blob: str) -> bool:
    """Word boundaries for short alphanumeric tokens; exact substring for symbols/phrases."""
    kw = keyword.lower().strip()
    if not kw or not blob:
        return False
    if kw.isalnum() and len(kw) <= 5:
        return bool(re.search(rf"\b{re.escape(kw)}\b", blob))
    return kw in blob


def _safe_url(url: str) -> bool:
    return url.startswith("https://www.youtube.com/watch?v=")


def match_lectures_for_weaknesses(weaknesses: list[dict], limit: int = 5) -> list[dict]:
    """Precision-first 2-pass matcher: breadth across topics first, depth for multi-card topics."""
    ranked_per_bucket: list[tuple[dict, list[tuple[int, int, LectureResource]]]] = []

    for w in weaknesses:
        raw_topic = w.get("topic") or ""
        canon_topics = _canonicalize_topics(raw_topic)
        bug_tags = _canonicalize_bugs(w.get("bug_category"))
        blob = _norm(w.get("context_text") if canon_topics else f"{raw_topic} {w.get('context_text') or ''}")
        lang = _norm(w.get("language"))

        candidates: list[tuple[int, int, LectureResource]] = []
        for res in CATALOG:
            if not _safe_url(res.url):
                continue

            topic_match = bool(canon_topics) and any(t in canon_topics for t in res.canonical_topics)
            bug_match = bool(bug_tags) and any(b in bug_tags for b in res.bug_categories)
            kw_hits = sum(1 for kw in res.keywords if _keyword_hit(kw, blob))

            if canon_topics:
                if not topic_match and not (res.cross_topic_bug and bug_match):
                    continue
            else:
                if kw_hits < 2 and not (res.cross_topic_bug and bug_match and kw_hits >= 1):
                    continue

            score = 0
            if topic_match:
                score += 14
            if res.cross_topic_bug and bug_match:
                if kw_hits >= 2:
                    score += 18
                elif kw_hits == 1:
                    score += 12
                else:
                    score += 6
            elif bug_match:
                score += 4

            score += min(kw_hits * 5, 20)
            if lang and res.languages and lang in res.languages:
                score += 2

            if score >= 12:
                candidates.append((score, kw_hits, res))

        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if candidates:
            ranked_per_bucket.append((w, candidates))

    recommendations: list[dict] = []
    seen_urls: set[str] = set()

    def _emit(w: dict, res: LectureResource) -> None:
        seen_urls.add(res.url)
        recommendations.append(
            {
                "topic": w.get("topic") or "General",
                "bug_category": w.get("bug_category") or "Logic / Edge Case",
                "card_count": int(w.get("card_count") or 1),
                "struggle_score": round(float(w.get("struggle_score") or 1.0), 2),
                "title": res.title,
                "channel": res.channel,
                "url": res.url,
                "why": res.why,
            }
        )

    # Pass 1: 1 best lecture per distinct weakness (breadth across user history)
    for w, candidates in ranked_per_bucket:
        if len(recommendations) >= limit:
            break
        for _score, _kw, res in candidates:
            if res.url not in seen_urls:
                _emit(w, res)
                break

    # Pass 2: Up to 1 extra lecture for multi-card buckets with distinct keyword hits (depth)
    if len(recommendations) < limit:
        for w, candidates in ranked_per_bucket:
            if len(recommendations) >= limit:
                break
            if int(w.get("card_count") or 1) < 2:
                continue
            for score, kw_hits, res in candidates:
                if res.url not in seen_urls and score >= 18 and kw_hits >= 1:
                    _emit(w, res)
                    break

    return recommendations