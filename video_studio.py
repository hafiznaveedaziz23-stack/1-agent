import asyncio
import math
import re
import subprocess
import textwrap
import time
import wave
from datetime import datetime
from pathlib import Path

import edge_tts
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from config_store import DATA_DIR, add_log

WIDTH = 720
HEIGHT = 1280
FPS = 24

VOICE_BY_LANG = {
    "en": ["en-US-AndrewNeural", "en-US-AriaNeural"],
    "ur": ["ur-PK-AsadNeural", "ur-PK-UzmaNeural"],
    "hi": ["hi-IN-MadhurNeural", "hi-IN-SwaraNeural"],
    "ar": ["ar-SA-HamedNeural", "ar-SA-ZariyahNeural"],
}

FONT_CANDIDATES_BOLD = [
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/calibrib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

FONT_CANDIDATES_REGULAR = [
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/calibri.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]


def _load_font(size: int, bold: bool = True) -> ImageFont.ImageFont:
    candidates = FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REGULAR
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (56, 189, 248)) -> tuple[int, int, int]:
    cleaned = (hex_color or "").strip().lstrip("#")
    if len(cleaned) == 6:
        try:
            return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
        except ValueError:
            pass
    return fallback


async def _tts_async(text: str, voice: str, out_path: Path) -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+4%")
    await communicate.save(str(out_path))


def _create_silent_wav(out_path: Path, seconds: float = 12.0) -> None:
    sample_rate = 22050
    total_frames = int(sample_rate * max(4.0, seconds))
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * total_frames)


def _probe_audio_duration(ffmpeg_exe: str, audio_path: Path, fallback: float) -> float:
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-i", str(audio_path)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
        if match:
            h, m, s = int(match.group(1)), int(match.group(2)), float(match.group(3))
            dur = h * 3600 + m * 60 + s
            if dur >= 2.0:
                return dur
    except Exception:
        pass
    return fallback


def synthesize_voiceover(narration: str, language: str, voice_override: str, stem: str) -> tuple[Path, float]:
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    lang_voices = VOICE_BY_LANG.get(language, VOICE_BY_LANG["en"])
    # Avoid forcing default English voice when user switched video language to Urdu/Hindi/Arabic
    if voice_override and not (language != "en" and voice_override == "en-US-AndrewNeural"):
        candidate_voices = [voice_override] + [v for v in lang_voices if v != voice_override]
    else:
        candidate_voices = list(lang_voices)

    mp3_path = DATA_DIR / f"voice_{stem}.mp3"
    clean_text = " ".join((narration or "").split()) or "Welcome to our automated daily insight."
    est_duration = max(10.0, min(45.0, len(clean_text.split()) * 0.42))

    last_err = None
    for attempt in range(3):
        voice = candidate_voices[attempt % len(candidate_voices)]
        try:
            asyncio.run(_tts_async(clean_text, voice, mp3_path))
            if mp3_path.exists() and mp3_path.stat().st_size > 1000:
                dur = _probe_audio_duration(ffmpeg_exe, mp3_path, est_duration)
                return mp3_path, dur
        except Exception as exc:
            last_err = exc
            time.sleep(1.0)

    add_log("WARN", "video_tts", f"Edge TTS failed after retries ({candidate_voices[0]}), using silent fallback", str(last_err))
    wav_path = DATA_DIR / f"voice_{stem}.wav"
    _create_silent_wav(wav_path, est_duration)
    return wav_path, est_duration


def _make_base_background(accent_rgb: tuple[int, int, int]) -> Image.Image:
    """Create a rich dark gradient canvas once per scene for fast frame compositing."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (10, 14, 28))
    draw = ImageDraw.Draw(img)
    r_a, g_a, b_a = accent_rgb
    for y in range(0, HEIGHT, 4):
        t = y / HEIGHT
        r = int(10 + r_a * 0.16 * (1 - abs(t - 0.35)))
        g = int(14 + g_a * 0.16 * (1 - abs(t - 0.35)))
        b = int(28 + b_a * 0.22 * (1 - t * 0.5))
        draw.rectangle([0, y, WIDTH, min(HEIGHT, y + 4)], fill=(min(255, r), min(255, g), min(255, b)))
    return img


def _render_scene_frame(
    base_bg: Image.Image,
    accent_rgb: tuple[int, int, int],
    brand_name: str,
    hook: str,
    headline: str,
    subtitle: str,
    scene_idx: int,
    total_scenes: int,
    local_progress: float,
    total_progress: float,
    fonts: tuple[ImageFont.ImageFont, ImageFont.ImageFont, ImageFont.ImageFont, ImageFont.ImageFont],
) -> bytes:
    font_brand, font_hook, font_head, font_sub = fonts
    frame = base_bg.copy()
    draw = ImageDraw.Draw(frame, "RGBA")

    # Animated ambient orbs
    pulse = 0.5 + 0.5 * math.sin(local_progress * math.pi * 2)
    orb1_x = int(WIDTH * (0.2 + 0.6 * local_progress))
    orb1_y = int(HEIGHT * 0.24 + 35 * math.sin(local_progress * math.pi))
    draw.ellipse(
        [orb1_x - 160, orb1_y - 160, orb1_x + 160, orb1_y + 160],
        fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], int(45 + 35 * pulse)),
    )
    orb2_x = int(WIDTH * (0.8 - 0.5 * local_progress))
    orb2_y = int(HEIGHT * 0.72)
    draw.ellipse(
        [orb2_x - 200, orb2_y - 200, orb2_x + 200, orb2_y + 200],
        fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 32),
    )

    # Top brand badge
    draw.rounded_rectangle([44, 58, WIDTH - 44, 126], radius=24, fill=(255, 255, 255, 24), outline=(255, 255, 255, 45), width=2)
    draw.text((74, 75), f"{brand_name[:28]}  •  {scene_idx + 1}/{total_scenes}", font=font_brand, fill=(226, 232, 240, 240))

    # Top hook pill
    hook_lines = textwrap.wrap(hook, width=26)[:2]
    hy = 175
    for line in hook_lines:
        bbox = draw.textbbox((0, 0), line, font=font_hook)
        tw = bbox[2] - bbox[0]
        draw.text(((WIDTH - tw) // 2, hy), line, font=font_hook, fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 255))
        hy += 44

    # Center animated glass card
    slide_offset = int((1.0 - min(1.0, local_progress * 4.0)) * 45)
    card_top = 340 + slide_offset
    card_bot = 920 + slide_offset
    draw.rounded_rectangle(
        [44, card_top, WIDTH - 44, card_bot],
        radius=36,
        fill=(15, 23, 42, 205),
        outline=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 180),
        width=3,
    )

    # Scene accent bar inside card
    draw.rounded_rectangle([84, card_top + 42, 210, card_top + 54], radius=6, fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 255))

    # Headline
    head_lines = textwrap.wrap(headline, width=16)[:3]
    cy = card_top + 92
    for line in head_lines:
        draw.text((84, cy), line, font=font_head, fill=(255, 255, 255, 255))
        cy += 76

    # Subtitle
    sub_lines = textwrap.wrap(subtitle, width=28)[:4]
    sy = max(cy + 28, card_top + 335)
    for line in sub_lines:
        draw.text((84, sy), line, font=font_sub, fill=(203, 213, 225, 245))
        sy += 48

    # Bottom progress bar
    bar_y = HEIGHT - 125
    draw.rounded_rectangle([54, bar_y, WIDTH - 54, bar_y + 14], radius=7, fill=(255, 255, 255, 40))
    fill_w = max(14, int((WIDTH - 108) * max(0.02, min(1.0, total_progress))))
    draw.rounded_rectangle([54, bar_y, 54 + fill_w, bar_y + 14], radius=7, fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 255))
    draw.text((54, bar_y + 28), "Auto-Generated Daily AI Video • Follow & Message Us", font=font_brand, fill=(148, 163, 184, 230))

    return frame.convert("RGB").tobytes()


def render_vertical_video(
    plan: dict,
    brand_name: str,
    language: str = "en",
    voice_override: str = "",
) -> tuple[str, float]:
    """Render a complete 720x1280 H.264/AAC MP4 video directly in BASE_DIR."""
    stem = datetime.now().strftime("%Y%m%d_%H%M%S")
    narration = plan.get("narration") or plan.get("caption") or plan.get("title") or "Daily AI Update"
    audio_path, duration_sec = synthesize_voiceover(narration, language, voice_override, stem)
    duration_sec = max(8.0, min(60.0, duration_sec + 0.6))

    scenes = plan.get("scenes") or [
        {"headline": plan.get("title", "AI Automation"), "subtitle": plan.get("hook", "Daily Insights"), "accent": "#38bdf8"}
    ]
    hook = plan.get("hook") or plan.get("title") or "Daily AI Update"

    fonts = (
        _load_font(26, bold=True),
        _load_font(34, bold=True),
        _load_font(58, bold=True),
        _load_font(34, bold=False),
    )

    out_filename = f"video_{stem}.mp4"
    out_path = DATA_DIR / out_filename
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

    total_frames = int(duration_sec * FPS)
    frames_per_scene = max(1, total_frames // len(scenes))

    scene_bgs = []
    for sc in scenes:
        rgb = _hex_to_rgb(sc.get("accent", "#38bdf8"))
        scene_bgs.append((rgb, _make_base_background(rgb), sc.get("headline", "AI Insight"), sc.get("subtitle", "")))

    cmd = [
        ffmpeg_exe,
        "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{WIDTH}x{HEIGHT}",
        "-r", str(FPS),
        "-i", "-",
        "-i", str(audio_path),
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_path),
    ]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for frame_idx in range(total_frames):
            sc_idx = min(len(scene_bgs) - 1, frame_idx // frames_per_scene)
            scene_start = sc_idx * frames_per_scene
            local_prog = min(1.0, (frame_idx - scene_start) / max(1, frames_per_scene))
            total_prog = frame_idx / max(1, total_frames - 1)
            rgb, base_bg, headline, subtitle = scene_bgs[sc_idx]
            raw_bytes = _render_scene_frame(
                base_bg=base_bg,
                accent_rgb=rgb,
                brand_name=brand_name,
                hook=hook,
                headline=headline,
                subtitle=subtitle,
                scene_idx=sc_idx,
                total_scenes=len(scene_bgs),
                local_progress=local_prog,
                total_progress=total_prog,
                fonts=fonts,
            )
            if proc.stdin:
                proc.stdin.write(raw_bytes)
        if proc.stdin:
            proc.stdin.close()
        stderr_bytes = proc.stderr.read() if proc.stderr else b""
        ret = proc.wait(timeout=120)
        if ret != 0 or not out_path.exists():
            raise RuntimeError(f"ffmpeg failed ({ret}): {stderr_bytes.decode(errors='ignore')[-500:]}")
    finally:
        if audio_path.exists():
            try:
                audio_path.unlink()
            except OSError:
                pass

    return out_filename, round(duration_sec, 1)
