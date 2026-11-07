"""阶段8：具有数据库持久化、受控状态转移和工具隔离的多轮业务工作流。

状态图：need_order -> need_reason -> ready -> awaiting_confirmation -> [外部确认后] completed。
模型只抽取字段。订单权限、状态转移和草稿写入由确定性Python逻辑负责。
"""

from time import time
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app.actions import prepare_ticket_in_transaction
from app.auth import Actor, require_customer
from app.llm_client import LLMSettings, call_chat_completion
from app.models import (
    AgentWorkflowDB,
    AgentWorkflowStepDB,
    OrderDB,
    PendingTicketActionDB,
)
from app.schemas import TicketRequest

EDITABLE_STATES = ("need_order", "need_reason", "ready")

# 只允许模型提取业务字段；这里没有创建工单、退款和数据库写入工具。
EXTRACTION_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "extract_ticket_fields",
            "description": "仅提取用户在本轮明确提供的售后订单编号和原因。不得猜测、补全或执行操作。",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "本轮用户明确给出的完整订单编号；没有则不要填写"},
                    "reason": {"type": "string", "description": "本轮用户明确描述的售后原因；没有则不要填写"},
                },
                "additionalProperties": False,
            },
        },
    }
]


class ExtractedFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str | None = Field(default=None, min_length=1, max_length=32)
    reason: str | None = Field(default=None, min_length=3, max_length=500)


def _now() -> int:
    return int(time())


def _find_workflow(session: Session, workflow_id: str, customer_id: str) -> AgentWorkflowDB:
    record = session.get(AgentWorkflowDB, workflow_id)
    if record is None or record.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="工作流不存在")
    return record


def _write_step(
    session: Session, workflow_id: str, event: str, old: str | None, new: str, sequence: int
) -> None:
    session.add(
        AgentWorkflowStepDB(
            step_id=f"WS-{uuid4().hex.upper()}",
            workflow_id=workflow_id,
            event=event,
            sequence=sequence,
            old_state=old,
            new_state=new,
            created_at=_now(),
        )
    )


def _public_view(session: Session, record: AgentWorkflowDB) -> dict[str, Any]:
    """GET不修改数据库；确认结果从已有的安全草稿表计算。"""
    status = record.state
    action_id = record.action_id
    ticket_id = None
    if action_id:
        action = session.get(PendingTicketActionDB, action_id)
        if action is not None:
            ticket_id = action.ticket_id
            if action.status == "confirmed":
                status = "completed"
            elif action.status == "cancelled":
                status = "cancelled"
            elif action.expires_at <= _now() and action.status == "pending":
                status = "expired"

    stmt = (
        select(AgentWorkflowStepDB)
        .where(AgentWorkflowStepDB.workflow_id == record.workflow_id)
        .order_by(AgentWorkflowStepDB.sequence, AgentWorkflowStepDB.step_id)
    )
    steps = [
        {
            "event": step.event,
            "sequence": step.sequence,
            "old_state": step.old_state,
            "new_state": step.new_state,
            "created_at": step.created_at,
        }
        for step in session.scalars(stmt).all()
    ]
    prompts = {
        "need_order": "请提供需要申请售后的完整订单编号。",
        "need_reason": "已记录订单编号，请描述具体售后原因。",
        "ready": "信息已齐全，请先检查订单与原因，再调用 /prepare 生成待确认草稿。",
        "awaiting_confirmation": "草稿已生成，请查看草稿并使用独立确认接口操作。聊天中的确认不会创建工单。",
        "completed": "工单已创建。",
        "cancelled": "该操作已取消。",
        "expired": "草稿已过期，请创建新工作流。",
    }
    return {
        "workflow_id": record.workflow_id,
        "state": status,
        "order_id": record.order_id,
        "reason": record.reason,
        "action_id": action_id,
        "ticket_id": ticket_id,
        "version": record.version,
        "next_step": prompts.get(status, "请检查工作流状态。"),
        "steps": steps,
    }


def start_workflow(engine: Engine, actor: Actor) -> dict[str, Any]:
    customer_id = require_customer(actor)
    workflow_id = f"WF-{uuid4().hex.upper()}"
    now = _now()
    with Session(engine) as session:
        with session.begin():
            session.add(
                AgentWorkflowDB(
                    workflow_id=workflow_id,
                    customer_id=customer_id,
                    state="need_order",
                    order_id=None,
                    reason=None,
                    action_id=None,
                    version=0,
                    created_at=now,
                    updated_at=now,
                )
            )
            _write_step(session, workflow_id, "started", None, "need_order", 0)
        record = _find_workflow(session, workflow_id, customer_id)
        return _public_view(session, record)


def get_workflow(engine: Engine, actor: Actor, workflow_id: str) -> dict[str, Any]:
    customer_id = require_customer(actor)
    with Session(engine) as session:
        return _public_view(session, _find_workflow(session, workflow_id, customer_id))


def _extract_fields(message: str, settings: LLMSettings) -> ExtractedFields:
    """模型只提取信息。不接受模型建议的下一步动作或任意函数调用。"""
    completion = call_chat_completion(
        settings,
        [
            {
                "role": "system",
                "content": (
                    "你是售后工单字段提取器。只提取本轮输入里用户明确提供的完整订单号与原因。"
                    "不要猜测或补全；不要使用示例中的订单；不要执行操作。"
                    "若缺少字段可以不填写。请优先调用extract_ticket_fields。"
                ),
            },
            {"role": "user", "content": message},
        ],
        EXTRACTION_TOOLS,
    )
    calls = completion.get("tool_calls") or []
    if not isinstance(calls, list):
        raise HTTPException(status_code=502, detail="模型返回的字段格式不正确")
    if not calls:
        return ExtractedFields()
    if len(calls) != 1 or not isinstance(calls[0], dict):
        raise HTTPException(status_code=502, detail="模型返回了意外的工具调用")
    function = calls[0].get("function")
    if not isinstance(function, dict) or function.get("name") != "extract_ticket_fields":
        raise HTTPException(status_code=502, detail="模型试图调用不允许的工具")
    raw_args = function.get("arguments")
    if not isinstance(raw_args, str):
        raise HTTPException(status_code=502, detail="模型返回的工具参数格式不正确")
    try:
        return ExtractedFields.model_validate_json(raw_args)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="模型提取的字段未通过校验") from exc


def continue_workflow(
    engine: Engine,
    actor: Actor,
    workflow_id: str,
    message: str,
    settings: LLMSettings,
) -> dict[str, Any]:
    customer_id = require_customer(actor)
    # 首先取得版本快照，远程LLM调用期间不持有数据库事务。
    with Session(engine) as session:
        current = _find_workflow(session, workflow_id, customer_id)
        if current.state not in EDITABLE_STATES:
            raise HTTPException(status_code=409, detail="工作流已进入确认阶段，不能继续修改信息")
        expected_version = current.version

    fields = _extract_fields(message, settings)
    with Session(engine) as session:
        with session.begin():
            # 乐观并发控制：同一版本最多成功修改一次。
            claimed = session.execute(
                update(AgentWorkflowDB)
                .where(
                    AgentWorkflowDB.workflow_id == workflow_id,
                    AgentWorkflowDB.customer_id == customer_id,
                    AgentWorkflowDB.version == expected_version,
                    AgentWorkflowDB.state.in_(EDITABLE_STATES),
                )
                .values(version=expected_version + 1, updated_at=_now())
            )
            if claimed.rowcount != 1:
                raise HTTPException(status_code=409, detail="工作流已被另一请求更新，请重新读取后重试")
            record = _find_workflow(session, workflow_id, customer_id)
            old_state = record.state
            if fields.order_id is not None:
                if record.order_id is not None and record.order_id != fields.order_id:
                    raise HTTPException(status_code=409, detail="订单已绑定，修改订单请创建新工作流")
                # 所属客户的订单才能进入工作流；不存在/无权限均返回404。
                order = session.get(OrderDB, fields.order_id)
                if order is None or order.customer_id != customer_id:
                    raise HTTPException(status_code=404, detail="订单不存在")
                record.order_id = fields.order_id
            if fields.reason is not None:
                record.reason = fields.reason
            if record.order_id and record.reason:
                record.state = "ready"
            elif record.order_id:
                record.state = "need_reason"
            else:
                record.state = "need_order"
            _write_step(session, workflow_id, "fields_updated", old_state, record.state, expected_version + 1)
        return _public_view(session, record)


def prepare_workflow(engine: Engine, actor: Actor, workflow_id: str) -> dict[str, Any]:
    customer_id = require_customer(actor)
    with Session(engine) as session:
        with session.begin():
            # 先执行条件更新，避免两次同时点击创建两份待确认草稿。
            claimed = session.execute(
                update(AgentWorkflowDB)
                .where(
                    AgentWorkflowDB.workflow_id == workflow_id,
                    AgentWorkflowDB.customer_id == customer_id,
                    AgentWorkflowDB.state == "ready",
                )
                .values(state="awaiting_confirmation", version=AgentWorkflowDB.version + 1, updated_at=_now())
            )
            record = _find_workflow(session, workflow_id, customer_id)
            if claimed.rowcount == 1:
                # 字段已收集完整，草稿与状态更新共享一个事务。
                preview = prepare_ticket_in_transaction(
                    session, actor, TicketRequest(order_id=record.order_id, reason=record.reason)
                )
                # 先INSERT草稿再UPDATE工作流外键；两步仍在同一事务中。
                session.flush()
                record.action_id = preview["action_id"]
                _write_step(session, workflow_id, "draft_prepared", "ready", "awaiting_confirmation", record.version)
            elif record.state != "awaiting_confirmation":
                raise HTTPException(status_code=409, detail="信息尚未收集完整或工作流不可继续")
        return _public_view(session, record)
