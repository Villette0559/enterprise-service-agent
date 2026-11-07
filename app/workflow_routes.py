"""状态机工作流API。所有读写均按当前认证客户的身份隔离。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import Actor, get_actor
from app.database import get_session
from app.llm_client import LLMSettings, get_llm_settings
from app.workflow import continue_workflow, get_workflow, prepare_workflow, start_workflow

router = APIRouter(prefix="/ai/workflows", tags=["阶段8：持久化工作流"])


class WorkflowStepResponse(BaseModel):
    event: str
    sequence: int
    old_state: str | None
    new_state: str
    created_at: int


class WorkflowResponse(BaseModel):
    workflow_id: str
    state: Literal[
        "need_order", "need_reason", "ready", "awaiting_confirmation",
        "completed", "cancelled", "expired",
    ]
    order_id: str | None
    reason: str | None
    action_id: str | None
    ticket_id: str | None
    version: int
    next_step: str
    steps: list[WorkflowStepResponse]


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=500)


ActorDep = Annotated[Actor, Depends(get_actor)]
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[LLMSettings, Depends(get_llm_settings)]


@router.post("", response_model=WorkflowResponse, status_code=201)
def create_workflow(actor: ActorDep, session: SessionDep) -> WorkflowResponse:
    # 新Session事务独立于GET/其他工具，避免Session自动开启的事务相互嵌套。
    return WorkflowResponse.model_validate(start_workflow(session.get_bind(), actor))


@router.get("/{workflow_id}", response_model=WorkflowResponse)
def read_workflow(workflow_id: str, actor: ActorDep, session: SessionDep) -> WorkflowResponse:
    return WorkflowResponse.model_validate(get_workflow(session.get_bind(), actor, workflow_id))


@router.post("/{workflow_id}/messages", response_model=WorkflowResponse)
def add_workflow_message(
    workflow_id: str,
    payload: MessageRequest,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> WorkflowResponse:
    return WorkflowResponse.model_validate(
        continue_workflow(session.get_bind(), actor, workflow_id, payload.message, settings)
    )


@router.post("/{workflow_id}/prepare", response_model=WorkflowResponse)
def prepare_workflow_action(
    workflow_id: str, actor: ActorDep, session: SessionDep
) -> WorkflowResponse:
    return WorkflowResponse.model_validate(prepare_workflow(session.get_bind(), actor, workflow_id))
