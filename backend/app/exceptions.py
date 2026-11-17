"""Custom exceptions. The API layer turns these into clean HTTP error responses."""


class RAGError(Exception):
    """Base class for all expected (handled) errors in this app."""

    status_code = 500


class InvalidPDFError(RAGError):
    status_code = 400


class EmptyDocumentError(RAGError):
    status_code = 422


class NoDocumentsError(RAGError):
    status_code = 400


class LLMError(RAGError):
    status_code = 502


class NotFoundError(RAGError):
    status_code = 404
