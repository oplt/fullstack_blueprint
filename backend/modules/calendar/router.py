from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.core.pagination import (
    PaginatedResponse,
    PaginationParams,
    paginated_response,
    pagination_params,
)
from backend.modules.calendar.schemas import CalendarItemCreate, CalendarItemResponse
from backend.modules.calendar.service import CalendarService
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/items", response_model=PaginatedResponse[CalendarItemResponse])
async def list_calendar_items(
    start_date: date,
    end_date: date,
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = CalendarService(db)
    items, total = await service.list_items_page(
        current_user, start_date, end_date, limit=pagination.limit, offset=pagination.offset
    )
    return paginated_response(items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.post("/items", response_model=CalendarItemResponse, status_code=201)
async def create_calendar_item(
    payload: CalendarItemCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = CalendarService(db)
    return await service.create_item(current_user, payload)
