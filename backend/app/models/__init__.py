"""SQLAlchemy models. Importing this package registers every table on Base."""

from app.models.admin_audit_event import AdminAuditEvent
from app.models.data_source import DataSource
from app.models.dosage_form import DosageForm
from app.models.ingredient import Ingredient
from app.models.manufacturer import Manufacturer
from app.models.medicine import Medicine
from app.models.price_history import PriceHistory
from app.models.rag_chunk_embedding import RagChunkEmbedding
from app.models.rag_document import RagDocument
from app.models.rag_document_chunk import RagDocumentChunk
from app.models.rag_document_medicine_link import RagDocumentMedicineLink
from app.models.rag_document_page import RagDocumentPage
from app.models.rag_document_review import RagDocumentReview
from app.models.rag_embedding_job import RagEmbeddingJob
from app.models.user import User

__all__ = [
    "AdminAuditEvent",
    "DataSource",
    "DosageForm",
    "Ingredient",
    "Manufacturer",
    "Medicine",
    "PriceHistory",
    "RagChunkEmbedding",
    "RagDocument",
    "RagDocumentChunk",
    "RagDocumentMedicineLink",
    "RagDocumentPage",
    "RagDocumentReview",
    "RagEmbeddingJob",
    "User",
]
