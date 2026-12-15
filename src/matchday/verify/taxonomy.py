"""Verifier result taxonomy.

ErrorType values follow Thomson and Reiter style classification.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel


class ErrorType(StrEnum):
    CITATION = "CITATION"
    RETRIEVAL_IRRELEVANT = "RETRIEVAL_IRRELEVANT"
    NUMBER = "NUMBER"
    NAME = "NAME"
    CONTEXT = "CONTEXT"
    UNSUPPORTED = "UNSUPPORTED"


class VerifyStatus(StrEnum):
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    UNSUPPORTED = "UNSUPPORTED"


class ClaimResult(BaseModel):
    claim_id: str
    status: VerifyStatus
    error_types: list[ErrorType] = []
    reason: str = ""
