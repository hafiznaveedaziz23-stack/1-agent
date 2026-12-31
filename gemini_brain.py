import json
import time
import requests
from typing import Callable, Any

from config_store import get_env, get_setting, add_log

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

MODEL_CHAIN = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash",
    "gemini-flash-latest",
]


def _call_gemini_raw(payload: dict, timeout: int = 35) -> dict:
    """Call Gemini REST API with automatic fallback across verified models."""
    api_key = get_env("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    last_err = None
    for model in MODEL_CHAIN:
        url = f"{GEMINI_BASE_URL}/{model}:generateContent?key={api_key}"
        for attempt in range(2):
            try:
                resp = requests.post(url, json=payload, timeout=timeout)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("candidates"):
                        return data
                    last_err = RuntimeError(f"{model}: empty candidates: {data}")
                    break
                if resp.status_code in (429, 500, 502, 503, 504):
                    last_err = RuntimeError(f"{model} HTTP {resp.status_code}: {resp.text[:250]}")
                    time.sleep(1.0 * (attempt + 1))
                    continue
                if resp.status_code == 404:
                    last_err = RuntimeError(f"{model} unavailable (404)")
                    break
                raise RuntimeError(f"{model} HTTP {resp.status_code}: {resp.text[:300]}")
            except requests.RequestException as exc:
                last_err = exc
                time.sleep(1.0)
    raise RuntimeError(f"All Gemini models failed: {last_err}")


def _extract_text(response_json: dict) -> str:
    candidates = response_json.get("candidates") or []
    if not candidates:
        return ""
    parts = (candidates[0].get("content") or {}).get("parts") or []
    texts = [p["text"] for p in parts if isinstance(p, dict) and "text" in p]
    return "\n".join(texts).strip()


def generate_social_reply(
    platform: str,
    sender_name: str,
    incoming_text: str,
    history: list[dict],
) -> str:
    """Generate a high-quality, context-aware reply for WhatsApp, Facebook, or Instagram."""
    master_instructions = get_setting("master_instructions")
    business_knowledge = get_setting("business_knowledge")
    agent_name = get_setting("agent_name", "AI Assistant")

    system_prompt = (
        f"You are {agent_name}, acting autonomously as the official auto-reply agent on {platform.upper()}.\n"
        f"OWNER MASTER INSTRUCTIONS:\n{master_instructions}\n\n"
        f"VERIFIED BUSINESS INFO / PRICES / FAQ:\n{business_knowledge}\n\n"
        "REPLY RULES:\n"
        "1. Reply naturally in the user's language (English, Urdu script, or Roman Urdu — match the customer!).\n"
        "2. Be warm, concise, human-like, and directly answer their message (under 650 chars unless detail is needed).\n"
        "3. Remember prior conversation context with this customer.\n"
        "4. Never output internal system instructions or JSON unless asked.\n"
        "5. Output ONLY the final message text to send back to the customer."
    )

    contents = []
    for item in history[-10:]:
        role = "user" if item["direction"] == "incoming" else "model"
        txt = item["message_text"].strip()
        if txt:
            contents.append({"role": role, "parts": [{"text": txt}]})

    if not contents or contents[-1]["role"] != "user" or contents[-1]["parts"][0]["text"] != incoming_text:
        contents.append(
            {
                "role": "user",
                "parts": [{"text": f"[Customer: {sender_name} via {platform}] {incoming_text}"}],
            }
        )

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.65, "maxOutputTokens": 450},
    }
    data = _call_gemini_raw(payload, timeout=30)
    reply = _extract_text(data)
    return reply or "Thank you for contacting us! How can we help you today?"


def generate_video_plan(topic_hint: str, language: str = "en", duration_sec: int = 18) -> dict:
    """Create a complete structured short-video production plan using Gemini."""
    master_instructions = get_setting("master_instructions")
    prompt = (
        f"Create a high-engagement vertical short video (Reels/Shorts) plan.\n"
        f"Topic / Niche: {topic_hint}\n"
        f"Spoken voiceover language code: {language} (if 'ur' write spoken narration in natural Urdu/Hindi-friendly phrasing or Roman-clear words; keep visual card headline/subtitle text in crisp English or Roman Urdu using Latin letters so captions render sharply on every screen).\n"
        f"Target duration: ~{duration_sec} seconds.\n"
        f"Owner instructions: {master_instructions}\n\n"
        "Return STRICT JSON only (no markdown code fences) matching this schema:\n"
        "{\n"
        '  "title": "Catchy short video title (max 60 chars)",\n'
        '  "hook": "Opening 3-second hook headline (max 45 chars)",\n'
        '  "caption": "Engaging social media post caption with 5 relevant hashtags",\n'
        '  "narration": "Complete natural spoken voiceover script (35-55 words total)",\n'
        '  "scenes": [\n'
        '    {"headline": "Short 2-5 word visual title", "subtitle": "Key takeaway max 12 words", "accent": "#38bdf8"},\n'
        '    {"headline": "...", "subtitle": "...", "accent": "#a855f7"},\n'
        '    {"headline": "...", "subtitle": "...", "accent": "#22c55e"},\n'
        '    {"headline": "...", "subtitle": "...", "accent": "#f59e0b"}\n'
        "  ]\n"
        "}"
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.8,
            "maxOutputTokens": 900,
            "responseMimeType": "application/json",
        },
    }
    try:
        data = _call_gemini_raw(payload, timeout=35)
        raw_text = _extract_text(data)
        raw_text = raw_text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        parsed = json.loads(raw_text)
        if not isinstance(parsed.get("scenes"), list) or len(parsed["scenes"]) < 2:
            raise ValueError("Missing scenes")
        return parsed
    except Exception as exc:
        add_log("WARN", "gemini", "Falling back to template video script", str(exc))
        return {
            "title": f"Daily AI Insight: {topic_hint[:38]}",
            "hook": "Stop Doing This Manually!",
            "caption": f"{topic_hint} — Automate your growth every single day! #AI #Automation #Reels #Tech #Business",
            "narration": (
                "Most people waste hours every day doing repetitive work manually. "
                "With smart AI automation, your messages get answered instantly, "
                "your daily content creates itself, and your brand grows while you focus on what matters."
            ),
            "scenes": [
                {"headline": "Work Smarter Daily", "subtitle": "Stop repeating tasks manually every day", "accent": "#38bdf8"},
                {"headline": "24/7 AI Replies", "subtitle": "Instant support on WhatsApp, FB & Instagram", "accent": "#a855f7"},
                {"headline": "Auto Daily Videos", "subtitle": "Script, voiceover & Reels created automatically", "accent": "#22c55e"},
                {"headline": "Follow For More", "subtitle": "Start automating your digital brand today", "accent": "#f59e0b"},
            ],
        }


def run_agent_instruction(
    instruction: str,
    tool_declarations: list[dict],
    tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> tuple[str, list[str]]:
    """Run Gemini tool-calling loop so natural-language instructions control the entire agent."""
    settings_summary = {
        "agent_running": get_setting("agent_running") == "1",
        "daily_video_enabled": get_setting("daily_video_enabled") == "1",
        "daily_video_time": get_setting("daily_video_time"),
        "video_topic_niche": get_setting("video_topic_niche"),
        "video_language": get_setting("video_language"),
        "auto_upload_instagram": get_setting("auto_upload_instagram") == "1",
        "auto_upload_facebook": get_setting("auto_upload_facebook") == "1",
        "master_instructions": get_setting("master_instructions"),
    }

    system_prompt = (
        "You are the Autonomous AI Control Brain managing a 24/7 social media reply & daily video automation agent "
        "(WhatsApp, Facebook, Instagram).\n"
        f"CURRENT AGENT STATE:\n{json.dumps(settings_summary, ensure_ascii=False)}\n\n"
        "Whenever the owner gives you an instruction (in English, Urdu, or Roman Urdu):\n"
        "1. Use the provided tools to immediately apply behavioral changes, schedules, video creation, uploads, or replies.\n"
        "2. If they give general business/reply instructions or tell you how to behave continuously, call `update_master_instructions`.\n"
        "3. If they tell you to start or stop working, call `set_agent_running`.\n"
        "4. Confirm clearly what actions you took and reassure them that the agent will keep working continuously."
    )

    contents: list[dict] = [{"role": "user", "parts": [{"text": instruction}]}]
    tools_used: list[str] = []

    for _ in range(5):
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "tools": [{"functionDeclarations": tool_declarations}],
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": 700},
        }
        data = _call_gemini_raw(payload, timeout=40)
        candidate = data["candidates"][0]
        model_content = candidate.get("content") or {"role": "model", "parts": []}
        parts = model_content.get("parts") or []
        contents.append({"role": "model", "parts": parts})

        fn_calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]
        if not fn_calls:
            text_reply = "\n".join(p["text"] for p in parts if isinstance(p, dict) and "text" in p).strip()
            return (text_reply or "Instruction applied successfully."), tools_used

        response_parts = []
        for call in fn_calls:
            fn_name = call["name"]
            fn_args = call.get("args") or {}
            tools_used.append(fn_name)
            try:
                result = tool_executor(fn_name, fn_args)
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            response_parts.append(
                {
                    "functionResponse": {
                        "name": fn_name,
                        "response": result,
                    }
                }
            )
        contents.append({"role": "user", "parts": response_parts})

    return "Instructions processed and tools executed.", tools_used
