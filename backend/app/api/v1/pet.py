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
    return pet_service.get_profile()


@router.put("/profile", response_model=PetProfileResponse)
def put_pet_profile(data: PetProfileUpdate):
    return pet_service.update_profile(data)


@router.post("/profile/photo", response_model=PetPhotoResponse)
async def post_pet_profile_photo(file: UploadFile = File(...)):
    try:
        content = await file.read(pet_service.MAX_PET_PHOTO_BYTES + 1)
        return pet_service.upload_photo(content, file.content_type or "")
    finally:
        await file.close()


@router.delete(
    "/profile/photo",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_pet_profile_photo():
    pet_service.delete_photo()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/appearance", response_model=PetAppearanceResponse)
def get_pet_appearance():
    return pet_service.get_appearance()
