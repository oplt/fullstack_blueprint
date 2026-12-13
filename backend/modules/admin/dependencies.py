import logging

from fastapi import Depends, HTTPException

from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

logger = logging.getLogger("backend.authz")


async def get_admin_user(current_user: Principal = Depends(get_current_principal)) -> Principal:
    if not current_user.is_admin:
        logger.warning("authorization_failed action=admin_access user_id=%s", current_user.id)
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user
