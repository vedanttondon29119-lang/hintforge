"""Auto-harness for LeetCode-style `class Solution` snippets in C++ and Python.

Supports primitives, strings, nested vectors/lists, ListNode*, and TreeNode*
(level-order JSON arrays). Emits `#line 1 "solution.cpp"` for C++ so g++ reports
exact 1-based editor line numbers.
"""
import ast
import json
import re


class Unsupported(ValueError):
    """Raised when a class Solution signature cannot be auto-wrapped safely."""


def compact(text: str) -> str:
    """Compact JSON-like expected output so `[1, 2]` matches `[1,2]`."""
    raw = (text or "").strip()
    if not raw:
        return ""
    try:
        return json.dumps(json.loads(raw), separators=(",", ":"))
    except ValueError:
        return raw


def _strip_cpp_comments(code: str) -> str:
    out = []
    i, n = 0, len(code)
    in_str = None
    while i < n:
        ch = code[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(code[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
        elif ch in ('"', "'"):
            in_str = ch
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and code[i + 1] == "/":
            while i < n and code[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and code[i + 1] == "*":
            i += 2
            while i + 1 < n and not (code[i] == "*" and code[i + 1] == "/"):
                if code[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_top_level_commas(s: str) -> list[str]:
    parts, cur, depth = [], [], 0
    for ch in s:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            item = "".join(cur).strip()
            if item:
                parts.append(item)
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _normalize_cpp_type(raw_type: str) -> str:
    t = re.sub(r"\bconst\b", "", raw_type).replace("&", "").strip()
    t = re.sub(r"\bstd::", "", t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s*<\s*", "<", t)
    t = re.sub(r"\s*>\s*", ">", t)
    t = re.sub(r"\s*\*", "*", t)
    return t.strip()


_SUPPORTED_CPP_TYPES = {
    "int", "long long", "double", "bool", "char", "string",
    "vector<int>", "vector<long long>", "vector<double>", "vector<bool>", "vector<char>", "vector<string>",
    "vector<vector<int>>", "vector<vector<char>>", "vector<vector<string>>",
    "ListNode*", "TreeNode*", "void",
}


def _find_cpp_solution_method(code: str) -> tuple[str, str, list[tuple[str, str]]]:
    clean = _strip_cpp_comments(code)
    m = re.search(r"\bclass\s+Solution\b[^{]*\{", clean)
    if not m:
        raise Unsupported("No `class Solution` found.")

    start = m.end()
    depth = 1
    pos = start
    while pos < len(clean) and depth > 0:
        if clean[pos] == "{":
            depth += 1
        elif clean[pos] == "}":
            depth -= 1
        pos += 1
    body = clean[start : pos - 1]

    pub = re.search(r"\bpublic\s*:", body)
    pub_body = body[pub.end() :] if pub else body
    priv = re.search(r"\b(?:private|protected)\s*:", pub_body)
    if priv:
        pub_body = pub_body[: priv.start()]

    # Scan top-level method definitions inside public section
    sig_re = re.compile(r"([A-Za-z_][\w\s:<>*&]*?)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?:const\s*)?\{", re.DOTALL)
    for match in sig_re.finditer(pub_body):
        # Ensure we are at brace depth 0 within pub_body
        prefix = pub_body[: match.start()]
        if prefix.count("{") != prefix.count("}"):
            continue
        ret_raw, name, params_raw = match.group(1), match.group(2), match.group(3)
        if name in ("Solution", "if", "for", "while", "switch"):
            continue
        ret_type = _normalize_cpp_type(ret_raw)
        if ret_type not in _SUPPORTED_CPP_TYPES:
            raise Unsupported(f"Unsupported C++ return type `{ret_type}` for auto-wrap. Add a custom main() to run.")

        params: list[tuple[str, str]] = []
        if params_raw.strip() and params_raw.strip() != "void":
            for p in _split_top_level_commas(params_raw):
                p_no_default = p.split("=", 1)[0].strip()
                pm = re.match(r"^(.*?)([A-Za-z_]\w*)$", p_no_default)
                if not pm:
                    raise Unsupported(f"Could not parse C++ parameter `{p}`.")
                ptype = _normalize_cpp_type(pm.group(1))
                pname = pm.group(2)
                if ptype not in _SUPPORTED_CPP_TYPES or ptype == "void":
                    raise Unsupported(f"Unsupported C++ parameter type `{ptype}` for auto-wrap. Add a custom main() to run.")
                params.append((ptype, pname))
        return ret_type, name, params

    raise Unsupported("No public method found inside `class Solution`.")


_CPP_HARNESS_PREAMBLE = r"""#include <bits/stdc++.h>
using namespace std;

#ifndef HF_LISTNODE_DEFINED
struct ListNode {
    int val;
    ListNode *next;
    ListNode() : val(0), next(nullptr) {}
    ListNode(int x) : val(x), next(nullptr) {}
    ListNode(int x, ListNode *next) : val(x), next(next) {}
};
#endif

#ifndef HF_TREENODE_DEFINED
struct TreeNode {
    int val;
    TreeNode *left;
    TreeNode *right;
    TreeNode() : val(0), left(nullptr), right(nullptr) {}
    TreeNode(int x) : val(x), left(nullptr), right(nullptr) {}
    TreeNode(int x, TreeNode *left, TreeNode *right) : val(x), left(left), right(right) {}
};
#endif
"""

_CPP_HARNESS_IO = r"""
namespace _hf {
string trim(const string& s) {
    size_t a = s.find_first_not_of(" \t\r\n");
    if (a == string::npos) return "";
    size_t b = s.find_last_not_of(" \t\r\n");
    return s.substr(a, b - a + 1);
}
string next_line() {
    string line;
    while (getline(cin, line)) {
        line = trim(line);
        if (!line.empty()) return line;
    }
    return "";
}
vector<string> split_json_array(const string& s) {
    string t = trim(s);
    if (t.size() < 2 || t.front() != '[' || t.back() != ']') return {};
    t = t.substr(1, t.size() - 2);
    vector<string> out;
    string cur;
    int depth = 0;
    bool in_str = false;
    for (size_t i = 0; i < t.size(); ++i) {
        char c = t[i];
        if (in_str) {
            cur.push_back(c);
            if (c == '\\' && i + 1 < t.size()) { cur.push_back(t[++i]); continue; }
            if (c == '"') in_str = false;
        } else {
            if (c == '"') { in_str = true; cur.push_back(c); }
            else if (c == '[' || c == '{') { depth++; cur.push_back(c); }
            else if (c == ']' || c == '}') { depth--; cur.push_back(c); }
            else if (c == ',' && depth == 0) { out.push_back(trim(cur)); cur.clear(); }
            else cur.push_back(c);
        }
    }
    if (!trim(cur).empty()) out.push_back(trim(cur));
    return out;
}
string unquote(const string& s) {
    string t = trim(s);
    if (t.size() >= 2 && ((t.front() == '"' && t.back() == '"') || (t.front() == '\'' && t.back() == '\''))) {
        string out;
        for (size_t i = 1; i + 1 < t.size(); ++i) {
            if (t[i] == '\\' && i + 2 < t.size()) {
                char n = t[++i];
                if (n == 'n') out.push_back('\n');
                else if (n == 't') out.push_back('\t');
                else out.push_back(n);
            } else out.push_back(t[i]);
        }
        return out;
    }
    return t;
}
template<typename T> T parse(const string& s);
template<> int parse<int>(const string& s) { return stoi(trim(s)); }
template<> long long parse<long long>(const string& s) { return stoll(trim(s)); }
template<> double parse<double>(const string& s) { return stod(trim(s)); }
template<> bool parse<bool>(const string& s) { string t = trim(s); return t == "true" || t == "1" || t == "True"; }
template<> char parse<char>(const string& s) { string u = unquote(s); return u.empty() ? '\0' : u[0]; }
template<> string parse<string>(const string& s) { return unquote(s); }
template<> vector<int> parse<vector<int>>(const string& s) { vector<int> v; for (auto& x : split_json_array(s)) v.push_back(parse<int>(x)); return v; }
template<> vector<long long> parse<vector<long long>>(const string& s) { vector<long long> v; for (auto& x : split_json_array(s)) v.push_back(parse<long long>(x)); return v; }
template<> vector<double> parse<vector<double>>(const string& s) { vector<double> v; for (auto& x : split_json_array(s)) v.push_back(parse<double>(x)); return v; }
template<> vector<bool> parse<vector<bool>>(const string& s) { vector<bool> v; for (auto& x : split_json_array(s)) v.push_back(parse<bool>(x)); return v; }
template<> vector<char> parse<vector<char>>(const string& s) { vector<char> v; for (auto& x : split_json_array(s)) v.push_back(parse<char>(x)); return v; }
template<> vector<string> parse<vector<string>>(const string& s) { vector<string> v; for (auto& x : split_json_array(s)) v.push_back(parse<string>(x)); return v; }
template<> vector<vector<int>> parse<vector<vector<int>>>(const string& s) { vector<vector<int>> v; for (auto& x : split_json_array(s)) v.push_back(parse<vector<int>>(x)); return v; }
template<> vector<vector<char>> parse<vector<vector<char>>>(const string& s) { vector<vector<char>> v; for (auto& x : split_json_array(s)) v.push_back(parse<vector<char>>(x)); return v; }
template<> vector<vector<string>> parse<vector<vector<string>>>(const string& s) { vector<vector<string>> v; for (auto& x : split_json_array(s)) v.push_back(parse<vector<string>>(x)); return v; }
template<> ListNode* parse<ListNode*>(const string& s) {
    ListNode dummy(0); ListNode* cur = &dummy;
    for (auto& x : split_json_array(s)) { cur->next = new ListNode(parse<int>(x)); cur = cur->next; }
    return dummy.next;
}
template<> TreeNode* parse<TreeNode*>(const string& s) {
    auto items = split_json_array(s);
    if (items.empty() || items[0] == "null" || items[0] == "None") return nullptr;
    TreeNode* root = new TreeNode(parse<int>(items[0]));
    queue<TreeNode*> q; q.push(root);
    size_t i = 1;
    while (!q.empty() && i < items.size()) {
        TreeNode* node = q.front(); q.pop();
        if (i < items.size() && items[i] != "null" && items[i] != "None") {
            node->left = new TreeNode(parse<int>(items[i])); q.push(node->left);
        }
        i++;
        if (i < items.size() && items[i] != "null" && items[i] != "None") {
            node->right = new TreeNode(parse<int>(items[i])); q.push(node->right);
        }
        i++;
    }
    return root;
}

string fmt(int v) { return to_string(v); }
string fmt(long long v) { return to_string(v); }
string fmt(double v) { ostringstream oss; oss << setprecision(10) << v; return oss.str(); }
string fmt(bool v) { return v ? "true" : "false"; }
string fmt(char v) { return string("\"") + v + "\""; }
string fmt(const string& v) {
    string out = "\"";
    for (char c : v) { if (c == '"' || c == '\\') out.push_back('\\'); out.push_back(c); }
    return out + "\"";
}
template<typename T> string fmt(const vector<T>& v) {
    string out = "[";
    for (size_t i = 0; i < v.size(); ++i) { if (i) out += ","; out += fmt(v[i]); }
    return out + "]";
}
string fmt(const vector<bool>& v) {
    string out = "[";
    for (size_t i = 0; i < v.size(); ++i) { if (i) out += ","; out += fmt(bool(v[i])); }
    return out + "]";
}
string fmt(ListNode* head) {
    string out = "[";
    int guard = 0;
    while (head && guard++ < 100000) { if (out.size() > 1) out += ","; out += to_string(head->val); head = head->next; }
    return out + "]";
}
string fmt(TreeNode* root) {
    if (!root) return "[]";
    vector<string> vals;
    queue<TreeNode*> q; q.push(root);
    int guard = 0;
    while (!q.empty() && guard++ < 100000) {
        TreeNode* n = q.front(); q.pop();
        if (!n) { vals.push_back("null"); continue; }
        vals.push_back(to_string(n->val));
        q.push(n->left); q.push(n->right);
    }
    while (!vals.empty() && vals.back() == "null") vals.pop_back();
    string out = "[";
    for (size_t i = 0; i < vals.size(); ++i) { if (i) out += ","; out += vals[i]; }
    return out + "]";
}
} // namespace _hf
"""


def _wrap_cpp(code: str) -> str | None:
    if "main(" in code.replace(" ", ""):
        return None
    if not re.search(r"\bclass\s+Solution\b", code):
        return None

    ret_type, method_name, params = _find_cpp_solution_method(code)
    read_lines = []
    arg_names = []
    for idx, (ptype, _pname) in enumerate(params):
        v = f"_arg{idx}"
        read_lines.append(f"    {ptype} {v} = _hf::parse<{ptype}>(_hf::next_line());")
        arg_names.append(v)

    call_expr = f"sol.{method_name}({', '.join(arg_names)})"
    if ret_type == "void":
        if not arg_names:
            body_call = f"    {call_expr};\n"
        else:
            body_call = f"    {call_expr};\n    cout << _hf::fmt({arg_names[0]}) << \"\\n\";\n"
    else:
        body_call = f"    auto _res = {call_expr};\n    cout << _hf::fmt(_res) << \"\\n\";\n"

    preamble = _CPP_HARNESS_PREAMBLE
    if re.search(r"\bstruct\s+ListNode\b", code):
        preamble = "#define HF_LISTNODE_DEFINED\n" + preamble
    if re.search(r"\bstruct\s+TreeNode\b", code):
        preamble = "#define HF_TREENODE_DEFINED\n" + preamble

    return (
        f"{preamble}\n"
        f'#line 1 "solution.cpp"\n'
        f"{code}\n"
        f"{_CPP_HARNESS_IO}\n"
        f"int main() {{\n"
        f"    ios::sync_with_stdio(false);\n"
        f"    cin.tie(nullptr);\n"
        f"    Solution sol;\n"
        f"{chr(10).join(read_lines)}\n"
        f"{body_call}"
        f"    return 0;\n"
        f"}}\n"
    )


_PY_HARNESS_HEADER = """from typing import List, Optional, Dict, Set, Tuple, Any
from collections import Counter, defaultdict, deque
import bisect, heapq, math, json, sys

class ListNode:
    def __init__(self, val=0, next=None):
        self.val = val
        self.next = next

class TreeNode:
    def __init__(self, val=0, left=None, right=None):
        self.val = val
        self.left = left
        self.right = right
"""

_PY_HARNESS_FOOTER = """
def _hf_to_listnode(arr):
    dummy = ListNode(0)
    cur = dummy
    for x in (arr or []):
        cur.next = ListNode(x)
        cur = cur.next
    return dummy.next

def _hf_from_listnode(head):
    out, guard = [], 0
    while head is not None and guard < 100000:
        out.append(head.val)
        head = head.next
        guard += 1
    return out

def _hf_to_treenode(arr):
    if not arr or arr[0] is None:
        return None
    root = TreeNode(arr[0])
    q = deque([root])
    i = 1
    while q and i < len(arr):
        node = q.popleft()
        if i < len(arr) and arr[i] is not None:
            node.left = TreeNode(arr[i])
            q.append(node.left)
        i += 1
        if i < len(arr) and arr[i] is not None:
            node.right = TreeNode(arr[i])
            q.append(node.right)
        i += 1
    return root

def _hf_from_treenode(root):
    if root is None:
        return []
    out, q, guard = [], deque([root]), 0
    while q and guard < 100000:
        n = q.popleft()
        guard += 1
        if n is None:
            out.append(None)
            continue
        out.append(n.val)
        q.append(n.left)
        q.append(n.right)
    while out and out[-1] is None:
        out.pop()
    return out

def _hf_parse_line(line, hint):
    val = json.loads(line)
    if "ListNode" in hint:
        return _hf_to_listnode(val)
    if "TreeNode" in hint:
        return _hf_to_treenode(val)
    return val

def _hf_format_out(val):
    if isinstance(val, ListNode):
        val = _hf_from_listnode(val)
    elif isinstance(val, TreeNode):
        val = _hf_from_treenode(val)
    return json.dumps(val, separators=(",", ":"))

if __name__ == "__main__":
    _lines = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
    _args = [_hf_parse_line(_lines[i], _HF_PARAM_HINTS[i]) for i in range(len(_HF_PARAM_HINTS))]
    _res = getattr(Solution(), _HF_METHOD_NAME)(*_args)
    if _res is None and _args:
        print(_hf_format_out(_args[0]))
    else:
        print(_hf_format_out(_res))
"""


def _wrap_python(code: str) -> str | None:
    if 'if __name__' in code:
        return None
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None

    sol_cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Solution"), None)
    if sol_cls is None:
        return None

    method = next(
        (n for n in sol_cls.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")),
        None,
    )
    if method is None:
        raise Unsupported("No public method found inside `class Solution`.")

    param_hints = []
    for arg in method.args.args[1:]:
        ann = ast.unparse(arg.annotation) if arg.annotation is not None else ""
        param_hints.append(ann)

    return (
        f"{_PY_HARNESS_HEADER}\n"
        f"{code}\n"
        f"_HF_METHOD_NAME = {method.name!r}\n"
        f"_HF_PARAM_HINTS = {param_hints!r}\n"
        f"{_PY_HARNESS_FOOTER}"
    )


def wrap(language: str, code: str) -> str | None:
    """Return wrapped source code if `class Solution` auto-wrap applies, else None."""
    if language == "C++":
        return _wrap_cpp(code)
    if language == "Python":
        return _wrap_python(code)
    return None
