from fastapi import FastAPI
from pydantic import BaseModel

from agent import run_agent


app = FastAPI(
    title="GRC Process Governance Agent",
    version="1.0.0",
)


class InvokeRequest(BaseModel):
    query: str


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "agent": "grc-process-governance-agent"
    }


@app.post("/invoke")
def invoke(request: InvokeRequest):
    response = run_agent(request.query)

    return {
        "status": "success",
        "response": response,
    }