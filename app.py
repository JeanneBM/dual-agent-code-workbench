import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv
import streamlit as st

from workbench.github import GitHubError, load_pr
from workbench.providers import AGENTS, DemoProvider, live_providers
from workbench.store import Store
from workbench.table import BUDGET_RANGE, MAX_CONTEXT, Table, TableError, new_table, peer

load_dotenv()
st.set_page_config(page_title="Dual Agent Workbench", page_icon="↔", layout="wide")
store = Store()

AVATAR = {"chair": "🧑‍💻", "GPT": "🟢", "Claude": "🟠", "table": "⚙️"}
NAME = {"chair": "You", "table": "Table"}
KIND = {"proposal": "proposes", "review": "reviews", "response": "answers the findings", "reply": "replies",
        "question": "asks you", "signoff": "signs off", "note": "note", "answer": "answers",
        "triage": "triage", "enough": "calls time", "decision": "decision", "error": "error"}
SEVERITY = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "⚪"}
DEFAULT_TASK = ("Review this change. Reject empty input explicitly and preserve the existing "
                "behavior for nonempty lists.")
MENTION = re.compile(r"\s*@(gpt|claude|both|oba)\b[\s:,]*", re.I)


def safe_md(text):
    """Model text is untrusted: no images (they would load remote URLs). HTML stays disabled."""
    return text.replace("![", "!\\[")


def providers_for(mode):
    return {n: DemoProvider(n) for n in AGENTS} if mode == "demo" else live_providers()


def act(fn, *args, spinner="The table is working…"):
    """Run one chair action, remember what was new, save if opted in, and redraw."""
    state = st.session_state.table
    st.session_state.seen = len(state["messages"])
    try:
        with st.spinner(spinner):
            fn(*args)
    except TableError as error:
        st.session_state.flash = str(error)
    if state.get("persist"):
        store.save(state)
    st.rerun()


# ---- setup -----------------------------------------------------------------------------
def setup():
    st.info("Local PoC: models propose and review. Code is not applied, tests are not run, PRs are not posted.")
    with st.container(border=True):
        st.markdown(
            "**How it works**\n"
            "1. Describe the task and paste the code or diff below (or import a PR), then **Sit down at the table**.\n"
            "2. Use the buttons in the **left panel** to give GPT and Claude the floor: propose, review each other, "
            "answer findings. Or write in the chat box at the bottom, starting with `@GPT`, `@Claude` or `@both`.\n"
            "3. Each answer appears at the bottom of the conversation, right above the chat box, with the full "
            "patch and **Accept / Reject** buttons for every finding. When the patch is good enough, use "
            "**Enough** in the left panel.")
    c1, c2, c3 = st.columns(3)
    mode = c1.radio("Execution", ["demo", "live"], horizontal=True,
                    help="Demo is scripted and makes no network calls.")
    budget = c2.slider("Call budget for this table", *BUDGET_RANGE, 12,
                       help="One agent turn is one provider call; 'both' is two. No automatic retries.")
    tokens = c3.slider("Output tokens per call", 512, 8000, 3000, step=128)
    if mode == "live":
        st.caption(f"Models from .env: GPT = {os.getenv('OPENAI_MODEL') or 'not configured'}, "
                   f"Claude = {os.getenv('ANTHROPIC_MODEL') or 'not configured'}")
    with st.expander("Import a GitHub PR (read-only)"):
        pr = st.text_input("PR URL")
        if st.button("Load PR context", key="load_pr"):
            try:
                st.session_state.context = load_pr(pr, os.getenv("GITHUB_TOKEN", ""))
                st.success("Loaded a snapshot with base and head commit IDs. Add acceptance criteria below.")
            except GitHubError as error:
                st.error(str(error))
    st.session_state.setdefault("task", DEFAULT_TASK)
    st.session_state.setdefault("context", Path("examples/context.diff").read_text())
    task = st.text_area("Task and acceptance criteria", key="task", height=100)
    context = st.text_area("Source context or diff", key="context", height=230)
    st.caption(f"{len(context):,} / {MAX_CONTEXT:,} characters. Add surrounding source and real test output "
               "when they matter.")
    consent = st.checkbox("Send this task, context and table messages (including the other model's replies) "
                          "to both API providers") if mode == "live" else True
    persist = st.checkbox("Save this table locally after every turn (SQLite)", value=False)
    if st.button("Sit down at the table", type="primary", disabled=not consent, key="sit_down"):
        try:
            models = {n: p.model for n, p in providers_for(mode).items()}
            state = new_table(task, context, mode, budget, tokens, models, persist)
        except ValueError as error:
            st.error(str(error))
            return
        st.session_state.table, st.session_state.seen = state, 0
        if persist:
            store.save(state)
        st.rerun()


# ---- rendering -------------------------------------------------------------------------
def finding(f, t, prefix=""):
    author = t.patch(f["patch_id"])["author"]
    with st.container(border=True):
        st.markdown(f"{SEVERITY[f['severity']]} **{f['id']} · {f['severity']}** · {f['reviewer']} on "
                    f"{author}'s {f['patch_id']} · {safe_md(f['location'])}")
        st.markdown(safe_md(f["issue"]))
        st.caption("Suggestion: " + safe_md(f["suggestion"]))
        if r := f["author_response"]:
            st.markdown(f"↳ **{author} {'agrees' if r['stance'] == 'agree' else 'disputes'}:** {safe_md(r['note'])}")
        st.caption(f"Status: **{f['status']}**" + (f" · your note: {safe_md(f['chair_note'])}" if f["chair_note"] else ""))
        if t.is_open:
            note = st.text_input("Note", key=f"{prefix}note_{f['id']}", label_visibility="collapsed",
                                 placeholder="Optional note for the author")
            a, r = st.columns(2)
            if a.button("Accept", key=f"{prefix}acc_{f['id']}", disabled=f["status"] == "accepted"):
                act(t.triage, f["id"], True, note)
            if r.button("Reject", key=f"{prefix}rej_{f['id']}", disabled=f["status"] == "rejected"):
                act(t.triage, f["id"], False, note)


def message(m, t, full=False):
    """One message. `full` shows the patch and finding cards inline (used for the latest turn)."""
    who = m["speaker"]
    with st.chat_message(NAME.get(who, who), avatar=AVATAR.get(who)):
        head = f"**{NAME.get(who, who)}** · {KIND.get(m['kind'], m['kind'])}"
        head += "".join(f" · {x}" for x in [m.get("about"), ", ".join(m.get("finding_ids", []))] if x)
        st.markdown(head)
        if m["kind"] == "error":
            st.error(m["text"])
        elif m["kind"] == "question":
            st.info(safe_md(m["text"]))
        else:
            st.markdown(safe_md(m["text"]))
        if m["kind"] == "proposal":
            if full:
                st.code(t.patch(m["about"])["text"], language="diff", wrap_lines=True)
            else:
                with st.expander(f"Patch {m['about']}"):
                    st.code(t.patch(m["about"])["text"], language="diff", wrap_lines=True)
        if m["kind"] in {"review", "signoff"} and m.get("finding_ids"):
            if full:
                for fid in m["finding_ids"]:
                    finding(t.finding(fid), t, prefix="new_")
            else:
                for fid in m["finding_ids"]:
                    f = t.finding(fid)
                    st.caption(f"{SEVERITY[f['severity']]} {fid} · {f['severity']} · {safe_md(f['issue'])}")
        if m["kind"] == "response":
            for fid in m.get("finding_ids", []):
                r = t.finding(fid)["author_response"]
                st.markdown(f"- **{fid}** {'agrees' if r['stance'] == 'agree' else 'disputes'}: {safe_md(r['note'])}")
        if m.get("suggest_next"):
            st.caption("Suggests next: " + safe_md(m["suggest_next"]))
        if any((m.get("usage") or {}).values()):
            st.caption(f"Reported tokens: input={m['usage']['input_tokens']}, output={m['usage']['output_tokens']}")


def on_the_table(t):
    st.subheader("On the table")
    latest = [p for a in AGENTS if (p := t.latest(a))]
    if not latest:
        st.caption("No patches yet.")
        return
    for tab, p in zip(st.tabs([f"{p['author']} · {p['id']} (v{p['version']})" for p in latest]), latest):
        with tab:
            st.code(p["text"], language="diff", wrap_lines=True)
            items = t.findings_on(p["id"])
            if not items:
                st.caption(f"No findings on {p['id']} yet.")
            for f in items:
                finding(f, t)
    older = [p for p in t.state["patches"] if p not in latest]
    if older:
        with st.expander(f"Earlier versions ({len(older)})"):
            for p in older:
                st.markdown(f"**{p['id']}** · {p['author']} v{p['version']}")
                st.code(p["text"], language="diff", wrap_lines=True)
                for f in t.findings_on(p["id"]):
                    st.caption(f"{f['id']} · {f['severity']} · {f['status']} · {safe_md(f['issue'])}")


# ---- controls (left panel, always visible) -----------------------------------------------
def floor(t):
    st.subheader("Give the floor")
    st.caption(f"{t.calls_left()} of {t.state['budget']} calls left.")
    one, two = t.blocked(1), t.blocked(2)
    if one:
        st.info(one)
    for agent in AGENTS:
        mine, theirs, todo = t.latest(agent), t.latest(peer(agent)), len(t.unanswered(agent))
        st.markdown(f"**{AVATAR[agent]} {agent}**")
        if st.button(f"{'Revise ' + mine['id'] if mine else 'Propose a patch'} · 1 call", key=f"propose_{agent}",
                     disabled=bool(one)):
            act(t.propose, agent, spinner=f"{agent} is writing a patch…")
        if st.button(f"Review {peer(agent)}'s {theirs['id'] if theirs else 'patch'} · 1 call",
                     key=f"review_{agent}", disabled=bool(one) or not theirs):
            act(t.review, agent, spinner=f"{agent} is reviewing…")
        if st.button(f"Answer {todo} finding(s) · 1 call", key=f"respond_{agent}", disabled=bool(one) or not todo):
            act(t.respond, agent, spinner=f"{agent} is answering the review…")
    st.markdown("**Both, independently**")
    if st.button("Both propose / revise · 2 calls", key="propose_both", disabled=bool(two)):
        act(t.propose, *AGENTS, spinner="GPT and Claude are writing patches…")
    cost = sum(1 for a in AGENTS if t.latest(a))
    if st.button(f"Cross-review · {cost or 2} call(s)", key="cross_review",
                 disabled=not cost or bool(t.blocked(cost))):
        act(t.cross_review, spinner="Each model is reviewing the other's patch…")


def finish(t):
    st.subheader("Finish")
    latest = [p for a in AGENTS if (p := t.latest(a))]
    note = st.text_input("Decision note (optional)", key="decision_note")
    if latest:
        pid = st.selectbox("Patch", [p["id"] for p in latest], key="finish_patch",
                           format_func=lambda i: f"{i} · {t.patch(i)['author']} v{t.patch(i)['version']}")
        signer = peer(t.patch(pid)["author"])
        if st.button(f"Enough: {signer} signs off · 1 call", key="enough", type="primary",
                     disabled=t.calls_left() < 1):
            act(t.enough, pid, note, spinner=f"{signer} is checking for blockers only…")
        st.caption(f"{signer} looks for blockers only. Good enough closes the table and defers the nits; "
                   "a blocker keeps it open and the decision stays yours.")
        if st.button("Accept without sign-off", key="accept"):
            act(t.accept, pid, note)
    if st.button("Abandon", key="abandon"):
        act(t.abandon, note)


def closed(t):
    state, d = t.state, t.state["decision"]
    if d["status"] == "accepted":
        st.success(f"Accepted {d['patch_id']} by {d['author']}"
                   + (f", signed off by {d['signed_off_by']}." if d["signed_off_by"] else ", without sign-off."))
        st.code(t.patch(d["patch_id"])["text"], language="diff", wrap_lines=True)
    else:
        st.info("Abandoned.")
    deferred = [f for f in state["findings"] if f["status"] == "deferred"]
    if deferred:
        st.markdown("**Deferred follow-ups**")
        for f in deferred:
            st.markdown(f"- {f['id']} · {f['severity']} · {safe_md(f['issue'])}")
    a, b, c = st.columns(3)
    a.download_button("Download the table record (JSON)", json.dumps(state, indent=2),
                      file_name=f"table-{state['id']}.json", mime="application/json")
    if d["status"] == "accepted" and b.button("Next task with this patch as context", key="next_task"):
        p = t.patch(d["patch_id"])
        carried = f"# Accepted at the previous table: {p['id']} by {p['author']}\n{p['text']}"
        both = state["context"] + "\n\n" + carried
        st.session_state.context = both if len(both) <= MAX_CONTEXT else carried[:MAX_CONTEXT]
        st.session_state.task = ""
        del st.session_state.table
        st.rerun()
    if c.button("New table", key="new_table"):
        del st.session_state.table
        st.rerun()


def chat(t, text):
    match = MENTION.match(text)
    agents = ()
    if match:
        who = match.group(1).lower()
        agents = AGENTS if who in {"both", "oba"} else (("GPT",) if who == "gpt" else ("Claude",))
        text = text[match.end():] or text

    def run():
        t.say(text, agents)
        if agents:
            t.ask(*agents)
    act(run, spinner="Passing the floor…" if agents else "Noting…")


# ---- the table -------------------------------------------------------------------------
def table_page(state):
    try:
        providers = providers_for(state["mode"])
    except ValueError as error:
        providers = {}
        st.warning(f"{error}. Agent turns are disabled; you can still read, triage and decide.")
    t = Table(state, providers)
    with st.sidebar:
        if t.is_open:
            floor(t)
            st.divider()
            finish(t)
            st.divider()
        if st.button("Leave this table", key="leave"):
            del st.session_state.table
            st.rerun()

    if state["mode"] == "demo":
        st.warning("SCRIPTED DEMO — not live model output.")
    m = st.columns(4)
    m[0].metric("State", state["status"])
    m[1].metric("Provider calls", f"{state['calls']} / {state['budget']}")
    m[2].metric("Patches", len(state["patches"]))
    m[3].metric("Executed tests", "None")
    with st.expander("Task and source context"):
        st.markdown(safe_md(state["task"]))
        st.code(state["context"], language="diff", wrap_lines=True)
    with st.expander("On the table: latest patches and all their findings"):
        on_the_table(t)

    # Newest at the bottom, next to the chat box: the page stays scrolled there.
    st.subheader("Conversation")
    seen = min(st.session_state.get("seen", len(state["messages"])), len(state["messages"]))
    if not state["messages"]:
        st.caption("Nobody has spoken yet. Use the buttons in the left panel, or write in the chat box below.")
    for msg in state["messages"]:
        if msg["seq"] == seen + 1:
            st.divider()
            st.caption("New since your last action")
        message(msg, t, full=msg["seq"] > seen)
    for q in state["pending_questions"]:
        st.info(f"**{q['from']} is waiting for your answer:** {safe_md(q['text'])}\n\n"
                "Answer in the chat box below.")
    if flash := st.session_state.pop("flash", None):
        st.warning(flash)
    if not t.is_open:
        closed(t)
    st.caption("A review or sign-off is a model opinion, not a test result. Agreement between models is not proof.")
    if t.is_open:
        if text := st.chat_input("Write to the table. Start with @GPT, @Claude or @both to give them the floor."):
            chat(t, text)


st.title("Dual Agent Code Workbench")
st.caption("GPT, Claude and you at one table. They propose and review each other; you chair and decide.")

if "table" in st.session_state:
    table_page(st.session_state.table)
else:
    setup()

# ---- saved tables (always at the bottom of the left panel) --------------------------------
with st.sidebar:
    with st.expander("Saved tables"):
        saved = {row[0]: f"{row[2]} · {row[1][:16]}" for row in store.list()}
        selected = st.selectbox("Saved locally", [""] + list(saved),
                                format_func=lambda x: saved.get(x, "Select a table"))
        if selected and st.button("Open", key="open_saved"):
            opened = store.get(selected)
            st.session_state.table, st.session_state.seen = opened, len(opened["messages"])
            st.rerun()
        if selected and st.button("Delete", key="delete_saved"):
            store.delete(selected)
            if st.session_state.get("table", {}).get("id") == selected:
                del st.session_state.table
            st.rerun()
        st.caption("Saved tables contain the task, code and every reply, never API keys.")
