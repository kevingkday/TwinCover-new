import asyncio
import logging
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.init_db import init_db
from app.api.auth import router as auth_router
from app.api.clients import router as clients_router
from app.api.policies import router as policies_router
from app.api.letters import router as letters_router
from app.api.rag import router as rag_router
from app.api.system import router as system_router
from app.api.submissions import router as submissions_router
from app.api.jobs import router as jobs_router
from app.api.intake import router as intake_router
from app.api.esign import router as esign_router
from app.api.carriers import router as carriers_router
from app.schemas.schemas import IntakeWebhookPayload
from app.services.email_intake_service import email_intake_service
from app.services.job_queue import job_queue

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("twincover")


async def _drain_edge_intake_queue_once() -> int:
    """Drain any offline-buffered emails from the Cloudflare Email Worker."""
    base_url = (settings.EDGE_INTAKE_QUEUE_URL or "").strip().rstrip("/")
    if not base_url:
        return 0
    headers = {"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET}
    drained = 0
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{base_url}/queue/pending", headers=headers)
            if resp.status_code != 200:
                logger.warning(f"Edge intake queue poll returned {resp.status_code}")
                return 0
            data = resp.json()
            for item in data.get("items") or []:
                queue_id = item.get("queue_id")
                payload_dict = item.get("payload") or {}
                db = SessionLocal()
                try:
                    webhook_payload = IntakeWebhookPayload.model_validate(payload_dict)
                    _, is_dup, job = email_intake_service.process_inbound_email(db, webhook_payload)
                    if job and not is_dup:
                        job_queue.schedule_background_job(job.id)
                    if queue_id:
                        await client.post(f"{base_url}/queue/{queue_id}/ack", headers=headers)
                    drained += 1
                except Exception as item_exc:
                    logger.error(f"Failed to ingest queued edge email {queue_id}: {item_exc}")
                finally:
                    db.close()
    except Exception as exc:
        logger.debug(f"Edge intake queue poller skipped: {exc}")
    if drained:
        logger.info(f"Drained {drained} offline-buffered email(s) from Cloudflare Edge Queue.")
    return drained


async def _edge_intake_poller_loop():
    """Run immediately on boot and every 60 seconds while EDGE_INTAKE_QUEUE_URL is configured."""
    while True:
        await _drain_edge_intake_queue_once()
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown lifecycle events."""
    logger.info("Initializing TwinCover backend & database schema...")
    init_db()
    poller_task = None
    if settings.EDGE_INTAKE_QUEUE_URL:
        logger.info(f"Starting Cloudflare Edge Intake Queue poller ({settings.EDGE_INTAKE_QUEUE_URL})...")
        poller_task = asyncio.create_task(_edge_intake_poller_loop())
    logger.info("TwinCover backend ready.")
    yield
    if poller_task:
        poller_task.cancel()
        try:
            await poller_task
        except asyncio.CancelledError:
            pass
    logger.info("TwinCover backend shutting down.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Vertical software for commercial insurance brokers: Policy ingestion, field verification, RAG Q&A, and client letter generation.",
    lifespan=lifespan
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount API routers
app.include_router(auth_router, prefix=settings.API_V1_STR)
app.include_router(clients_router, prefix=settings.API_V1_STR)
app.include_router(policies_router, prefix=settings.API_V1_STR)
app.include_router(letters_router, prefix=settings.API_V1_STR)
app.include_router(rag_router, prefix=settings.API_V1_STR)
app.include_router(system_router, prefix=settings.API_V1_STR)
app.include_router(submissions_router, prefix=settings.API_V1_STR)
app.include_router(jobs_router, prefix=settings.API_V1_STR)
app.include_router(intake_router, prefix=settings.API_V1_STR)
app.include_router(esign_router, prefix=settings.API_V1_STR)
app.include_router(carriers_router, prefix=settings.API_V1_STR)


@app.get("/")
def root():
    return {
        "service": "TwinCover API",
        "version": settings.VERSION,
        "status": "online",
        "docs_url": "/docs"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
