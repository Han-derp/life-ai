from fastapi import APIRouter, Query, Response, status

from app.schemas.timeline import TimelineCreate, TimelineResponse, TimelineUpdate
from app.services.timeline_service import (
    create_timeline_event, delete_timeline_event, list_timeline_for_date,
    update_timeline_event,
)

router = APIRouter(prefix="/timeline", tags=["timeline"])


@router.get("/today", response_model=list[TimelineResponse])
def get_today_timeline(local_date: str | None = Query(default=None)):
    return list_timeline_for_date(local_date)


@router.post("", response_model=TimelineResponse, status_code=201)
def post_timeline(data: TimelineCreate):
    return create_timeline_event(data)


@router.patch("/{event_id}", response_model=TimelineResponse)
def patch_timeline(event_id: int, data: TimelineUpdate):
    return update_timeline_event(event_id, data)


@router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_timeline(event_id: int):
    delete_timeline_event(event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
