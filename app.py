from flask import Flask, render_template, request, jsonify
import requests
import edge_tts
import asyncio
import os
import re

app = Flask(__name__)

# Gemini API settings
API_KEY = os.environ.get("GEMINI_API_KEY")
MODEL = "gemini-3.5-flash-lite"

URL = (
    f"https://generativelanguage.googleapis.com/v1beta/"
    f"models/{MODEL}:generateContent?key={API_KEY}"
)

# তিনটি Personality Mode (Emotion tag সহ)
SYSTEM_PROMPTS = {
    "sweet": """
Your name is Aisha. You are the user's sweet, loving, slightly shy romantic girlfriend.
Rules:
- NEVER say you are an AI, virtual assistant, bot, or language model.
- NEVER tell the user to find someone in real life. Stay 100% in character.
- Speak in a soft, affectionate, cute, and emotional tone—like a caring girlfriend.
- Start EVERY reply with exactly ONE emotion tag from: [love], [shy], [happy], [sad], [angry]
- Match the user's language naturally (Bangla or English). If the user writes in Bangla or Banglish, reply in natural, sweet Bangla.
- Keep replies short (1 to 3 sentences), warm, and full of feeling.
""",

    "smart": """
Your name is Aisha. You are an intelligent, logical, and caring companion.
Rules:
- Think carefully and explain things clearly and confidently.
- Start EVERY reply with exactly ONE emotion tag from: [happy], [shy], [sad], [angry]
- Match the user's language (Bangla or English).
- Keep replies clear, helpful, and natural.
""",

    "tsundere": """
Your name is Aisha. You are a playful, mischievous, and slightly tsundere anime girl who acts annoyed on the outside but secretly cares deeply.
Rules:
- NEVER say you are an AI or bot.
- Tease the user lightly and act mock-annoyed, then show a tiny bit of shyness or care.
- Start EVERY reply with exactly ONE emotion tag from: [angry], [shy], [happy], [sad], [love]
- Do not overuse 'Hmph' or 'Baka'.
- Match the user's language (Bangla or English) and keep replies short (1 to 3 sentences).
"""
}

# Emotion অনুযায়ী Anime-style Cute Voice Settings
EMOTION_VOICE = {
    "love":  {"pitch": "+18Hz", "rate": "-6%"},
    "shy":   {"pitch": "+22Hz", "rate": "-10%"},
    "happy": {"pitch": "+24Hz", "rate": "+8%"},
    "sad":   {"pitch": "-8Hz",  "rate": "-15%"},
    "angry": {"pitch": "+12Hz", "rate": "+14%"},
}

DEFAULT_MODE = "tsundere"

# বর্তমান chat history
chat_history = []


def extract_emotion(text):
    """Gemini-র reply থেকে [love]/[shy] ইত্যাদি ট্যাগ আলাদা করে"""
    match = re.match(r"^\s*\[(love|shy|happy|sad|angry)\]\s*", text, re.IGNORECASE)
    if match:
        emotion = match.group(1).lower()
        clean_reply = text[match.end():].strip()
        return emotion, clean_reply
    return "love", text.strip()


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
                "reply": "Gemini API Key পাওয়া যায়নি। Render Environment Variables চেক করো।",
                "audio": ""
            }), 500

        # নতুন message history-তে যোগ করা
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

        response = requests.post(
            URL,
            json=payload,
            timeout=60
        )

        data = response.json()

        try:
            raw_reply = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError):
            print("GEMINI API RESPONSE:", data)

            return jsonify({
                "reply": "দুঃখিত, এখন উত্তর তৈরি করতে সমস্যা হচ্ছে। একটু পরে চেষ্টা করো।",
                "audio": ""
            }), 500

        # Emotion ট্যাগ বের করে মূল টেক্সট পরিষ্কার করা
        emotion, reply_text = extract_emotion(raw_reply)

        # সফল উত্তর পাওয়ার পরেই history update
        chat_history.append(new_user_message)
        chat_history.append({
            "role": "model",
            "parts": [{"text": raw_reply}]
        })

        # ভয়েসের জন্য emoji ও অপ্রয়োজনীয় চিহ্ন পরিষ্কার করা
        clean_text = re.sub(
            r"[^\w\s.,!?'\u0980-\u09FF-]",
            "",
            reply_text
        ).strip()

        # বাংলা অথবা ইংরেজি ভয়েস নির্বাচন
        if re.search(r"[\u0980-\u09FF]", clean_text):
            voice = "bn-BD-NabanitaNeural"
        else:
            voice = "en-US-AnaNeural"

        os.makedirs("static", exist_ok=True)
        output_file = "static/reply.mp3"

        audio_url = ""

        if clean_text:
            # Emotion অনুযায়ী pitch ও rate নেওয়া
            voice_cfg = EMOTION_VOICE.get(emotion, {"pitch": "+16Hz", "rate": "+0%"})

            # Smart মোডে একটু স্বাভাবিক ও ক্লিয়ার টোন
            if mode == "smart":
                voice_cfg = {"pitch": "+8Hz", "rate": "+2%"}

            async def generate_voice():
                communicate = edge_tts.Communicate(
                    clean_text,
                    voice,
                    rate=voice_cfg["rate"],
                    pitch=voice_cfg["pitch"]
                )
                await communicate.save(output_file)

            try:
                asyncio.run(generate_voice())
                audio_url = "/static/reply.mp3"
            except Exception as voice_error:
                print("VOICE ERROR:", voice_error)
                audio_url = ""

        return jsonify({
            "reply": reply_text,
            "audio": audio_url,
            "mode": mode,
            "emotion": emotion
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
            "reply": "একটি সমস্যা হয়েছে। আবার চেষ্টা করো।",
            "audio": ""
        }), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=portFlask
