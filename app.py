import sys
sys.dont_write_bytecode = True

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

from agent_daemon import (
    create_and_maybe_upload_video,
    enqueue_social_event,
    get_daemon_runtime,
    handle_incoming_message,
    process_owner_instruction,
    start_daemon,
    stop_daemon,
    upload_video_by_id,
)
from config_store import (
    BASE_DIR,
    DATA_DIR,
    add_log,
    get_all_settings,
    get_credential_status,
    get_env,
    get_instruction_history,
    get_recent_logs,
    get_recent_messages,
    get_recent_videos,
    set_setting,
    update_env_secrets,
)
from social_connectors import exchange_meta_long_lived_token, extract_meta_events, test_meta_connections, verify_meta_signature


@asynccontextmanager
async def lifespan(_app: FastAPI):
    start_daemon()
    yield
    stop_daemon()


app = FastAPI(title="King 24/7 AI Social & Video Automation Agent", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ToggleRequest(BaseModel):
    running: bool


class InstructionRequest(BaseModel):
    instruction: str


class SimulateMessageRequest(BaseModel):
    platform: str = "whatsapp"
    sender_id: str = "demo_user_1"
    sender_name: str = "Ali Khan"
    message: str
    is_comment: bool = False


class GenerateVideoRequest(BaseModel):
    topic: Optional[str] = ""
    upload_now: bool = True


class UploadVideoRequest(BaseModel):
    instagram: bool = True
    facebook: bool = True


class SettingsUpdateRequest(BaseModel):
    agent_name: Optional[str] = None
    master_instructions: Optional[str] = None
    business_knowledge: Optional[str] = None
    auto_reply_whatsapp: Optional[bool] = None
    auto_reply_facebook: Optional[bool] = None
    auto_reply_instagram: Optional[bool] = None
    auto_reply_comments: Optional[bool] = None
    daily_video_enabled: Optional[bool] = None
    daily_video_time: Optional[str] = None
    timezone_offset_hours: Optional[str] = None
    video_topic_niche: Optional[str] = None
    video_language: Optional[str] = None
    video_voice: Optional[str] = None
    video_duration_sec: Optional[int] = None
    auto_upload_instagram: Optional[bool] = None
    auto_upload_facebook: Optional[bool] = None
    public_base_url: Optional[str] = None
    secrets: Optional[dict[str, str]] = None


class ExchangeTokenRequest(BaseModel):
    short_token: str
    app_id: str
    app_secret: str
    page_id: Optional[str] = ""


@app.get("/", response_class=HTMLResponse)
def serve_dashboard():
    for name in ("index.html", "dashboard.html"):
        html_file = BASE_DIR / name
        if html_file.exists():
            return HTMLResponse(html_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>index.html not found</h1>", status_code=404)


@app.get("/health")
def health_check():
    runtime = get_daemon_runtime()
    return {"ok": True, **runtime}


@app.get("/api/status")
def api_status():
    return {
        "runtime": get_daemon_runtime(),
        "credentials": get_credential_status(),
        "settings": get_all_settings(),
        "messages": get_recent_messages(40),
        "videos": get_recent_videos(15),
        "logs": get_recent_logs(50),
        "instructions": get_instruction_history(12),
    }


@app.post("/api/agent/toggle")
def api_toggle_agent(body: ToggleRequest):
    set_setting("agent_running", "1" if body.running else "0")
    add_log("INFO", "control", f"Owner toggled agent running = {body.running}")
    return {"ok": True, "agent_running": body.running, "runtime": get_daemon_runtime()}


@app.post("/api/instruct")
def api_instruct(body: InstructionRequest):
    res = process_owner_instruction(body.instruction)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Instruction failed"))
    return res


@app.post("/api/simulate-message")
def api_simulate_message(body: SimulateMessageRequest):
    if body.platform.lower() not in ("whatsapp", "facebook", "instagram"):
        raise HTTPException(status_code=400, detail="Platform must be whatsapp, facebook, or instagram")
    return handle_incoming_message(
        platform=body.platform,
        sender_id=body.sender_id,
        sender_name=body.sender_name,
        text=body.message,
        is_comment=body.is_comment,
        force_reply=True,
    )


@app.post("/api/video/generate")
def api_generate_video(body: GenerateVideoRequest):
    try:
        return create_and_maybe_upload_video(topic_override=body.topic or "", upload_now=body.upload_now)
    except Exception as exc:
        add_log("ERROR", "video_pipeline", "Manual video generation failed", str(exc))
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/video/upload/{video_id}")
def api_upload_video(video_id: int, body: UploadVideoRequest):
    res = upload_video_by_id(video_id, to_instagram=body.instagram, to_facebook=body.facebook)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error", "Upload failed"))
    return res


@app.post("/api/settings")
def api_update_settings(body: SettingsUpdateRequest):
    bool_fields = [
        "auto_reply_whatsapp",
        "auto_reply_facebook",
        "auto_reply_instagram",
        "auto_reply_comments",
        "daily_video_enabled",
        "auto_upload_instagram",
        "auto_upload_facebook",
    ]
    str_fields = [
        "agent_name",
        "master_instructions",
        "business_knowledge",
        "daily_video_time",
        "timezone_offset_hours",
        "video_topic_niche",
        "video_language",
        "video_voice",
        "public_base_url",
    ]
    data = body.model_dump()
    for field in bool_fields:
        if data.get(field) is not None:
            set_setting(field, "1" if data[field] else "0")
    for field in str_fields:
        if data.get(field) is not None:
            set_setting(field, str(data[field]).strip())
    if body.video_language is not None and body.video_voice is None:
        set_setting("video_voice", "")
    if data.get("video_duration_sec") is not None:
        set_setting("video_duration_sec", str(max(8, min(60, int(data["video_duration_sec"])))))

    if body.secrets:
        update_env_secrets(body.secrets)
        if body.secrets.get("PUBLIC_BASE_URL"):
            set_setting("public_base_url", body.secrets["PUBLIC_BASE_URL"].strip())

    add_log("INFO", "settings", "Owner updated settings/credentials")
    return {"ok": True, "settings": get_all_settings(), "credentials": get_credential_status()}


@app.post("/api/test-connections")
def api_test_connections():
    results = test_meta_connections()
    add_log("INFO", "connections", "Tested live API connections", str(results))
    return {"ok": True, "results": results}


@app.post("/api/meta/exchange-token")
def api_exchange_meta_token(body: ExchangeTokenRequest):
    res = exchange_meta_long_lived_token(
        short_token=body.short_token,
        app_id=body.app_id,
        app_secret=body.app_secret,
        page_id=body.page_id or "",
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Exchange failed"))
    return res


@app.get("/media/{filename}")
def serve_media(filename: str):
    if "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Invalid media filename")
    path: Path = DATA_DIR / filename
    if not path.exists():
        path = BASE_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="Media file not found")
    return FileResponse(path, media_type="video/mp4", filename=filename)


@app.get("/webhook/meta")
def verify_meta_webhook(
    hub_mode: Optional[str] = Query(None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(None, alias="hub.challenge"),
):
    expected_token = get_env("META_VERIFY_TOKEN", "king_ai_verify_2026")
    if hub_mode == "subscribe" and hub_verify_token == expected_token and hub_challenge:
        add_log("INFO", "webhook", "Meta webhook verified successfully")
        return PlainTextResponse(hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@app.post("/webhook/meta")
async def receive_meta_webhook(request: Request):
    raw_body = await request.body()
    sig = request.headers.get("X-Hub-Signature-256", "")
    if not verify_meta_signature(raw_body, sig):
        add_log("WARN", "webhook", "Rejected webhook with invalid X-Hub-Signature-256")
        raise HTTPException(status_code=403, detail="Invalid signature")

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON"}, status_code=400)

    events = extract_meta_events(payload)
    for ev in events:
        enqueue_social_event(ev)

    if events:
        add_log("INFO", "webhook", f"Queued {len(events)} incoming social event(s)")
    return {"ok": True, "queued": len(events)}


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=False)
