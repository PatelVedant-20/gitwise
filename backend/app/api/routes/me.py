from fastapi import APIRouter

from app.api.deps import CurrentUser
from app.api.responses import error_responses
from app.schemas.user import UserOut

router = APIRouter(tags=["users"])


@router.get("/me", response_model=UserOut, responses=error_responses(401))
async def me(user: CurrentUser) -> UserOut:
    """The signed-in user. The frontend calls this to confirm a session is accepted."""
    return UserOut.model_validate(user)
