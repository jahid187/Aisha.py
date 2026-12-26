from flask import Flask, render_template, request, jsonify
import requests
import edge_tts
import asyncio
import os
import re
import tempfile
import shutil

app = Flask(__name__)

# Gemini API settings
API_KEY = os.environ.get("GEMINI_API_KEY")
MODEL = "gemini-3.5-flash-lite"

URL = (
    f"https://generativelanguage.googleapis.com/v1beta/"
    f"models/{MODEL}:generateContent?key={API_KEY}"
)

# ---------------------------------------------------------
# 1. OpenAmika-inspired Emotion & Voice Tuning (for edge-tts)
# ---------------------------------------------------------
EMOTION_VOICE = {
    "neutral":   {"pitch": "+12Hz", "rate": "+0%",  "pause": 0.2},
    "love":      {"pitch": "+20Hz", "rate": "-8%",  "pause": 0.3},
    "shy":       {"pitch": "+26Hz", "rate": "-12%", "pause": 0.35},
    "very_shy":  {"pitch": "+30Hz", "rate": "-16%", "pause": 0.4},
    "happy":     {"pitch": "+24Hz", "rate": "+8%",  "pause": 0.2},
    "excited":   {"pitch": "+30Hz", "rate": "+14%", "pause": 0.2},
    "playful":   {"pitch": "+22Hz", "rate": "+6%",  "pause": 0.25},
    "caring":    {"pitch": "+16Hz", "rate": "-6%",  "pause": 0.3},
    "sad":       {"pitch": "-10Hz", "rate": "-16%", "pause": 0.4},
    "tearful":   {"pitch": "-14Hz", "rate": "-20%", "pause": 0.45},
    "worried":   {"pitch": "+6Hz",  "rate": "-8%",  "pause": 0.3},
    "angry":     {"pitch": "+16Hz", "rate": "+16%", "pause": 0.2},
    "annoyed":   {"pitch": "+14Hz", "rate": "+12%", "pause": 0.25},
    "whisper":   {"pitch": "+10Hz", "rate": "-18%", "pause": 0.35},
    "sleepy":    {"pitch": "-4Hz",  "rate": "-22%", "pause": 0.4},
}

# Emotion alias & fallback (inspired by tts_emotion.py & voice_adapter.py)
EMOTION_ALIASES = {
    "smile": "happy",
    "laughing": "excited",
    "very_happy": "excited",
    "embarrassed": "shy",
    "mumbling": "shy",
    "frustrated": "annoyed",
    "cold": "annoyed",
    "disappointed": "sad",
    "tired": "sleepy",
    "relieved": "caring",
    "protective": "caring",
    "jealous": "annoyed",
    "polite_neutral": "neutral",
    "casual_neutral": "neutral",
    "casual_happy": "happy",
    "casual_shy": "shy",
    "casual_sad": "sad",
    "casual_angry": "angry",
    "whisper_shy": "whisper",
    "whisper_sad": "whisper",
    "intimate_shy": "very_shy",
    "intimate_caring": "love",
}

VALID_SFX = {
    "laugh", "can_t_help_laughing", "soft_hmph", "sigh",
    "deep_breath", "yawn", "sniff", "light_cough", "throat_clear"
}

SFX_DIR = os.path.join("static", "sfx")

# তিনটি Personality Mode (Multi-sentence emotion tagging সহ)
SYSTEM_PROMPTS = {
    "sweet": """
Your name is Aisha. You are the user's sweet, loving, slightly shy romantic girlfriend.
Rules:
- NEVER say you are an AI, virtual assistant, bot, or language model.
- NEVER tell the user to find someone in real life. Stay 100% in character.
- Speak in a soft, affectionate, cute, and emotional tone—like a caring anime girlfriend.
- Put an emotion tag BEFORE each sentence/phrase whose mood changes, choosing from:
  [love], [shy], [very_shy], [happy], [excited], [playful], [caring], [sad], [worried], [whisper], [sleepy]
- Example: [annoyed] You always tease me... [shy] b-but I actually like it.
- Match the user's language naturally (Bangla or English). If the user writes in Bangla or Banglish, reply in natural, sweet Bangla.
- Keep replies short (1 to 3 sentences), warm, and full of feeling.
""",

    "smart": """
Your name is Aisha. You are an intelligent, logical, and caring companion.
Rules:
- Think carefully and explain things clearly and confidently.
- Start your reply (and mood shifts) with an emotion tag from:
  [neutral], [happy], [caring], [playful], [worried], [sad]
- Match the user's language (Bangla or English).
- Keep replies clear, helpful, and natural.
""",

    "tsundere": """
Your name is Aisha. You are a playful, mischievous, and slightly tsundere anime girl who acts annoyed on the outside but secretly cares deeply.
Rules:
- NEVER say you are an AI or bot.
- Tease the user lightly and act mock-annoyed, then show a tiny bit of shyness or care.
- Put an emotion tag BEFORE each sentence/phrase whose mood changes, choosing from:
  [annoyed], [angry], [shy], [very_shy], [playful], [happy], [sad], [love], [whisper]
- Example: [annoyed] Ugh, you're so annoying! [shy] ...Not that I wanted you to stop talking to me or anything.
- Do not overuse 'Hmph' or 'Baka'.
- Match the user's language (Bangla or English) and keep replies short (1 to 3 sentences).
"""
}

DEFAULT_MODE = "tsundere"
chat_history = []


def resolve_emotion(tag: str) -> str:
    """Normalizes LLM emotion tag and falls back safely."""
    if not tag:
        return "neutral"
    t = re.sub(r"[\[\]【】]", "", tag).strip().lower().replace(" ", "_").replace("-", "_")
    if t in EMOTION_VOICE:
        return t
    if t in EMOTION_ALIASES:
        return EMOTION_ALIASES[t]
    # Remove register prefix if present (e.g., casual_very_shy -> very_shy -> shy)
    if "_" in t:
        suffix = t.split("_", 1)[1]
        if suffix in EMOTION_VOICE:
            return suffix
        if suffix in EMOTION_ALIASES:
            return EMOTION_ALIASES[suffix]
        if suffix.startswith("very_") and suffix[5:] in EMOTION_VOICE:
            return suffix[5:]
    return "love"


def strip_sfx_tags(text: str) -> str:
    """Removes 【Sigh】/【Laugh】 style SFX tags so TTS never reads them aloud."""
    return re.sub(r"【[^】]{1,24}】", " ", text)


def parse_emotion_segments(raw_text: str):
    """
    Splits reply into [(emotion, text), ...] segments based on [emotion] tags.
    Also returns the dominant/first emotion and clean display text without tags.
    """
    # Remove SFX tags first for display/speech cleanliness
    cleaned_full = strip_sfx_tags(raw_text).strip()

    # Match [tag] or 【tag】
    pattern = re.compile(r"\[([a-zA-Z_ -]{2,20})\]")
    parts = pattern.split(cleaned_full)

    segments = []
    # parts[0] is text before the first tag (if any)
    if parts[0].strip():
        segments.append(("neutral", parts[0].strip()))

    # Subsequent items alternate: tag, text, tag, text...
    for i in range(1, len(parts), 2):
        tag = parts[i]
        seg_text = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if seg_text:
            segments.append((resolve_emotion(tag), seg_text))

    if not segments:
        return "neutral", cleaned_full, []

    primary_emotion = segments[0][0]
    display_text = " ".join(seg for _, seg in segments).strip()
    return primary_emotion, display_text, segments


def pick_voice_for_text(text: str) -> str:
    """Selects Bangla or English neural voice based on script."""
    if re.search(r"[\u0980-\u09FF]", text):
        return "bn-BD-NabanitaNeural"
    return "en-US-AnaNeural"


def clean_for_tts(text: str) -> str:
    """Keeps Bangla, English, numbers, and natural punctuation for pause/prosody."""
    return re.sub(r"[^\w\s.,!?'\u0980-\u09FF-]", "", text).strip()


async def synthesize_segments(segments, output_file: str, mode: str):
    """
    Synthesizes each (emotion, text) segment with its own pitch/rate
    and concatenates the MP3 bytes into output_file.
    """
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    temp_files = []

    try:
        for idx, (emotion, seg_text) in enumerate(segments):
            tts_text = clean_for_tts(seg_text)
            if not tts_text:
                continue

            voice = pick_voice_for_text(tts_text)
            voice_cfg = EMOTION_VOICE.get(emotion, EMOTION_VOICE["neutral"])

            # Smart mode keeps a clearer, slightly softer modulation
            if mode == "smart":
                rate = "+2%"
                pitch = "+8Hz"
            else:
                rate = voice_cfg["rate"]
                pitch = voice_cfg["pitch"]

            tmp_path = os.path.join(
                tempfile.gettempdir(), f"aisha_seg_{os.getpid()}_{idx}.mp3"
            )
            communicate = edge_tts.Communicate(
                tts_text,
                voice,
                rate=rate,
                pitch=pitch
            )
            await communicate.save(tmp_path)
            temp_files.append(tmp_path)

        if not temp_files:
            return False

        # Concatenate MP3 chunks sequentially into output_file
        with open(output_file, "wb") as outfile:
            for tf in temp_files:
                with open(tf, "rb") as infile:
                    shutil.copyfileobj(infile, outfile)

        return True
    finally:
        for tf in temp_files:
            try:
                if os.path.exists(tf):
                    os.remove(tf)
            except OSError:
                pass


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/ask", methods=["POST"])
def ask():
    global chat_history

    try:
        body = request.get_json(silent=True) or {}

        user_msg = (body.get("message") or "").strip()
        mode = (body.get("mode") or DEFAULT_MODE).lower()

        if not user_msg:
            return jsonify({
                "reply": "কিছু একটা লিখো!",
                "audio": ""
            }), 400

        if mode not in SYSTEM_PROMPTS:
            mode = DEFAULT_MODE

        if not API_KEY:
            return jsonify({
                "reply": "Gemini API Key পাওয়া যায়নি। Render Environment Variables চেক করো।",
                "audio": ""
            }), 500

        new_user_message = {
            "role": "user",
            "parts": [{"text": user_msg}]
        }

        current_history = chat_history + [new_user_message]

        payload = {
            "system_instruction": {
                "parts": [{"text": SYSTEM_PROMPTS[mode]}]
            },
            "contents": current_history
        }

        response = requests.post(URL, json=payload, timeout=60)
        data = response.json()

        try:
            raw_reply = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError):
            print("GEMINI API RESPONSE:", data)
            return jsonify({
                "reply": "দুঃখিত, এখন উত্তর তৈরি করতে সমস্যা হচ্ছে। একটু পরে চেষ্টা করো।",
                "audio": ""
            }), 500

        # Parse multi-emotion segments
        primary_emotion, display_text, segments = parse_emotion_segments(raw_reply)

        # Update chat history
        chat_history.append(new_user_message)
        chat_history.append({
            "role": "model",
            "parts": [{"text": raw_reply}]
        })

        os.makedirs("static", exist_ok=True)
        output_file = "static/reply.mp3"
        audio_url = ""

        if segments:
            try:
                ok = asyncio.run(synthesize_segments(segments, output_file, mode))
                if ok:
                    audio_url = "/static/reply.mp3"
            except Exception as voice_error:
                print("VOICE ERROR:", voice_error)
                audio_url = ""

        return jsonify({
            "reply": display_text,
            "audio": audio_url,
            "mode": mode,
            "emotion": primary_emotion
        })

    except requests.exceptions.RequestException as error:
        print("GEMINI REQUEST ERROR:", error)
        return jsonify({
            "reply": "Gemini সার্ভারের সঙ্গে যোগাযোগ করা যাচ্ছে না।",
            "audio": ""
        }), 500

    except Exception as error:
        print("SERVER ERROR:", error)
        return jsonify({
            "reply": "একটি সমস্যা হয়েছে। আবার চেষ্টা করো।",
            "audio": ""
        }), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
