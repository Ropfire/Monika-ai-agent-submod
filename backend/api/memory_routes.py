"""Memory import, knowledge benchmark, and user verification quiz routes."""
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException

from backend.api.deps import AppRuntime, ImportMasRequest, UserQuizSubmitRequest

logger = logging.getLogger("monika.server")


def memory_router(deps: AppRuntime) -> APIRouter:
    router = APIRouter()

    @router.post("/api/memory/import_mas")
    async def import_mas_endpoint(req: Optional[ImportMasRequest] = None):
        """Импортирует вехи отношений и воспоминания из MAS в долговременную память Моники."""
        try:
            from backend.memory.mas_importer import import_mas_memories
            data = req.data if req else None
            return await import_mas_memories(deps.memory_store, data=data)
        except Exception as e:
            logger.exception("Failed to import MAS memories")
            raise HTTPException(status_code=500, detail=f"Ошибка импорта MAS: {str(e)}")

    @router.get("/api/test/knowledge")
    async def test_knowledge_endpoint():
        """Запускает бенчмарк контрольных вопросов о пользователе, отношениях, привычках и вкусах."""
        try:
            from backend.benchmark.knowledge_tester import run_knowledge_benchmark
            return await run_knowledge_benchmark(deps.memory_store)
        except Exception as e:
            logger.exception("Knowledge benchmark error")
            raise HTTPException(status_code=500, detail=f"Ошибка тестирования знаний: {str(e)}")

    @router.get("/api/user-test/quiz")
    async def get_user_quiz_endpoint(count: int = 20):
        """Возвращает набор вопросов для тестирования пользователя без правильных ответов."""
        try:
            from backend.benchmark.user_quiz import get_quiz_for_user
            return get_quiz_for_user(count=min(30, max(5, count)))
        except Exception as e:
            logger.exception("Error getting user quiz")
            raise HTTPException(status_code=500, detail=f"Ошибка создания теста: {str(e)}")

    @router.post("/api/user-test/submit")
    async def submit_user_quiz_endpoint(req: UserQuizSubmitRequest):
        """Проверяет ответы пользователя и возвращает оценку и вердикт Моники."""
        try:
            from backend.benchmark.user_quiz import evaluate_user_quiz
            return evaluate_user_quiz(req.answers)
        except Exception as e:
            logger.exception("Error evaluating user quiz")
            raise HTTPException(status_code=500, detail=f"Ошибка проверки ответов: {str(e)}")

    return router
