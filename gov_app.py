import os
import random
import sqlite3
import smtplib
from email.mime.text import MIMEText
from flask import Blueprint, render_template, request, redirect, url_for, session
from werkzeug.security import generate_password_hash, check_password_hash

gov_bp = Blueprint('gov', __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
COMPLAINTS_DB_PATH = os.path.join(BASE_DIR, 'database.db')
GOV_DB_PATH = os.path.join(BASE_DIR, 'gov_database.db')

EMAIL_SENDER = 'aadityachitroda1203@gmail.com'
EMAIL_PASSWORD = 'jeme gwoo tpug inkp'


# --- DATABASE HELPERS ---
def get_complaints_db():
    conn = sqlite3.connect(COMPLAINTS_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_gov_db():
    conn = sqlite3.connect(GOV_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_gov_db():
    with get_gov_db() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS gov_users
            (id INTEGER PRIMARY KEY AUTOINCREMENT,
             department_name TEXT NOT NULL,
             email TEXT UNIQUE NOT NULL,
             category TEXT NOT NULL,
             password_hash TEXT NOT NULL,
             created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        conn.commit()


init_gov_db()


# --- EMAIL OTP HELPER ---
def send_gov_otp(receiver_email, otp):
    msg = MIMEText(f"Your नैत्रम् (Naitram) Government Portal verification code is: {otp}")
    msg['Subject'] = 'Naitram Gov Portal Verification Code'
    msg['From'] = EMAIL_SENDER
    msg['To'] = receiver_email

    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=15) as server:
            server.ehlo()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD.replace(" ", ""))
            server.sendmail(EMAIL_SENDER, receiver_email, msg.as_string())
        return True
    except Exception as e1:
        print(f"Gov Email Error (465 SSL): {e1}")

    try:
        with smtplib.SMTP('smtp.gmail.com', 587, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD.replace(" ", ""))
            server.sendmail(EMAIL_SENDER, receiver_email, msg.as_string())
        return True
    except Exception as e2:
        print(f"Gov Email Error (587 TLS): {e2}")
        return False


# --- GOV AUTH ROUTES ---

@gov_bp.route('/gov-signup', methods=['GET', 'POST'])
def gov_signup():
    if request.method == 'GET':
        session.pop('gov_generated_otp', None)
        session.pop('gov_signup_email', None)
        session.pop('gov_otp_verified', None)
        session.pop('gov_signup_dept', None)
        session.pop('gov_signup_category', None)
        return render_template('gov_signup.html', step='email', email='', department_name='', category='')

    action = request.form.get('action')
    email = (request.form.get('email') or session.get('gov_signup_email') or '').strip().lower()
    department_name = (request.form.get('department_name') or session.get('gov_signup_dept') or '').strip()
    category = (request.form.get('category') or session.get('gov_signup_category') or '').strip()

    # STEP 1: Send OTP
    if action == 'send_otp':
        if not email or not department_name or not category:
            return render_template('gov_signup.html', step='email', email=email,
                                   department_name=department_name, category=category,
                                   error='Please fill in Department Name, Official Email, and Category.')

        with get_gov_db() as conn:
            existing = conn.execute('SELECT id FROM gov_users WHERE email = ?', (email,)).fetchone()
        if existing:
            return render_template('gov_signup.html', step='email', email=email,
                                   department_name=department_name, category=category,
                                   error='This official email is already registered. Please login.')

        otp = str(random.randint(100000, 999999))
        session['gov_generated_otp'] = otp
        session['gov_signup_email'] = email
        session['gov_signup_dept'] = department_name
        session['gov_signup_category'] = category
        session['gov_otp_verified'] = False

        if send_gov_otp(email, otp):
            return render_template('gov_signup.html', step='otp', email=email,
                                   department_name=department_name, category=category,
                                   success='OTP sent to your official email.')
        else:
            return render_template('gov_signup.html', step='email', email=email,
                                   department_name=department_name, category=category,
                                   error='Failed to send OTP email. Check SMTP settings.')

    # STEP 2: Verify OTP
    elif action == 'verify_otp':
        if not session.get('gov_generated_otp') or not session.get('gov_signup_email'):
            return render_template('gov_signup.html', step='email', email=email,
                                   department_name=department_name, category=category,
                                   error='Please request an OTP first.')

        entered_otp = request.form.get('otp', '').strip()
        if entered_otp == session.get('gov_generated_otp'):
            session['gov_otp_verified'] = True
            session.pop('gov_generated_otp', None)
            return render_template('gov_signup.html', step='password',
                                   email=session['gov_signup_email'],
                                   department_name=session['gov_signup_dept'],
                                   category=session['gov_signup_category'],
                                   success='OTP verified! Now set your password.')
        else:
            return render_template('gov_signup.html', step='otp',
                                   email=session['gov_signup_email'],
                                   department_name=session['gov_signup_dept'],
                                   category=session['gov_signup_category'],
                                   error='Incorrect OTP. Please try again.')

    # STEP 3: Save Department Account in gov_database.db
    elif action == 'register':
        if not session.get('gov_otp_verified') or not session.get('gov_signup_email'):
            return render_template('gov_signup.html', step='email', email='',
                                   department_name='', category='',
                                   error='Please verify your email OTP first.')

        verified_email = session['gov_signup_email']
        dept_name = session['gov_signup_dept']
        dept_cat = session['gov_signup_category']
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        if len(password) < 6:
            return render_template('gov_signup.html', step='password',
                                   email=verified_email, department_name=dept_name, category=dept_cat,
                                   error='Password must be at least 6 characters.')

        if password != confirm_password:
            return render_template('gov_signup.html', step='password',
                                   email=verified_email, department_name=dept_name, category=dept_cat,
                                   error='Passwords do not match.')

        try:
            with get_gov_db() as conn:
                conn.execute(
                    'INSERT INTO gov_users (department_name, email, category, password_hash) VALUES (?, ?, ?, ?)',
                    (dept_name, verified_email, dept_cat, generate_password_hash(password))
                )
                conn.commit()
        except sqlite3.IntegrityError:
            return render_template('gov_signup.html', step='email', email=verified_email,
                                   department_name=dept_name, category=dept_cat,
                                   error='Email already exists. Please login.')

        session.pop('gov_otp_verified', None)
        session.pop('gov_signup_email', None)
        session.pop('gov_signup_dept', None)
        session.pop('gov_signup_category', None)

        session['gov_user_email'] = verified_email
        session['gov_department'] = dept_name
        session['gov_category'] = dept_cat
        return redirect(url_for('gov.gov_dashboard'))

    return render_template('gov_signup.html', step='email', email='', department_name='', category='')


@gov_bp.route('/gov-login', methods=['GET', 'POST'])
def gov_login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        with get_gov_db() as conn:
            user = conn.execute(
                'SELECT department_name, email, category, password_hash FROM gov_users WHERE email = ?',
                (email,)
            ).fetchone()

        if user and check_password_hash(user['password_hash'], password):
            session['gov_user_email'] = user['email']
            session['gov_department'] = user['department_name']
            session['gov_category'] = user['category']
            return redirect(url_for('gov.gov_dashboard'))
        else:
            return render_template('gov_login.html', email=email, error='Invalid email or password.')

    return render_template('gov_login.html', email='')


@gov_bp.route('/gov-logout')
def gov_logout():
    session.pop('gov_user_email', None)
    session.pop('gov_department', None)
    session.pop('gov_category', None)
    return redirect(url_for('gov.gov_login'))


# --- PROTECTED GOV DASHBOARD ROUTES ---

@gov_bp.route('/gov-dashboard')
def gov_dashboard():
    if 'gov_user_email' not in session:
        return redirect(url_for('gov.gov_login'))
    return render_template('gov_dashboard.html',
                           gov_email=session['gov_user_email'],
                           gov_department=session.get('gov_department', 'Department'))


@gov_bp.route('/gov-new-complaints')
def gov_new_complaints():
    if 'gov_user_email' not in session:
        return redirect(url_for('gov.gov_login'))
    with get_complaints_db() as conn:
        complaints = conn.execute("""
            SELECT * FROM complaints
            WHERE status = 'Pending'
            ORDER BY
                CASE priority
                    WHEN 'Emergency' THEN 1
                    WHEN 'High' THEN 2
                    WHEN 'Medium' THEN 3
                    ELSE 4
                END,
                id DESC
        """).fetchall()
    return render_template('gov_new_complaint.html', complaints=complaints, count=len(complaints))


@gov_bp.route('/update-status/<int:id>/<string:status>', methods=['POST'])
def update_status(id, status):
    if 'gov_user_email' not in session:
        return redirect(url_for('gov.gov_login'))
    with get_complaints_db() as conn:
        conn.execute("UPDATE complaints SET status = ? WHERE id = ?", (status, id))
        conn.commit()
    if status == 'Completed':
        return redirect(url_for('gov.gov_accepted_complaints'))
    return redirect(url_for('gov.gov_new_complaints'))


@gov_bp.route('/gov-accepted-complaints')
def gov_accepted_complaints():
    if 'gov_user_email' not in session:
        return redirect(url_for('gov.gov_login'))
    with get_complaints_db() as conn:
        complaints = conn.execute("""
            SELECT * FROM complaints
            WHERE status = 'Accepted'
            ORDER BY
                CASE priority
                    WHEN 'Emergency' THEN 1
                    WHEN 'High' THEN 2
                    WHEN 'Medium' THEN 3
                    ELSE 4
                END,
                id DESC
        """).fetchall()
    return render_template('gov_accepted_complaints.html', complaints=complaints)