"""阶段3：演示身份识别和角色授权。

重要：这些写死的 token 只供本机学习，不是生产环境认证。
生产环境应使用正式身份提供方（OIDC/OAuth2）、密钥管理和权限体系。
"""
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


@dataclass(frozen=True)
class Actor:
    role: str
    customer_id: str | None = None

    @property
    def is_staff(self) -> bool:
        return self.role == "staff"


DEMO_TOKENS = {
    "demo-c001-token": Actor(role="customer", customer_id="DEMO-C001"),
    "demo-c002-token": Actor(role="customer", customer_id="DEMO-C002"),
    "demo-staff-token": Actor(role="staff"),
}

bearer_scheme = HTTPBearer(auto_error=False)


def get_actor(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
) -> Actor:
    if credentials is None:
        raise HTTPException(status_code=401, detail="需要演示身份令牌")
    actor = DEMO_TOKENS.get(credentials.credentials)
    if actor is None:
        raise HTTPException(status_code=401, detail="身份令牌无效")
    return actor


def require_staff(actor: Actor) -> None:
    if not actor.is_staff:
        raise HTTPException(status_code=403, detail="仅客服人员可执行此操作")


def require_customer(actor: Actor) -> str:
    if actor.is_staff or actor.customer_id is None:
        raise HTTPException(status_code=403, detail="仅客户可提交工单")
    return actor.customer_id
