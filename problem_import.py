"""SSRF-hardened problem importer for LeetCode, Codeforces, and CodeChef."""
import html
import ipaddress
import re
import socket
from urllib.parse import urlparse

import httpx

ALLOWED_HOSTS = {
    "leetcode.com",
    "www.leetcode.com",
    "codeforces.com",
    "www.codeforces.com",
    "codechef.com",
    "www.codechef.com",
}
MAX_RESPONSE_BYTES = 512 * 1024
MAX_STATEMENT_CHARS = 8000
FETCH_TIMEOUT = 8.0


class ImportFailed(ValueError):
    """Raised when a problem URL is rejected or cannot be parsed."""


def _validate_public_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ImportFailed("Only http(s) links from LeetCode, Codeforces, or CodeChef are supported.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise ImportFailed("Only LeetCode, Codeforces, and CodeChef links are supported.")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ImportFailed("Could not resolve problem host.") from exc
    for _fam, _type, _proto, _canon, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            raise ImportFailed("Blocked non-public host address.")
    return parsed.geturl()


def _html_to_text(raw_html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "", raw_html or "")
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|pre|h[1-6]|tr)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _bounded_request(method: str, url: str, **kwargs) -> httpx.Response:
    safe_url = _validate_public_url(url)
    headers = {"User-Agent": "HintForge/10.4 (+https://hintforge.local)"}
    headers.update(kwargs.pop("headers", {}))
    with httpx.Client(timeout=FETCH_TIMEOUT, follow_redirects=False) as client:
        resp = client.request(method, safe_url, headers=headers, **kwargs)
        if resp.is_redirect and "location" in resp.headers:
            next_url = _validate_public_url(resp.headers["location"])
            resp = client.request(method, next_url, headers=headers, **kwargs)
    if len(resp.content) > MAX_RESPONSE_BYTES:
        raise ImportFailed("Problem page exceeded size limit. Paste the statement manually.")
    if resp.status_code >= 400:
        raise ImportFailed(f"Site returned HTTP {resp.status_code}. Paste the problem statement manually.")
    return resp


def _import_leetcode(url: str) -> dict:
    m = re.search(r"/problems/([a-z0-9-]+)", urlparse(url).path.lower())
    if not m:
        raise ImportFailed("Could not find a LeetCode problem slug in that URL.")
    slug = m.group(1)
    query = (
        "query questionData($titleSlug: String!) { "
        "question(titleSlug: $titleSlug) { title content exampleTestcaseList } }"
    )
    resp = _bounded_request(
        "POST",
        "https://leetcode.com/graphql",
        json={"query": query, "variables": {"titleSlug": slug}},
        headers={"Content-Type": "application/json", "Referer": f"https://leetcode.com/problems/{slug}/"},
    )
    data = resp.json().get("data", {}).get("question")
    if not data or not data.get("content"):
        raise ImportFailed("LeetCode did not return the problem statement (may be premium). Paste it manually.")
    statement = _html_to_text(data["content"])
    tests = [{"stdin": tc, "expected_output": ""} for tc in (data.get("exampleTestcaseList") or [])[:10]]
    truncated = len(statement) > MAX_STATEMENT_CHARS
    return {"title": data.get("title") or slug, "statement": statement[:MAX_STATEMENT_CHARS], "tests": tests, "truncated": truncated}


def _import_codeforces(url: str) -> dict:
    resp = _bounded_request("GET", url)
    body = resp.text
    title_m = re.search(r'<div class="title">([^<]+)</div>', body)
    title = html.unescape(title_m.group(1)).strip() if title_m else "Codeforces Problem"
    stmt_m = re.search(r'<div class="problem-statement">(.*?)<div class="sample-tests">', body, re.DOTALL)
    statement = _html_to_text(stmt_m.group(1)) if stmt_m else _html_to_text(body)
    if not statement.strip():
        raise ImportFailed("Codeforces blocked automated fetch. Paste the statement manually.")
    inputs = re.findall(r'<div class="input">.*?<pre[^>]*>(.*?)</pre>', body, re.DOTALL)
    outputs = re.findall(r'<div class="output">.*?<pre[^>]*>(.*?)</pre>', body, re.DOTALL)
    tests = [
        {"stdin": _html_to_text(inp), "expected_output": _html_to_text(out)}
        for inp, out in zip(inputs[:10], outputs[:10])
    ]
    truncated = len(statement) > MAX_STATEMENT_CHARS
    return {"title": title[:160], "statement": statement[:MAX_STATEMENT_CHARS], "tests": tests, "truncated": truncated}


def _import_codechef(url: str) -> dict:
    m = re.search(r"/problems/([A-Za-z0-9_]+)", urlparse(url).path)
    if not m:
        raise ImportFailed("Could not find a CodeChef problem code in that URL.")
    code = m.group(1)
    resp = _bounded_request("GET", f"https://www.codechef.com/api/contests/PRACTICE/problems/{code}")
    data = resp.json()
    raw = data.get("body") or data.get("problemComponents", {}).get("statement") or ""
    statement = _html_to_text(raw)
    if not statement.strip():
        raise ImportFailed("CodeChef did not return a statement. Paste it manually.")
    title = data.get("problem_name") or code
    truncated = len(statement) > MAX_STATEMENT_CHARS
    return {"title": str(title)[:160], "statement": statement[:MAX_STATEMENT_CHARS], "tests": [], "truncated": truncated}


def import_problem(url: str) -> dict:
    safe_url = _validate_public_url(url)
    host = (urlparse(safe_url).hostname or "").lower()
    try:
        if "leetcode.com" in host:
            return _import_leetcode(safe_url)
        if "codeforces.com" in host:
            return _import_codeforces(safe_url)
        if "codechef.com" in host:
            return _import_codechef(safe_url)
    except ImportFailed:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise ImportFailed("Could not fetch problem from that link. Paste the statement manually.") from exc
    raise ImportFailed("Unsupported problem host.")
