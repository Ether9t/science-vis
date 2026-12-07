"""
The loop every agent uses: run the agent until it hands off, check the handoff in plain
code, and send any problems back for revision (a limited number of times).

    out = run_with_revisions(agent, first_message, check, max_revisions=2, max_steps=40)
    out["handoff"], out["problems"], out["revisions"], out["error"], out["messages"]

    transcript, stats = summarize_messages(out["messages"])
"""

import json
import re

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


def text_of(message) -> str:
    """Message content as plain text (some providers return a list of content blocks)."""
    c = message.content
    if isinstance(c, str):
        return c
    return "\n".join(b.get("text", "") for b in c if isinstance(b, dict))


def parse_handoff(text: str) -> dict | None:
    """Return the last ```json ... ``` block in the text, parsed, or None."""
    for block in reversed(re.findall(r"```json\s*(.*?)```", text, re.DOTALL)):
        try:
            parsed = json.loads(block)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):   # a list or number is not a handoff
            return parsed
    return None


def run_with_revisions(agent, first_message: str, check, max_revisions: int = 2,
                       max_steps: int = 40, feedback_hint: str = "") -> dict:
    """check(handoff) -> list of problems (empty = fine). Problems go back to the agent.
    feedback_hint: optional extra sentence added to the feedback message."""
    messages = [HumanMessage(first_message)]
    handoff, problems, revisions, error = None, [], 0, None
    for round_no in range(max_revisions + 1):
        try:
            # Stream so the messages so far are kept even if the run fails midway.
            for state in agent.stream({"messages": messages},
                                      config={"recursion_limit": max_steps}, stream_mode="values"):
                messages = state["messages"]
        except Exception as e:  # step limit reached, API error, ...
            error = f"{type(e).__name__}: {str(e)[:500]}"
            break
        handoff = parse_handoff(text_of(messages[-1]))
        problems = (check(handoff) if handoff
                    else ["Your last message did not end with a valid ```json handoff block."])
        if not problems or round_no == max_revisions:
            break
        revisions += 1
        feedback = ("Harness check failed. Fix these problems, then end with a new JSON handoff."
                    + (" " + feedback_hint if feedback_hint else "") + "\n"
                    + "\n".join(f"- {p}" for p in problems))
        messages = list(messages) + [HumanMessage(feedback)]
    return {"handoff": handoff, "problems": problems, "revisions": revisions,
            "error": error, "messages": messages}


def summarize_messages(messages) -> tuple[list, dict]:
    """A readable transcript plus token and tool-call counts."""
    tokens_in = tokens_out = tool_calls = 0
    transcript = []
    for m in messages:
        if isinstance(m, AIMessage):
            usage = m.usage_metadata or {}
            tokens_in += usage.get("input_tokens", 0)
            tokens_out += usage.get("output_tokens", 0)
            tool_calls += len(m.tool_calls)
            transcript.append({"role": "assistant", "text": text_of(m),
                               "tool_calls": [{"name": t["name"], "args": t["args"]}
                                              for t in m.tool_calls]})
        elif isinstance(m, ToolMessage):
            transcript.append({"role": "tool", "name": m.name, "text": text_of(m)})
        else:
            transcript.append({"role": m.type, "text": text_of(m)})
    return transcript, {"tool_calls": tool_calls, "tokens_in": tokens_in, "tokens_out": tokens_out}
