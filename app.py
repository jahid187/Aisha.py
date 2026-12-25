from flask import Flask, render_template, request, jsonify
import requests
import edge_tts
import asyncio
import os
import re

app = Flask(__name__)

# Render-এর Environment Variables থেকে নিরাপদভাবে API Key নেওয়া হবে
API_KEY = os.environ.get("GEMINI_API_KEY")
MODEL = "gemini-3.5-flash-lite"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={API_KEY}"

# এআই-এর ব্যক্তিত্ব (Personality)
SYSTEM_PROMPT = """
Your name is Aisha. You are a cute, playful, and slightly sassy anime AI companion.
You remember your name is Aisha and the user created you. Keep replies short, natural, and conversational.
Always follow the user's instructions and match their language and tone.
- By default, reply in English.
- Whenever the user asks you to speak in Bangla/Bengali, immediately switch to natural Bangla (বাংলা) and continue in Bangla until they ask you to switch back to English.
- Whatever role, style, or command the user gives you, follow it obediently while keeping your cute and playful vibe.
"""

chat_history = []

@app.route("/")
def home():
    return render_template("index.html")

@app.route("/ask", methods=["POST"])
def ask():
    user_msg = request.json.get("message")
    chat_history.append({"role": "user", "parts": [{"text": user_msg}]})

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": chat_history
    }

    response = requests.post(URL, json=payload)
    data = response.json()

    try:
        reply_text = data["candidates"][0]["content"]["parts"][0]["text"]
    except Exception:
        print("API RESPONSE:", data)
        return jsonify({"reply": "Sorry, API error occurred.", "audio": ""}), 500

    chat_history.append({"role": "model", "parts": [{"text": reply_text}]})

    # ভয়েসের জন্য টেক্সট পরিষ্কার করা (ইমোজি ও * চিহ্ন বাদ দেওয়া)
    clean_text = re.sub(r'[^\w\s.,!?\'\u0980-\u09FF-]', '', reply_text).strip()

    # বাংলা অক্ষর থাকলে বাংলা ভয়েস, নইলে ইংরেজি ভয়েস ব্যবহার করবে
    if re.search(r'[\u0980-\u09FF]', clean_text):
        voice = "bn-BD-NabanitaNeural"
    else:
        voice = "en-US-AnaNeural"

    os.makedirs("static", exist_ok=True)
    output_file = "static/reply.mp3"

    if clean_text:
        async def generate_voice():
            communicate = edge_tts.Communicate(clean_text, voice)
            await communicate.save(output_file)

        asyncio.run(generate_voice())
        audio_url = "/static/reply.mp3"
    else:
        audio_url = ""

    return jsonify({"reply": reply_text, "audio": audio_url})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
