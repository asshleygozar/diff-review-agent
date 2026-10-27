from fastapi import APIRouter
from app.api.v1.routes.auth import authRouter
from app.api.v1.routes.repository import repositoryRouter

v1_router = APIRouter(prefix="/v1", tags=["v1"])

v1_router.include_router(authRouter, prefix="/auth", tags=["Authentication"])
v1_router.include_router(
    repositoryRouter,
    prefix="/repositories",
    tags=["Repositories"],
)
