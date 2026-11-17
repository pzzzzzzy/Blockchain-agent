from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request

from . import __version__
from .clients import build_http_client
from .models import AssessmentRequest, AssessmentResponse, BatchAssessmentRequest, BatchAssessmentResponse
from .service import RiskAssessmentService


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = build_http_client()
    app.state.service = RiskAssessmentService(client)
    yield
    await client.aclose()


app = FastAPI(
    title="Multi-Asset Risk Agent",
    description="Evidence-first execution, volatility, settlement, and data-quality risk reports.",
    version=__version__,
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    return {"status": "ok", "version": __version__}


@app.get("/health/data-sources")
async def data_source_health(request: Request):
    return await request.app.state.service.source_health()


@app.get("/health/llm")
async def llm_health(request: Request):
    return await request.app.state.service.llm_health()


@app.post("/risk-assessments", response_model=AssessmentResponse)
async def create_assessment(payload: AssessmentRequest, request: Request):
    return await request.app.state.service.assess(payload)


@app.post("/batch-risk-assessments", response_model=BatchAssessmentResponse)
async def create_batch_assessment(payload: BatchAssessmentRequest, request: Request):
    return await request.app.state.service.assess_batch(payload)


@app.get("/risk-assessments/{assessment_id}", response_model=AssessmentResponse)
async def get_assessment(assessment_id: str, request: Request):
    result = request.app.state.service.get(assessment_id)
    if result is None:
        raise HTTPException(status_code=404, detail="assessment not found")
    return result
