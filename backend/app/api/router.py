from fastapi import APIRouter

from app.api.routes import health, jobs, me, repos

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(me.router)
api_router.include_router(repos.router)
api_router.include_router(jobs.router)
