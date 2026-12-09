"""Provider adapters. Every agent turn returns one JSON object matching TURN_SCHEMA.

GPT uses OpenAI Responses with a strict JSON schema; Claude uses Anthropic Messages
with one forced tool. Models get no real tools: the "tool" is only a typed reply form.
"""
from dataclasses import dataclass
import json
import os
import re

import httpx

AGENTS = ("GPT", "Claude")

_FINDING = {
    "type": "object", "additionalProperties": False,
    "required": ["severity", "location", "issue", "suggestion"],
    "properties": {
        "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
        "location": {"type": "string"},
        "issue": {"type": "string"},
        "suggestion": {"type": "string"},
    },
}
_RESPONSE = {
    "type": "object", "additionalProperties": False,
    "required": ["finding_id", "stance", "note"],
    "properties": {
        "finding_id": {"type": "string"},
        "stance": {"type": "string", "enum": ["agree", "dispute"]},
        "note": {"type": "string"},
    },
}
TURN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["message", "patch", "findings", "responses", "verdict",
                 "question_for_human", "suggest_next"],
    "properties": {
        "message": {"type": "string"},
        "patch": {"type": ["string", "null"]},
        "findings": {"type": "array", "items": _FINDING},
        "responses": {"type": "array", "items": _RESPONSE},
        "verdict": {"type": "string", "enum": ["none", "good_enough", "blocking"]},
        "question_for_human": {"type": ["string", "null"]},
        "suggest_next": {"type": ["string", "null"]},
    },
}
TOOL_NAME = "submit_turn"


class ProviderError(Exception):
    """Safe error message; never includes provider payloads or credentials."""


@dataclass(frozen=True)
class Reply:
    data: dict
    input_tokens: int | None = None
    output_tokens: int | None = None


class APIProvider:
    def __init__(self, name, model, key, client=None):
        if name not in AGENTS:
            raise ValueError("Unknown provider")
        if not model.strip() or not key.strip():
            raise ValueError(f"Configure the {name} model and API key first")
        self.name, self.model, self._key = name, model.strip(), key.strip()
        self._client = client

    def turn(self, system, prompt, max_tokens):
        try:
            if self._client is not None:
                return self._request(self._client, system, prompt, max_tokens)
            with httpx.Client(timeout=120, follow_redirects=False) as client:
                return self._request(client, system, prompt, max_tokens)
        except ProviderError:
            raise
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError(f"{self.name}: request failed or response was invalid") from None

    def _request(self, client, system, prompt, max_tokens):
        if self.name == "GPT":
            response = client.post("https://api.openai.com/v1/responses",
                headers={"Authorization": f"Bearer {self._key}"},
                json={"model": self.model, "instructions": system, "input": prompt,
                      "max_output_tokens": max_tokens, "store": False,
                      "text": {"format": {"type": "json_schema", "name": "table_turn",
                                          "schema": TURN_SCHEMA, "strict": True}}})
        else:
            response = client.post("https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self._key, "anthropic-version": "2023-06-01"},
                json={"model": self.model, "system": system, "max_tokens": max_tokens,
                      "messages": [{"role": "user", "content": prompt}],
                      "tools": [{"name": TOOL_NAME, "input_schema": TURN_SCHEMA,
                                 "description": "Submit your turn at the shared table."}],
                      "tool_choice": {"type": "tool", "name": TOOL_NAME}})
        if not response.is_success:
            raise ProviderError(f"{self.name}: HTTP {response.status_code}; check access, model and quota")
        data = response.json()
        usage = data.get("usage") or {}
        if self.name == "GPT":
            if data.get("status") != "completed":
                raise ProviderError("GPT: incomplete response; increase output limit or reduce context")
            parts = [part for item in data.get("output", []) if item.get("type") == "message"
                     for part in item.get("content", [])]
            if any(part.get("type") == "refusal" for part in parts):
                raise ProviderError("GPT: the model refused this turn")
            payload = json.loads("".join(p["text"] for p in parts if p.get("type") == "output_text"))
        else:
            if data.get("stop_reason") == "max_tokens":
                raise ProviderError("Claude: incomplete response; increase output limit or reduce context")
            blocks = [b for b in data.get("content", [])
                      if b.get("type") == "tool_use" and b.get("name") == TOOL_NAME]
            if len(blocks) != 1:
                raise ProviderError("Claude: no structured turn returned; the model may have refused")
            payload = blocks[0]["input"]
        if not isinstance(payload, dict):
            raise ProviderError(f"{self.name}: structured turn was not an object")
        return Reply(payload, usage.get("input_tokens"), usage.get("output_tokens"))


def live_providers():
    # Keys stay server-side and are never placed in the table record.
    return {name: APIProvider(name, os.getenv(f"{prefix}_MODEL", ""),
                              os.getenv(f"{prefix}_API_KEY", ""))
            for name, prefix in (("GPT", "OPENAI"), ("Claude", "ANTHROPIC"))}


def _turn(message, patch=None, findings=(), responses=(), verdict="none", question=None, suggest=None):
    return {"message": message, "patch": patch, "findings": list(findings), "responses": list(responses),
            "verdict": verdict, "question_for_human": question, "suggest_next": suggest}


class DemoProvider:
    """Scripted demonstration of the table flow. Not evidence of model quality."""
    model = "scripted-demo"

    def __init__(self, name):
        self.name = name

    def turn(self, system, prompt, max_tokens):
        intent = re.search(r"INTENT: (\w+)", system).group(1)
        view = json.loads(prompt.split("\n", 1)[1])
        other = AGENTS[1] if self.name == AGENTS[0] else AGENTS[0]
        if intent == "propose":
            revision = bool(view.get("your_previous_patch"))
            return Reply(_turn(
                "DEMO — scripted, not model output. " + (
                    "Applied the accepted findings and left the rejected ones out." if revision else
                    "Reject empty input explicitly; non-empty lists behave as before."),
                patch=_demo_patch(self.name, revision),
                suggest=f"{other} reviews this patch"))
        if intent == "review":
            nit = ("error message could name the parameter" if self.name == "Claude"
                   else "a docstring would document the new exception")
            return Reply(_turn(
                f"DEMO — scripted review of {other}'s patch. I could not run the tests.",
                findings=[
                    {"severity": "medium", "location": "tests", "issue": "DEMO: no regression test covers the empty-list case.",
                     "suggestion": "Add a test that expects ValueError for []."},
                    {"severity": "low", "location": "stats.py:3", "issue": f"DEMO: {nit}.",
                     "suggestion": "Optional polish."}],
                suggest=f"{other} answers the findings"))
        if intent == "respond":
            answers = [{"finding_id": f["id"],
                        "stance": "dispute" if f["severity"] == "low" else "agree",
                        "note": "DEMO: style nit, outside the task." if f["severity"] == "low"
                                else "DEMO: agreed, will add it in the revision."}
                       for f in view.get("findings_to_answer", [])]
            return Reply(_turn("DEMO — scripted answers to the review.", responses=answers))
        if intent == "signoff":
            return Reply(_turn("DEMO — no blockers found. Remaining nits can be deferred.",
                               verdict="good_enough"))
        answered = any(m["kind"] == "answer" for m in view.get("recent_messages", []))
        return Reply(_turn("DEMO — scripted reply to the chair.",
                           question=None if answered else
                           "DEMO: should an empty list raise ValueError or return None?"))


def _demo_patch(name, revision):
    guard = ('+    if not values:\n'
             '+        raise ValueError("average() needs at least one value")\n')
    patch = ("--- a/stats.py\n+++ b/stats.py\n@@ -1,2 +1,4 @@\n def average(values):\n"
             + guard + "     return sum(values) / len(values)\n")
    if revision or name == "Claude":
        patch += ("--- /dev/null\n+++ b/tests/test_stats.py\n@@ -0,0 +1,6 @@\n+import pytest\n"
                  "+from stats import average\n+\n+def test_empty_input_is_rejected():\n"
                  "+    with pytest.raises(ValueError):\n+        average([])\n")
    return f"# DEMO patch by {name}\n" + patch
