from fastapi import APIRouter

from app.api.routes import chat, explain, health, jobs, me, repo_data, repos

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(me.router)
api_router.include_router(repos.router)
api_router.include_router(repo_data.router)
api_router.include_router(chat.router)
api_router.include_router(explain.router)
api_router.include_router(jobs.router)
