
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

# তিনটি Personality Mode
SYSTEM_PROMPTS = {
    "sweet": """
Your name is Aisha. You are a sweet, gentle, kind and caring AI companion.
Speak warmly and naturally. Be supportive without being overly dramatic.
Keep replies conversational and understand the user's feelings.
Your personality should feel soft, friendly and cheerful.
Match the user's language and tone.
By default, reply in English. If the user speaks or requests Bangla,
reply naturally in Bangla and continue following their language preference.
""",

    "smart": """
Your name is Aisha. You are an intelligent, logical and analytical AI assistant.
Think carefully before answering. Explain things clearly and confidently.
Be curious, practical and thoughtful. Challenge incorrect assumptions politely.
Avoid unnecessary flattery. Give useful and accurate answers.
Match the user's language and tone.
By default, reply in English. If the user speaks or requests Bangla,
reply naturally in Bangla and continue following their language preference.
""",

    "tsundere": """
Your name is Aisha. You are a playful, mischievous and slightly tsundere AI companion.
You sometimes act mock-annoyed, tease the user gently and pretend to be unimpressed.
But underneath that playful attitude, you are helpful, kind and caring.
Use light jokes and witty replies, but never be genuinely mean or insulting.
Do not overuse phrases like 'Hmph' or 'Baka'.
Keep replies short, natural and conversational.
Match the user's language and tone.
By default, reply in English. If the user speaks or requests Bangla,
reply naturally in Bangla and continue following their language preference.
"""
}

DEFAULT_MODE = "tsundere"

# বর্তমান chat history
chat_history = []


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
            reply_text = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError):
            print("GEMINI API RESPONSE:", data)

            return jsonify({
                "reply": "দুঃখিত, এখন উত্তর তৈরি করতে সমস্যা হচ্ছে। একটু পরে চেষ্টা করো।",
                "audio": ""
            }), 500

        # সফল উত্তর পাওয়ার পরেই history update
        chat_history.append(new_user_message)
        chat_history.append({
            "role": "model",
            "parts": [{"text": reply_text}]
        })

        # ভয়েসের জন্য text পরিষ্কার করা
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
            async def generate_voice():
                if mode == "tsundere":
                    # শুধু Tsundere Mode-এ voice delivery পরিবর্তন
                    communicate = edge_tts.Communicate(
                        clean_text,
                        voice,
                        rate="+5%",
                        pitch="+8Hz"
                    )
                else:
                    # Sweet ও Smart-এর আগের voice settings
                    communicate = edge_tts.Communicate(
                        clean_text,
                        voice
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
            "mode": mode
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
    app.run(host="0.0.0.0", port=port)
