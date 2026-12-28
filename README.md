# HintForge

**Stop letting AI spoil your DSA problems. Debug them yourself, and actually remember why your code broke.**

> **Live Demo:** Deploying soon on Streamlit Community Cloud + Neon Postgres

Every time I hit a `Wrong Answer` or `TLE` and pasted my code into a normal AI chat, it immediately handed me the complete working solution. I'd get AC, feel productive for five minutes, and walk right into the exact same off-by-one or pointer bug a week later.

I built **HintForge** to fix that. It works as a strict Socratic debugging coach for C++, C, and Python that refuses to give away the answer upfront. Once you find the bug yourself, it turns the session into a spaced-repetition revision card so your mistakes actually stick.

---

## Why I Built This

Most AI coding tools try to give you working code as fast as possible. That's great for boilerplate, and terrible for getting better at DSA and competitive programming:

- **Spoilers kill debugging intuition:** Reading a full rewrite before tracing your own broken invariant doesn't teach you how to catch bugs under time pressure.
- **Mistakes get forgotten right after AC:** Once the test cases pass, you close the tab and forget the exact edge case that broke your logic.
- **Hard to see your own patterns:** You rarely notice that half your bugs are `Off-by-One` or `Wrong State / Invariant` errors until they cost you in a contest or interview.

---

## What It Does

### 1. Socratic Debugging Tutor (Hint Ladder)
Instead of dumping fixed code on the first reply, HintForge uses your problem context (title, language, code snippet, constraints like `N <= 10^5`, and judge verdict like `Wrong Answer`, `TLE`, or `RE`) and controls how much it reveals using a `hint_level` system:
- **Level 1:** Nudges you toward the flawed assumption or invariant without calling out the exact line.
- **Level 2:** Points you to the suspicious loop, boundary, or state update and asks you to dry-run a tricky case.
- **Level 3+:** Gives you a small killer test case that breaks your code and guides you to write the fix yourself.

Because it keeps the full LangChain chat history across turns, the tutor reacts to what you've already tried instead of repeating generic hints.

### 2. Structured Revision Cards
Once the bug clicks, one click turns your debugging chat into a permanent **Revision Card**. Instead of letting the LLM output messy free-form text that breaks filtering later, cards are generated with Gemini structured outputs and validated against a Pydantic `RevisionCard` schema with strict `Literal` fields:
- **Language:** `C++`, `C`, `Python`
- **Topic:** `Binary Search`, `Sliding Window`, `Two Pointers`, `Linked List`, `DP`, `Trees`, `Graphs`, `Greedy`, `Sorting`, `Stack/Queue`, `Other`
- **Bug Category:** `Off-by-One`, `Infinite Loop`, `Edge Case`, `Integer Overflow`, `Wrong State / Invariant`, `TLE / Complexity`, `Segfault / Pointer`

Each card saves only the minimal buggy vs. fixed lines (no 80-line boilerplate), the smallest `killer_test_case` that exposes the bug, a `one_line_rule` you can actually recall mid-contest, and a short `complexity_note`.

### 3. Spaced-Repetition Vault & Bug Stats
Notes you never reopen don't help. Every saved card goes into a SQL-backed Revision Vault that tracks `interval_days` and `next_review_date`:
- **Review scheduling:** When a card is due, you look at the buggy snippet, try to recall the fix/rule, and rate yourself:
  - `forgot` -> back in **1 day**
  - `shaky` -> back in **3 days**
  - `solid` -> steps up from **7 -> 14 -> 30 days**
- **Live vault metrics:** Pulls **Due Today**, **Total Cards**, and your **#1 recurring bug category** straight from SQL (`GROUP BY`), so you can see what's actually tripping you up.
- **Filtering & search:** Combine filters for due cards, exact topic, bug category, and case-insensitive keyword search (`ILIKE`) across titles, topics, and one-line rules.

### 4. Saved Sessions & Workspaces
Refreshing Streamlit normally wipes in-memory state. HintForge persists full sessions (`title`, `language`, `code_snippet`, `constraints`, `verdict`, `hint_level`, plus LangChain message history serialized via `langchain_core.load`) in a `chat_sessions` table so you can reload any past problem and pick up where you left off.

Everything is scoped by a `workspace_id` column instead of forcing people through a login wall:
- **`demo` workspace:** Auto-seeds once on startup with realistic starter cards due today, so anyone opening the live link can test the whole app right away.
- **Personal workspace:** Switch the workspace ID in the sidebar to keep your own prep vault separate.

### 5. In-App Code & Killer-Test Runner
Copying code back and forth between the browser and a local editor kills momentum. `runner.py` lets you test your `C++`, `C`, or `Python` snippet directly against custom inputs (especially the AI's `killer_test_case`), with timeouts so an `Infinite Loop` won't hang the app.

### 6. SQLite-to-Postgres Storage & Markdown Export
- **Dual DB setup:** Built with **SQLAlchemy Core** instead of hardcoded SQLite queries. Locally it runs on a plain `hintforge.db` file; in production, setting `DATABASE_URL` switches it to **Neon Postgres** automatically (rewriting the driver prefix to `postgresql+psycopg://` and turning on `pool_pre_ping=True` so Neon's free-tier auto-sleep doesn't break queries).
- **Markdown export:** Export your vault to a clean `.md` cheat sheet for GitHub, Notion, Obsidian, or a quick 5-minute skim before a contest.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **UI** | Streamlit |
| **AI & Orchestration** | Google Gemini API, LangChain |
| **Validation** | Pydantic (`BaseModel`, `Literal`) |
| **Database** | SQLAlchemy Core (SQLite in dev, Neon Postgres + `psycopg` in prod) |
| **Languages Supported** | C++, C, Python |

---

## Project Structure

```text
hintforge/
├── .streamlit/config.toml   # UI theme & layout config
├── assets/                  # Static assets & screenshots
├── storage/
│   ├── __init__.py
│   └── db.py                # SQLAlchemy Core tables, CRUD, spaced repetition & sessions
├── schemas.py               # Pydantic RevisionCard model & Literal types
├── prompts.py               # Socratic hint-ladder & card extraction prompts
├── llm.py                   # Gemini + LangChain orchestration & structured outputs
├── runner.py                # Code execution & killer-test runner
├── app.py                   # Main Streamlit app (Tutor + Revision Vault)
└── requirements.txt
`
