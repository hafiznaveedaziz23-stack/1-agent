import hashlib
import hmac
import time
from pathlib import Path
import requests

from config_store import DATA_DIR, get_env, get_first_env, get_setting, add_log, update_env_secrets

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def verify_meta_signature(raw_body: bytes, signature_header: str) -> bool:
    """Verify X-Hub-Signature-256 when META_APP_SECRET is configured."""
    app_secret = get_env("META_APP_SECRET")
    if not app_secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    received = signature_header.split("=", 1)[1].strip()
    return hmac.compare_digest(expected, received)


def _wa_token() -> str:
    return get_first_env("WHATSAPP_TOKEN", "WHATSAPP_ACCESS_TOKEN")


def _fb_token() -> str:
    return get_first_env("FACEBOOK_PAGE_TOKEN", "FACEBOOK_TOKEN")


def _ig_token() -> str:
    return get_first_env("INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_TOKEN", "FACEBOOK_PAGE_TOKEN", "FACEBOOK_TOKEN")


def _resolve_facebook_page_token(raw_token: str, page_id: str) -> str:
    """If the user provided a User Token, automatically resolve the Page Access Token for page_id."""
    if not raw_token or not page_id:
        return raw_token
    try:
        r = requests.get(
            f"{GRAPH_API_BASE}/{page_id}",
            params={"fields": "access_token", "access_token": raw_token},
            timeout=12,
        )
        if r.status_code == 200:
            page_tok = (r.json() or {}).get("access_token")
            if page_tok:
                return page_tok
        r_acc = requests.get(
            f"{GRAPH_API_BASE}/me/accounts",
            params={"fields": "id,access_token", "access_token": raw_token},
            timeout=12,
        )
        if r_acc.status_code == 200:
            for item in (r_acc.json() or {}).get("data") or []:
                if str(item.get("id", "")) == str(page_id) and item.get("access_token"):
                    return item["access_token"]
    except Exception:
        pass
    return raw_token


def send_whatsapp_message(to_number: str, text: str) -> dict:
    token = _wa_token()
    phone_id = get_env("WHATSAPP_PHONE_NUMBER_ID")
    if not token or not phone_id:
        return {"ok": True, "mode": "simulated", "detail": "Saved locally (WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID not set)"}

    url = f"{GRAPH_API_BASE}/{phone_id}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_number,
        "type": "text",
        "text": {"preview_url": False, "body": text[:4096]},
    }
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=20,
    )
    if resp.status_code in (200, 201):
        data = resp.json()
        msg_id = ((data.get("messages") or [{}])[0]).get("id", "")
        return {"ok": True, "mode": "live", "remote_id": msg_id}
    return {"ok": False, "mode": "live", "error": f"HTTP {resp.status_code}: {resp.text[:300]}"}


def send_facebook_message(recipient_id: str, text: str) -> dict:
    raw_token = _fb_token()
    page_id = get_env("FACEBOOK_PAGE_ID")
    if not raw_token or not page_id:
        return {"ok": True, "mode": "simulated", "detail": "Saved locally (FACEBOOK_PAGE_TOKEN / FACEBOOK_PAGE_ID not set)"}

    token = _resolve_facebook_page_token(raw_token, page_id)
    url = f"{GRAPH_API_BASE}/{page_id}/messages"
    payload = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "message": {"text": text[:2000]},
    }
    resp = requests.post(url, params={"access_token": token}, json=payload, timeout=20)
    if resp.status_code in (200, 201):
        return {"ok": True, "mode": "live", "remote_id": resp.json().get("message_id", "")}
    return {"ok": False, "mode": "live", "error": f"HTTP {resp.status_code}: {resp.text[:300]}"}


def reply_facebook_comment(comment_id: str, text: str) -> dict:
    raw_token = _fb_token()
    if not raw_token:
        return {"ok": True, "mode": "simulated", "detail": "Saved locally (FACEBOOK_PAGE_TOKEN not set)"}
    token = _resolve_facebook_page_token(raw_token, get_env("FACEBOOK_PAGE_ID"))
    url = f"{GRAPH_API_BASE}/{comment_id}/comments"
    resp = requests.post(url, params={"access_token": token}, data={"message": text[:2000]}, timeout=20)
    if resp.status_code in (200, 201):
        return {"ok": True, "mode": "live", "remote_id": resp.json().get("id", "")}
    return {"ok": False, "mode": "live", "error": f"HTTP {resp.status_code}: {resp.text[:300]}"}


def send_instagram_message(recipient_id: str, text: str) -> dict:
    token = _ig_token()
    ig_id = get_env("INSTAGRAM_ACCOUNT_ID") or "me"
    if not token or not get_env("INSTAGRAM_ACCOUNT_ID"):
        return {"ok": True, "mode": "simulated", "detail": "Saved locally (INSTAGRAM_ACCESS_TOKEN / INSTAGRAM_ACCOUNT_ID not set)"}

    url = f"{GRAPH_API_BASE}/{ig_id}/messages"
    payload = {"recipient": {"id": recipient_id}, "message": {"text": text[:1000]}}
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=20,
    )
    if resp.status_code in (200, 201):
        return {"ok": True, "mode": "live", "remote_id": resp.json().get("message_id", "")}
    return {"ok": False, "mode": "live", "error": f"HTTP {resp.status_code}: {resp.text[:300]}"}


def reply_instagram_comment(comment_id: str, text: str) -> dict:
    token = _ig_token()
    if not token:
        return {"ok": True, "mode": "simulated", "detail": "Saved locally (INSTAGRAM_ACCESS_TOKEN not set)"}
    url = f"{GRAPH_API_BASE}/{comment_id}/replies"
    resp = requests.post(url, params={"access_token": token}, data={"message": text[:1000]}, timeout=20)
    if resp.status_code in (200, 201):
        return {"ok": True, "mode": "live", "remote_id": resp.json().get("id", "")}
    return {"ok": False, "mode": "live", "error": f"HTTP {resp.status_code}: {resp.text[:300]}"}


def dispatch_reply(platform: str, target_id: str, text: str, is_comment: bool = False) -> dict:
    p = platform.lower().strip()
    if p == "whatsapp":
        return send_whatsapp_message(target_id, text)
    if p == "facebook":
        return reply_facebook_comment(target_id, text) if is_comment else send_facebook_message(target_id, text)
    if p == "instagram":
        return reply_instagram_comment(target_id, text) if is_comment else send_instagram_message(target_id, text)
    return {"ok": False, "error": f"Unsupported platform: {platform}"}


def upload_facebook_video(filename: str, title: str, description: str) -> dict:
    raw_token = _fb_token()
    page_id = get_env("FACEBOOK_PAGE_ID")
    video_path = DATA_DIR / filename
    if not video_path.exists():
        return {"ok": False, "status": "error", "error": f"File not found: {filename}"}
    if not raw_token or not page_id:
        return {"ok": False, "status": "awaiting_token", "error": "FACEBOOK_PAGE_TOKEN or FACEBOOK_PAGE_ID not configured"}

    token = _resolve_facebook_page_token(raw_token, page_id)
    url = f"https://graph-video.facebook.com/v21.0/{page_id}/videos"
    with open(video_path, "rb") as fh:
        resp = requests.post(
            url,
            params={"access_token": token},
            data={"title": title[:100], "description": description[:2000]},
            files={"source": (filename, fh, "video/mp4")},
            timeout=120,
        )
    if resp.status_code in (200, 201):
        vid = resp.json().get("id", "")
        add_log("INFO", "facebook_upload", f"Uploaded video to Facebook Page: {vid}")
        return {"ok": True, "status": "uploaded", "remote_id": vid}
    err = f"HTTP {resp.status_code}: {resp.text[:300]}"
    add_log("ERROR", "facebook_upload", "Facebook upload failed", err)
    return {"ok": False, "status": "failed", "error": err}


def upload_instagram_reel(filename: str, caption: str) -> dict:
    token = _ig_token()
    ig_id = get_env("INSTAGRAM_ACCOUNT_ID")
    public_base = (get_env("PUBLIC_BASE_URL") or get_setting("public_base_url", "")).rstrip("/")
    if not token or not ig_id:
        return {"ok": False, "status": "awaiting_token", "error": "INSTAGRAM_ACCESS_TOKEN or INSTAGRAM_ACCOUNT_ID not configured"}
    if not public_base.startswith("https://"):
        return {
            "ok": False,
            "status": "awaiting_public_url",
            "error": "Instagram Reels API requires PUBLIC_BASE_URL starting with https:// so Meta can fetch /media/<file>",
        }

    video_url = f"{public_base}/media/{filename}"
    create_url = f"{GRAPH_API_BASE}/{ig_id}/media"
    create_resp = requests.post(
        create_url,
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption[:2200],
            "share_to_feed": "true",
            "access_token": token,
        },
        timeout=30,
    )
    if create_resp.status_code not in (200, 201):
        err = f"Container error HTTP {create_resp.status_code}: {create_resp.text[:300]}"
        add_log("ERROR", "instagram_upload", "Instagram container creation failed", err)
        return {"ok": False, "status": "failed", "error": err}

    container_id = create_resp.json().get("id")
    if not container_id:
        return {"ok": False, "status": "failed", "error": "Missing container ID from Meta"}

    for _ in range(24):
        time.sleep(5)
        status_resp = requests.get(
            f"{GRAPH_API_BASE}/{container_id}",
            params={"fields": "status_code,status", "access_token": token},
            timeout=20,
        )
        if status_resp.status_code == 200:
            st = status_resp.json().get("status_code")
            if st == "FINISHED":
                break
            if st in ("ERROR", "EXPIRED"):
                return {"ok": False, "status": "failed", "error": f"IG container status: {status_resp.text[:250]}"}

    pub_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_id}/media_publish",
        data={"creation_id": container_id, "access_token": token},
        timeout=30,
    )
    if pub_resp.status_code in (200, 201):
        media_id = pub_resp.json().get("id", "")
        add_log("INFO", "instagram_upload", f"Published Reel to Instagram: {media_id}")
        return {"ok": True, "status": "uploaded", "remote_id": media_id}
    err = f"Publish HTTP {pub_resp.status_code}: {pub_resp.text[:300]}"
    add_log("ERROR", "instagram_upload", "Instagram Reel publish failed", err)
    return {"ok": False, "status": "failed", "error": err}


def extract_meta_events(payload: dict) -> list[dict]:
    """Normalize incoming Meta Webhook events across WhatsApp, Facebook, and Instagram."""
    events: list[dict] = []
    obj_type = payload.get("object", "")

    for entry in payload.get("entry") or []:
        # WhatsApp Cloud API format
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            field = change.get("field", "")
            if obj_type == "whatsapp_business_account" or "messages" in value:
                contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name", "WhatsApp User") for c in (value.get("contacts") or [])}
                for msg in value.get("messages") or []:
                    sender_id = msg.get("from", "")
                    text = ""
                    mtype = msg.get("type", "")
                    if mtype == "text":
                        text = (msg.get("text") or {}).get("body", "")
                    elif mtype == "button":
                        text = (msg.get("button") or {}).get("text", "")
                    elif mtype == "interactive":
                        inter = msg.get("interactive") or {}
                        text = ((inter.get("button_reply") or {}).get("title") or (inter.get("list_reply") or {}).get("title") or "")
                    elif mtype in ("image", "video", "document"):
                        text = (msg.get(mtype) or {}).get("caption") or f"[Sent a {mtype}]"
                    if sender_id and text:
                        events.append({
                            "platform": "whatsapp",
                            "sender_id": sender_id,
                            "sender_name": contacts.get(sender_id, sender_id),
                            "text": text,
                            "external_id": msg.get("id", ""),
                            "is_comment": False,
                        })

            # Instagram comment webhook
            if obj_type == "instagram" and field == "comments":
                comment_id = value.get("id", "")
                text = value.get("text", "")
                frm = value.get("from") or {}
                sender_id = frm.get("id", "")
                if comment_id and text:
                    events.append({
                        "platform": "instagram",
                        "sender_id": comment_id,
                        "sender_name": frm.get("username", "IG User"),
                        "text": text,
                        "external_id": f"ig_comment_{comment_id}",
                        "is_comment": True,
                    })

            # Facebook Page comment webhook
            if obj_type == "page" and field == "feed" and value.get("item") == "comment" and value.get("verb") == "add":
                comment_id = value.get("comment_id", "")
                text = value.get("message", "")
                frm = value.get("from") or {}
                if comment_id and text and str(frm.get("id", "")) != str(entry.get("id", "")):
                    events.append({
                        "platform": "facebook",
                        "sender_id": comment_id,
                        "sender_name": frm.get("name", "FB User"),
                        "text": text,
                        "external_id": f"fb_comment_{comment_id}",
                        "is_comment": True,
                    })

        # Messenger & Instagram DM `messaging` format
        for messaging in entry.get("messaging") or []:
            msg = messaging.get("message") or {}
            if msg.get("is_echo"):
                continue
            text = msg.get("text", "")
            sender_id = (messaging.get("sender") or {}).get("id", "")
            platform = "instagram" if obj_type == "instagram" else "facebook"
            if sender_id and text:
                events.append({
                    "platform": platform,
                    "sender_id": sender_id,
                    "sender_name": f"{platform.title()} User",
                    "text": text,
                    "external_id": msg.get("mid", ""),
                    "is_comment": False,
                })

    return events


def exchange_meta_long_lived_token(
    short_token: str,
    app_id: str,
    app_secret: str,
    page_id: str = "",
) -> dict:
    """Exchange short-lived User Token -> Long-lived User Token -> Never-expiring Page Token."""
    if not short_token or not app_id or not app_secret:
        return {"ok": False, "error": "Need short-lived User Token, META_APP_ID, and META_APP_SECRET"}

    r_ll = requests.get(
        f"{GRAPH_API_BASE}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id.strip(),
            "client_secret": app_secret.strip(),
            "fb_exchange_token": short_token.strip(),
        },
        timeout=20,
    )
    if r_ll.status_code != 200:
        return {"ok": False, "error": f"Token exchange failed HTTP {r_ll.status_code}: {r_ll.text[:260]}"}

    long_user_token = (r_ll.json() or {}).get("access_token", "")
    if not long_user_token:
        return {"ok": False, "error": f"Unexpected exchange response: {r_ll.text[:260]}"}

    r_pages = requests.get(
        f"{GRAPH_API_BASE}/me/accounts",
        params={"fields": "id,name,access_token,instagram_business_account{id,username}", "access_token": long_user_token},
        timeout=20,
    )
    pages = (r_pages.json() or {}).get("data") or [] if r_pages.status_code == 200 else []

    chosen_page = None
    for p in pages:
        if page_id and str(p.get("id", "")) == str(page_id).strip():
            chosen_page = p
            break
    if not chosen_page and pages:
        chosen_page = pages[0]

    updates: dict[str, str] = {
        "META_APP_ID": app_id.strip(),
        "META_APP_SECRET": app_secret.strip(),
        "INSTAGRAM_ACCESS_TOKEN": long_user_token,
        "INSTAGRAM_TOKEN": long_user_token,
    }
    info: dict = {"pages_found": len(pages)}

    if chosen_page and chosen_page.get("access_token"):
        updates["FACEBOOK_PAGE_ID"] = str(chosen_page["id"])
        updates["FACEBOOK_PAGE_TOKEN"] = chosen_page["access_token"]
        updates["FACEBOOK_TOKEN"] = chosen_page["access_token"]
        info["page_id"] = chosen_page["id"]
        info["page_name"] = chosen_page.get("name", "")
        ig_biz = chosen_page.get("instagram_business_account") or {}
        if ig_biz.get("id"):
            updates["INSTAGRAM_ACCOUNT_ID"] = str(ig_biz["id"])
            info["instagram_id"] = ig_biz["id"]
            info["instagram_username"] = ig_biz.get("username", "")
    elif page_id:
        # Fallback: try direct page token lookup
        resolved = _resolve_facebook_page_token(long_user_token, page_id)
        updates["FACEBOOK_PAGE_ID"] = page_id.strip()
        updates["FACEBOOK_PAGE_TOKEN"] = resolved
        updates["FACEBOOK_TOKEN"] = resolved
        info["page_id"] = page_id.strip()

    update_env_secrets(updates)
    add_log("INFO", "meta_oauth", "Exchanged token and saved permanent credentials", str(info))
    return {"ok": True, **info}


def test_meta_connections() -> dict:
    """Verify configured WhatsApp, Facebook, Instagram, and Gemini credentials against live APIs."""
    results: dict[str, dict] = {}

    gemini_key = get_env("GEMINI_API_KEY")
    if not gemini_key:
        results["gemini"] = {"ok": False, "detail": "GEMINI_API_KEY not set"}
    else:
        try:
            r = requests.get(
                f"https://generativelanguage.googleapis.com/v1beta/models?pageSize=1&key={gemini_key}",
                timeout=12,
            )
            results["gemini"] = (
                {"ok": True, "detail": "Gemini API active"}
                if r.status_code == 200
                else {"ok": False, "detail": f"HTTP {r.status_code}: {r.text[:160]}"}
            )
        except Exception as exc:
            results["gemini"] = {"ok": False, "detail": str(exc)}

    wa_tok, wa_id = _wa_token(), get_env("WHATSAPP_PHONE_NUMBER_ID")
    if not wa_tok or not wa_id:
        results["whatsapp"] = {"ok": False, "detail": "Not configured (need WHATSAPP_TOKEN + WHATSAPP_PHONE_NUMBER_ID)"}
    else:
        try:
            r = requests.get(
                f"{GRAPH_API_BASE}/{wa_id}",
                params={"fields": "display_phone_number,verified_name"},
                headers={"Authorization": f"Bearer {wa_tok}"},
                timeout=15,
            )
            if r.status_code == 200:
                d = r.json()
                results["whatsapp"] = {"ok": True, "detail": f"{d.get('verified_name', 'Connected')} ({d.get('display_phone_number', wa_id)})"}
            else:
                results["whatsapp"] = {"ok": False, "detail": f"HTTP {r.status_code}: {r.text[:220]}"}
        except Exception as exc:
            results["whatsapp"] = {"ok": False, "detail": str(exc)}

    fb_tok, fb_id = _fb_token(), get_env("FACEBOOK_PAGE_ID")
    if not fb_tok or not fb_id:
        results["facebook"] = {"ok": False, "detail": "Not configured (need FACEBOOK_PAGE_TOKEN + FACEBOOK_PAGE_ID)"}
    else:
        try:
            resolved_fb = _resolve_facebook_page_token(fb_tok, fb_id)
            r = requests.get(
                f"{GRAPH_API_BASE}/{fb_id}",
                params={"fields": "name,id", "access_token": resolved_fb},
                timeout=15,
            )
            if r.status_code == 200:
                d = r.json()
                mode_note = "Page Token auto-resolved" if resolved_fb != fb_tok else "Direct Page Token"
                results["facebook"] = {"ok": True, "detail": f"Page: {d.get('name', fb_id)} ({mode_note})"}
            else:
                results["facebook"] = {"ok": False, "detail": f"HTTP {r.status_code}: {r.text[:240]}"}
        except Exception as exc:
            results["facebook"] = {"ok": False, "detail": str(exc)}

    ig_tok = _ig_token()
    ig_id = get_env("INSTAGRAM_ACCOUNT_ID")
    if not ig_tok or not ig_id:
        results["instagram"] = {"ok": False, "detail": "Not configured (need INSTAGRAM_ACCESS_TOKEN + INSTAGRAM_ACCOUNT_ID)"}
    else:
        try:
            r = requests.get(
                f"{GRAPH_API_BASE}/{ig_id}",
                params={"fields": "username,name", "access_token": ig_tok},
                timeout=15,
            )
            if r.status_code == 200:
                d = r.json()
                perms_note = ""
                rp = requests.get(f"{GRAPH_API_BASE}/me/permissions", params={"access_token": ig_tok}, timeout=12)
                if rp.status_code == 200:
                    granted = {p["permission"] for p in (rp.json() or {}).get("data") or [] if p.get("status") == "granted"}
                    needed = {"instagram_basic", "instagram_content_publish", "instagram_manage_messages"}
                    missing = sorted(needed - granted)
                    if missing:
                        perms_note = f" — Missing permissions: {', '.join(missing)}"
                results["instagram"] = {"ok": len(perms_note) == 0, "detail": f"@{d.get('username') or d.get('name', ig_id)}{perms_note}"}
            else:
                results["instagram"] = {"ok": False, "detail": f"HTTP {r.status_code}: {r.text[:240]}"}
        except Exception as exc:
            results["instagram"] = {"ok": False, "detail": str(exc)}

    return results
