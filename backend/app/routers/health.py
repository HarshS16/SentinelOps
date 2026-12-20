from fastapi import APIRouter

from app.config import get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "env": get_settings().app_env,
        "llm_provider": get_settings().llm_provider,
    }
