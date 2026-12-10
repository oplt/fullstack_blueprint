from fastapi import APIRouter

from backend.modules.integrations import api_key_routes, webhook_routes

router = APIRouter()
router.include_router(api_key_routes.router)
router.include_router(webhook_routes.router)
