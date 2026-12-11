"""Pet profile and appearance endpoints.

The profile API is deliberately partial-update friendly: clients may update one
field without accidentally resetting the other fields. Photo uploads are bounded
before they are read into memory.
"""

from fastapi import APIRouter, File, UploadFile, status
from fastapi.responses import Response

from app.schemas.pet_profile import (
    PetAppearanceResponse,
    PetPhotoResponse,
    PetProfileResponse,
    PetProfileUpdate,
)
from app.services import pet_service


router = APIRouter(prefix="/pet", tags=["pet"])


@router.get("/profile", response_model=PetProfileResponse)
def get_pet_profile():
    """Read the current profile; an absent row is represented by defaults."""
    return pet_service.get_profile()


@router.put("/profile", response_model=PetProfileResponse)
def put_pet_profile(data: PetProfileUpdate):
    """Update only fields explicitly supplied by the client."""
    fields = data.model_dump(exclude_unset=True, exclude_none=True)
    return pet_service.update_profile(fields)


@router.post("/profile/photo", response_model=PetPhotoResponse)
async def post_pet_profile_photo(file: UploadFile = File(...)):
    """Upload or replace a photo, reading at most the configured limit + 1 byte."""
    try:
        content = await file.read(pet_service.MAX_PHOTO_BYTES + 1)
        return pet_service.save_photo(content, file.content_type)
    finally:
        await file.close()


@router.delete(
    "/profile/photo",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_pet_profile_photo():
    """Delete the custom photo. Repeated deletion is safe."""
    pet_service.delete_photo()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/appearance", response_model=PetAppearanceResponse)
def get_pet_appearance():
    """Return a transient state derived from current schedule and focus facts."""
    return pet_service.get_appearance()
