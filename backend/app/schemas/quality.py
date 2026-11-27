from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DriftLevel = Literal["stable", "moderate", "significant", "insufficient_data"]


class QualitySummary(BaseModel):
    questions: int
    errors: int
    error_rate: float | None
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    retrieval_p95_ms: float | None
    generation_p95_ms: float | None
    answered_from_documents_rate: float | None
    declined_rate: float | None
    gated_rate: float | None
    follow_up_rate: float | None
    mean_best_similarity: float | None
    feedback_up: int
    feedback_down: int
    satisfaction: float | None


class DailyQuality(BaseModel):
    date: str
    questions: int
    errors: int
    latency_p95_ms: float | None
    declined_rate: float | None
    mean_best_similarity: float | None
    feedback_up: int
    feedback_down: int


class QuestionDrift(BaseModel):
    baseline_samples: int
    recent_samples: int
    psi: float | None
    ks: float | None
    baseline_mean: float | None
    recent_mean: float | None
    level: DriftLevel


class DeclineDrift(BaseModel):
    baseline_rate: float | None
    recent_rate: float | None
    change_points: float | None
    level: DriftLevel


class ContentDrift(BaseModel):
    recent_chunks: int
    baseline_chunks: int
    similarity: float | None
    level: DriftLevel


class DriftReport(BaseModel):
    question_similarity: QuestionDrift
    decline_rate: DeclineDrift
    content: ContentDrift


class QualityReport(BaseModel):
    window_days: int
    recent_days: int
    generated_at: str
    summary: QualitySummary
    daily: list[DailyQuality]
    drift: DriftReport


class FeedbackRequest(BaseModel):
    rating: Literal[-1, 0, 1] = Field(description="1 = helpful, -1 = not helpful, 0 = clear")


class FeedbackResponse(BaseModel):
    message_id: str
    feedback: int | None
