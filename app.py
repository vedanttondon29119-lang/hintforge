import difflib
from typing import get_args

from langchain_core.messages import AIMessage, HumanMessage
import streamlit as st

from llm import extract_revision_card, stream_tutor_reply
from runner import run_code
from schemas import RevisionCard
from storage.db import (
    export_cards_markdown,
    get_cards,
    get_db_label,
    get_vault_stats,
    init_db,
    list_sessions,
    load_session,
    save_card,
    save_session,
    seed_demo_workspace,
    update_review_schedule,
)

st.set_page_config(page_title="HintForge", page_icon="🛠️", layout="wide")

st.markdown(
    """
    <style>
    textarea { font-family: "Consolas", "Fira Code", monospace !important; font-size: 0.9rem !important; }
    .level-pill { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.8rem; font-weight: 600; background: #1f2937; color: #f9fafb; }
    </style>
    """,
    unsafe_allow_html=True,
)

LANGUAGES = list(get_args(RevisionCard.model_fields["language"].annotation))
TOPICS = list(get_args(RevisionCard.model_fields["topic"].annotation))
BUG_CATEGORIES = list(get_args(RevisionCard.model_fields["bug_category"].annotation))
VERDICTS = [
    "Wrong Answer",
    "TLE",
    "Runtime Error",
    "Compile Error",
    "MLE",
    "Logic Check",
]
HINT_LABELS = {
    1: "Level 1 · Conceptual Nudge",
    2: "Level 2 · Narrow Down + Dry-Run",
    3: "Level 3 · Killer Test Case",
    4: "Level 4 · Minimal Fix Unlocked",
}
CODE_FENCE_MAP = {"C++": "cpp", "C": "c", "Python": "python"}

SAMPLE_PROBLEM = {
    "problem_title": "Upper Bound Binary Search",
    "language": "C++",
    "verdict": "TLE",
    "constraints": "N <= 1e5, 0 <= a[i] <= 1e9",
    "code_snippet": (
        "#include <iostream>\n"
        "#include <vector>\n"
        "using namespace std;\n\n"
        "int main() {\n"
        "    int n, target;\n"
        "    cin >> n >> target;\n"
        "    vector<int> a(n);\n"
        "    for (int i = 0; i < n; i++) cin >> a[i];\n\n"
        "    int l = 0, r = n - 1;\n"
        "    while (l < r) {\n"
        "        int mid = l + (r - l) / 2;\n"
        "        if (a[mid] <= target) l = mid;\n"
        "        else r = mid - 1;\n"
        "    }\n"
        "    cout << l << endl;\n"
        "    return 0;\n"
        "}\n"
    ),
    "runner_stdin": "2 5\n5 10\n",
}


def init_app() -> None:
    if not st.session_state.get("_db_initialized"):
        init_db()
        seed_demo_workspace("demo")
        st.session_state["_db_initialized"] = True

    defaults = {
        "workspace_id": "demo",
        "active_session_id": None,
        "problem_title": "",
        "language": "C++",
        "verdict": "Wrong Answer",
        "constraints": "",
        "code_snippet": "",
        "runner_stdin": "",
        "hint_level": 1,
        "messages": [],
        "draft_card": None,
        "open_card_modal": False,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def reset_session() -> None:
    st.session_state.active_session_id = None
    st.session_state.problem_title = ""
    st.session_state.language = "C++"
    st.session_state.verdict = "Wrong Answer"
    st.session_state.constraints = ""
    st.session_state.code_snippet = ""
    st.session_state.runner_stdin = ""
    st.session_state.hint_level = 1
    st.session_state.messages = []


def load_sample_problem() -> None:
    reset_session()
    for k, v in SAMPLE_PROBLEM.items():
        st.session_state[k] = v


def open_saved_session(session_id: int) -> None:
    data = load_session(session_id)
    if not data:
        return
    st.session_state.active_session_id = data["id"]
    st.session_state.problem_title = data["title"]
    st.session_state.language = data["language"] if data["language"] in LANGUAGES else "C++"
    st.session_state.verdict = data["verdict"] if data["verdict"] in VERDICTS else "Wrong Answer"
    st.session_state.constraints = data["constraints"]
    st.session_state.code_snippet = data["code_snippet"]
    st.session_state.hint_level = int(data["hint_level"])
    st.session_state.messages = data["messages"]


def make_unified_diff(buggy: str, fixed: str) -> str:
    diff_lines = difflib.unified_diff(
        buggy.splitlines(),
        fixed.splitlines(),
        fromfile="buggy",
        tofile="fixed",
        lineterm="",
    )
    return "\n".join(diff_lines) or "(No line differences)"


@st.dialog("Review & Save Revision Card", width="large")
def card_save_dialog() -> None:
    card: RevisionCard = st.session_state.draft_card
    if card is None:
        st.warning("No draft card found.")
        return

    with st.form("save_card_form"):
        title = st.text_input("Problem Title", value=card.problem_title)
        c1, c2, c3 = st.columns(3)
        topic = c1.selectbox("Topic", TOPICS, index=TOPICS.index(card.topic))
        bug_cat = c2.selectbox("Bug Category", BUG_CATEGORIES, index=BUG_CATEGORIES.index(card.bug_category))
        lang = c3.selectbox("Language", LANGUAGES, index=LANGUAGES.index(card.language))

        buggy = st.text_area("Minimal Buggy Snippet", value=card.buggy_snippet, height=110)
        fixed = st.text_area("Minimal Fixed Snippet", value=card.fixed_snippet, height=110)
        killer = st.text_input("Killer Test Case", value=card.killer_test_case)
        rule = st.text_input("One-Line Rule", value=card.one_line_rule)
        complexity = st.text_input("Complexity Note", value=card.complexity_note)
        due_today = st.checkbox("Mark due today for immediate review", value=False)

        submitted = st.form_submit_button("Save to Revision Vault", type="primary", use_container_width=True)

    if submitted:
        final_card = RevisionCard(
            problem_title=title.strip() or "Untitled Problem",
            topic=topic,
            bug_category=bug_cat,
            language=lang,
            buggy_snippet=buggy.strip(),
            fixed_snippet=fixed.strip(),
            killer_test_case=killer.strip(),
            one_line_rule=rule.strip(),
            complexity_note=complexity.strip(),
        )
        save_card(st.session_state.workspace_id, final_card, due_today=due_today)
        st.session_state.draft_card = None
        st.session_state.open_card_modal = False
        st.toast("Saved Revision Card to Vault!")
        st.rerun()


@st.fragment
def render_code_runner() -> None:
    with st.expander("In-App Killer-Test Runner", expanded=False):
        st.text_area(
            "Custom Stdin (paste sample or killer test case)",
            key="runner_stdin",
            height=90,
            placeholder="e.g.\n2 5\n5 10",
        )
        c1, c2 = st.columns([2, 1])
        timeout = c2.number_input("Timeout (s)", min_value=0.5, max_value=5.0, value=2.5, step=0.5)
        if c1.button("Run Code", use_container_width=True):
            with st.status("Executing code...", expanded=False) as status:
                result = run_code(
                    language=st.session_state.language,
                    code=st.session_state.code_snippet,
                    stdin_data=st.session_state.runner_stdin,
                    timeout_sec=float(timeout),
                )
                state = "complete" if result.status == "OK" else "error"
                status.update(label=f"{result.status} · {result.runtime_ms} ms", state=state)

            if result.status == "OK":
                st.success(f"Status: {result.status} ({result.runtime_ms} ms)")
            elif result.status == "TLE":
                st.warning(f"Status: {result.status} ({result.runtime_ms} ms)")
            else:
                st.error(f"Status: {result.status} ({result.runtime_ms} ms)")

            if result.stdout:
                st.caption("stdout")
                st.code(result.stdout, language="text")
            if result.stderr:
                st.caption("stderr")
                st.code(result.stderr, language="text")
            if not result.stdout and not result.stderr:
                st.caption("(No output produced)")


@st.fragment
def render_review_card(card: dict) -> None:
    cid = card["id"]
    rev_key = f"revealed_{cid}"
    rated_key = f"rated_{cid}"
    fence = CODE_FENCE_MAP.get(card["language"], "text")

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1])
        top_l.markdown(f"#### {card['problem_title']}")
        top_r.caption(f"Next review: `{card['next_review_date']}` ({card['interval_days']}d)")
        st.caption(f"`{card['topic']}` · `{card['bug_category']}` · `{card['language']}`")

        if st.session_state.get(rated_key):
            st.success(f"Rescheduled for {st.session_state[rated_key]}")
            return

        st.markdown("**Buggy Snippet**")
        st.code(card["buggy_snippet"], language=fence)
        st.markdown(f"**Killer Test Case:** `{card['killer_test_case']}`")

        if not st.session_state.get(rev_key, False):
            if st.button("Reveal Fix & Rule", key=f"reveal_{cid}", use_container_width=True):
                st.session_state[rev_key] = True
                st.rerun(scope="fragment")
        else:
            st.markdown("**Minimal Diff**")
            st.code(make_unified_diff(card["buggy_snippet"], card["fixed_snippet"]), language="diff")
            st.markdown("**Fixed Snippet**")
            st.code(card["fixed_snippet"], language=fence)
            st.info(f"Rule:")
            if card["complexity_note"]:
                st.caption(f"Complexity: {card['complexity_note']}")

            b1, b2, b3 = st.columns(3)
            for col, rating, label in [
                (b1, "forgot", "Forgot (1d)"),
                (b2, "shaky", "Shaky (3d)"),
                (b3, "solid", "Solid (7d+)"),
            ]:
                if col.button(label, key=f"{rating}_{cid}", use_container_width=True):
                    next_date = update_review_schedule(cid, rating)
                    st.session_state[rated_key] = str(next_date)
                    st.toast(f"Scheduled '{card['problem_title']}' for {next_date}")
                    st.rerun(scope="fragment")


def render_sidebar() -> None:
    with st.sidebar:
        st.title("HintForge")
        st.caption(f"Socratic DSA Coach · Storage: **{get_db_label()}**")

        ws_input = st.text_input("Workspace ID", value=st.session_state.workspace_id)
        clean_ws = ws_input.strip() or "demo"
        if clean_ws != st.session_state.workspace_id:
            st.session_state.workspace_id = clean_ws
            reset_session()
            st.rerun()

        c1, c2 = st.columns(2)
        c1.button("New Chat", on_click=reset_session, use_container_width=True)
        c2.button("Load Demo", on_click=load_sample_problem, use_container_width=True)

        st.divider()
        st.subheader("Saved Sessions")
        sessions = list_sessions(st.session_state.workspace_id, limit=15)
        if not sessions:
            st.caption("No saved sessions in this workspace yet.")
        else:
            for s in sessions:
                is_active = s["id"] == st.session_state.active_session_id
                prefix = "▶ " if is_active else ""
                label = f"{prefix}{s['title']} ({s['language']} · L{s['hint_level']})"
                st.button(
                    label,
                    key=f"sess_{s['id']}",
                    on_click=open_saved_session,
                    args=(s["id"],),
                    use_container_width=True,
                )

        st.divider()
        md_data = export_cards_markdown(st.session_state.workspace_id)
        st.download_button(
            "Export Vault (.md)",
            data=md_data,
            file_name=f"hintforge_{st.session_state.workspace_id}_vault.md",
            mime="text/markdown",
            use_container_width=True,
        )


def handle_tutor_turn(user_text: str, chat_box) -> None:
    if not st.session_state.code_snippet.strip():
        st.warning("Paste your code on the left first so HintForge can inspect it.")
        return

    history = list(st.session_state.messages)

    with chat_box:
        with st.chat_message("user"):
            st.markdown(user_text)

        with st.chat_message("assistant"):
            try:
                reply = st.write_stream(
                    stream_tutor_reply(
                        problem_title=st.session_state.problem_title,
                        language=st.session_state.language,
                        verdict=st.session_state.verdict,
                        constraints=st.session_state.constraints,
                        code_snippet=st.session_state.code_snippet,
                        hint_level=st.session_state.hint_level,
                        chat_history=history,
                        user_input=user_text,
                    )
                )
            except Exception as exc:
                st.error(f"Gemini request failed: {exc}")
                return

    st.session_state.messages.append(HumanMessage(content=user_text))
    st.session_state.messages.append(AIMessage(content=str(reply)))

    sid = save_session(
        workspace_id=st.session_state.workspace_id,
        title=st.session_state.problem_title.strip() or "Untitled Problem",
        language=st.session_state.language,
        code_snippet=st.session_state.code_snippet,
        constraints=st.session_state.constraints,
        verdict=st.session_state.verdict,
        hint_level=st.session_state.hint_level,
        messages=st.session_state.messages,
        session_id=st.session_state.active_session_id,
    )
    st.session_state.active_session_id = sid
    st.rerun()


def render_tutor_tab() -> None:
    left_col, right_col = st.columns([1.05, 1.15], gap="large")

    with left_col:
        st.subheader("Problem & Code")
        st.text_input("Problem Title", key="problem_title", placeholder="e.g., Aggressive Cows / Upper Bound BS")

        c1, c2 = st.columns(2)
        c1.selectbox("Language", LANGUAGES, key="language")
        c2.selectbox("Judge Verdict", VERDICTS, key="verdict")

        st.text_input("Constraints", key="constraints", placeholder="e.g., N <= 2e5, 1 <= a[i] <= 1e9")
        st.text_area(
            "Your Code",
            key="code_snippet",
            height=290,
            placeholder="Paste your buggy C++, C, or Python code here...",
        )

        render_code_runner()

    with right_col:
        st.subheader("Socratic Debugging Coach")

        lvl = st.session_state.hint_level
        st.markdown(f"<span class='level-pill'>{HINT_LABELS[lvl]}</span>", unsafe_allow_html=True)

        b1, b2, b3 = st.columns([1.2, 1.0, 1.4])
        if b1.button("Next Hint Level", disabled=(lvl >= 4), use_container_width=True):
            st.session_state.hint_level = min(4, lvl + 1)
            st.rerun()
        if b2.button("Reset to L1", disabled=(lvl == 1), use_container_width=True):
            st.session_state.hint_level = 1
            st.rerun()
        if b3.button("Extract Revision Card", type="primary", use_container_width=True):
            if not st.session_state.code_snippet.strip():
                st.warning("Paste your code first before extracting a card.")
            else:
                with st.status("Extracting structured Revision Card...", expanded=False) as status:
                    try:
                        card = extract_revision_card(
                            problem_title=st.session_state.problem_title,
                            language=st.session_state.language,
                            verdict=st.session_state.verdict,
                            constraints=st.session_state.constraints,
                            code_snippet=st.session_state.code_snippet,
                            messages=st.session_state.messages,
                        )
                        st.session_state.draft_card = card
                        st.session_state.open_card_modal = True
                        status.update(label="Revision Card ready!", state="complete")
                    except Exception as exc:
                        status.update(label="Extraction failed", state="error")
                        st.error(f"Could not extract card: {exc}")

        chat_box = st.container(height=410, border=True)
        with chat_box:
            if not st.session_state.messages:
                st.caption(
                    "Paste your code on the left (or click **Load Demo** in the sidebar), "
                    "then ask why it's failing. HintForge will coach you without spoiling the fix."
                )
            for msg in st.session_state.messages:
                role = "user" if getattr(msg, "type", "") == "human" else "assistant"
                with st.chat_message(role):
                    st.markdown(msg.content)

        if not st.session_state.messages and st.session_state.code_snippet.strip():
            if st.button("Start Level 1 Diagnosis", use_container_width=True):
                handle_tutor_turn(
                    f"My {st.session_state.language} code is getting {st.session_state.verdict}. Give me a Level {st.session_state.hint_level} hint.",
                    chat_box,
                )

        user_prompt = st.chat_input("Share your dry-run, hypothesis, or ask for the next nudge...")
        if user_prompt:
            handle_tutor_turn(user_prompt, chat_box)

    if st.session_state.get("open_card_modal") and st.session_state.get("draft_card") is not None:
        card_save_dialog()


def render_vault_tab() -> None:
    ws = st.session_state.workspace_id
    stats = get_vault_stats(ws)

    m1, m2, m3 = st.columns(3)
    m1.metric("Due Today", stats["due_today"])
    m2.metric("Total Cards", stats["total"])
    top_name, top_cnt = stats["top_bug"]
    m3.metric("#1 Recurring Bug", f"{top_name} ({top_cnt})" if top_cnt else top_name)

    st.divider()

    f1, f2, f3, f4 = st.columns([0.9, 1.2, 1.2, 1.7])
    due_only = f1.toggle("Due Only", value=False)
    topic_filter = f2.selectbox("Topic", ["All"] + TOPICS)
    bug_filter = f3.selectbox("Bug Category", ["All"] + BUG_CATEGORIES)
    search_query = f4.text_input("Search", placeholder="Filter by title, topic, or rule...")

    cards = get_cards(
        workspace_id=ws,
        due_only=due_only,
        topic=topic_filter,
        bug_category=bug_filter,
        search=search_query,
    )

    if not cards:
        st.info("No revision cards match the current filters.")
        return

    for card in cards:
        render_review_card(card)


def main() -> None:
    init_app()
    render_sidebar()

    tutor_tab, vault_tab = st.tabs(["Socratic Tutor", "Revision Vault"])
    with tutor_tab:
        render_tutor_tab()
    with vault_tab:
        render_vault_tab()


if __name__ == "__main__":
    main()