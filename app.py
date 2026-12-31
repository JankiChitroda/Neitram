import io
import os
import json
import joblib
import random
import sqlite3
import smtplib
import numpy as np
import socket
import speech_recognition as sr
from datetime import datetime
from email.mime.text import MIMEText
from dotenv import load_dotenv
from pydub import AudioSegment
from deep_translator import GoogleTranslator
from flask import Flask, render_template, request, redirect, url_for, jsonify, session, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from google import genai
from google.genai import types
from gov_app import gov_bp

# --- FFMPEG CONFIGURATION ---
ffmpeg_path = "C:\\ffmpeg\\bin\\ffmpeg.exe"
ffprobe_path = "C:\\ffmpeg\\bin\\ffprobe.exe"

AudioSegment.converter = ffmpeg_path
AudioSegment.ffprobe = ffprobe_path

if os.path.exists(ffmpeg_path):
    print(f"DEBUG: FFmpeg successfully linked at: {ffmpeg_path}")
else:
    print("DEBUG: CRITICAL ERROR - FFmpeg file not found at the path!")

# --- ENV & APP CONFIGURATION ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, 'twilio.env'), override=True)

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'naitram-dev-secret-key')
app.register_blueprint(gov_bp)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
print(f"DEBUG: GEMINI_API_KEY loaded? {bool(GEMINI_API_KEY)}")
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

GOOGLE_CLIENT_ID = "YOUR_CLIENT_ID_HERE"
EMAIL_SENDER = 'aadityachitroda1203@gmail.com'
EMAIL_PASSWORD = 'jeme gwoo tpug inkp'
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

DB_PATH = os.path.join(BASE_DIR, 'database.db')

# --- DATABASE SETUP ---
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS complaints
            (id INTEGER PRIMARY KEY AUTOINCREMENT,
             ref_id TEXT UNIQUE,
             text TEXT,
             category TEXT,
             priority TEXT DEFAULT 'Medium',
             status TEXT DEFAULT 'Pending',
             created_at TEXT)''')

        # Safely add missing columns if database.db already existed
        cols = [row[1] for row in conn.execute("PRAGMA table_info(complaints)").fetchall()]
        if 'priority' not in cols:
            conn.execute("ALTER TABLE complaints ADD COLUMN priority TEXT DEFAULT 'Medium'")
        if 'ref_id' not in cols:
            conn.execute("ALTER TABLE complaints ADD COLUMN ref_id TEXT")
        if 'created_at' not in cols:
            conn.execute("ALTER TABLE complaints ADD COLUMN created_at TEXT")

        conn.execute('''CREATE TABLE IF NOT EXISTS users
            (id INTEGER PRIMARY KEY AUTOINCREMENT,
             email TEXT UNIQUE NOT NULL,
             password_hash TEXT NOT NULL,
             created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        conn.commit()

init_db()

def generate_unique_ref_id():
    year_short = datetime.now().strftime("%y")
    with get_db() as conn:
        while True:
            ref_id = f"IND-{year_short}-{random.randint(1000, 9999)}"
            exists = conn.execute("SELECT 1 FROM complaints WHERE ref_id = ?", (ref_id,)).fetchone()
            if not exists:
                return ref_id

# --- EMAIL OTP HELPER ---
def send_email_otp(receiver_email, otp):
    msg = MIMEText(f"Your नैत्रम् (Naitram) verification code is: {otp}")
    msg['Subject'] = 'Naitram Verification Code'
    msg['From'] = EMAIL_SENDER
    msg['To'] = receiver_email

    # Try 465 (SSL) first
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=15) as server:
            server.ehlo()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD.replace(" ", ""))
            server.sendmail(EMAIL_SENDER, receiver_email, msg.as_string())
        return True
    except Exception as e1:
        print(f"Email Error (465 SSL): {e1}")

    # Fallback to 587 (STARTTLS)
    try:
        with smtplib.SMTP('smtp.gmail.com', 587, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD.replace(" ", ""))
            server.sendmail(EMAIL_SENDER, receiver_email, msg.as_string())
        return True
    except Exception as e2:
        print(f"Email Error (587 TLS): {e2}")
        return False

# --- LOAD AI MODELS ---
print(f"DEBUG: Loading models from: {os.getcwd()}")
print(f"DEBUG: Does model.pkl exist here? {os.path.exists('model.pkl')}")

model = None
vectorizer = None
try:
    model = joblib.load('model.pkl')
    vectorizer = joblib.load('vectorizer.pkl')
    print("AI Models Loaded Successfully")
except FileNotFoundError:
    print("Error: model.pkl or vectorizer.pkl not found. Run train_model.py first.")

# --- NAVIGATION & AUTH ROUTES ---

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'GET':
        session.pop('generated_otp', None)
        session.pop('signup_email', None)
        session.pop('otp_verified', None)
        return render_template('signup.html', step='email', email='')

    action = request.form.get('action')
    email = (request.form.get('email') or session.get('signup_email') or '').strip().lower()

    # STEP 1: Send OTP to new email
    if action == 'send_otp':
        if not email:
            return render_template('signup.html', step='email', email='', error='Please enter a valid email.')

        with get_db() as conn:
            existing = conn.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()
        if existing:
            return render_template('signup.html', step='email', email=email, error='Email already registered. Please login.')

        otp = str(random.randint(100000, 999999))
        session['generated_otp'] = otp
        session['signup_email'] = email
        session['otp_verified'] = False

        if send_email_otp(email, otp):
            return render_template('signup.html', step='otp', email=email, success='OTP sent to your email.')
        else:
            return render_template('signup.html', step='email', email=email, error='Failed to send OTP email. Check SMTP settings.')

    # STEP 2: Verify exact OTP before allowing password entry
    elif action == 'verify_otp':
        if not session.get('generated_otp') or not session.get('signup_email'):
            return render_template('signup.html', step='email', email=email, error='Please request an OTP first.')

        entered_otp = request.form.get('otp', '').strip()
        if entered_otp == session.get('generated_otp'):
            session['otp_verified'] = True
            session.pop('generated_otp', None)
            return render_template('signup.html', step='password', email=session['signup_email'], success='OTP verified! Now set your password.')
        else:
            return render_template('signup.html', step='otp', email=session['signup_email'], error='Incorrect OTP. Please try again.')

    # STEP 3: Create Account only if OTP verified and passwords match
    elif action == 'register':
        if not session.get('otp_verified') or not session.get('signup_email'):
            return render_template('signup.html', step='email', email='', error='Please verify your email OTP first.')

        verified_email = session['signup_email']
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        if len(password) < 6:
            return render_template('signup.html', step='password', email=verified_email, error='Password must be at least 6 characters.')

        if password != confirm_password:
            return render_template('signup.html', step='password', email=verified_email, error='Passwords do not match.')

        try:
            with get_db() as conn:
                conn.execute(
                    'INSERT INTO users (email, password_hash) VALUES (?, ?)',
                    (verified_email, generate_password_hash(password))
                )
                conn.commit()
        except sqlite3.IntegrityError:
            return render_template('signup.html', step='email', email=verified_email, error='Email already exists. Please login.')

        session.pop('otp_verified', None)
        session.pop('signup_email', None)
        session['user_email'] = verified_email
        return redirect(url_for('dashboard'))

    return render_template('signup.html', step='email', email='')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        with get_db() as conn:
            user = conn.execute('SELECT email, password_hash FROM users WHERE email = ?', (email,)).fetchone()

        if user and check_password_hash(user['password_hash'], password):
            session['user_email'] = user['email']
            return redirect(url_for('dashboard'))
        else:
            return render_template('login.html', email=email, error='Invalid email or password.', google_client_id=GOOGLE_CLIENT_ID)

    return render_template('login.html', email='', google_client_id=GOOGLE_CLIENT_ID)


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


# --- CITIZEN DASHBOARD & COMPLAINT ROUTES ---

@app.route('/dashboard')
def dashboard():
    if 'user_email' not in session:
        return redirect(url_for('login'))
    return render_template('dashboard.html', user_email=session['user_email'])


@app.route('/complaint-text')
def complaint_text():
    return render_template('complaint_text.html')


@app.route('/process-text', methods=['POST'])
def process_text():
    user_input = (request.form.get('complaint_text') or '').strip()
    if not user_input:
        return redirect(url_for('complaint_text'))

    unique_id = generate_unique_ref_id()

    original_text = user_input
    translated_text = user_input
    category = None
    priority = "Medium"

    if gemini_client:
        prompt = f"""
Analyze this civic grievance text. It may be in English, Hindi, Gujarati, Hinglish, or any other language.
Return ONLY valid JSON with these exact keys:
{{
  "original": "the exact original complaint text as written",
  "transcript": "accurate English translation (if already in English, keep it clean and accurate)",
  "language": "detected language name",
  "category": "Water Supply, Roads & Infrastructure, Electricity, Sanitation, Public Safety, Healthcare, or General",
  "priority": "Emergency, High, Medium, or Low"
}}

Priority Rules:
- Emergency: immediate danger to human life, fire, sparking/live broken electric cables, gas leak, open manhole causing injury, flood, collapse.
- High: severe disruption affecting many people or safety risk without immediate fire/injury (e.g., broken road/large pothole on main road, major water pipeline burst, prolonged power outage > 24 hours, sewage overflow).
- Medium: essential service disruption or recurring inconvenience needing timely inspection (e.g., no water supply in a house/area, garbage not collected, irregular electricity).
- Low: minor or cosmetic civic issues (e.g., single streetlight flickering in a park, minor wall damage, faded road paint).

Complaint text: {user_input}
"""
        try:
            response = gemini_client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json"
                )
            )
            result = json.loads(response.text)
            print("GEMINI TEXT RESULT:", result)
            original_text = result.get("original", user_input)
            translated_text = result.get("transcript", user_input)
            category = result.get("category", "General")
            priority = str(result.get("priority", "Medium")).strip().title()
            if priority not in {"Emergency", "High", "Medium", "Low"}:
                priority = "Medium"
        except Exception as e:
            print(f"GEMINI TEXT ERROR: {e}")

    return redirect(url_for('complaint_summary',
                            text=translated_text,
                            original=original_text,
                            complaint_id=unique_id,
                            category=category,
                            priority=priority))


@app.route('/complaint-voice')
def complaint_voice():
    return render_template('complaint_voice.html')


@app.route('/process-voice', methods=['POST'])
def process_voice():
    if 'audio_data' not in request.files:
        return jsonify({"error": "No audio file received."}), 400

    audio_file = request.files['audio_data']
    raw_path = os.path.join(app.config['UPLOAD_FOLDER'], "raw_audio.webm")
    audio_file.save(raw_path)

    with open(raw_path, "rb") as f:
        audio_bytes = f.read()

    if not gemini_client:
        return jsonify({"error": "GEMINI_API_KEY is not configured in twilio.env."}), 500

    prompt = """
Listen to this civic grievance audio.
If there is no clear speech or only silence, return: {"error": "No clear speech detected."}

Otherwise, return ONLY valid JSON with these exact keys:
{
  "original": "exact transcript in the spoken language (Hindi/Gujarati/English/etc.)",
  "transcript": "accurate English translation",
  "language": "detected language name",
  "category": "Water Supply, Roads & Infrastructure, Electricity, Sanitation, Public Safety, Healthcare, or General",
  "priority": "Emergency, High, Medium, or Low"
}

Priority Rules (pick EXACTLY ONE word for the priority field):
- Emergency: immediate danger to human life, fire, sparking/live broken electric cables, gas leak, open manhole causing injury, flood, collapse.
- High: severe disruption affecting many people or safety risk without immediate fire/injury (e.g., broken road/large pothole on main road, major water pipeline burst, prolonged power outage > 24 hours, sewage overflow).
- Medium: essential service disruption or recurring inconvenience needing timely inspection (e.g., no water supply in a house/area, garbage not collected, irregular electricity).
- Low: minor or cosmetic civic issues (e.g., single streetlight flickering in a park, minor wall damage, faded road paint).
"""

    try:
        response = gemini_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type="audio/webm"),
                prompt
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json"
            )
        )
        result = json.loads(response.text)
        print("GEMINI RESULT:", result)

        if result.get("error"):
            return jsonify({"error": result["error"]}), 422

        priority = str(result.get("priority", "Medium")).strip().title()
        if priority not in {"Emergency", "High", "Medium", "Low"}:
            priority = "Medium"

        return jsonify({
            "transcript": result.get("transcript", ""),
            "original": result.get("original", ""),
            "language": result.get("language", "Detected"),
            "category": result.get("category", "General"),
            "priority": priority
        })

    except Exception as e:
        print(f"GEMINI VOICE ERROR: {e}")
        return jsonify({"error": "Could not process audio with AI. Please try again."}), 500


@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)


@app.route('/complaint-summary')
def complaint_summary():
    # Keep the ID passed from /process-text if present; otherwise generate a unique one
    generated_id = (request.args.get('complaint_id') or '').strip().lstrip('#').upper()
    if not generated_id:
        generated_id = generate_unique_ref_id()

    text = request.args.get('text', 'No text provided')
    original = request.args.get('original', 'Regional text captured-Hindi(IN)')
    category = request.args.get('category')
    priority = request.args.get('priority', 'Medium').strip().title()
    if priority not in {'Emergency', 'High', 'Medium', 'Low'}:
        priority = 'Medium'

    if not category:
        category = "General"
        if model and vectorizer and text and text != 'No text provided':
            text_vector = vectorizer.transform([text])
            category = model.predict(text_vector)[0]

    return render_template('complaint_summary.html',
                           transcription=text,
                           original=original,
                           complaint_id=generated_id,
                           category=category,
                           priority=priority)


@app.route('/submit-complaint', methods=['POST'])
def submit_complaint():
    user_text = (request.form.get('final_text') or '').strip()
    if not user_text:
        return "Error: No text provided", 400

    ref_id = (request.form.get('complaint_id') or '').strip().lstrip('#').upper()
    if not ref_id:
        ref_id = generate_unique_ref_id()

    category_prediction = (request.form.get('category') or '').strip()
    if not category_prediction:
        category_prediction = "General"
        if model and vectorizer:
            text_vector = vectorizer.transform([user_text])
            category_prediction = model.predict(text_vector)[0]

    priority = (request.form.get('priority') or 'Medium').strip().title()
    if priority not in {'Emergency', 'High', 'Medium', 'Low'}:
        priority = 'Medium'

    now_str = datetime.now().strftime("%b %d, %Y - %I:%M %p")

    with get_db() as conn:
        if conn.execute("SELECT 1 FROM complaints WHERE ref_id = ?", (ref_id,)).fetchone():
            ref_id = generate_unique_ref_id()

        conn.execute(
            "INSERT INTO complaints (ref_id, text, category, priority, status, created_at) VALUES (?, ?, ?, ?, 'Pending', ?)",
            (ref_id, user_text, category_prediction, priority, now_str)
        )
        conn.commit()

    print("--- NEW COMPLAINT SUBMITTED ---")
    print(f"Ref ID: #{ref_id}")
    print(f"Text: {user_text}")
    print(f"Department: {category_prediction} | Priority: {priority}")

    return redirect(url_for('success', category=category_prediction, priority=priority, complaint_id=ref_id))


# --- INFO & TRACKING ROUTES ---

@app.route('/success')
def success():
    category = request.args.get('category', 'General')
    priority = request.args.get('priority', 'Standard')
    complaint_id = request.args.get('complaint_id', '')
    return render_template('success.html', department=category, priority=priority, complaint_id=complaint_id)


@app.route('/track-complaint')
def track_complaint():
    raw_id = (request.args.get('complaint_id') or '').strip()
    clean_id = raw_id.lstrip('#').upper()

    if not clean_id:
        return render_template('track_complaint.html', complaint=None, query='', error=None)

    with get_db() as conn:
        complaint = conn.execute(
            "SELECT * FROM complaints WHERE UPPER(ref_id) = ?",
            (clean_id,)
        ).fetchone()

    if not complaint:
        return render_template(
            'track_complaint.html',
            complaint=None,
            query=clean_id,
            error=f'No complaint found with reference ID #{clean_id}. Please check and try again.'
        )

    return render_template('track_complaint.html', complaint=complaint, query=clean_id, error=None)


@app.route('/contact')
def contact():
    return render_template('contact.html')

@app.route('/services')
def services():
    return render_template('services.html')

@app.route('/feedback')
def feedback():
    return render_template('feedback_form.html')


# --- EXECUTION BLOCK ---
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)