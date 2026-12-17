"""FairClick AI REST API (FastAPI).

    uvicorn api:app --reload --port 8000

POST /scan            url | html | files (+ roles, jurisdiction, language, rescan_seconds, dynamic)
GET  /scan/{id}       stored report
GET  /patterns        pattern labels, official names (when loaded) and weights
POST /feedback        review queue: confirm / reject a finding
GET  /report/{id}.pdf PDF report
GET  /scan/{id}/page/{page_id}  annotated, sanitized page preview (HTML)
GET  /scan/{id}/complaint       complaint draft (text)
GET  /health
"""
from __future__ import annotations

import json
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel

from service import ScanError, ScanService, get_service

MAX_UPLOAD_FILES = 11


class Feedback(BaseModel):
    scan_id: str
    candidate_id: str
    verdict: str
    note: str = ""


def create_app(service: Optional[ScanService] = None) -> FastAPI:
    """App factory; tests pass a service built with FakeLLM so no key is needed."""
    app = FastAPI(title="FairClick AI", version="1.0.0",
                  description="Flags possible dark patterns that need review. Not legal advice.")
    app.add_middleware(CORSMiddleware, allow_origin_regex=r"^(chrome-extension://.*|http://(localhost|127\.0\.0\.1)(:\d+)?)$",
                       allow_methods=["GET", "POST"], allow_headers=["*"])

    def svc() -> ScanService:
        return service or get_service()

    @app.get("/health")
    def health() -> dict:
        return svc().health()

    @app.get("/patterns")
    def patterns() -> list[dict]:
        return svc().patterns()

    @app.post("/scan")
    async def scan(url: Optional[str] = Form(None), html: Optional[str] = Form(None),
                   files: Optional[list[UploadFile]] = File(None), roles: Optional[str] = Form(None),
                   jurisdiction: str = Form("IN"), language: str = Form("en"), name: str = Form("pasted.html"),
                   rescan_seconds: float = Form(0), dynamic: bool = Form(False)) -> dict:
        uploads = None
        if files:
            if len(files) > MAX_UPLOAD_FILES:
                raise HTTPException(400, f"Upload at most {MAX_UPLOAD_FILES} files.")
            uploads = [(f.filename or "page.html", await f.read()) for f in files]
        try:
            role_map = json.loads(roles) if roles else None
            if role_map is not None and not isinstance(role_map, dict):
                raise ValueError
        except ValueError:
            raise HTTPException(400, "roles must be a JSON object like {\"cart.html\": \"cart\"}") from None
        if not 0 <= rescan_seconds <= 300:
            raise HTTPException(400, "rescan_seconds must be between 0 and 300")
        try:
            return svc().scan(url=url or None, html=html or None, files=uploads, roles=role_map,
                              jurisdiction=jurisdiction, language=language, name=name,
                              rescan_seconds=rescan_seconds, dynamic=dynamic)
        except ScanError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get("/scan/{scan_id}")
    def get_scan(scan_id: str) -> dict:
        report = svc().get(scan_id)
        if report is None:
            raise HTTPException(404, "scan not found")
        return report

    @app.get("/scan/{scan_id}/page/{page_id}", response_class=HTMLResponse)
    def page_preview(scan_id: str, page_id: str) -> HTMLResponse:
        html = svc().annotated_page(scan_id, page_id)
        if html is None:
            raise HTTPException(404, "page not found")
        return HTMLResponse(html, headers={"Content-Security-Policy": "script-src 'none'; frame-ancestors 'self'"})

    @app.get("/scan/{scan_id}/complaint", response_class=PlainTextResponse)
    def complaint(scan_id: str) -> PlainTextResponse:
        text = svc().complaint(scan_id)
        if text is None:
            raise HTTPException(404, "scan not found")
        return PlainTextResponse(text)

    @app.post("/feedback")
    def feedback(body: Feedback) -> dict:
        try:
            return svc().feedback(body.scan_id, body.candidate_id, body.verdict, body.note)
        except ScanError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get("/report/{scan_id}.pdf")
    def report_pdf(scan_id: str) -> Response:
        pdf = svc().pdf(scan_id)
        if pdf is None:
            raise HTTPException(404, "scan not found")
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="fairclick-{scan_id}.pdf"'})

    return app


app = create_app()
