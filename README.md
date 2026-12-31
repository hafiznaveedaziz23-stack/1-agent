# King 24/7 AI Social & Video Automation Agent

An always-on autonomous AI agent built with **FastAPI + Google Gemini + Edge Neural TTS + FFmpeg**.

## Features
- **24/7 Autonomous Loop**: Runs continuously until you press **Stop Agent** (`agent_running` persists in SQLite).
- **WhatsApp, Facebook & Instagram Auto-Replies**: Unified Meta Graph API v21.0 webhook (`/webhook/meta`) for DMs & post comments, plus live conversation memory per customer.
- **Natural-Language Instruction Control**: Give instructions in English, Urdu, or Roman Urdu; the AI executes real tools (`configure_daily_video`, `create_and_upload_video_now`, `update_master_instructions`, etc.).
- **Daily Video Studio & Auto-Uploader**: Generates script + neural voiceover + 720x1280 vertical MP4 video and automatically uploads to **Facebook Page Videos** and **Instagram Reels**.
- **100% Flat Structure**: Every file sits in the root folder with zero nested source folders.

## Run Locally (Windows / Linux)
```bash
pip install -r requirements.txt
cp .env.example .env   # Add your GEMINI_API_KEY
python app.py
```
Open `http://127.0.0.1:8000` in your browser (or double-click `start_agent.bat` on Windows for auto-restart watchdog mode).

## Deploy Live 24/7 (Railway / Render)
1. Upload all files (except `.env`, `*.db`, `*.mp4`) to your GitHub repo `https://github.com/hafiznaveedaziz23-stack/1-agent`.
2. Deploy on **Railway** (`railway.json`) or **Render** (`render.yaml` / `Dockerfile`).
3. Set `GEMINI_API_KEY` and your Meta tokens (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `FACEBOOK_PAGE_TOKEN`, `FACEBOOK_PAGE_ID`, `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_ACCOUNT_ID`, `PUBLIC_BASE_URL`) inside your cloud dashboard's **Environment Variables** (never commit `.env` to a public GitHub repository!).
4. In **Meta for Developers**, set Webhook Callback URL to `https://YOUR-LIVE-DOMAIN/webhook/meta` and Verify Token to `king_ai_verify_2026`.
