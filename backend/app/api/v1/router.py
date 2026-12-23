from fastapi import APIRouter

from app.api.v1.routes import (
    auth_routes,
    health_routes,
    medicine_routes,
    rag_answer_routes,
    rag_document_routes,
    rag_evaluation_routes,
    rag_licence_admin_routes,
    rag_ocr_routes,
    rag_retrieval_routes,
    rag_workflow_routes,
    user_admin_routes,
)

api_router = APIRouter()
api_router.include_router(health_routes.router)
api_router.include_router(medicine_routes.router)
api_router.include_router(auth_routes.router)
api_router.include_router(user_admin_routes.router)
api_router.include_router(rag_document_routes.router)
api_router.include_router(rag_workflow_routes.router)
api_router.include_router(rag_licence_admin_routes.router)
api_router.include_router(rag_ocr_routes.router)
api_router.include_router(rag_retrieval_routes.router)
api_router.include_router(rag_answer_routes.router)
api_router.include_router(rag_evaluation_routes.router)
