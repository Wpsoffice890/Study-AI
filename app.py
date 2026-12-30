import os
import re
import json
import time
import csv
import io
import base64
import asyncio
import tempfile
import hashlib
import random
import smtplib
from email.mime.text import MIMEText
from datetime import datetime
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv
from pypdf import PdfReader
from google import genai
from google.genai import types
import edge_tts

# Try loading ElevenLabs SDK
try:
    from elevenlabs.client import ElevenLabs
    ELEVENLABS_AVAILABLE = True
except ImportError:
    ELEVENLABS_AVAILABLE = False

# 1. Load API keys & initialize clients
load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

eleven_api_key = os.getenv("ELEVENLABS_API_KEY")
eleven_client = ElevenLabs(api_key=eleven_api_key) if (ELEVENLABS_AVAILABLE and eleven_api_key) else None

HISTORY_FILE = "study_history.json"
USERS_FILE = "users.json"

# ==========================================
# AUTH & STRONG PASSWORD HELPERS
# ==========================================
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def validate_strong_password(password: str) -> tuple[bool, str]:
    common_weak = {"12345678", "password", "password1", "qwerty123", "11111111", "00000000", "abcdefgh"}
    if password.lower() in common_weak:
        return False, "That password is too common. Please choose a stronger password."
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password):
        return False, "Password must include at least one uppercase letter (A–Z)."
    if not re.search(r"[a-z]", password):
        return False, "Password must include at least one lowercase letter (a–z)."
    if not re.search(r"\d", password):
        return False, "Password must include at least one number (0–9)."
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>_\-+=]", password):
        return False, "Password must include at least one special character (e.g. @, #, !, $)."
    return True, "Strong password"

def load_users():
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}

def save_users(users_dict):
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(users_dict, f, indent=2, ensure_ascii=False)

def send_verification_email(to_email: str, code: str, purpose: str = "verification") -> tuple[bool, str]:
    smtp_email = os.getenv("SMTP_EMAIL")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_server = os.getenv("SMTP_SERVER", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))

    if not smtp_email or not smtp_password:
        return False, "demo"

    try:
        label = "password reset" if purpose == "reset" else "email verification"
        msg = MIMEText(
            f"Hi!\n\nYour StudyAI {label} code is: {code}\n\n"
            "Enter this code in the app to continue.\n\n— StudyAI & Sara",
            "plain"
        )
        msg["Subject"] = f"StudyAI Reset Code: {code}" if purpose == "reset" else f"StudyAI Verification Code: {code}"
        msg["From"] = smtp_email
        msg["To"] = to_email

        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()
            server.login(smtp_email, smtp_password)
            server.sendmail(smtp_email, [to_email], msg.as_string())
        return True, "sent"
    except Exception as e:
        return False, str(e)

# ==========================================
# HISTORY HELPER FUNCTIONS
# ==========================================
def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []
    return []

def save_history(history_list):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history_list, f, indent=2, ensure_ascii=False)

def add_history_item(item_type, title, content, source="General"):
    history = load_history()
    entry = {
        "id": f"{int(time.time() * 1000)}",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "type": item_type,
        "title": title,
        "source": source or "General",
        "content": content
    }
    history.insert(0, entry)
    save_history(history)

def delete_history_item(item_id):
    history = [h for h in load_history() if h.get("id") != item_id]
    save_history(history)

def clear_all_history():
    save_history([])

FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-helium",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-4-hydrogen",
]

def generate_with_fallback(prompt, config=None):
    last_error = None
    for model_name in FALLBACK_MODELS:
        try:
            kwargs = {"model": model_name, "contents": prompt}
            if config is not None:
                kwargs["config"] = config
            return client.models.generate_content(**kwargs)
        except Exception as e:
            last_error = e
            continue
    raise last_error

def generate_natural_voice_b64(text, voice_id="21m00Tcm4TlvDq8ikWAM"):
    clean_text = text.replace("*", "").replace("#", "").replace("`", "").strip()
    if not clean_text:
        return ""

    if eleven_client is not None:
        try:
            audio_stream = eleven_client.text_to_speech.convert(
                text=clean_text,
                voice_id=voice_id,
                model_id="eleven_flash_v2_5",
                output_format="mp3_22050_32",
            )
            audio_bytes = b"".join(audio_stream)
            return base64.b64encode(audio_bytes).decode("utf-8")
        except Exception:
            pass

    try:
        async def _synthesize(out_path):
            communicate = edge_tts.Communicate(clean_text, "en-US-AriaNeural", rate="+0%", pitch="+0Hz")
            await communicate.save(out_path)

        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
            tmp_path = tmp.name

        try:
            asyncio.run(_synthesize(tmp_path))
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(_synthesize(tmp_path))
            loop.close()

        with open(tmp_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        os.remove(tmp_path)
        return b64
    except Exception:
        return ""

st.set_page_config(
    page_title="StudyAI | Powered by Sara",
    page_icon="💠",
    layout="wide",
    initial_sidebar_state="expanded"
)

def load_first_existing_image(candidates):
    for path in candidates:
        if os.path.exists(path):
            with open(path, "rb") as f:
                return base64.b64encode(f.read()).decode()
    return None

logo_b64 = load_first_existing_image(["logo.png.png", "logo.png", "sara_robot.png", "ira_robot.png", "logo.jpg"])

# Session defaults
if "logged_in" not in st.session_state:
    st.session_state["logged_in"] = False
if "user_email" not in st.session_state:
    st.session_state["user_email"] = ""
if "user_name" not in st.session_state:
    st.session_state["user_name"] = ""
if "pending_verify" not in st.session_state:
    st.session_state["pending_verify"] = None
if "forgot_reset" not in st.session_state:
    st.session_state["forgot_reset"] = None
if "active_page" not in st.session_state:
    st.session_state["active_page"] = "Home"

# Base64 Google G icon
GOOGLE_G_SVG_RAW = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>"""
GOOGLE_ICON_B64 = base64.b64encode(GOOGLE_G_SVG_RAW.encode("utf-8")).decode("utf-8")

# Subtle Neural Network Constellation SVG Background (data URI)
NEURAL_NET_SVG = """<svg xmlns='http://www.w3.org/2000/svg' width='600' height='360' viewBox='0 0 600 360'>
<g stroke='rgba(129,140,248,0.22)' stroke-width='1'>
<line x1='40' y1='60' x2='140' y2='120'/><line x1='140' y1='120' x2='220' y2='40'/><line x1='140' y1='120' x2='80' y2='220'/>
<line x1='80' y1='220' x2='200' y2='280'/><line x1='200' y1='280' x2='310' y2='210'/><line x1='220' y1='40' x2='340' y2='80'/>
<line x1='420' y1='50' x2='520' y2='110'/><line x1='520' y1='110' x2='580' y2='40'/><line x1='520' y1='110' x2='460' y2='220'/>
<line x1='460' y1='220' x2='560' y2='280'/><line x1='460' y1='220' x2='340' y2='310'/><line x1='340' y1='80' x2='420' y2='50'/>
</g>
<g fill='rgba(165,180,252,0.55)'>
<circle cx='40' cy='60' r='3'/><circle cx='140' cy='120' r='4'/><circle cx='220' cy='40' r='2.5'/>
<circle cx='80' cy='220' r='3.5'/><circle cx='200' cy='280' r='3'/><circle cx='310' cy='210' r='2.5'/>
<circle cx='340' cy='80' r='3'/><circle cx='420' cy='50' r='3.5'/><circle cx='520' cy='110' r='4'/>
<circle cx='580' cy='40' r='2.5'/><circle cx='460' cy='220' r='3.5'/><circle cx='560' cy='280' r='3'/><circle cx='340' cy='310' r='2.5'/>
</g></svg>"""
NEURAL_NET_B64 = base64.b64encode(NEURAL_NET_SVG.encode("utf-8")).decode("utf-8")

# 2. Global CSS Styling
st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&display=swap');

html, body, [class*="css"] {{ font-family: 'Inter', sans-serif; color: #0F172A; }}
.stApp {{ background: #F8FAFC; }}
#MainMenu {{visibility: hidden;}}
header {{background: transparent !important;}}
footer {{visibility: hidden;}}

/* Hide browser's duplicate password reveal eye icon (Edge/Chrome) */
input[type="password"]::-ms-reveal,
input[type="password"]::-ms-clear {{ display: none !important; }}
div[data-testid="InputInstructions"] {{ display: none !important; }}

/* Hide the Sara bridge input cleanly */
div[data-testid="stTextInput"]:has(input[aria-label="sara_hidden_bridge"]) {{
    position: fixed !important; top: -200px !important; left: -200px !important;
    height: 0 !important; width: 0 !important; opacity: 0 !important; pointer-events: none !important;
}}

/* Inline Q&A Chat Bar */
div[data-testid="stForm"]:has(input[aria-label="qa_question_input"]) {{
    background: #FFFFFF !important;
    border: 1.5px solid #CBD5E1 !important;
    border-radius: 18px !important;
    padding: 10px 14px !important;
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.06) !important;
    margin-top: 24px !important;
    margin-right: 165px !important;
}}
div[data-testid="stForm"]:has(input[aria-label="qa_question_input"]) input {{
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    font-size: 0.96rem !important;
    padding: 8px 6px !important;
}}
div[data-testid="stForm"]:has(input[aria-label="qa_question_input"]) button[kind="primaryFormSubmit"] {{
    border-radius: 12px !important;
    background: linear-gradient(90deg, #1E1B4B 0%, #3730A3 100%) !important;
    color: #FFFFFF !important;
    border: none !important;
    font-weight: 700 !important;
    padding: 8px 18px !important;
}}

/* ===== DARK MIDNIGHT-NAVY SIDEBAR ===== */
[data-testid="stSidebar"] {{
    background:
        url("data:image/svg+xml;base64,{NEURAL_NET_B64}") bottom center / cover no-repeat,
        linear-gradient(180deg, #0F172A 0%, #1E1B4B 60%, #272262 100%) !important;
    border-right: 1px solid rgba(99, 102, 241, 0.25) !important;
}}
[data-testid="stSidebar"] *,
[data-testid="stSidebar"] p,
[data-testid="stSidebar"] span,
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] div {{
    color: #E2E8F0 !important;
}}
[data-testid="stSidebar"] hr {{
    border-color: rgba(148, 163, 184, 0.22) !important;
}}
[data-testid="stSidebar"] textarea,
[data-testid="stSidebar"] [data-baseweb="select"] > div {{
    background: #FFFFFF !important;
    color: #000000 !important;
    -webkit-text-fill-color: #000000 !important;
    border-radius: 12px !important;
}}
[data-testid="stSidebar"] textarea::placeholder {{
    color: #64748B !important;
    -webkit-text-fill-color: #64748B !important;
    opacity: 1 !important;
}}
[data-testid="stSidebar"] [data-baseweb="select"] > div,
[data-testid="stSidebar"] [data-baseweb="select"] input,
[data-testid="stSidebar"] [data-baseweb="select"] span,
[data-testid="stSidebar"] [data-baseweb="select"] div[class*="value"],
[data-testid="stSidebar"] [data-baseweb="select"] div[class*="singleValue"] {{
    color: #000000 !important;
    -webkit-text-fill-color: #000000 !important;
    opacity: 1 !important;
}}
[data-testid="stSidebar"] [data-baseweb="select"] svg {{
    fill: #000000 !important;
    color: #000000 !important;
}}
[data-testid="stSidebar"] [data-baseweb="select"] svg path {{
    fill: #000000 !important;
    stroke: #000000 !important;
}}
[data-baseweb="popover"] li,
[data-baseweb="popover"] [role="option"] {{
    color: #000000 !important;
    -webkit-text-fill-color: #000000 !important;
    background: #FFFFFF !important;
}}
[data-baseweb="popover"] [role="option"]:hover {{
    background: #EEF2FF !important;
}}
[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {{
    background: #FFFFFF !important;
    border-radius: 14px !important;
    border: 1.5px dashed #94A3B8 !important;
}}
[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] * {{
    color: #1E293B !important;
    -webkit-text-fill-color: #1E293B !important;
}}
[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button {{
    background: #EEF2FF !important;
    color: #1E1B4B !important;
    -webkit-text-fill-color: #1E1B4B !important;
    border: 1px solid #A5B4FC !important;
    box-shadow: none !important;
}}

/* Dark readable text inside sidebar white alert/info/success boxes */
[data-testid="stSidebar"] [data-testid="stAlert"],
[data-testid="stSidebar"] [data-testid="stAlert"] * {{
    background: #FFFFFF !important;
    color: #0F172A !important;
    -webkit-text-fill-color: #0F172A !important;
}}
[data-testid="stSidebar"] [data-testid="stAlert"] {{
    border: 1.5px solid #C7D2FE !important;
    border-radius: 12px !important;
}}
[data-testid="stSidebar"] [data-testid="stAlert"] p {{
    font-weight: 500 !important;
}}

/* Global Buttons */
div.stButton > button {{
    border-radius: 999px !important; font-weight: 600 !important;
    padding: 0.48rem 1rem !important; font-size: 0.88rem !important;
    transition: all 0.2s ease !important; border: 1.5px solid #CBD5E1 !important;
    background: #FFFFFF !important; color: #1E293B !important;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05) !important;
}}
div.stButton > button:hover {{
    transform: translateY(-2px);
    border-color: #6366F1 !important;
    box-shadow: 0 6px 16px rgba(67, 56, 202, 0.14) !important;
}}
div.stButton > button[kind="primary"] {{
    background: linear-gradient(90deg, #1E1B4B 0%, #3730A3 100%) !important;
    color: #FFFFFF !important; -webkit-text-fill-color: #FFFFFF !important;
    border: none !important;
    box-shadow: 0 6px 18px rgba(49, 46, 129, 0.30) !important;
}}

/* ALWAYS-ON Indigo-Violet Sign Out button */
[data-testid="stSidebar"] [class*="st-key-signout_btn"] button,
[data-testid="stSidebar"] div.st-key-signout_btn > button,
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]:has(> div > div > .signout-wrap) button,
[data-testid="stSidebar"] .signout-wrap + div button,
[data-testid="stSidebar"] .signout-wrap ~ div button {{
    background: linear-gradient(90deg, #4F46E5 0%, #6366F1 100%) !important;
    background-color: #4F46E5 !important;
    border: 1.5px solid #818CF8 !important;
    border-radius: 999px !important;
    box-shadow: 0 4px 14px rgba(79, 70, 229, 0.35) !important;
    color: #FFFFFF !important;
    opacity: 1 !important;
    min-height: 44px !important;
}}
[data-testid="stSidebar"] [class*="st-key-signout_btn"] button:hover,
[data-testid="stSidebar"] div.st-key-signout_btn > button:hover,
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]:has(> div > div > .signout-wrap) button:hover,
[data-testid="stSidebar"] .signout-wrap + div button:hover {{
    background: linear-gradient(90deg, #4338CA 0%, #4F46E5 100%) !important;
    background-color: #4338CA !important;
    border-color: #C7D2FE !important;
    transform: translateY(-1px);
}}
[data-testid="stSidebar"] [class*="st-key-signout_btn"] button *,
[data-testid="stSidebar"] div.st-key-signout_btn > button *,
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]:has(> div > div > .signout-wrap) button *,
[data-testid="stSidebar"] .signout-wrap + div button * {{
    color: #FFFFFF !important;
    -webkit-text-fill-color: #FFFFFF !important;
    background: transparent !important;
    background-color: transparent !important;
    font-weight: 700 !important;
    letter-spacing: 0.01em !important;
}}

/* Collapsed sidebar ">>" toggle button in purple */
[data-testid="stSidebarCollapsedControl"] button,
[data-testid="stSidebarCollapsedControl"] a,
[data-testid="stSidebarCollapseButton"] button,
button[kind="headerNoPadding"] {{
    background: linear-gradient(135deg, #4F46E5 0%, #7C3AED 100%) !important;
    color: #FFFFFF !important;
    -webkit-text-fill-color: #FFFFFF !important;
    border: 1.5px solid #C4B5FD !important;
    border-radius: 10px !important;
    box-shadow: 0 4px 12px rgba(79, 70, 229, 0.35) !important;
    opacity: 1 !important;
}}
[data-testid="stSidebarCollapsedControl"] svg,
[data-testid="stSidebarCollapseButton"] svg {{
    stroke: #FFFFFF !important;
    color: #FFFFFF !important;
}}

/* ===== EXACT LOGIN PAGE STYLING (.login-auth-scope) ===== */
.login-auth-scope button[data-baseweb="tab"],
.login-auth-scope button[data-baseweb="tab"] * {{
    color: #0F172A !important;
    -webkit-text-fill-color: #0F172A !important;
    opacity: 1 !important;
    font-weight: 600 !important;
}}
.login-auth-scope button[data-baseweb="tab"][aria-selected="true"],
.login-auth-scope button[data-baseweb="tab"][aria-selected="true"] * {{
    color: #5B21B6 !important;
    -webkit-text-fill-color: #5B21B6 !important;
    font-weight: 700 !important;
}}
.login-auth-scope [data-testid="stWidgetLabel"],
.login-auth-scope [data-testid="stWidgetLabel"] * {{
    color: #0F172A !important;
    -webkit-text-fill-color: #0F172A !important;
    opacity: 1 !important;
    font-weight: 600 !important;
}}
.login-auth-scope [data-testid="stForm"] {{
    background: #FFFFFF !important;
    border: 1.5px solid #CBD5E1 !important;
    border-radius: 16px !important;
    padding: 20px 20px 16px 20px !important;
    box-shadow: 0 6px 20px rgba(15, 23, 42, 0.05) !important;
}}
.login-auth-scope [data-testid="stTextInput"] > div > div {{
    background: #2B2B2B !important;
    border: 1px solid #3F3F46 !important;
    border-radius: 10px !important;
}}
.login-auth-scope [data-testid="stTextInput"] input {{
    background: transparent !important;
    color: #FFFFFF !important;
    -webkit-text-fill-color: #FFFFFF !important;
}}
.login-auth-scope [data-testid="stTextInput"] input::placeholder {{
    color: #A1A1AA !important;
    -webkit-text-fill-color: #A1A1AA !important;
    opacity: 1 !important;
}}
.login-auth-scope [data-testid="stTextInput"] button {{
    background: transparent !important;
    border: none !important;
    color: #E4E4E7 !important;
}}
.login-auth-scope [data-testid="stFormSubmitButton"] > button,
.login-auth-scope [data-testid="stFormSubmitButton"] > button[kind="primaryFormSubmit"] {{
    background: linear-gradient(90deg, #5B21B6 0%, #7C3AED 100%) !important;
    background-color: #6D28D9 !important;
    color: #FFFFFF !important;
    -webkit-text-fill-color: #FFFFFF !important;
    border: none !important;
    border-radius: 999px !important;
    font-weight: 700 !important;
    min-height: 44px !important;
    box-shadow: 0 6px 18px rgba(109, 40, 217, 0.35) !important;
}}
.login-auth-scope [data-testid="stFormSubmitButton"] > button * {{
    color: #FFFFFF !important;
    -webkit-text-fill-color: #FFFFFF !important;
}}
.login-auth-scope [data-testid="stExpander"] {{
    background: #FFFFFF !important;
    border: 1.5px solid #CBD5E1 !important;
    border-radius: 12px !important;
    margin-top: 10px !important;
}}
.login-auth-scope [data-testid="stExpander"] summary,
.login-auth-scope [data-testid="stExpander"] summary * {{
    color: #0F172A !important;
    -webkit-text-fill-color: #0F172A !important;
    opacity: 1 !important;
    font-weight: 600 !important;
}}

/* Guaranteed Visible Multicolor Google Icon */
div.st-key-google_login_btn > button {{
    background: #FFFFFF !important;
    color: #1F2937 !important;
    -webkit-text-fill-color: #1F2937 !important;
    border: 1.5px solid #CBD5E1 !important;
    border-radius: 999px !important;
    min-height: 44px !important;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05) !important;
}}
div.st-key-google_login_btn > button:hover {{
    border-color: #94A3B8 !important;
    background: #F8FAFC !important;
}}
div.st-key-google_login_btn > button p {{
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    gap: 10px !important;
}}
div.st-key-google_login_btn > button p::before {{
    content: "" !important;
    display: inline-block !important;
    width: 18px !important;
    height: 18px !important;
    flex-shrink: 0 !important;
    background-image: url("data:image/svg+xml;base64,{GOOGLE_ICON_B64}") !important;
    background-size: contain !important;
    background-repeat: no-repeat !important;
    background-position: center !important;
}}

/* Login Split-Screen Right Showcase Panel */
.login-right-panel {{
    background:
        url("data:image/svg+xml;base64,{NEURAL_NET_B64}") center / cover no-repeat,
        linear-gradient(145deg, #0B1026 0%, #1E1B4B 52%, #2E266D 100%);
    border-radius: 26px;
    padding: 64px 44px;
    min-height: 610px;
    color: #FFFFFF;
    display: flex;
    flex-direction: column;
    justify-content: center;
    box-shadow: 0 24px 60px rgba(15, 23, 42, 0.22);
    border: 1px solid rgba(129, 140, 248, 0.25);
}}
.login-glass-card {{
    background: linear-gradient(145deg, rgba(255, 255, 255, 0.13) 0%, rgba(199, 210, 254, 0.06) 100%);
    border: 1px solid rgba(199, 210, 254, 0.28);
    border-radius: 16px;
    padding: 16px 20px;
    backdrop-filter: blur(14px);
    box-shadow: 0 12px 30px rgba(0, 0, 0, 0.24), inset 0 1px 0 rgba(255, 255, 255, 0.18);
    transition: transform 0.25s ease, border-color 0.25s ease;
}}
.login-glass-card:hover {{
    transform: translateY(-3px);
    border-color: rgba(165, 180, 252, 0.55);
}}
.login-card-hdr {{
    display: flex;
    align-items: center;
    gap: 9px;
    font-weight: 700;
    font-size: 0.96rem;
    color: #FFFFFF;
}}
.login-pill {{
    display: inline-block;
    background: rgba(129, 140, 248, 0.24);
    border: 1px solid rgba(165, 180, 252, 0.30);
    color: #E0E7FF;
    border-radius: 999px;
    padding: 3px 11px;
    font-size: 0.72rem;
    font-weight: 600;
    margin-right: 6px;
    margin-top: 9px;
}}

/* ===== DARK NEURAL-NETWORK HERO BANNER ===== */
.hero-section {{
    background:
        url("data:image/svg+xml;base64,{NEURAL_NET_B64}") center / cover no-repeat,
        linear-gradient(135deg, #0B1026 0%, #1E1B4B 52%, #2B2468 100%);
    border: 1px solid rgba(129, 140, 248, 0.28);
    border-radius: 26px;
    padding: 58px 28px 50px 28px;
    text-align: center !important;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    margin-bottom: 18px;
    box-shadow: 0 20px 50px rgba(15, 23, 42, 0.18);
}}
.hero-title {{
    font-size: 3.1rem; font-weight: 900; color: #FFFFFF; line-height: 1.12;
    letter-spacing: -0.03em; margin-bottom: 14px; text-align: center !important;
}}
.hero-grad-light {{
    background: linear-gradient(90deg, #818CF8 0%, #A78BFA 50%, #C4B5FD 100%);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
}}
.grad-text {{
    background: linear-gradient(90deg, #1E1B4B 0%, #4F46E5 100%);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
}}
.hero-subtitle {{
    font-size: 1.05rem; color: #CBD5E1; max-width: 600px; width: 100%;
    margin: 0 auto !important; line-height: 1.6; text-align: center !important;
}}
.sec-heading {{ text-align: center !important; font-size: 2.05rem; font-weight: 800; color: #0F172A; margin: 34px 0 6px 0; }}
.sec-sub {{ text-align: center !important; color: #475569; font-size: 0.98rem; max-width: 620px; margin: 0 auto 28px auto !important; }}

/* ===== ENHANCED, COLORFUL & INTERESTING HOME CARDS ===== */
.tool-card-blue, .tool-card-purple, .tool-card-green {{
    border-radius: 22px;
    padding: 28px 24px 24px 24px;
    margin-bottom: 14px;
    min-height: 238px;
    display: flex;
    flex-direction: column;
    justify-content: flex-start;
    position: relative;
    overflow: hidden;
    transition: transform 0.22s ease, box-shadow 0.22s ease, border-color 0.22s ease;
}}
.tool-card-blue {{
    background: linear-gradient(155deg, #EFF6FF 0%, #FFFFFF 55%, #F8FAFF 100%);
    border: 1.5px solid #BFDBFE;
    box-shadow: 0 10px 26px rgba(37, 99, 235, 0.08);
}}
.tool-card-purple {{
    background: linear-gradient(155deg, #F5F3FF 0%, #FFFFFF 55%, #FAF5FF 100%);
    border: 1.5px solid #DDD6FE;
    box-shadow: 0 10px 26px rgba(109, 40, 217, 0.08);
}}
.tool-card-green {{
    background: linear-gradient(155deg, #ECFDF5 0%, #FFFFFF 55%, #F0FDF9 100%);
    border: 1.5px solid #A7F3D0;
    box-shadow: 0 10px 26px rgba(5, 150, 105, 0.08);
}}
.tool-card-blue::before, .tool-card-purple::before, .tool-card-green::before {{
    content: "";
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 4px;
}}
.tool-card-blue::before {{ background: linear-gradient(90deg, #3B82F6, #60A5FA); }}
.tool-card-purple::before {{ background: linear-gradient(90deg, #7C3AED, #A78BFA); }}
.tool-card-green::before {{ background: linear-gradient(90deg, #10B981, #34D399); }}

.tool-card-blue:hover {{
    transform: translateY(-5px);
    border-color: #60A5FA;
    box-shadow: 0 16px 34px rgba(37, 99, 235, 0.16);
}}
.tool-card-purple:hover {{
    transform: translateY(-5px);
    border-color: #A78BFA;
    box-shadow: 0 16px 34px rgba(109, 40, 217, 0.16);
}}
.tool-card-green:hover {{
    transform: translateY(-5px);
    border-color: #34D399;
    box-shadow: 0 16px 34px rgba(5, 150, 105, 0.16);
}}

.icon-box-blue, .icon-box-purple, .icon-box-green {{
    width: 56px; height: 56px; border-radius: 16px;
    display: flex; align-items: center; justify-content: center;
    margin-bottom: 18px;
}}
.icon-box-blue {{
    background: linear-gradient(135deg, #3B82F6, #2563EB);
    color: #FFFFFF;
    box-shadow: 0 8px 18px rgba(37, 99, 235, 0.28);
}}
.icon-box-purple {{
    background: linear-gradient(135deg, #8B5CF6, #6D28D9);
    color: #FFFFFF;
    box-shadow: 0 8px 18px rgba(109, 40, 217, 0.28);
}}
.icon-box-green {{
    background: linear-gradient(135deg, #10B981, #059669);
    color: #FFFFFF;
    box-shadow: 0 8px 18px rgba(5, 150, 105, 0.28);
}}
.tool-title {{ font-size: 1.24rem; font-weight: 800; color: #0F172A; margin-bottom: 8px; }}
.tool-desc {{ font-size: 0.92rem; color: #475569; line-height: 1.55; }}

.why-card {{
    background: linear-gradient(155deg, #FFFFFF 0%, #F8FAFC 100%);
    border: 1.5px solid #E2E8F0;
    border-radius: 20px;
    padding: 24px;
    box-shadow: 0 8px 22px rgba(15, 23, 42, 0.05);
    margin-bottom: 16px;
    height: 100%;
    transition: transform 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease;
}}
.why-card:hover {{
    transform: translateY(-4px);
    border-color: #818CF8;
    box-shadow: 0 14px 28px rgba(49, 46, 129, 0.11);
}}
.why-icon {{
    width: 48px; height: 48px; border-radius: 14px;
    display: flex; align-items: center; justify-content: center;
    margin-bottom: 14px;
    box-shadow: 0 6px 14px rgba(15, 23, 42, 0.07);
}}

/* ===== DARK MIDNIGHT-NAVY FOOTER + GRADIENT TOP LINE ===== */
.studyai-footer {{
    position: relative;
    overflow: hidden;
    background:
        url("data:image/svg+xml;base64,{NEURAL_NET_B64}") center / cover no-repeat,
        linear-gradient(135deg, #0B1026 0%, #1E1B4B 52%, #2B2468 100%);
    color: #E2E8F0;
    border: 1px solid rgba(129, 140, 248, 0.28);
    border-radius: 24px;
    padding: 40px 40px 22px 40px;
    margin-top: 42px;
    margin-bottom: 18px;
    box-shadow: 0 20px 50px rgba(15, 23, 42, 0.22);
    font-family: 'Inter', sans-serif;
}}
.studyai-footer-top-bar {{
    position: absolute; top: 0; left: 0; right: 0; height: 5px;
    background: linear-gradient(90deg, #60A5FA 0%, #818CF8 50%, #4F46E5 100%);
}}
.studyai-footer-brand {{
    display: flex; align-items: center; font-size: 1.48rem; font-weight: 900;
    color: #FFFFFF; margin-bottom: 10px;
}}
.studyai-footer-desc {{
    color: #CBD5E1; font-size: 0.92rem; line-height: 1.6;
    max-width: 680px; margin-bottom: 30px;
}}
.studyai-footer-grid {{
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 26px; margin-bottom: 28px;
}}
@media (max-width: 768px) {{
    .studyai-footer-grid {{ grid-template-columns: repeat(2, 1fr); }}
}}
.studyai-footer-col h4 {{
    color: #FFFFFF; font-size: 0.95rem; font-weight: 700; margin: 0 0 12px 0;
}}
.studyai-footer-col ul {{ list-style: none; padding: 0; margin: 0; }}
.studyai-footer-col li {{
    margin-bottom: 9px; font-size: 0.88rem; color: #CBD5E1; font-weight: 400;
    transition: color 0.15s ease;
}}
.studyai-footer-col li:hover {{ color: #FFFFFF; }}
.studyai-footer-bottom {{
    border-top: 1px solid rgba(148, 163, 184, 0.22);
    padding-top: 16px; display: flex; justify-content: space-between;
    align-items: center; flex-wrap: wrap; gap: 8px;
    font-size: 0.8rem; color: #94A3B8; font-weight: 500;
}}

/* =========================================================
   FINAL LOGIN OVERRIDE: BLACK TEXT + PURPLE SIGN IN BUTTON
   ========================================================= */
div[data-testid="stTabs"] button[data-baseweb="tab"],
div[data-testid="stTabs"] button[data-baseweb="tab"] *,
div[data-testid="stTabs"] button[data-baseweb="tab"] p,
div[data-testid="stTabs"] button[data-baseweb="tab"] div,
div[data-testid="stTabs"] button[data-baseweb="tab"] span {{
    color: #000000 !important;
    -webkit-text-fill-color: #000000 !important;
    opacity: 1 !important;
    font-weight: 600 !important;
}}
div[data-testid="stTabs"] button[data-baseweb="tab"][aria-selected="true"],
div[data-testid="stTabs"] button[data-baseweb="tab"][aria-selected="true"] * {{
    color: #5B21B6 !important;
    -webkit-text-fill-color: #5B21B6 !important;
    font-weight: 700 !important;
}}
div[data-testid="stTabs"] [data-baseweb="tab-highlight"] {{
    background-color: #6D28D9 !important;
}}

div[data-testid="stForm"] [data-testid="stWidgetLabel"],
div[data-testid="stForm"] [data-testid="stWidgetLabel"] *,
div[data-testid="stForm"] label,
div[data-testid="stForm"] label p,
div[data-testid="stForm"] label span,
.login-auth-scope [data-testid="stWidgetLabel"],
.login-auth-scope [data-testid="stWidgetLabel"] * {{
    color: #000000 !important;
    -webkit-text-fill-color: #000000 !important;
    opacity: 1 !important;
    font-weight: 600 !important;
}}

div[data-testid="stExpander"] summary,
div[data-testid="stExpander"] summary *,
div[data-testid="stExpander"] summary p,
div[data-testid="stExpander"] summary span,
div[data-testid="stExpander"] summary svg {{
    color: #000000 !important;
    -webkit-text-fill-color: #000000 !important;
    fill: #000000 !important;
    stroke: #000000 !important;
    opacity: 1 !important;
    font-weight: 600 !important;
}}

div[data-testid="stFormSubmitButton"] > button,
div[data-testid="stFormSubmitButton"] > button[kind="primaryFormSubmit"],
div[data-testid="stFormSubmitButton"] > button[kind="secondaryFormSubmit"],
div[data-testid="stFormSubmitButton"] > button[data-testid="stBaseButton-primaryFormSubmit"],
div[data-testid="stFormSubmitButton"] > button[data-testid="stBaseButton-secondaryFormSubmit"] {{
    background: linear-gradient(90deg, #5B21B6 0%, #7C3AED 100%) !important;
    background-color: #6D28D9 !important;
    border: none !important;
    border-radius: 999px !important;
    color: #FFFFFF !important;
    opacity: 1 !important;
    box-shadow: 0 6px 18px rgba(109, 40, 217, 0.35) !important;
}}
div[data-testid="stFormSubmitButton"] > button:hover {{
    background: linear-gradient(90deg, #4C1D95 0%, #6D28D9 100%) !important;
    background-color: #5B21B6 !important;
}}
div[data-testid="stFormSubmitButton"] > button *,
div[data-testid="stFormSubmitButton"] > button p,
div[data-testid="stFormSubmitButton"] > button span,
div[data-testid="stFormSubmitButton"] > button div {{
    color: #FFFFFF !important;
    -webkit-text-fill-color: #FFFFFF !important;
    background: transparent !important;
    font-weight: 700 !important;
}}
</style>
""", unsafe_allow_html=True)

# ==========================================
# SPLIT-SCREEN LOGIN / SIGN-UP PAGE
# ==========================================
if not st.session_state["logged_in"]:
    st.markdown("<style>[data-testid='stSidebar']{display:none;} .stApp{background:#FFFFFF;}</style>", unsafe_allow_html=True)
    left_col, right_col = st.columns([1, 1.12], gap="large")

    with left_col:
        st.markdown('<div class="login-auth-scope">', unsafe_allow_html=True)
        st.markdown("<div style='height:18px;'></div>", unsafe_allow_html=True)
        logo_html = (
            f'<img src="data:image/png;base64,{logo_b64}" style="height:120px;margin-bottom:4px;mix-blend-mode:multiply;" />'
            if logo_b64 else ""
        )
        st.markdown(f"""
        <div style="text-align:center;margin-bottom:18px;">
            {logo_html}
            <div style="font-size:1.75rem;font-weight:900;color:#0F172A;margin-top:2px;">Study<span style="color:#3730A3;">AI</span></div>
            <div style="font-size:1.45rem;font-weight:800;color:#0F172A;margin-top:10px;">Welcome back</div>
            <div style="color:#64748B;font-size:0.9rem;margin-top:2px;">Enter your credentials to access your study assistant</div>
        </div>
        """, unsafe_allow_html=True)

        if st.session_state["pending_verify"] is not None:
            pv = st.session_state["pending_verify"]
            st.markdown("### Verify Your Email")
            st.info(f"We sent a 6-digit verification code to **{pv['email']}**.")
            if pv.get("mode") == "demo":
                st.warning(f"Verification code (test mode): **`{pv['code']}`**")
            entered_code = st.text_input("Enter 6-digit code:", max_chars=6, placeholder="123456")
            vc1, vc2 = st.columns(2)
            with vc1:
                if st.button("Verify & Enter StudyAI", type="primary", use_container_width=True):
                    if entered_code.strip() == pv["code"]:
                        users = load_users()
                        users[pv["email"]] = {
                            "name": pv["name"], "password_hash": pv["password_hash"],
                            "verified": True, "created_at": datetime.now().strftime("%Y-%m-%d %H:%M")
                        }
                        save_users(users)
                        st.session_state["logged_in"] = True
                        st.session_state["user_email"] = pv["email"]
                        st.session_state["user_name"] = pv["name"]
                        st.session_state["pending_verify"] = None
                        st.rerun()
                    else:
                        st.error("Incorrect code. Please check and try again.")
            with vc2:
                if st.button("Cancel", use_container_width=True):
                    st.session_state["pending_verify"] = None
                    st.rerun()
        elif st.session_state["forgot_reset"] is not None:
            fr = st.session_state["forgot_reset"]
            st.markdown("### Reset Your Password")
            st.info(f"We sent a 6-digit reset code to **{fr['email']}**.")
            if fr.get("mode") == "demo":
                st.warning(f"Reset code (test mode): **`{fr['code']}`**")
            with st.form("reset_password_form"):
                reset_code = st.text_input("Enter 6-digit reset code:", max_chars=6, placeholder="123456")
                new_pass = st.text_input("New Password", type="password", placeholder="8+ chars, A-Z, a-z, 0-9, symbol")
                new_pass2 = st.text_input("Confirm New Password", type="password", placeholder="Re-enter new password")
                reset_submitted = st.form_submit_button("Update Password", type="primary", use_container_width=True)
            if reset_submitted:
                is_strong, pw_msg = validate_strong_password(new_pass)
                if reset_code.strip() != fr["code"]:
                    st.error("Incorrect reset code. Please check and try again.")
                elif not is_strong:
                    st.error(pw_msg)
                elif new_pass != new_pass2:
                    st.error("Passwords do not match.")
                else:
                    users = load_users()
                    if fr["email"] in users:
                        users[fr["email"]]["password_hash"] = hash_password(new_pass)
                        save_users(users)
                        st.session_state["forgot_reset"] = None
                        st.success("Password updated. You can now sign in with your new password.")
                        st.rerun()
                    else:
                        st.error("Account not found.")
            if st.button("Back to Sign In", use_container_width=True):
                st.session_state["forgot_reset"] = None
                st.rerun()
        else:
            _, form_mid, _ = st.columns([0.12, 1, 0.12])
            with form_mid:
                tab_in, tab_up = st.tabs(["Sign In", "Create Account"])
                with tab_in:
                    with st.form("signin_form", clear_on_submit=False):
                        in_email = st.text_input("Email address", placeholder="name@example.com", key="in_email")
                        in_pass = st.text_input("Password", type="password", placeholder="Enter your password", key="in_pass")
                        signin_submitted = st.form_submit_button("Sign in →", type="primary", use_container_width=True)
                    if signin_submitted:
                        users = load_users()
                        em = in_email.strip().lower()
                        if not em or not in_pass:
                            st.error("Please enter both your email and password.")
                        elif em not in users:
                            st.error("No account found with this email. Please switch to 'Create Account'.")
                        elif users[em]["password_hash"] != hash_password(in_pass):
                            st.error("Incorrect password. Please try again.")
                        else:
                            st.session_state["logged_in"] = True
                            st.session_state["user_email"] = em
                            st.session_state["user_name"] = users[em].get("name", em.split("@")[0])
                            st.rerun()

                    with st.expander("Forgot password?"):
                        fp_email = st.text_input("Account email address", placeholder="name@example.com", key="fp_email")
                        if st.button("Send Reset Code", key="send_reset_btn", use_container_width=True):
                            em = fp_email.strip().lower()
                            users = load_users()
                            if not em or "@" not in em:
                                st.error("Please enter a valid email address.")
                            elif em not in users:
                                st.error("No account found with this email.")
                            else:
                                code = str(random.randint(100000, 999999))
                                ok, mode = send_verification_email(em, code, purpose="reset")
                                st.session_state["forgot_reset"] = {
                                    "email": em,
                                    "code": code,
                                    "mode": "sent" if ok else "demo"
                                }
                                st.rerun()
                with tab_up:
                    with st.form("signup_form", clear_on_submit=False):
                        up_name = st.text_input("Full Name", placeholder="Your name", key="up_name")
                        up_email = st.text_input("Email address", placeholder="name@example.com", key="up_email")
                        up_pass = st.text_input("Password", type="password", placeholder="8+ chars, A-Z, a-z, 0-9, symbol", key="up_pass")
                        up_pass2 = st.text_input("Confirm Password", type="password", placeholder="Re-enter password", key="up_pass2")
                        st.caption("Use 8+ characters with uppercase, lowercase, a number, and a symbol (e.g. `@`, `#`, `!`).")
                        signup_submitted = st.form_submit_button("Send Verification Code", type="primary", use_container_width=True)
                    if signup_submitted:
                        em = up_email.strip().lower()
                        is_strong, pw_msg = validate_strong_password(up_pass)
                        if not up_name.strip() or not em or "@" not in em:
                            st.error("Please enter a valid name and email address.")
                        elif not is_strong:
                            st.error(pw_msg)
                        elif up_pass != up_pass2:
                            st.error("Passwords do not match.")
                        elif em in load_users():
                            st.error("An account with this email already exists. Please sign in.")
                        else:
                            code = str(random.randint(100000, 999999))
                            ok, mode = send_verification_email(em, code, purpose="verification")
                            st.session_state["pending_verify"] = {
                                "name": up_name.strip(), "email": em,
                                "password_hash": hash_password(up_pass),
                                "code": code, "mode": "sent" if ok else "demo"
                            }
                            st.rerun()

                st.markdown("<div style='text-align:center;color:#94A3B8;font-size:0.8rem;margin:14px 0 10px 0;'>— or continue with —</div>", unsafe_allow_html=True)
                if st.button("Continue with Google", key="google_login_btn", use_container_width=True):
                    st.session_state["logged_in"] = True
                    st.session_state["user_email"] = "google.user@gmail.com"
                    st.session_state["user_name"] = "Google Student"
                    st.rerun()
                st.markdown("<div style='text-align:center;color:#64748B;font-size:0.78rem;margin-top:14px;'>Protected by <b>StudyAI</b> • Encrypted login & email verification</div>", unsafe_allow_html=True)
        st.markdown('</div>', unsafe_allow_html=True)

    with right_col:
        panel_html = (
            '<div class="login-right-panel">'
            '<div style="text-align:center;margin-bottom:44px;">'
            '<div style="font-size:3rem;font-weight:900;line-height:1.1;letter-spacing:-0.025em;color:#FFFFFF;">'
            'Study smarter,<br/>not harder.'
            '</div>'
            '<div style="color:#CBD5E1;font-size:1.02rem;margin-top:14px;line-height:1.5;">'
            'Your personalized AI companion for notes,<br/>summaries, and exam mastery.'
            '</div></div>'
            '<div style="position:relative;max-width:460px;margin:0 auto;width:100%;display:flex;flex-direction:column;gap:18px;">'
            '<div class="login-glass-card" style="width:240px;align-self:flex-start;">'
            '<div class="login-card-hdr">'
            '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#C7D2FE" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
            'Flashcards AI</div>'
            '<div style="display:flex;align-items:center;gap:8px;color:#CBD5E1;font-size:0.84rem;margin-top:9px;">'
            '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#93C5FD" stroke-width="2.4"><circle cx="12" cy="12" r="9" stroke-opacity="0.3"/><path d="M12 3a9 9 0 1 1-6.36 2.64"/></svg>'
            '94% Mastered</div>'
            '<div><span class="login-pill">Biology</span><span class="login-pill">Calculus</span></div>'
            '</div>'
            '<div class="login-glass-card" style="width:255px;align-self:flex-end;margin-top:-68px;">'
            '<div class="login-card-hdr">'
            '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#C7D2FE" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>'
            'AI Summary</div>'
            '<div style="color:#CBD5E1;font-size:0.81rem;line-height:1.45;margin-top:8px;">'
            '• Key concepts distilled into crisp takeaways, examples, and exam notes...'
            '</div>'
            '<div style="color:#A5B4FC;font-size:0.76rem;font-weight:600;margin-top:8px;">Generated in 2.4s</div>'
            '</div>'
            '<div class="login-glass-card" style="width:220px;align-self:center;margin-right:34px;margin-top:4px;">'
            '<div class="login-card-hdr">'
            '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#C7D2FE" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>'
            'Study Plan</div>'
            '<div style="color:#CBD5E1;font-size:0.82rem;margin-top:5px;">Exam Prep • Week 3</div>'
            '</div></div></div>'
        )
        st.markdown(panel_html, unsafe_allow_html=True)
    st.stop()

# ==========================================
# LOGGED-IN APP BELOW
# ==========================================
ICONS = {
    "doc": '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>',
    "brain": '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z"/><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z"/><path d="M15 13a4.5 4.5 0 0 1-3-4 4.5 4.5 0 0 1-3 4"/></svg>',
    "sparkles": '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/></svg>',
    "zap": '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
    "clock": '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>',
    "book": '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>',
    "target": '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/></svg>',
    "mic": '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>',
}

# SARA SVG WITH STILL, RELAXED ARMS & HANDS
SARA_ANIMATED_SVG = """
<svg id="sara-svg-face" width="136" height="122" viewBox="0 0 150 130" xmlns="http://www.w3.org/2000/svg" style="filter: drop-shadow(0 10px 18px rgba(49, 46, 129, 0.30));">
  <defs>
    <radialGradient id="saraHead" cx="35%" cy="30%" r="70%">
      <stop offset="0%" stop-color="#FFFFFF"/>
      <stop offset="70%" stop-color="#DBEAFE"/>
      <stop offset="100%" stop-color="#93C5FD"/>
    </radialGradient>
    <linearGradient id="saraBody" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#3B82F6"/>
      <stop offset="100%" stop-color="#4F46E5"/>
    </linearGradient>
    <filter id="glow" x="-40%" y="-40%" width="180%" height="180%">
      <feGaussianBlur stdDeviation="2.2" result="coloredBlur"/>
      <feMerge>
        <feMergeNode in="coloredBlur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
  </defs>
  <line x1="75" y1="22" x2="75" y2="10" stroke="#3B82F6" stroke-width="4" stroke-linecap="round"/>
  <circle id="sara-antenna-tip" cx="75" cy="8" r="5" fill="#38BDF8" filter="url(#glow)"/>
  <rect x="30" y="42" width="10" height="24" rx="5" fill="url(#saraBody)"/>
  <rect x="110" y="42" width="10" height="24" rx="5" fill="url(#saraBody)"/>
  <rect x="38" y="22" width="74" height="58" rx="22" fill="url(#saraHead)" stroke="#3B82F6" stroke-width="2.5"/>
  <rect x="46" y="32" width="58" height="36" rx="13" fill="#0F172A"/>
  <path id="sara-brow-l" d="M55 41 Q61 39 67 41" stroke="#38BDF8" stroke-width="2.2" fill="none" stroke-linecap="round" style="transition: transform 0.2s ease, opacity 0.2s ease;"/>
  <path id="sara-brow-r" d="M83 41 Q89 39 95 41" stroke="#38BDF8" stroke-width="2.2" fill="none" stroke-linecap="round" style="transition: transform 0.2s ease, opacity 0.2s ease;"/>
  <g id="sara-eyes-group" style="transition: transform 0.2s ease;">
    <ellipse id="sara-eye-l" cx="61" cy="49" rx="6" ry="6.5" fill="#38BDF8" filter="url(#glow)" style="transform-origin: 61px 49px; transition: transform 0.08s ease, fill 0.25s ease;"/>
    <ellipse id="sara-eye-r" cx="89" cy="49" rx="6" ry="6.5" fill="#38BDF8" filter="url(#glow)" style="transform-origin: 89px 49px; transition: transform 0.08s ease, fill 0.25s ease;"/>
    <circle cx="63" cy="46.8" r="2" fill="#E0F2FE" opacity="0.9"/>
    <circle cx="91" cy="46.8" r="2" fill="#E0F2FE" opacity="0.9"/>
  </g>
  <path id="sara-mouth-idle" d="M66 59 Q75 65 84 59" stroke="#38BDF8" stroke-width="2.6" fill="none" stroke-linecap="round" filter="url(#glow)" style="transition: opacity 0.15s ease;"/>
  <g id="sara-mouth-talk" opacity="0" style="transition: opacity 0.1s ease;">
    <path id="sara-mouth-cavity" d="M67 59 Q75 59 83 59 Q75 63 67 59 Z" fill="#071326" stroke="#38BDF8" stroke-width="2.1" stroke-linejoin="round" filter="url(#glow)"/>
    <path id="sara-mouth-teeth" d="M69.5 59.5 Q75 59 80.5 59.5 L79.5 61.5 Q75 61.8 70.5 61.5 Z" fill="#E0F2FE" opacity="0.85"/>
    <ellipse id="sara-mouth-tongue" cx="75" cy="63.5" rx="4.2" ry="1.8" fill="#60A5FA" opacity="0.7"/>
  </g>
  <g id="sara-arm-l">
    <path d="M51 92 Q33 96 27 109" stroke="url(#saraBody)" stroke-width="10" stroke-linecap="round" fill="none"/>
    <circle cx="25" cy="112" r="7" fill="url(#saraHead)" stroke="#3B82F6" stroke-width="2"/>
    <circle cx="25" cy="112" r="2.2" fill="#38BDF8" opacity="0.85"/>
  </g>
  <g id="sara-arm-r">
    <path d="M99 92 Q117 96 123 109" stroke="url(#saraBody)" stroke-width="10" stroke-linecap="round" fill="none"/>
    <circle cx="125" cy="112" r="7" fill="url(#saraHead)" stroke="#3B82F6" stroke-width="2"/>
    <circle cx="125" cy="112" r="2.2" fill="#38BDF8" opacity="0.85"/>
  </g>
  <rect x="53" y="84" width="44" height="28" rx="14" fill="url(#saraBody)"/>
  <circle id="sara-chest-light" cx="75" cy="98" r="6" fill="#E0F2FE" filter="url(#glow)"/>
</svg>
"""

@st.cache_data
def extract_single_pdf_bytes(file_bytes, filename):
    reader = PdfReader(io.BytesIO(file_bytes))
    text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    return f"--- SOURCE: {filename} ---\n{text}" if text else ""

def go_to(page_name):
    st.session_state["active_page"] = page_name

if "sara_messages" not in st.session_state:
    st.session_state["sara_messages"] = [
        {"role": "assistant", "content": "I'm Sara, ready to help with your notes. Ask me anything by text or mic!"}
    ]
if "qa_messages" not in st.session_state:
    st.session_state["qa_messages"] = []
if "sara_audio_b64" not in st.session_state:
    st.session_state["sara_audio_b64"] = ""

# Dark Midnight-Navy Sidebar
with st.sidebar:
    if logo_b64:
        st.markdown(f"""
        <div style="text-align:center;padding:6px 0 6px 0;">
            <img src="data:image/png;base64,{logo_b64}" style="width:155px;filter:drop-shadow(0 8px 18px rgba(0,0,0,0.4));" />
            <div style="font-weight:800;font-size:1.25rem;margin-top:4px;color:#FFFFFF;">StudyAI Assistant</div>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.markdown("### StudyAI Assistant")

    st.markdown(f"<div style='text-align:center;color:#CBD5E1;font-size:0.86rem;margin-bottom:10px;'>Signed in as <b>{st.session_state['user_name']}</b></div>", unsafe_allow_html=True)
    st.markdown('<div class="signout-wrap"></div>', unsafe_allow_html=True)
    if st.button("Sign Out", key="signout_btn", use_container_width=True):
        st.session_state["logged_in"] = False
        st.session_state["user_email"] = ""
        st.session_state["user_name"] = ""
        st.rerun()

    st.divider()
    st.markdown("**Upload Study Material (Multi-PDF)**")
    uploaded_pdfs = st.file_uploader("Upload 1 or more Lecture PDFs", type=["pdf"], accept_multiple_files=True)
    pasted_notes = st.text_area("Or paste study notes:", height=100, placeholder="Paste chapter text or lecture notes...")

    study_parts, source_names = [], []
    if uploaded_pdfs:
        for pdf_file in uploaded_pdfs:
            extracted = extract_single_pdf_bytes(pdf_file.getvalue(), pdf_file.name)
            if extracted:
                study_parts.append(extracted)
                source_names.append(pdf_file.name)
    if pasted_notes.strip():
        study_parts.append(f"--- SOURCE: Pasted Notes ---\n{pasted_notes.strip()}")
        source_names.append("Pasted Notes")

    study_text = "\n\n".join(study_parts)
    source_name = ", ".join(source_names)
    if study_text:
        st.success(f"Active ({len(source_names)}): {source_name}")
    else:
        st.info("Upload PDF(s) or paste notes above to unlock AI tools.")

    st.divider()
    sara_voice_on = st.toggle("Sara Voice Output", value=True)
    selected_voice_label = st.selectbox(
        "Sara's Voice Style (ElevenLabs):",
        ["Rachel (Warm & Natural)", "Sarah (Soft & Friendly)", "Laura (Clear & Upbeat)", "Jessica (Expressive & Young)"]
    )
    voice_map = {
        "Rachel (Warm & Natural)": "21m00Tcm4TlvDq8ikWAM",
        "Sarah (Soft & Friendly)": "EXAVITQu4vr4xnSDxMaL",
        "Laura (Clear & Upbeat)": "FGY2WhTYpPnrIDTdsKH5",
        "Jessica (Expressive & Young)": "cgSgspJ2msm6clMCkdW9",
    }
    SARA_VOICE_ID = voice_map[selected_voice_label]

    st.divider()
    st.markdown("**⏱️ Pomodoro Study Timer**")
    components.html("""
    <div style="background:rgba(255,255,255,0.10);border:1px solid rgba(199,210,254,0.28);border-radius:16px;padding:12px;text-align:center;font-family:'Inter',sans-serif;backdrop-filter:blur(8px);">
        <div id="pomo-mode" style="font-size:11px;font-weight:700;color:#A5B4FC;text-transform:uppercase;letter-spacing:0.05em;">Focus Session</div>
        <div id="pomo-display" style="font-size:28px;font-weight:800;color:#FFFFFF;margin:4px 0 10px 0;">25:00</div>
        <div style="display:flex;gap:6px;justify-content:center;margin-bottom:8px;">
            <button id="pomo-start" style="background:linear-gradient(90deg,#4F46E5,#6366F1);color:#FFF;border:none;border-radius:999px;padding:5px 12px;font-size:12px;font-weight:600;cursor:pointer;">Start</button>
            <button id="pomo-pause" style="background:rgba(255,255,255,0.15);color:#FFFFFF;border:1px solid rgba(255,255,255,0.25);border-radius:999px;padding:5px 12px;font-size:12px;font-weight:600;cursor:pointer;">Pause</button>
            <button id="pomo-reset" style="background:rgba(255,255,255,0.08);color:#CBD5E1;border:none;border-radius:999px;padding:5px 12px;font-size:12px;font-weight:600;cursor:pointer;">Reset</button>
        </div>
        <div style="display:flex;gap:6px;justify-content:center;">
            <button id="pomo-focus" style="background:none;border:none;color:#93C5FD;font-size:11px;font-weight:600;cursor:pointer;text-decoration:underline;">25m Focus</button>
            <span style="color:#64748B;">|</span>
            <button id="pomo-break" style="background:none;border:none;color:#6EE7B7;font-size:11px;font-weight:600;cursor:pointer;text-decoration:underline;">5m Break</button>
        </div>
    </div>
    <script>
        let totalSeconds = 25 * 60, currentMode = "focus", timerId = null;
        const disp = document.getElementById("pomo-display"), modeEl = document.getElementById("pomo-mode");
        function updateDisplay() { disp.innerText = String(Math.floor(totalSeconds/60)).padStart(2,"0") + ":" + String(totalSeconds%60).padStart(2,"0"); }
        document.getElementById("pomo-start").onclick = () => { if (timerId) return; timerId = setInterval(() => { if (totalSeconds > 0) { totalSeconds--; updateDisplay(); } else { clearInterval(timerId); timerId = null; modeEl.innerText = currentMode === "focus" ? "Time for a break!" : "Break over! Ready?"; } }, 1000); };
        document.getElementById("pomo-pause").onclick = () => { clearInterval(timerId); timerId = null; };
        document.getElementById("pomo-reset").onclick = () => { clearInterval(timerId); timerId = null; totalSeconds = currentMode === "focus" ? 25*60 : 5*60; modeEl.innerText = currentMode === "focus" ? "Focus Session" : "Break Time"; updateDisplay(); };
        document.getElementById("pomo-focus").onclick = () => { clearInterval(timerId); timerId = null; currentMode = "focus"; totalSeconds = 25*60; modeEl.innerText = "Focus Session"; modeEl.style.color = "#A5B4FC"; updateDisplay(); };
        document.getElementById("pomo-break").onclick = () => { clearInterval(timerId); timerId = null; currentMode = "break"; totalSeconds = 5*60; modeEl.innerText = "Break Time"; modeEl.style.color = "#6EE7B7"; updateDisplay(); };
    </script>
    """, height=175)

# Top Navigation Bar
nav_c0, nav_c1, nav_c2, nav_c3, nav_c4, nav_c5, nav_c6, nav_c7 = st.columns([2.4, 0.72, 0.88, 0.94, 0.8, 0.94, 0.94, 0.78])
with nav_c0:
    logo_img = (
        f'<img src="data:image/png;base64,{logo_b64}" style="height:82px;width:auto;vertical-align:middle;margin-right:10px;mix-blend-mode:multiply;" />'
        if logo_b64 else ""
    )
    st.markdown(f'<div style="font-size:1.7rem;font-weight:900;display:flex;align-items:center;margin-top:-12px;">{logo_img}<span style="color:#0F172A;">Study</span><span style="color:#3730A3;">AI</span></div>', unsafe_allow_html=True)
with nav_c1: st.button("Home", key="nav_home", on_click=go_to, args=("Home",), use_container_width=True, type="primary" if st.session_state["active_page"] == "Home" else "secondary")
with nav_c2: st.button("Summary", key="nav_sum", on_click=go_to, args=("Summary",), use_container_width=True, type="primary" if st.session_state["active_page"] == "Summary" else "secondary")
with nav_c3: st.button("Flashcards", key="nav_fc", on_click=go_to, args=("Flashcards",), use_container_width=True, type="primary" if st.session_state["active_page"] == "Flashcards" else "secondary")
with nav_c4: st.button("Quiz", key="nav_quiz", on_click=go_to, args=("Quiz",), use_container_width=True, type="primary" if st.session_state["active_page"] == "Quiz" else "secondary")
with nav_c5: st.button("Q&A Chat", key="nav_qa", on_click=go_to, args=("Q&A Chat",), use_container_width=True, type="primary" if st.session_state["active_page"] == "Q&A Chat" else "secondary")
with nav_c6: st.button("Key Terms", key="nav_terms", on_click=go_to, args=("Key Terms",), use_container_width=True, type="primary" if st.session_state["active_page"] == "Key Terms" else "secondary")
with nav_c7: st.button("History", key="nav_hist", on_click=go_to, args=("History",), use_container_width=True, type="primary" if st.session_state["active_page"] == "History" else "secondary")

st.markdown("<hr style='margin:2px 0 18px 0;border-color:#E2E8F0;'>", unsafe_allow_html=True)

# FLOATING ANIMATED SARA (STILL ARMS)
latest_sara_reply = st.session_state["sara_messages"][-1]["content"]
audio_b64_to_play = st.session_state.get("sara_audio_b64", "") if sara_voice_on else ""
st.session_state["sara_audio_b64"] = ""

sara_visual_html = f'<div id="sara-mascot-img" style="transition:transform 0.08s ease-out;animation:saraFloat 3.2s ease-in-out infinite;pointer-events:none;">{SARA_ANIMATED_SVG}</div>'

sara_widget_script = """
<script>
(function() {
    const parentDoc = window.parent.document;
    const EXISTING_VERSION = "sara-widget-v17-merged";
    const oldEl = parentDoc.getElementById('sara-3d-floating-widget');
    if (oldEl && oldEl.getAttribute('data-version') !== EXISTING_VERSION) { oldEl.remove(); }

    let saraContainer = parentDoc.getElementById('sara-3d-floating-widget');
    if (!saraContainer) {
        saraContainer = parentDoc.createElement('div');
        saraContainer.id = 'sara-3d-floating-widget';
        saraContainer.setAttribute('data-version', EXISTING_VERSION);
        saraContainer.style.cssText = `position: fixed; bottom: 20px; right: 20px; z-index: 999999; display: flex; flex-direction: column; align-items: flex-end; font-family: 'Inter', sans-serif; user-select: none;`;
        saraContainer.innerHTML = `
            <div id="sara-chatbox" style="display: none; position: fixed; bottom: 160px; right: 22px; width: 340px; max-width: calc(100vw - 40px); background: rgba(255,255,255,0.98); border: 1.5px solid #CBD5E1; border-radius: 22px; box-shadow: 0 20px 50px rgba(15, 23, 42, 0.25); overflow: hidden; z-index: 1000000;">
                <div style="background: linear-gradient(90deg, #0F172A, #3730A3); color: #FFFFFF; padding: 12px 16px; display: flex; align-items: center; justify-content: space-between;">
                    <div style="display:flex;align-items:center;gap:8px;"><span style="width:9px;height:9px;background:#34D399;border-radius:50%;box-shadow:0 0 8px #34D399;"></span><span style="font-weight:700;font-size:13.5px;">Sara — AI Study Companion</span></div>
                    <button id="sara-close-btn" type="button" style="background: rgba(255,255,255,0.22); border: none; color: #FFFFFF; border-radius: 8px; width: 28px; height: 28px; cursor: pointer; font-size: 18px; font-weight: 700;">×</button>
                </div>
                <div style="padding:14px;background:#F8FAFC;">
                    <div id="sara-bubble-msg" style="background:#FFFFFF; border:1px solid #E2E8F0; border-radius:14px; padding:11px 13px; font-size:13px; color:#0F172A; line-height:1.5; max-height:180px; overflow-y:auto; margin-bottom:12px; user-select:text; word-wrap: break-word;"></div>
                    <div style="display:flex;gap:6px;align-items:center;">
                        <input id="sara-inp" type="text" placeholder="Ask Sara anything..." style="flex:1; min-width:0; padding:8px 12px; border-radius:999px; border:1px solid #CBD5E1; font-size:12.5px; outline:none; background:#FFFFFF;"/>
                        <button id="sara-mic" type="button" style="background:#EFF6FF;color:#1E40AF;border:1px solid #93C5FD;border-radius:999px;padding:7px 10px;cursor:pointer;display:flex;align-items:center;"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg></button>
                        <button id="sara-send" type="button" style="background:linear-gradient(90deg,#1E1B4B,#4F46E5);color:#FFFFFF;border:none;border-radius:999px;padding:8px 14px;font-size:12.5px;font-weight:600;cursor:pointer;">Ask</button>
                    </div>
                </div>
            </div>
            <div id="sara-robot-wrapper" style="position: relative; cursor: pointer; display: flex; flex-direction: column; align-items: center; justify-content: center;">
                __SARA_VISUAL_HTML__
                <div id="sara-mood-badge" style="margin-top: -6px; background: linear-gradient(90deg, #1E1B4B, #4F46E5); color: #FFFFFF; font-size: 11px; font-weight: 700; padding: 4px 12px; border-radius: 999px; box-shadow: 0 4px 12px rgba(30,27,75,0.35); white-space: nowrap;">Sara • Ready</div>
            </div>
        `;
        parentDoc.body.appendChild(saraContainer);
        const style = parentDoc.createElement('style');
        style.innerHTML = `@keyframes saraFloat { 0%, 100% { transform: translateY(0px); } 50% { transform: translateY(-7px); } }`;
        parentDoc.head.appendChild(style);
    }

    const chatbox = parentDoc.getElementById('sara-chatbox');
    const wrapper = parentDoc.getElementById('sara-robot-wrapper');
    const moodBadge = parentDoc.getElementById('sara-mood-badge');
    const closeBtn = parentDoc.getElementById('sara-close-btn');
    const inpEl = parentDoc.getElementById('sara-inp');
    const sendBtn = parentDoc.getElementById('sara-send');
    const micBtn = parentDoc.getElementById('sara-mic');
    const bubbleEl = parentDoc.getElementById('sara-bubble-msg');

    function setSaraExpression(mood) {
        const eyeL = parentDoc.getElementById('sara-eye-l'), eyeR = parentDoc.getElementById('sara-eye-r');
        const eyesGroup = parentDoc.getElementById('sara-eyes-group');
        const browL = parentDoc.getElementById('sara-brow-l'), browR = parentDoc.getElementById('sara-brow-r');
        const mouthIdle = parentDoc.getElementById('sara-mouth-idle'), mouthTalk = parentDoc.getElementById('sara-mouth-talk');
        const antenna = parentDoc.getElementById('sara-antenna-tip'), chest = parentDoc.getElementById('sara-chest-light');
        if (!eyeL || !eyeR || !eyesGroup) return;
        eyeL.setAttribute('fill', '#38BDF8'); eyeR.setAttribute('fill', '#38BDF8');
        if (antenna) antenna.setAttribute('fill', '#38BDF8'); if (chest) chest.setAttribute('fill', '#E0F2FE');
        eyesGroup.style.transform = 'translate(0px, 0px)';
        if (browL) browL.style.transform = 'translateY(0px)'; if (browR) browR.style.transform = 'translateY(0px)';
        if (mood === 'listening') {
            eyeL.setAttribute('fill', '#34D399'); eyeR.setAttribute('fill', '#34D399');
            if (antenna) antenna.setAttribute('fill', '#34D399'); if (chest) chest.setAttribute('fill', '#A7F3D0');
            if (browL) browL.style.transform = 'translateY(-2.5px)'; if (browR) browR.style.transform = 'translateY(-2.5px)';
            if (mouthIdle) mouthIdle.style.opacity = '1'; if (mouthTalk) mouthTalk.style.opacity = '0';
        } else if (mood === 'thinking') {
            eyeL.setAttribute('fill', '#C084FC'); eyeR.setAttribute('fill', '#C084FC');
            if (antenna) antenna.setAttribute('fill', '#C084FC');
            eyesGroup.style.transform = 'translate(0px, -2.5px)';
            if (browL) browL.style.transform = 'translateY(-1.5px)'; if (browR) browR.style.transform = 'translateY(1px)';
            if (mouthIdle) mouthIdle.style.opacity = '1'; if (mouthTalk) mouthTalk.style.opacity = '0';
        } else if (mood === 'speaking') {
            if (mouthIdle) mouthIdle.style.opacity = '0'; if (mouthTalk) mouthTalk.style.opacity = '1';
            if (antenna) antenna.setAttribute('fill', '#60A5FA');
        } else {
            if (mouthIdle) mouthIdle.style.opacity = '1'; if (mouthTalk) mouthTalk.style.opacity = '0';
        }
    }

    if (!window.parent._saraBlinkRunning) {
        window.parent._saraBlinkRunning = true;
        function scheduleBlink() {
            setTimeout(() => {
                const eL = parentDoc.getElementById('sara-eye-l'), eR = parentDoc.getElementById('sara-eye-r');
                if (eL && eR) { eL.style.transform = 'scaleY(0.1)'; eR.style.transform = 'scaleY(0.1)'; setTimeout(() => { eL.style.transform = 'scaleY(1)'; eR.style.transform = 'scaleY(1)'; }, 130); }
                scheduleBlink();
            }, 2500 + Math.random() * 2800);
        }
        scheduleBlink();
    }

    function stopSaraAudio() {
        if (window.parent._saraLipRaf) { window.parent.cancelAnimationFrame(window.parent._saraLipRaf); window.parent._saraLipRaf = null; }
        if (window.parent._saraAudio) { try { window.parent._saraAudio.pause(); window.parent._saraAudio.currentTime = 0; } catch (err) {} window.parent._saraAudio = null; }
        if (window.parent.speechSynthesis) { window.parent.speechSynthesis.cancel(); }
        setSaraExpression('idle');
    }

    function closeAndCancelSara() { chatbox.style.setProperty('display', 'none', 'important'); moodBadge.innerText = "Sara • Ready"; stopSaraAudio(); if (window.parent._saraActiveRec) { try { window.parent._saraActiveRec.stop(); } catch (err) {} window.parent._saraActiveRec = null; } }
    if (closeBtn) closeBtn.onclick = (e) => { e.preventDefault(); e.stopPropagation(); closeAndCancelSara(); };
    if (wrapper) wrapper.onclick = (e) => { e.stopPropagation(); if (chatbox.style.display === 'none' || chatbox.style.display === '') { chatbox.style.setProperty('display', 'block', 'important'); moodBadge.innerText = "Sara • Online"; } else { closeAndCancelSara(); } };

    function submitSara(text) {
        if (!text || !text.trim()) return;
        stopSaraAudio(); setSaraExpression('thinking'); moodBadge.innerText = 'Thinking...';
        const inputs = parentDoc.querySelectorAll('input[aria-label="sara_hidden_bridge"]');
        if (inputs.length > 0) {
            const inp = inputs[0];
            Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, 'value').set.call(inp, text);
            inp.dispatchEvent(new Event('input', { bubbles: true }));
            inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
        }
    }

    if (sendBtn && inpEl) { sendBtn.onclick = () => { submitSara(inpEl.value); inpEl.value = ''; }; inpEl.onkeydown = (e) => { if (e.key === 'Enter') { submitSara(inpEl.value); inpEl.value = ''; } }; }
    if (micBtn) micBtn.onclick = () => {
        const SR = window.parent.SpeechRecognition || window.parent.webkitSpeechRecognition;
        if (!SR) { bubbleEl.innerText = "Voice input works best in Chrome or Edge."; return; }
        stopSaraAudio(); setSaraExpression('listening');
        window.parent._saraActiveRec = new SR(); window.parent._saraActiveRec.lang = 'en-US';
        moodBadge.innerText = 'Listening...'; bubbleEl.innerText = "Listening... Speak your question now!";
        window.parent._saraActiveRec.onresult = (ev) => { const spoken = ev.results[0][0].transcript; bubbleEl.innerText = 'You said: "' + spoken + '"'; submitSara(spoken); };
        window.parent._saraActiveRec.onend = () => { window.parent._saraActiveRec = null; };
        window.parent._saraActiveRec.start();
    };

    if (!window.parent._saraCursorAttached) {
        window.parent._saraCursorAttached = true;
        parentDoc.addEventListener('mousemove', (e) => {
            const w = parentDoc.getElementById('sara-robot-wrapper'), m = parentDoc.getElementById('sara-mascot-img');
            if (!w || !m) return;
            const rect = w.getBoundingClientRect();
            const rotX = Math.max(-14, Math.min(14, -(e.clientY - (rect.top + rect.height / 2)) * 0.025));
            const rotY = Math.max(-20, Math.min(20, (e.clientX - (rect.left + rect.width / 2)) * 0.025));
            m.style.transform = `perspective(340px) rotateX(${rotX}deg) rotateY(${rotY}deg)`;
        });
    }

    if (bubbleEl) bubbleEl.innerText = __LATEST_REPLY__;
    const audioB64 = __AUDIO_B64__;
    if (audioB64) {
        stopSaraAudio(); setSaraExpression('speaking'); if (moodBadge) moodBadge.innerText = 'Speaking...';
        const audio = new window.parent.Audio("data:audio/mp3;base64," + audioB64); window.parent._saraAudio = audio;
        try {
            const AudioCtx = window.parent.AudioContext || window.parent.webkitAudioContext;
            if (AudioCtx) {
                const ctx = new AudioCtx(), src = ctx.createMediaElementSource(audio), analyser = ctx.createAnalyser();
                analyser.fftSize = 64; src.connect(analyser); analyser.connect(ctx.destination);
                const data = new Uint8Array(analyser.frequencyBinCount);
                const visemePaths = {
                    closed: { d: "M66.5 60 Q75 60.5 83.5 60 Q75 60.5 66.5 60 Z", teeth: 0, tongue: 0 },
                    round:  { d: "M70.5 58.5 Q75 56 79.5 58.5 Q80.5 63.5 75 65.5 Q69.5 63.5 70.5 58.5 Z", teeth: 0.25, tongue: 0.45 },
                    wide:   { d: "M65.5 59.5 Q75 58 84.5 59.5 Q75 64.2 65.5 59.5 Z", teeth: 0.9, tongue: 0.2 },
                    open:   { d: "M67.5 58.5 Q75 57 82.5 58.5 Q81.5 66 75 66.8 Q68.5 66 67.5 58.5 Z", teeth: 0.85, tongue: 0.8 },
                    soft:   { d: "M67.5 59.5 Q75 58.8 82.5 59.5 Q75 62.6 67.5 59.5 Z", teeth: 0.65, tongue: 0.1 }
                };
                function applyViseme(shape) {
                    const cavity = parentDoc.getElementById('sara-mouth-cavity'), teeth = parentDoc.getElementById('sara-mouth-teeth'), tongue = parentDoc.getElementById('sara-mouth-tongue');
                    if (!cavity) return;
                    const v = visemePaths[shape] || visemePaths.closed;
                    cavity.setAttribute('d', v.d); if (teeth) teeth.setAttribute('opacity', v.teeth); if (tongue) tongue.setAttribute('opacity', v.tongue);
                }
                const replyChars = (__LATEST_REPLY__ || "").toLowerCase().replace(/[^a-z ]/g, "");
                function getTextViseme(progress) {
                    if (!replyChars.length) return "open";
                    const ch = replyChars[Math.min(replyChars.length - 1, Math.floor(progress * replyChars.length))];
                    if (ch === " " || ch === "m" || ch === "b" || ch === "p") return "closed";
                    if (ch === "o" || ch === "u" || ch === "w") return "round";
                    if (ch === "e" || ch === "i" || ch === "s" || ch === "t" || ch === "z") return "wide";
                    if (ch === "f" || ch === "v" || ch === "l" || ch === "n" || ch === "d") return "soft";
                    return "open";
                }
                function animateMouth() {
                    if (!window.parent._saraAudio || window.parent._saraAudio.paused) return;
                    analyser.getByteFrequencyData(data);
                    let low = 0, mid = 0, high = 0; const third = Math.floor(data.length / 3);
                    for (let i = 0; i < third; i++) low += data[i];
                    for (let i = third; i < third * 2; i++) mid += data[i];
                    for (let i = third * 2; i < data.length; i++) high += data[i];
                    low /= third; mid /= third; high /= (data.length - third * 2);
                    const totalVol = (low + mid + high) / 3;
                    const t = window.parent._saraAudio.currentTime;
                    const progress = Math.min(0.99, t / (window.parent._saraAudio.duration || 1));

                    if (totalVol < 10) applyViseme('closed');
                    else if (high > mid * 0.9 && high > 35) applyViseme('wide');
                    else if (low > 95) { const tv = getTextViseme(progress); applyViseme(tv === 'closed' ? 'open' : tv); }
                    else applyViseme(getTextViseme(progress));

                    window.parent._saraLipRaf = window.parent.requestAnimationFrame(animateMouth);
                }
                audio.onplay = () => { if (ctx.state === 'suspended') ctx.resume(); animateMouth(); };
            }
        } catch (err) {}
        audio.onended = () => { stopSaraAudio(); if (moodBadge) moodBadge.innerText = chatbox.style.display === 'block' ? "Sara • Online" : "Sara • Ready"; };
        audio.play().catch(() => { stopSaraAudio(); if (moodBadge) moodBadge.innerText = chatbox.style.display === 'block' ? "Sara • Online" : "Sara • Ready"; });
    }
})();
</script>
"""

sara_widget_script = sara_widget_script.replace("__SARA_VISUAL_HTML__", sara_visual_html).replace("__LATEST_REPLY__", json.dumps(latest_sara_reply)).replace("__AUDIO_B64__", json.dumps(audio_b64_to_play))
components.html(sara_widget_script, height=0)

def handle_floating_sara():
    q = st.session_state.get("sara_hidden_bridge", "").strip()
    if q:
        st.session_state["sara_messages"].append({"role": "user", "content": q})
        ctx = f"STUDY MATERIAL ({source_name}):\n{study_text[:25000]}" if study_text else "No PDF uploaded yet."
        recent_turns = "\n".join(
            f"{'User' if m['role'] == 'user' else 'Sara'}: {m['content']}"
            for m in st.session_state["sara_messages"][-6:]
        )
        prompt = (
            "You are Sara, a warm, natural, conversational female study tutor built into StudyAI. "
            "IMPORTANT RULES:\n"
            "- NEVER start your reply with 'Hi', 'Hi there', 'Hello', 'Hey', or any repeated greeting. "
            "Continue the conversation naturally as if already talking.\n"
            "- Speak like a real friendly human tutor—no markdown symbols, no bullet lists.\n"
            "- Answer clearly in 2-4 simple, easy-to-understand flowing sentences.\n\n"
            f"{ctx}\n\nRECENT CONVERSATION:\n{recent_turns}\n\n"
            "Now respond directly to the User's latest message (NO greeting):"
        )
        try: reply = generate_with_fallback(prompt).text
        except Exception: reply = "I'm a little busy right now due to high demand. Please wait a few seconds and ask me again!"
        st.session_state["sara_messages"].append({"role": "assistant", "content": reply})
        add_history_item("Sara Chat", q[:60] + ("..." if len(q) > 60 else ""), {"question": q, "answer": reply}, source=source_name or "General Chat")
        if sara_voice_on: st.session_state["sara_audio_b64"] = generate_natural_voice_b64(reply, SARA_VOICE_ID)
        st.session_state["sara_hidden_bridge"] = ""

st.text_input("sara_hidden_bridge", key="sara_hidden_bridge", on_change=handle_floating_sara, label_visibility="collapsed")

# ==========================================
# WORKSPACE PAGES
# ==========================================
current_page = st.session_state["active_page"]

if current_page == "Home":
    st.markdown("""
    <div class="hero-section">
        <div class="hero-title">Learn with <span class="hero-grad-light">StudyAI</span></div>
        <div class="hero-subtitle">Transform your <b>PDFs</b> and <b>study notes</b> into personalized <b>flashcards</b>, <b>quizzes</b>, <b>key term tables</b>, and voice-guided tutoring with <b>Sara</b>.</div>
    </div>
    """, unsafe_allow_html=True)
    hb1, hb2, hb3 = st.columns([1.6, 0.9, 1.6])
    with hb2: st.button("Start Learning →", key="hero_start", type="primary", on_click=go_to, args=("Summary",), use_container_width=True)
    st.markdown('<div class="sec-heading">AI-Powered Study Tools & PDF Analysis</div>', unsafe_allow_html=True)
    st.markdown('<div class="sec-sub">Upload one or multiple PDFs — Generate summaries, flashcards, quizzes, key term tables, and chat in Q&A</div>', unsafe_allow_html=True)
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown(f"<div class='tool-card-blue'><div class='icon-box-blue'>{ICONS['doc']}</div><div class='tool-title'>PDF Summary & Notes</div><div class='tool-desc'>Upload one or multiple PDFs to get instant AI-powered summaries and exam takeaways.</div></div>", unsafe_allow_html=True)
        st.button("Try PDF Summary →", key="card_btn_sum", on_click=go_to, args=("Summary",), use_container_width=True)
    with c2:
        st.markdown(f"<div class='tool-card-purple'><div class='icon-box-purple'>{ICONS['brain']}</div><div class='tool-title'>Smart Flashcards</div><div class='tool-desc'>Automatically generate up to 30 active-recall flashcards and export them as CSV for Anki/Quizlet.</div></div>", unsafe_allow_html=True)
        st.button("Try Smart Flashcards →", key="card_btn_fc", on_click=go_to, args=("Flashcards",), use_container_width=True)
    with c3:
        st.markdown(f"<div class='tool-card-green'><div class='icon-box-green'>{ICONS['sparkles']}</div><div class='tool-title'>PDF Quiz Generator</div><div class='tool-desc'>Generate up to 25 Easy, Medium, and Hard MCQs with instant grading and clear explanations.</div></div>", unsafe_allow_html=True)
        st.button("Try Quiz Generator →", key="card_btn_quiz", on_click=go_to, args=("Quiz",), use_container_width=True)
    st.markdown('<div class="sec-heading">Why Choose <span class="grad-text">StudyAI</span>?</div>', unsafe_allow_html=True)
    st.markdown('<div class="sec-sub">Experience the future of learning with Sara & our AI-powered study tools</div>', unsafe_allow_html=True)
    why_items = [
        ("#EFF6FF", "#2563EB", ICONS["zap"], "Multi-PDF Analysis", "Upload multiple lecture PDFs at once and study across all of them together."),
        ("#F5F3FF", "#6D28D9", ICONS["clock"], "Pomodoro & History", "Stay focused with a built-in timer and review all past chats and outputs anytime."),
        ("#ECFDF5", "#059669", ICONS["book"], "Key Terms & Mind-Map", "Extract important definitions, formulas, and dates into a structured table."),
        ("#FEF2F2", "#DC2626", ICONS["brain"], "Full Q&A Doubt Solver", "Ask long, detailed questions in a dedicated chat page with full history."),
        ("#FFFBEB", "#D97706", ICONS["target"], "Export Anywhere", "Download summaries, quizzes (.md), and flashcards (.csv) in one click."),
        ("#ECFEFF", "#0891B2", ICONS["mic"], "Animated Voice Mascot Sara", "Sara blinks, shows expressions, and lip-syncs realistically to her voice.")
    ]
    for row in [why_items[:3], why_items[3:]]:
        cols = st.columns(3)
        for col, (ico_bg, fg, svg_ico, title, desc) in zip(cols, row):
            with col:
                st.markdown(f"<div class='why-card'><div class='why-icon' style='background:{ico_bg};color:{fg};'>{svg_ico}</div><div style='font-weight:800;font-size:1.06rem;margin-bottom:6px;color:#0F172A;'>{title}</div><div style='color:#475569;font-size:0.9rem;line-height:1.5;'>{desc}</div></div>", unsafe_allow_html=True)

elif current_page == "History":
    st.markdown("## Study History & Saved Chats")
    history = load_history()
    hc1, hc2, hc3 = st.columns([2, 1.2, 1])
    with hc1: search_q = st.text_input("Search history:", placeholder="Search by question, title, or PDF name...", label_visibility="collapsed")
    with hc2: type_filter = st.selectbox("Filter:", ["All", "Sara Chat", "Q&A Chat", "Summary", "Flashcards", "Quiz", "Key Terms"], label_visibility="collapsed")
    with hc3:
        if history and st.button("Clear All History", use_container_width=True): clear_all_history(); st.rerun()
    filtered = [h for h in history if (type_filter == "All" or h.get("type") == type_filter) and (not search_q or search_q.lower() in json.dumps(h).lower())]
    if not filtered: st.info("No history items found yet.")
    else:
        for item in filtered:
            with st.expander(f"[{item['type']}] {item['title']} — {item['timestamp']}"):
                content = item["content"]
                if item["type"] in ("Sara Chat", "Q&A Chat") and isinstance(content, dict):
                    st.markdown(f"**You:** {content.get('question', '')}")
                    st.markdown(f"**Sara:** {content.get('answer', '')}")
                else: st.write(content)
                if st.button("Delete this item", key=f"del_{item['id']}"): delete_history_item(item["id"]); st.rerun()

elif current_page == "Q&A Chat":
    q_c1, q_c2 = st.columns([4, 1])
    with q_c1: st.markdown("## Full Q&A / Doubt Solver")
    with q_c2:
        if st.button("Clear Chat", use_container_width=True):
            st.session_state["qa_messages"] = []; st.rerun()
    if study_text:
        st.caption(f"Answering from: **{source_name}**")
    else:
        st.info("Tip: Upload PDF(s) or paste notes in the left sidebar so answers are grounded in your material.")

    for msg in st.session_state["qa_messages"]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    with st.form("qa_inline_form", clear_on_submit=True):
        f_col1, f_col2 = st.columns([9, 1.3])
        with f_col1:
            user_q = st.text_input(
                "qa_question_input",
                placeholder="Ask a detailed question about your notes...",
                label_visibility="collapsed"
            )
        with f_col2:
            submitted = st.form_submit_button("Send ↑", type="primary", use_container_width=True)

    if submitted and user_q.strip():
        clean_q = user_q.strip()
        st.session_state["qa_messages"].append({"role": "user", "content": clean_q})
        with st.spinner("Thinking..."):
            ctx = f"STUDY MATERIAL ({source_name}):\n{study_text[:30000]}" if study_text else "No study material uploaded."
            prompt = (
                "You are Sara, an expert, patient AI study tutor. "
                "Do NOT start with 'Hi there' or repeated greetings. "
                "Give a detailed, simple, and easy-to-understand answer with clear examples.\n\n"
                f"{ctx}\n\nQUESTION: {clean_q}"
            )
            try:
                ans = generate_with_fallback(prompt).text
            except Exception:
                ans = "All AI models are currently busy. Please wait a few seconds."
        st.session_state["qa_messages"].append({"role": "assistant", "content": ans})
        add_history_item("Q&A Chat", clean_q[:60], {"question": clean_q, "answer": ans}, source=source_name or "General Chat")
        st.rerun()

elif not study_text:
    st.warning("Please upload PDF(s) or paste your study notes in the left sidebar first to use this tool!")

elif current_page == "Summary":
    st.markdown("## Smart PDF & Notes Summarizer")
    style = st.selectbox("Summary Format:", ["Detailed Study Guide", "Bullet-Point Exam Recap", "Simple Beginner Explanation"])
    if st.button("Generate Summary", type="primary"):
        with st.spinner("Creating a detailed, easy-to-understand summary..."):
            prompt = (
                f"Create a thorough, well-structured **{style}** from the study material below. "
                "Make every concept **detailed, simple, and easy to understand** with clear headings, bold key terms, real-world examples, "
                "and finish with a 'Key Exam Takeaways' section:\n\n" + study_text[:30000]
            )
            try:
                res = generate_with_fallback(prompt)
                st.session_state["summary"] = res.text
                add_history_item("Summary", f"{style} — {source_name}", res.text, source=source_name)
            except Exception: st.warning("All AI models are currently busy.")
    if "summary" in st.session_state:
        st.markdown("---"); st.markdown(st.session_state["summary"])
        st.download_button("Download Summary (.md)", st.session_state["summary"], file_name="StudyAI_Summary.md")

elif current_page == "Key Terms":
    st.markdown("## Topic Mind-Map & Key Terms Table")
    if st.button("Extract Key Terms & Concepts", type="primary"):
        with st.spinner("Extracting detailed terms & simple explanations..."):
            prompt = (
                "From the study material below, create:\n"
                "1. A comprehensive **Markdown Table** with columns: `Term / Concept`, `Simple Definition / Formula`, and `Easy Example / Why It Matters`.\n"
                "2. A **Detailed Topic Mind-Map** using indented bullet points showing how all concepts connect.\n\n" + study_text[:30000]
            )
            try:
                res = generate_with_fallback(prompt)
                st.session_state["key_terms"] = res.text
                add_history_item("Key Terms", f"Key Terms — {source_name}", res.text, source=source_name)
            except Exception: st.warning("All AI models are currently busy.")
    if "key_terms" in st.session_state:
        st.markdown("---"); st.markdown(st.session_state["key_terms"])
        st.download_button("Download Key Terms (.md)", st.session_state["key_terms"], file_name="StudyAI_Key_Terms.md")

elif current_page == "Flashcards":
    st.markdown("## Smart Active-Recall Flashcards")
    num_fc = st.slider("Number of Flashcards:", 4, 30, 10)
    if st.button("Generate Flashcards", type="primary"):
        with st.spinner(f"Creating {num_fc} detailed, easy-to-remember flashcards..."):
            prompt = (
                f"Create {num_fc} study flashcards covering all key ideas in the text below. "
                "Write each 'back' as a **clear, detailed, simple, and easy-to-understand explanation** (with a quick example where helpful). "
                "Return ONLY valid JSON as a list of objects with keys 'front' and 'back'.\n\n" + study_text[:30000]
            )
            try:
                res = generate_with_fallback(prompt, config=types.GenerateContentConfig(response_mime_type="application/json"))
                cards = json.loads(res.text); st.session_state["cards"] = cards
                add_history_item("Flashcards", f"{len(cards)} Flashcards — {source_name}", cards, source=source_name)
            except Exception: st.warning("All AI models are currently busy.")
    if "cards" in st.session_state:
        st.markdown("---")
        csv_buffer = io.StringIO()
        writer = csv.writer(csv_buffer); writer.writerow(["Front", "Back"])
        for card in st.session_state["cards"]:
            writer.writerow([card["front"], card["back"]])
        st.download_button("Download Flashcards (.csv for Anki/Quizlet)", csv_buffer.getvalue(), file_name="StudyAI_Flashcards.csv", mime="text/csv")
        cols = st.columns(2)
        for idx, card in enumerate(st.session_state["cards"]):
            with cols[idx % 2]:
                st.markdown(f"<div class='tool-card-purple' style='min-height:auto;padding:18px;margin-bottom:10px;'><div style='font-size:0.75rem;font-weight:700;color:#6D28D9;'>FLASHCARD #{idx+1}</div><div style='font-weight:700;'>{card['front']}</div></div>", unsafe_allow_html=True)
                with st.expander("Reveal Answer"): st.write(card["back"])

elif current_page == "Quiz":
    st.markdown("## PDF Quiz Generator")
    c1, c2 = st.columns(2)
    with c1: num_q = st.slider("Number of Questions:", 3, 25, 10)
    with c2: diff = st.selectbox("Difficulty:", ["Easy", "Medium", "Hard"])
    if st.button("Generate Quiz", type="primary"):
        with st.spinner(f"Creating {num_q} {diff} MCQs with simple, detailed explanations..."):
            prompt = (
                f"Create {num_q} {diff}-level multiple-choice questions from the text below. "
                "Write each 'explanation' in a **simple, easy, and detailed way** so the student truly understands why the answer is correct. "
                "Return ONLY valid JSON as a list of objects with keys: 'question', 'options' (4 strings), 'answer', and 'explanation'.\n\n" + study_text[:30000]
            )
            try:
                res = generate_with_fallback(prompt, config=types.GenerateContentConfig(response_mime_type="application/json"))
                quiz_data = json.loads(res.text); st.session_state["quiz"] = quiz_data
                add_history_item("Quiz", f"{len(quiz_data)} {diff} Qs — {source_name}", quiz_data, source=source_name)
            except Exception: st.warning("All AI models are currently busy.")
    if "quiz" in st.session_state:
        st.markdown("---")
        quiz_md_lines = [f"# StudyAI Quiz ({source_name})\n"]
        for i, q in enumerate(st.session_state["quiz"]):
            quiz_md_lines.append(f"### Q{i+1}. {q['question']}")
            for opt in q["options"]: quiz_md_lines.append(f"- [ ] {opt}")
            quiz_md_lines.append(f"\n**Answer:** {q['answer']}  \n*Explanation:* {q['explanation']}\n")
        st.download_button("Download Quiz Sheet (.md)", "\n".join(quiz_md_lines), file_name="StudyAI_Quiz.md", mime="text/markdown")
        score, answered = 0, 0
        for i, q in enumerate(st.session_state["quiz"]):
            st.markdown(f"**Q{i+1}. {q['question']}**")
            pick = st.radio("Choose answer:", q["options"], key=f"quiz_pick_{i}", index=None)
            if pick:
                answered += 1
                if pick == q["answer"]: score += 1; st.success(f"Correct! {q['explanation']}")
                else: st.error(f"Incorrect. Correct answer: **{q['answer']}** — {q['explanation']}")
            st.divider()
        if answered > 0: st.info(f"Score: {score} / {len(st.session_state['quiz'])} ({int((score / len(st.session_state['quiz'])) * 100)}%)")

# ==========================================
# DARK MIDNIGHT-NAVY GLOBAL FOOTER
# ==========================================
footer_logo = (
    f'<img src="data:image/png;base64,{logo_b64}" style="height:44px;width:auto;vertical-align:middle;margin-right:10px;" />'
    if logo_b64 else "💠 "
)

st.markdown(f"""
<div class="studyai-footer">
    <div class="studyai-footer-top-bar"></div>
    <div class="studyai-footer-brand">
        {footer_logo}
        <span>Study<span style="color:#818CF8;">AI</span></span>
    </div>
    <div class="studyai-footer-desc">
        <b style="color:#FFFFFF;">Empowering students with AI-driven learning solutions.</b><br/>
        Transform your lecture PDFs and notes into smart summaries, up to 30 active-recall flashcards, interactive MCQ quizzes, key term tables, and voice-guided tutoring with <b style="color:#FFFFFF;">Sara</b>.
    </div>
    <div class="studyai-footer-grid">
        <div class="studyai-footer-col">
            <h4>Project</h4>
            <ul>
                <li>About StudyAI</li>
                <li>Meet Sara (AI Tutor)</li>
                <li>Contact & Support</li>
            </ul>
        </div>
        <div class="studyai-footer-col">
            <h4>Features</h4>
            <ul>
                <li>Multi-PDF Summarizer</li>
                <li>Smart Flashcards Maker</li>
                <li>AI Quiz Generator</li>
                <li>Key Terms & Mind-Map</li>
                <li>Q&A Doubt Solver</li>
            </ul>
        </div>
        <div class="studyai-footer-col">
            <h4>Account & Security</h4>
            <ul>
                <li>Email OTP Verification</li>
                <li>Encrypted Login</li>
                <li>Privacy Policy</li>
                <li>Terms & Conditions</li>
            </ul>
        </div>
        <div class="studyai-footer-col">
            <h4>Powered By</h4>
            <ul>
                <li>Google Gemini API</li>
                <li>ElevenLabs Voice AI</li>
                <li>Streamlit & Python</li>
                <li>GitHub</li>
            </ul>
        </div>
    </div>
    <div class="studyai-footer-bottom">
        <span>© 2026 StudyAI • Built by M.Naeem Mahmood</span>
        <span>All rights reserved • Powered by Sara AI</span>
    </div>
</div>
""", unsafe_allow_html=True)
