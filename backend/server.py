"""
Backend API for the chat + visualization app.

Endpoints:
    GET  /api/datasets   datasets available in data/clean/
    GET  /api/datasets/{name}/summary   what is in one dataset (shown on the start screen)
    GET  /api/sessions   saved conversations (newest first); GET/PATCH/DELETE /api/sessions/{id} open / rename / delete one
    POST /api/ask        question -> a stream of JSON lines: each finished step, the chart, then the reply
    POST /api/check-key  checks that the Bedrock key in the request header works

`vis.code` is JavaScript that the frontend runs as the body of
    function (el, data, d3, width, height) { ... }
so the agents can produce ANY D3 visualization. /api/ask runs one chat turn through the
agent workflow (agents/workflow.py).

The AWS Bedrock key comes from the app's start screen via a request header (see llm.py).

Usage (from the project root):
    python backend/server.py      ->  http://127.0.0.1:8000
"""

import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agents.workflow import json_safe, stream_turn
from llm import config_from_request, get_chat_model

HERE = Path(__file__).resolve().parent
DATASETS = HERE.parent / "data" / "clean"   # one sub-folder per dataset
RUNS = HERE.parent / "runs" / "sessions"    # one folder per conversation, see below
SESSIONS: dict[str, dict] = {}              # cache of session.json files, by session id

# runs/sessions/<session id>/
#     session.json   dataset, turn count, and `previous` (what follow-up questions build on)
#     chat.json      every question and reply, in order
#     turn_NNN/      one folder per question: turn.json (plan, events, review) and the same
#                    agent folders the tests produce (analyst_r0/, designer_r0/, evaluator_r0/, ...)

app = FastAPI()


@app.on_event("startup")
def warm_up():
    """Import the Bedrock client now, in the background: the first import takes several
    seconds, which would otherwise be added to the user's first "Set" click."""
    threading.Thread(target=lambda: __import__("langchain_aws"), daemon=True).start()


class Message(BaseModel):
    role: str
    text: str


class RenameRequest(BaseModel):
    title: str


class AskRequest(BaseModel):
    question: str
    dataset: str   # folder name under data/clean/
    history: list[Message] = []
    session_id: str = ""   # one per page load; links follow-up questions to earlier turns


@app.get("/api/datasets")
def list_datasets():
    """Every folder in data/clean/ with parquet files; uses catalog.json when it exists."""
    out = []
    for folder in sorted(p for p in DATASETS.iterdir() if p.is_dir()):
        files = list(folder.glob("*.parquet"))
        if not files:
            continue
        info = {"name": folder.name, "description": "", "n_tables": len(files),
                "n_rows": None, "has_catalog": False}
        cat = folder / "catalog.json"
        if cat.exists():
            c = json.loads(cat.read_text(encoding="utf-8"))
            info.update(description=c.get("description", ""), has_catalog=True,
                        n_tables=len(c["tables"]),
                        n_rows=sum(t["n_rows"] for t in c["tables"].values()))
        out.append(info)
    return out


def describe_column(col: dict) -> str:
    """One short line about a column, from its catalog statistics."""
    n = col.get("approx_distinct")
    if "min" in col and "max" in col:
        text = f"{col['min']:,} to {col['max']:,}, median {col['median']:,}"
    elif col.get("top_values"):
        top = ", ".join(f"{v['value']} ({v['count']:,})" for v in col["top_values"][:3])
        text = f"{n:,} distinct; most common: {top}"
    else:
        text = f"about {n:,} distinct values" if n is not None else ""
    if col.get("null_pct"):
        text += f"; {col['null_pct']}% missing"
    return text


@app.get("/api/datasets/{name}/summary")
def dataset_summary(name: str):
    """What is in a dataset: tables, row counts, and each column's type and statistics.
    Read from catalog.json, which scripts/build_catalog.py builds by scanning the data."""
    folder = DATASETS / name
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or not (folder / "catalog.json").exists():
        raise HTTPException(404, f"No catalog for dataset '{name}'. Run scripts/build_catalog.py.")
    cat = json.loads((folder / "catalog.json").read_text(encoding="utf-8"))
    tables = [{"name": t, "n_rows": info["n_rows"], "size_mb": info.get("size_mb"),
               "columns": [{"name": c, "type": col["type"], "detail": describe_column(col)}
                           for c, col in info["columns"].items()]}
              for t, info in cat["tables"].items()]
    return {"name": name, "generated_at": cat.get("generated_at", "")[:10],
            "n_rows": sum(t["n_rows"] for t in tables), "tables": tables}


def load_session(sid: str, dataset: str) -> dict:
    """The session from memory, else from its session.json (so a restart loses nothing), else new."""
    if sid not in SESSIONS:
        path = RUNS / sid / "session.json"
        SESSIONS[sid] = (json.loads(path.read_text(encoding="utf-8")) if path.exists()
                         else {"dataset": dataset, "previous": None, "turns": 0,
                               "created": time.strftime("%Y-%m-%d %H:%M:%S")})
    return SESSIONS[sid]


def save_session(sid: str, session: dict, question: str, out: dict):
    """Write session.json and append this question and reply to chat.json."""
    folder = RUNS / sid
    folder.mkdir(parents=True, exist_ok=True)
    session["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (folder / "session.json").write_text(
        json.dumps(session, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    chat = read_chat(folder)
    chat += [{"turn": session["turns"], "role": "user", "text": question, "time": session["updated"]},
             {"turn": session["turns"], "role": "assistant", "text": out["reply"],
              "action": out["action"], "has_chart": out["vis"] is not None}]
    (folder / "chat.json").write_text(json.dumps(chat, indent=2, ensure_ascii=False), encoding="utf-8")


def session_folder(sid: str) -> Path:
    """The folder of a saved session. The id becomes a path, so accept only plain ids."""
    folder = RUNS / sid
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", sid) or not (folder / "session.json").exists():
        raise HTTPException(404, "No such session.")
    return folder


def read_chat(folder: Path) -> list:
    path = folder / "chat.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


@app.get("/api/sessions")
def list_sessions():
    """Saved sessions, newest first: id, title (the first question), dataset, last update."""
    out = []
    for path in RUNS.glob("*/session.json"):
        info = json.loads(path.read_text(encoding="utf-8"))
        first = next((m["text"] for m in read_chat(path.parent) if m["role"] == "user"), "")
        out.append({"id": path.parent.name, "title": info.get("title") or first[:80] or "New chat",
                    "dataset": info.get("dataset", ""), "updated": info.get("updated", ""),
                    "turns": info.get("turns", 0)})
    return sorted(out, key=lambda s: s["updated"], reverse=True)


@app.get("/api/sessions/{sid}")
def get_session(sid: str):
    """The conversation, to show it again: every question and reply, in order."""
    folder = session_folder(sid)
    info = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    return {"id": sid, "dataset": info.get("dataset", ""), "chat": read_chat(folder)}


@app.get("/api/sessions/{sid}/turns/{turn}/chart")
def get_session_chart(sid: str, turn: int):
    """The chart the user saw in one turn (saved in turn_NNN/final/), to draw it again."""
    final = session_folder(sid) / f"turn_{turn:03d}" / "final"
    data_files = [p for p in final.glob("*.json") if p.name != "final_check.json"]
    if not (final / "chart.js").exists() or not data_files:
        raise HTTPException(404, "No chart was saved for this turn.")
    return {"code": (final / "chart.js").read_text(encoding="utf-8"),
            "data": json_safe(json.loads(data_files[0].read_text(encoding="utf-8")))}


@app.patch("/api/sessions/{sid}")
def rename_session(sid: str, req: RenameRequest):
    """Give a session a name. An empty name goes back to the first question."""
    folder = session_folder(sid)
    info = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    title = req.title.strip()[:80]
    for session in (info, SESSIONS.get(sid, {})):   # the file, and the copy kept in memory
        session["title"] = title
    (folder / "session.json").write_text(json.dumps(info, indent=2, ensure_ascii=False, default=str),
                                         encoding="utf-8")
    return {"ok": True, "title": title}


@app.delete("/api/sessions/{sid}")
def delete_session(sid: str):
    """Delete a session and everything saved in its folder."""
    shutil.rmtree(session_folder(sid))
    SESSIONS.pop(sid, None)
    return {"ok": True}


@app.post("/api/ask")
def ask(req: AskRequest, request: Request):
    """Run one chat turn. The answer is a stream of JSON lines, sent as the agents finish:
        {"type": "step", "event": {agent, status, summary, seconds, tokens}}
        {"type": "chart", "vis": {"code", "data"}}     a chart is ready (may still be revised)
        {"type": "done", "reply", "vis", "action", "events"}   last line; vis is null if no chart"""
    llm = config_from_request(request)   # the agents need the key: no key -> clear 401
    # The dataset name and session id become folder names: accept only plain names.
    dataset_dir = DATASETS / req.dataset
    if not re.fullmatch(r"[A-Za-z0-9_-]+", req.dataset) or not (dataset_dir / "catalog.json").exists():
        raise HTTPException(400, f"Unknown dataset '{req.dataset}' (or its catalog.json is missing).")
    sid = req.session_id if re.fullmatch(r"[A-Za-z0-9-]{8,64}", req.session_id) else str(uuid.uuid4())
    session = load_session(sid, req.dataset)
    if session["dataset"] != req.dataset:   # new dataset: earlier results do not apply
        session.update(dataset=req.dataset, previous=None)
    session["turns"] += 1
    turn_dir = RUNS / sid / f"turn_{session['turns']:03d}"
    history = [m.model_dump() for m in req.history]

    def lines():
        for kind, payload in stream_turn(req.question, history, session["previous"],
                                         dataset_dir, llm, turn_dir):
            if kind == "step":
                yield json.dumps({"type": "step", "event": payload}) + "\n"
            elif kind == "chart":
                yield json.dumps({"type": "chart", "vis": payload}) + "\n"
            else:
                session["previous"] = payload["previous"]
                save_session(sid, session, req.question, payload)
                yield json.dumps({"type": "done", "reply": payload["reply"], "vis": payload["vis"],
                                  "action": payload["action"], "events": payload["events"]}) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/check-key")
def check_key(request: Request):
    """Send a tiny prompt to confirm the key and model work."""
    cfg = config_from_request(request)
    try:
        # Short timeouts and no retries: a wrong key or no network should fail fast, not hang.
        from botocore.config import Config
        quick = Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 1})
        get_chat_model(cfg, max_tokens=5, config=quick).invoke("Reply with OK.")
    except Exception as e:
        # Provider error messages do not contain the key; still keep them short.
        hint = ""
        if "prefix" in str(e) or "format" in str(e):
            # Bedrock API keys start with "ABSK" (long-term) or "bedrock-api-key-" (short-term).
            hint = (f" (the key received has {len(cfg.bearer_token)} characters and starts with "
                    f"'{cfg.bearer_token[:4]}'; if that is not a Bedrock key, the browser may "
                    f"have autofilled another saved password: clear the box and paste again)")
        raise HTTPException(400, f"{type(e).__name__}: {str(e)[:200]}{hint}")
    return {"ok": True, "model": cfg.model}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
