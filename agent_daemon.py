import queue
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from config_store import (
    add_log,
    get_all_settings,
    get_conversation_history,
    get_credential_status,
    get_setting,
    get_video,
    record_instruction,
    record_message,
    save_video_record,
    set_setting,
    update_video_upload_status,
)
from gemini_brain import generate_social_reply, generate_video_plan, run_agent_instruction
from social_connectors import dispatch_reply, upload_facebook_video, upload_instagram_reel
from video_studio import render_vertical_video

_EVENT_QUEUE: queue.Queue = queue.Queue()
_SHUTDOWN = threading.Event()
_WORKER_STARTED = False
_START_LOCK = threading.Lock()
_VIDEO_LOCK = threading.Lock()
_LAST_HEARTBEAT = ""
_CURRENT_ACTIVITY = "Idle & watching channels"


def _local_now() -> datetime:
    try:
        offset_h = float(get_setting("timezone_offset_hours", "5"))
    except ValueError:
        offset_h = 5.0
    return datetime.now(timezone.utc) + timedelta(hours=offset_h)


def get_daemon_runtime() -> dict:
    return {
        "worker_alive": _WORKER_STARTED and not _SHUTDOWN.is_set(),
        "agent_running": get_setting("agent_running") == "1",
        "last_heartbeat": _LAST_HEARTBEAT,
        "current_activity": _CURRENT_ACTIVITY,
        "queued_events": _EVENT_QUEUE.qsize(),
    }


def upload_video_by_id(video_id: int, to_instagram: bool = True, to_facebook: bool = True) -> dict:
    video = get_video(video_id)
    if not video:
        return {"ok": False, "error": f"Video {video_id} not found"}

    import json
    try:
        script = json.loads(video["script_json"])
    except Exception:
        script = {}

    title = video["title"]
    caption = script.get("caption") or f"{title} #AI #Automation"
    results = {}

    if to_instagram:
        ig_res = upload_instagram_reel(video["filename"], caption)
        update_video_upload_status(
            video_id,
            "instagram",
            ig_res.get("status", "failed"),
            ig_res.get("remote_id", ""),
            ig_res.get("error", "") or ig_res.get("remote_id", ""),
        )
        results["instagram"] = ig_res

    if to_facebook:
        fb_res = upload_facebook_video(video["filename"], title, caption)
        update_video_upload_status(
            video_id,
            "facebook",
            fb_res.get("status", "failed"),
            fb_res.get("remote_id", ""),
            fb_res.get("error", "") or fb_res.get("remote_id", ""),
        )
        results["facebook"] = fb_res

    return {"ok": True, "video_id": video_id, "results": results}


def create_and_maybe_upload_video(topic_override: str = "", upload_now: bool = True) -> dict:
    global _CURRENT_ACTIVITY
    with _VIDEO_LOCK:
        _CURRENT_ACTIVITY = "Generating AI video script & voiceover"
        topic = (topic_override or get_setting("video_topic_niche") or "AI Automation & Productivity").strip()
        language = get_setting("video_language", "en")
        voice = get_setting("video_voice", "")
        brand_name = get_setting("agent_name", "King AI Agent")
        try:
            duration_target = int(float(get_setting("video_duration_sec", "18")))
        except ValueError:
            duration_target = 18

        add_log("INFO", "video_pipeline", f"Starting video generation for topic: {topic}")
        plan = generate_video_plan(topic_hint=topic, language=language, duration_sec=duration_target)
        _CURRENT_ACTIVITY = "Rendering 720x1280 MP4 video"
        filename, actual_duration = render_vertical_video(
            plan=plan,
            brand_name=brand_name,
            language=language,
            voice_override=voice,
        )
        video_id = save_video_record(
            title=plan.get("title", topic[:50]),
            topic=topic,
            script_data=plan,
            filename=filename,
            audio_filename="",
            duration_sec=actual_duration,
        )
        add_log("INFO", "video_pipeline", f"Video #{video_id} rendered: {filename} ({actual_duration}s)")

        upload_results = {}
        if upload_now:
            do_ig = get_setting("auto_upload_instagram") == "1"
            do_fb = get_setting("auto_upload_facebook") == "1"
            if do_ig or do_fb:
                _CURRENT_ACTIVITY = "Uploading video to configured social channels"
                upload_results = upload_video_by_id(video_id, to_instagram=do_ig, to_facebook=do_fb).get("results", {})
        _CURRENT_ACTIVITY = "Running 24/7 autonomous loop"
        return {
            "ok": True,
            "video_id": video_id,
            "filename": filename,
            "title": plan.get("title", topic),
            "duration_sec": actual_duration,
            "uploads": upload_results,
        }


def handle_incoming_message(
    platform: str,
    sender_id: str,
    sender_name: str,
    text: str,
    external_id: str = "",
    is_comment: bool = False,
    force_reply: bool = False,
) -> dict:
    """Process an incoming WhatsApp/Facebook/Instagram message or comment and reply automatically."""
    platform = platform.lower().strip()
    inserted = record_message(
        platform=platform,
        sender_id=sender_id,
        sender_name=sender_name,
        direction="incoming",
        message_text=text,
        external_id=external_id,
        delivery_status="received",
    )
    if external_id and not inserted:
        return {"ok": True, "skipped": True, "reason": "duplicate_external_id"}

    if not force_reply:
        if get_setting("agent_running") != "1":
            add_log("INFO", "auto_reply", f"Agent paused; skipped auto-reply for {platform}/{sender_name}")
            return {"ok": True, "skipped": True, "reason": "agent_paused"}
        toggle_key = f"auto_reply_{platform}"
        if get_setting(toggle_key, "1") != "1":
            return {"ok": True, "skipped": True, "reason": f"{toggle_key}_disabled"}
        if is_comment and get_setting("auto_reply_comments", "1") != "1":
            return {"ok": True, "skipped": True, "reason": "comment_replies_disabled"}

    history = get_conversation_history(platform, sender_id, limit=12)
    try:
        reply_text = generate_social_reply(platform, sender_name, text, history)
    except Exception as exc:
        add_log("ERROR", "auto_reply", f"Gemini reply error on {platform}", str(exc))
        reply_text = "Thank you for reaching out! We received your message and will assist you shortly."

    send_res = dispatch_reply(platform, sender_id, reply_text, is_comment=is_comment)
    status_label = send_res.get("mode", "ok") if send_res.get("ok") else "failed"
    record_message(
        platform=platform,
        sender_id=sender_id,
        sender_name=sender_name,
        direction="outgoing",
        message_text=reply_text,
        external_id="",
        delivery_status=status_label,
    )
    add_log(
        "INFO" if send_res.get("ok") else "WARN",
        f"{platform}_reply",
        f"Replied to {sender_name} ({status_label})",
        send_res.get("error") or reply_text[:200],
    )
    return {"ok": True, "reply": reply_text, "delivery": send_res}


def enqueue_social_event(event: dict) -> None:
    _EVENT_QUEUE.put(event)


TOOL_DECLARATIONS = [
    {
        "name": "set_agent_running",
        "description": "Start or stop the 24/7 continuous AI agent loop.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"running": {"type": "BOOLEAN"}},
            "required": ["running"],
        },
    },
    {
        "name": "update_master_instructions",
        "description": "Update the permanent master instructions the AI follows when replying on WhatsApp, Facebook, and Instagram.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"instructions": {"type": "STRING"}},
            "required": ["instructions"],
        },
    },
    {
        "name": "update_business_knowledge",
        "description": "Update verified business info, services, prices, timings, phone numbers, and FAQ for customer replies.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"knowledge": {"type": "STRING"}},
            "required": ["knowledge"],
        },
    },
    {
        "name": "configure_daily_video",
        "description": "Configure automatic daily video generation and auto-uploading schedule.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "enabled": {"type": "BOOLEAN"},
                "daily_time_hhmm": {"type": "STRING", "description": "24h HH:MM format e.g. 18:00"},
                "topic_niche": {"type": "STRING"},
                "language": {"type": "STRING", "description": "Language code: en, ur, hi, or ar"},
                "auto_upload_instagram": {"type": "BOOLEAN"},
                "auto_upload_facebook": {"type": "BOOLEAN"},
            },
            "required": ["enabled"],
        },
    },
    {
        "name": "create_and_upload_video_now",
        "description": "Immediately create a vertical MP4 video and optionally upload it to Instagram/Facebook.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "topic": {"type": "STRING"},
                "upload_now": {"type": "BOOLEAN"},
            },
            "required": ["topic"],
        },
    },
    {
        "name": "toggle_platform_auto_reply",
        "description": "Enable or disable automatic AI replies per social platform.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "whatsapp": {"type": "BOOLEAN"},
                "facebook": {"type": "BOOLEAN"},
                "instagram": {"type": "BOOLEAN"},
                "comments": {"type": "BOOLEAN"},
            },
        },
    },
    {
        "name": "send_manual_social_reply",
        "description": "Send a message right now to a specific user on whatsapp, facebook, or instagram.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "platform": {"type": "STRING", "description": "whatsapp, facebook, or instagram"},
                "recipient_id": {"type": "STRING"},
                "message": {"type": "STRING"},
            },
            "required": ["platform", "recipient_id", "message"],
        },
    },
    {
        "name": "get_live_agent_status",
        "description": "Inspect current settings, credentials readiness, and daemon status.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
]


def _execute_agent_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "set_agent_running":
        running = bool(args.get("running", True))
        set_setting("agent_running", "1" if running else "0")
        add_log("INFO", "control", f"Agent running state set to {running}")
        return {"ok": True, "agent_running": running}

    if name == "update_master_instructions":
        inst = str(args.get("instructions", "")).strip()
        if inst:
            set_setting("master_instructions", inst)
            add_log("INFO", "control", "Updated master instructions", inst[:200])
        return {"ok": True, "master_instructions": get_setting("master_instructions")}

    if name == "update_business_knowledge":
        kb = str(args.get("knowledge", "")).strip()
        if kb:
            set_setting("business_knowledge", kb)
            add_log("INFO", "control", "Updated business knowledge", kb[:200])
        return {"ok": True, "business_knowledge": get_setting("business_knowledge")}

    if name == "configure_daily_video":
        if "enabled" in args:
            set_setting("daily_video_enabled", "1" if args["enabled"] else "0")
        if args.get("daily_time_hhmm"):
            set_setting("daily_video_time", str(args["daily_time_hhmm"]).strip())
        if args.get("topic_niche"):
            set_setting("video_topic_niche", str(args["topic_niche"]).strip())
        if args.get("language"):
            set_setting("video_language", str(args["language"]).strip().lower())
            set_setting("video_voice", "")
        if "auto_upload_instagram" in args:
            set_setting("auto_upload_instagram", "1" if args["auto_upload_instagram"] else "0")
        if "auto_upload_facebook" in args:
            set_setting("auto_upload_facebook", "1" if args["auto_upload_facebook"] else "0")
        add_log("INFO", "scheduler", "Updated daily video schedule", str(args))
        return {"ok": True, "settings": get_all_settings()}

    if name == "create_and_upload_video_now":
        return create_and_maybe_upload_video(
            topic_override=str(args.get("topic", "")),
            upload_now=bool(args.get("upload_now", True)),
        )

    if name == "toggle_platform_auto_reply":
        for p in ("whatsapp", "facebook", "instagram", "comments"):
            if p in args:
                set_setting(f"auto_reply_{p}", "1" if args[p] else "0")
        add_log("INFO", "control", "Updated platform auto-reply flags", str(args))
        return {"ok": True, "settings": get_all_settings()}

    if name == "send_manual_social_reply":
        platform = str(args.get("platform", "whatsapp")).lower()
        recipient = str(args.get("recipient_id", "")).strip()
        msg = str(args.get("message", "")).strip()
        res = dispatch_reply(platform, recipient, msg)
        record_message(platform, recipient, recipient, "outgoing", msg, "", res.get("mode", "ok"))
        return res

    if name == "get_live_agent_status":
        return {
            "ok": True,
            "runtime": get_daemon_runtime(),
            "credentials": get_credential_status(),
            "settings": get_all_settings(),
        }

    return {"ok": False, "error": f"Unknown tool: {name}"}


def process_owner_instruction(instruction: str) -> dict:
    clean = (instruction or "").strip()
    if not clean:
        return {"ok": False, "error": "Empty instruction"}
    reply, tools_used = run_agent_instruction(clean, TOOL_DECLARATIONS, _execute_agent_tool)
    record_instruction(clean, reply, tools_used)
    add_log("INFO", "instruction", f"Executed owner instruction (tools: {tools_used})", clean[:200])
    return {"ok": True, "reply": reply, "tools_used": tools_used}


def _drain_event_queue() -> None:
    while not _EVENT_QUEUE.empty():
        try:
            ev = _EVENT_QUEUE.get_nowait()
        except queue.Empty:
            break
        try:
            handle_incoming_message(
                platform=ev["platform"],
                sender_id=ev["sender_id"],
                sender_name=ev.get("sender_name", "Customer"),
                text=ev["text"],
                external_id=ev.get("external_id", ""),
                is_comment=bool(ev.get("is_comment", False)),
            )
        except Exception as exc:
            add_log("ERROR", "event_queue", "Failed processing incoming event", str(exc))
        finally:
            _EVENT_QUEUE.task_done()


def _check_daily_video_schedule() -> None:
    if get_setting("agent_running") != "1":
        return
    if get_setting("daily_video_enabled") != "1":
        return

    now = _local_now()
    today_str = now.strftime("%Y-%m-%d")
    if get_setting("last_daily_video_date") == today_str:
        return

    target_hhmm = get_setting("daily_video_time", "10:00").strip()
    try:
        target_h, target_m = [int(x) for x in target_hhmm.split(":", 1)]
    except Exception:
        target_h, target_m = 10, 0

    if (now.hour, now.minute) >= (target_h, target_m):
        set_setting("last_daily_video_date", today_str)
        add_log("INFO", "scheduler", f"Daily video schedule triggered ({target_hhmm} local)")
        try:
            create_and_maybe_upload_video(upload_now=True)
        except Exception as exc:
            add_log("ERROR", "scheduler", "Scheduled daily video failed", str(exc))


def _daemon_loop() -> None:
    global _LAST_HEARTBEAT, _CURRENT_ACTIVITY
    add_log("INFO", "daemon", "24/7 Autonomous AI Agent loop started")
    tick = 0
    while not _SHUTDOWN.is_set():
        try:
            _LAST_HEARTBEAT = _local_now().strftime("%Y-%m-%d %H:%M:%S")
            running = get_setting("agent_running") == "1"
            _CURRENT_ACTIVITY = "Running 24/7 autonomous loop" if running else "Paused by owner (waiting to resume)"
            _drain_event_queue()
            if tick % 10 == 0:
                _check_daily_video_schedule()
            tick += 1
        except Exception as exc:
            add_log("ERROR", "daemon", "Recovered from background loop error", str(exc))
        _SHUTDOWN.wait(timeout=2.0)


def start_daemon() -> None:
    global _WORKER_STARTED
    with _START_LOCK:
        if _WORKER_STARTED:
            return
        _SHUTDOWN.clear()
        t = threading.Thread(target=_daemon_loop, name="king-agent-daemon", daemon=True)
        t.start()
        _WORKER_STARTED = True


def stop_daemon() -> None:
    _SHUTDOWN.set()
