import json
import uuid
from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from app import eval_results
from app.agent import AgentRunner, LLMAgentRunner
from app.auth import WRITE_TABLES, Principal, get_principal
from app.settings import get_settings

app = FastAPI(title="Agentic DB Assistant")
STATIC = Path(__file__).parent / "static"


class ChatRequest(BaseModel):
    """Send exactly one of: question (new turn), answer (reply to a 'question' event),
    approve (decision on an 'approval' event). answer/approve need the session_id."""

    session_id: str | None = Field(default=None, max_length=64, pattern=r"^[\w-]+$")
    question: str | None = Field(default=None, min_length=1, max_length=1000)
    answer: str | None = Field(default=None, min_length=1, max_length=1000)
    approve: bool | None = None

    @model_validator(mode="after")
    def _exactly_one(self):
        given = [v is not None for v in (self.question, self.answer, self.approve)]
        if sum(given) != 1:
            raise ValueError("Send exactly one of question, answer, approve.")
        if self.question is None and not self.session_id:
            raise ValueError("session_id is required to answer or approve.")
        return self

    @property
    def resume_value(self):
        if self.answer is not None:
            return self.answer
        if self.approve is not None:
            return {"approve": self.approve}
        return None


@lru_cache
def _runner() -> AgentRunner:
    return LLMAgentRunner(get_settings())


def get_runner() -> AgentRunner:
    return _runner()  # singleton: it owns the in-memory session state


async def _events(runner: AgentRunner, principal: Principal, req: ChatRequest):
    session_id = req.session_id or uuid.uuid4().hex
    yield {"type": "session", "session_id": session_id}
    async for event in runner.stream(
        principal, session_id, question=req.question, resume=req.resume_value
    ):
        yield event


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/evals")
def evals_page():
    return FileResponse(STATIC / "evals.html")  # the page itself holds no data; the API below needs an admin key


def require_admin(principal: Principal = Depends(get_principal)) -> Principal:
    if principal.role != "admin":
        raise HTTPException(status_code=403, detail="Evaluation results are admin-only")
    return principal


@app.get("/evals/runs")
def evals_runs(_: Principal = Depends(require_admin)):
    return eval_results.list_runs(eval_results.RESULTS_DIR)


@app.get("/evals/runs/{name}")
def evals_run(name: str, _: Principal = Depends(require_admin)):
    data = eval_results.load_run(name, eval_results.RESULTS_DIR)
    if data is None:
        raise HTTPException(status_code=404, detail="No such run")
    return data


@app.get("/me")
def me(principal: Principal = Depends(get_principal)):
    return {"role": principal.role, "can_write": WRITE_TABLES[principal.role] != set()}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/chat")
async def chat(
    req: ChatRequest,
    principal: Principal = Depends(get_principal),
    runner: AgentRunner = Depends(get_runner),
):
    events = [e async for e in _events(runner, principal, req)]
    answer = next((e["content"] for e in reversed(events) if e["type"] == "answer"), "")
    last = events[-1]
    return {
        "session_id": events[0]["session_id"],
        "answer": answer,
        "pending": last if last["type"] in ("question", "approval") else None,
        "steps": [e for e in events if e["type"] not in ("session", "answer")],
    }


@app.post("/chat/stream")
async def chat_stream(
    req: ChatRequest,
    principal: Principal = Depends(get_principal),
    runner: AgentRunner = Depends(get_runner),
):
    async def sse():
        try:
            async for event in _events(runner, principal, req):
                yield f"data: {json.dumps(event, default=str)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'content': str(e)})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream")
