"""AI 对话 + 工单草稿确认入口；模型没有直接写工单权限。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.agent import run_agent
from app.actions import cancel_ticket_action, confirm_ticket_action, get_ticket_action
from app.auth import Actor, get_actor
from app.database import get_session
from app.llm_client import LLMSettings, get_llm_settings
from app.auth import require_staff
from app.observability import metrics
from app.schemas import Ticket
from app.rag import grounded_answer
from app.retrieval import RetrievalSetupError, Strategy, search_documents
from fastapi import HTTPException

router = APIRouter(prefix="/ai", tags=["AI Agent 与待确认操作"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)


class ToolTrace(BaseModel):
    name: str
    ok: bool


class PendingActionView(BaseModel):
    action_id: str
    order_id: str
    reason: str
    status: str
    expires_at: str


class ChatResponse(BaseModel):
    answer: str
    tool_trace: list[ToolTrace]
    pending_actions: list[PendingActionView] = Field(default_factory=list)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]


class ConfirmResponse(BaseModel):
    action_id: str
    status: str
    ticket: Ticket
    newly_created: bool


@router.post("/chat", response_model=ChatResponse)
def chat(
    payload: ChatRequest,
    actor: Annotated[Actor, Depends(get_actor)],
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[LLMSettings, Depends(get_llm_settings)],
) -> ChatResponse:
    result = run_agent(session, actor, payload.message, settings)
    return ChatResponse.model_validate(result)


@router.get("/actions/{action_id}", response_model=PendingActionView)
def preview_action(
    action_id: str,
    actor: Annotated[Actor, Depends(get_actor)],
    session: Annotated[Session, Depends(get_session)],
) -> PendingActionView:
    return PendingActionView.model_validate(get_ticket_action(session, actor, action_id))


@router.post("/actions/{action_id}/confirm", response_model=ConfirmResponse, status_code=201)
def confirm_action(
    action_id: str,
    payload: ConfirmRequest,
    response: Response,
    actor: Annotated[Actor, Depends(get_actor)],
    session: Annotated[Session, Depends(get_session)],
) -> ConfirmResponse:
    ticket, is_new = confirm_ticket_action(session, actor, action_id)
    if not is_new:
        response.status_code = 200
    return ConfirmResponse(
        action_id=action_id, status="confirmed", ticket=ticket, newly_created=is_new
    )


@router.post("/actions/{action_id}/cancel", response_model=PendingActionView)
def cancel_action(
    action_id: str,
    actor: Annotated[Actor, Depends(get_actor)],
    session: Annotated[Session, Depends(get_session)],
) -> PendingActionView:
    return PendingActionView.model_validate(cancel_ticket_action(session, actor, action_id))


class KnowledgeAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=2, max_length=300)
    top_k: int = Field(default=3, ge=1, le=5)
    strategy: Strategy = "bm25"


class KnowledgeSource(BaseModel):
    source_id: str
    title: str
    heading: str
    content: str
    version: str
    score: float


class KnowledgeAnswer(BaseModel):
    answer: str
    citations: list[str]
    sources: list[KnowledgeSource]
    has_evidence: bool


@router.get("/knowledge/search", response_model=list[KnowledgeSource])
def search_policy_knowledge(
    actor: Annotated[Actor, Depends(get_actor)],
    q: Annotated[str, Query(min_length=2, max_length=300)],
    top_k: Annotated[int, Query(ge=1, le=5)] = 3,
    strategy: Strategy = "bm25",
) -> list[KnowledgeSource]:
    # 原有bm25为默认选项；其他策略需安装本地Embedding模型。
    try:
        hits = search_documents(q, top_k, strategy)
    except RetrievalSetupError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return [KnowledgeSource.model_validate(h) for h in hits]


@router.post("/knowledge/ask", response_model=KnowledgeAnswer)
def ask_policy_knowledge(
    payload: KnowledgeAskRequest,
    actor: Annotated[Actor, Depends(get_actor)],
    settings: Annotated[LLMSettings, Depends(get_llm_settings)],
) -> KnowledgeAnswer:
    # 先检索，再生成；回答必须使用实际检索到的source_id进行引用。
    from app.llm_client import call_chat_completion

    try:
        hits = search_documents(payload.question, payload.top_k, payload.strategy)
    except RetrievalSetupError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    result = grounded_answer(
        payload.question,
        hits,
        lambda messages: call_chat_completion(settings, messages, []),
    )
    return KnowledgeAnswer.model_validate(result)


@router.get("/metrics", tags=["阶段10：运维指标"])
def runtime_metrics(actor: Annotated[Actor, Depends(get_actor)]) -> dict:
    """Demo-only, in-memory summary. Restricted to staff and no user content."""
    require_staff(actor)
    return metrics.snapshot()
