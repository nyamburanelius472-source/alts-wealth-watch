import csv
import hashlib
import io
import json
import re
import secrets
import os
import smtplib
import uuid
from email.message import EmailMessage
from dotenv import load_dotenv
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort, send_file, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect
from flask_wtf.csrf import CSRFError
from sqlalchemy import func, or_, cast, case, String
from werkzeug.security import check_password_hash, generate_password_hash
import requests
import pyotp
import qrcode
import qrcode.image.svg

load_dotenv()

app = Flask(__name__)
# The secret key signs session cookies and CSRF tokens, so a missing key is a hard
# stop rather than a random fallback: a silent fallback would invalidate every
# session on restart and hide a real deployment mistake. The value is never logged.
secret_key = os.environ.get("SECRET_KEY")
if not secret_key:
    raise RuntimeError(
        "SECRET_KEY is not set. Set it in the environment, for example in .env as "
        "SECRET_KEY=<a long random value>, before starting ALTS Wealth Watch."
    )
app.config["SECRET_KEY"] = secret_key
# The database URI is environment driven too, with the local development database as
# the default so a fresh clone runs without extra setup.
app.config["SQLALCHEMY_DATABASE_URI"] = (os.environ.get("DATABASE_URL")
                                         or "mysql+pymysql://root:@127.0.0.1/alts_wealth_watch")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
# Session cookies are unreadable to JavaScript and are not sent on cross-site form
# posts, which is the pairing the CSRF tokens rely on.
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=30)
# Guards every POST route in one place, so a form that forgets its token is refused
# rather than quietly accepted.
csrf = CSRFProtect(app)
MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
MAIL_PASSWORD = (os.environ.get("MAIL_PASSWORD") or "").replace(" ", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
GROQ_MODEL = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-120b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MIN_CONFIDENCE = 0.5
EVIDENCE_FOLDER = os.environ.get("EVIDENCE_FOLDER") or os.path.join(app.root_path, "uploads", "evidence")
MFA_ISSUER = "ALTS Wealth Watch"
MFA_SESSION_MINUTES = 5
MFA_ATTEMPT_LIMIT = 5
db = SQLAlchemy(app)


class User(db.Model):
    __tablename__ = "Users"
    user_id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(255))
    role = db.Column(db.String(20), nullable=False)
    account_status = db.Column(db.String(20), nullable=False)
    department = db.Column(db.String(100))
    position_title = db.Column(db.String(100))
    county = db.Column(db.String(50))
    reset_token = db.Column(db.String(64))
    reset_token_expiry = db.Column(db.DateTime)
    mfa_secret = db.Column(db.String(64))
    mfa_enabled = db.Column(db.Boolean, nullable=False, default=False)


class Declaration(db.Model):
    __tablename__ = "Declarations"
    declaration_id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("Users.user_id"), nullable=False)
    filing_period = db.Column(db.String(20), nullable=False)
    annual_income = db.Column(db.Numeric(12, 2))
    status = db.Column(db.String(20), nullable=False)
    date_submitted = db.Column(db.DateTime)
    current_version_no = db.Column(db.Integer, default=1)
    confirmation_checked = db.Column(db.Boolean)


class Asset(db.Model):
    __tablename__ = "Assets"
    asset_id = db.Column(db.Integer, primary_key=True)
    declaration_id = db.Column(db.Integer, db.ForeignKey("Declarations.declaration_id"), nullable=False)
    asset_type = db.Column(db.String(20), nullable=False)
    description = db.Column(db.Text, nullable=False)
    self_declared_value = db.Column(db.Numeric(14, 2))
    county = db.Column(db.String(50))
    size_value = db.Column(db.Numeric(12, 2))
    size_unit = db.Column(db.String(10))
    land_use = db.Column(db.String(20))
    title_number = db.Column(db.String(100))
    make = db.Column(db.String(50))
    model = db.Column(db.String(50))
    year_of_manufacture = db.Column(db.Integer)
    registration_number = db.Column(db.String(20))
    company = db.Column(db.String(100))
    quantity = db.Column(db.BigInteger)


class Liability(db.Model):
    __tablename__ = "Liabilities"
    liability_id = db.Column(db.Integer, primary_key=True)
    declaration_id = db.Column(db.Integer, db.ForeignKey("Declarations.declaration_id"), nullable=False)
    liability_type = db.Column(db.String(20), nullable=False)
    description = db.Column(db.Text, nullable=False)
    amount = db.Column(db.Numeric(14, 2))


class DeclarationVersion(db.Model):
    __tablename__ = "DeclarationVersions"
    version_id = db.Column(db.Integer, primary_key=True)
    declaration_id = db.Column(db.Integer, db.ForeignKey("Declarations.declaration_id"), nullable=False)
    version_number = db.Column(db.Integer, nullable=False)
    date_created = db.Column(db.DateTime)
    change_notes = db.Column(db.Text)
    snapshot = db.Column(db.Text)


class ReviewLog(db.Model):
    __tablename__ = "ReviewLog"
    log_id = db.Column(db.Integer, primary_key=True)
    declaration_id = db.Column(db.Integer, db.ForeignKey("Declarations.declaration_id"), nullable=False)
    admin_id = db.Column(db.Integer, db.ForeignKey("Users.user_id"), nullable=False)
    action = db.Column(db.String(20), nullable=False)
    comment = db.Column(db.Text)
    date_actioned = db.Column(db.DateTime)
    
    
class Valuation(db.Model):
    __tablename__ = "Valuations"
    valuation_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("Assets.asset_id"), nullable=False)
    benchmark_low = db.Column(db.Numeric(14, 2))
    benchmark_high = db.Column(db.Numeric(14, 2))
    benchmark_value = db.Column(db.Numeric(14, 2))
    benchmark_source = db.Column(db.String(255))
    benchmark_effective_date = db.Column(db.Date)
    benchmark_reference = db.Column(db.String(100))
    match_method = db.Column(db.String(20))
    match_reason = db.Column(db.String(255))
    justification = db.Column(db.Text)
    gap_percentage = db.Column(db.Numeric(7, 2))
    flag_tier = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="active")
    declaration_version = db.Column(db.Integer)
    input_hash = db.Column(db.String(64))
    date_generated = db.Column(db.DateTime)
    
    
class Evidence(db.Model):
    __tablename__ = "Evidence"
    evidence_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("Assets.asset_id"), nullable=False)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(100), nullable=False, unique=True)
    mime_type = db.Column(db.String(100), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    checksum = db.Column(db.String(64), nullable=False)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("Users.user_id"), nullable=False)
    date_uploaded = db.Column(db.DateTime, nullable=False)
    removed_at = db.Column(db.DateTime)
    removed_by = db.Column(db.Integer)


class LandBenchmark(db.Model):
    __tablename__ = "LandBenchmarks"
    benchmark_id = db.Column(db.Integer, primary_key=True)
    county = db.Column(db.String(50))
    land_use = db.Column(db.String(20))
    unit = db.Column(db.String(30), nullable=False)
    low_value = db.Column(db.Numeric(14, 2), nullable=False)
    high_value = db.Column(db.Numeric(14, 2), nullable=False)
    source = db.Column(db.String(255), nullable=False)
    effective_date = db.Column(db.Date, nullable=False)
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="active")
    created_by = db.Column(db.Integer, db.ForeignKey("Users.user_id"), nullable=False)
    date_created = db.Column(db.DateTime, nullable=False)
    retired_at = db.Column(db.DateTime)
    replaced_by = db.Column(db.Integer, db.ForeignKey("LandBenchmarks.benchmark_id"))


class VehicleBenchmark(db.Model):
    __tablename__ = "VehicleBenchmarks"
    benchmark_id = db.Column(db.Integer, primary_key=True)
    make = db.Column(db.String(50), nullable=False)
    model = db.Column(db.String(50), nullable=False)
    body_type = db.Column(db.String(50))
    unit = db.Column(db.String(30), nullable=False)
    low_value = db.Column(db.Numeric(14, 2), nullable=False)
    high_value = db.Column(db.Numeric(14, 2), nullable=False)
    source = db.Column(db.String(255), nullable=False)
    effective_date = db.Column(db.Date, nullable=False)
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="active")
    created_by = db.Column(db.Integer, db.ForeignKey("Users.user_id"), nullable=False)
    date_created = db.Column(db.DateTime, nullable=False)
    retired_at = db.Column(db.DateTime)
    replaced_by = db.Column(db.Integer, db.ForeignKey("VehicleBenchmarks.benchmark_id"))


class VehicleMatchCache(db.Model):
    __tablename__ = "VehicleMatchCache"
    cache_id = db.Column(db.Integer, primary_key=True)
    lookup_key = db.Column(db.String(160), unique=True, nullable=False)
    make = db.Column(db.String(50))
    model = db.Column(db.String(50))
    year_of_manufacture = db.Column(db.Integer)
    matched_ids = db.Column(db.Text)
    confidence = db.Column(db.Numeric(4, 2))
    reason = db.Column(db.String(255))
    date_created = db.Column(db.DateTime, nullable=False)


class AssetMatchCache(db.Model):
    __tablename__ = "AssetMatchCache"
    cache_id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False)
    lookup_key = db.Column(db.String(200), unique=True, nullable=False)
    matched_ids = db.Column(db.Text)
    confidence = db.Column(db.Numeric(4, 2))
    reason = db.Column(db.String(255))
    date_created = db.Column(db.DateTime, nullable=False)


class SharesBenchmark(db.Model):
    __tablename__ = "SharesBenchmarks"
    benchmark_id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20))
    company = db.Column(db.String(100), nullable=False)
    unit = db.Column(db.String(30), nullable=False)
    low_value = db.Column(db.Numeric(14, 2), nullable=False)
    high_value = db.Column(db.Numeric(14, 2), nullable=False)
    source = db.Column(db.String(255), nullable=False)
    effective_date = db.Column(db.Date, nullable=False)
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="active")
    created_by = db.Column(db.Integer, db.ForeignKey("Users.user_id"), nullable=False)
    date_created = db.Column(db.DateTime, nullable=False)
    retired_at = db.Column(db.DateTime)
    replaced_by = db.Column(db.Integer, db.ForeignKey("SharesBenchmarks.benchmark_id"))


def to_decimal(value):
    return Decimal(value) if value else None


def send_email(to_address, subject, body):
    if not MAIL_USERNAME or not MAIL_PASSWORD:
        print("Email failed: mail settings are missing")
        return False
    message = EmailMessage()
    message["From"] = f"ALTS Wealth Watch <{MAIL_USERNAME}>"
    message["To"] = to_address
    message["Subject"] = subject
    message.set_content(body)
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
            server.starttls()
            server.login(MAIL_USERNAME, MAIL_PASSWORD)
            server.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        print(f"Email failed: {exc}")
        return False
    return True


def pending_user():
    user_id = session.get("pending_user_id")
    started = session.get("pending_at")
    if not user_id or not started:
        return None
    if datetime.now().timestamp() - started > MFA_SESSION_MINUTES * 60:
        session.clear()
        return None
    user = db.session.get(User, user_id)
    if not user or user.account_status != "active":
        session.clear()
        return None
    return user


def finish_login(user):
    """Starts a signed-in session with a fresh idle timer."""
    session.clear()
    session.permanent = True
    session["user_id"] = user.user_id
    session["role"] = user.role
    session["name"] = user.full_name
    session["last_seen"] = datetime.now().timestamp()


def totp_uri(user):
    return pyotp.TOTP(user.mfa_secret).provisioning_uri(name=user.email, issuer_name=MFA_ISSUER)


def qr_svg(text):
    image = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage)
    return image.to_string(encoding="unicode")


def totp_code_ok(user, raw):
    code = (raw or "").strip().replace(" ", "")
    if len(code) != 6 or not code.isdigit():
        return False
    return pyotp.TOTP(user.mfa_secret).verify(code, valid_window=1)


def mfa_attempts_left():
    return max(MFA_ATTEMPT_LIMIT - session.get("mfa_attempts", 0), 0)


def record_mfa_failure():
    session["mfa_attempts"] = session.get("mfa_attempts", 0) + 1
    return MFA_ATTEMPT_LIMIT - session["mfa_attempts"]


def landing_page(user):
    if user.role == "admin":
        return redirect(url_for("review_queue"))
    return redirect(url_for("dashboard"))


def amount_error():
    limits = {
        "annual_income": ("Annual income", Decimal("9999999999.99"), True),
        "asset_value": ("Asset value", Decimal("999999999999.99"), False),
        "liability_amount": ("Liability amount", Decimal("999999999999.99"), False),
    }
    for name, (label, maximum, allow_zero) in limits.items():
        raw = (request.form.get(name) or "").strip()
        if not raw:
            continue
        try:
            amount = Decimal(raw)
        except InvalidOperation:
            return f"{label} must be a number."
        if not amount.is_finite():
            return f"{label} must be a number."
        if amount < 0:
            return f"{label} cannot be negative."
        if amount == 0 and not allow_zero:
            return f"{label} must be greater than zero."
        if amount > maximum:
            return f"{label} is too large."
    return None


COUNTIES = [
    "Baringo", "Bomet", "Bungoma", "Busia", "Elgeyo-Marakwet", "Embu", "Garissa",
    "Homa Bay", "Isiolo", "Kajiado", "Kakamega", "Kericho", "Kiambu", "Kilifi",
    "Kirinyaga", "Kisii", "Kisumu", "Kitui", "Kwale", "Laikipia", "Lamu", "Machakos",
    "Makueni", "Mandera", "Marsabit", "Meru", "Migori", "Mombasa", "Murang'a",
    "Nairobi", "Nakuru", "Nandi", "Narok", "Nyamira", "Nyandarua", "Nyeri", "Samburu",
    "Siaya", "Taita-Taveta", "Tana River", "Tharaka-Nithi", "Trans-Nzoia", "Turkana",
    "Uasin Gishu", "Vihiga", "Wajir", "West Pokot",
]
LAND_USES = ("residential", "agricultural", "commercial")
ASSET_TYPES = ("land", "vehicle", "shares", "other")
DETAIL_LIMITS = {"title_number": 100, "make": 50, "model": 50, "registration_number": 20, "company": 100}


def clean(value, limit):
    value = (value or "").strip()
    return value[:limit] or None


def to_int(value):
    value = (value or "").strip()
    return int(value) if value else None


def asset_detail_error(require):
    form = request.form
    asset_type = form.get("asset_type")
    if not asset_type:
        return None
    if asset_type not in ASSET_TYPES:
        return "Choose a valid asset type."
    if require and not (form.get("asset_value") or "").strip():
        return "Enter the declared value of the asset."
    if require and asset_type == "other" and not (form.get("asset_description") or "").strip():
        return "Describe the asset."
    required = {
        "land": ["county", "size_value", "size_unit", "land_use"],
        "vehicle": ["make", "model", "year_of_manufacture"],
        "shares": ["company", "quantity"],
    }
    if require:
        for name in required.get(asset_type, []):
            if not (form.get(name) or "").strip():
                return "Please fill in all the details for the selected asset type."
    if asset_type == "land":
        if form.get("county") and form.get("county") not in COUNTIES:
            return "Choose a valid county."
        if form.get("size_unit") and form.get("size_unit") not in ("acres", "hectares"):
            return "Choose a valid size unit."
        if form.get("land_use") and form.get("land_use") not in LAND_USES:
            return "Choose a valid land use."
        raw = (form.get("size_value") or "").strip()
        if raw:
            try:
                size = Decimal(raw)
            except InvalidOperation:
                return "Size must be a number."
            if not size.is_finite() or size <= 0 or size > Decimal("1000000"):
                return "Size must be greater than zero and realistic."
    if asset_type == "vehicle":
        raw = (form.get("year_of_manufacture") or "").strip()
        if raw:
            if not (raw.isascii() and raw.isdigit()) or not 1950 <= int(raw) <= datetime.now().year + 1:
                return "Enter a valid year of manufacture."
    if asset_type == "shares":
        raw = (form.get("quantity") or "").strip()
        if raw:
            if not (raw.isascii() and raw.isdigit()) or not 0 < int(raw) <= 10 ** 12:
                return "Number of shares must be a whole number greater than zero."
    for name, limit in DETAIL_LIMITS.items():
        if len((form.get(name) or "").strip()) > limit:
            return "One of the details is too long."
    return None


def asset_details(asset_type):
    form = request.form
    if asset_type == "land":
        return {
            "county": clean(form.get("county"), 50),
            "size_value": to_decimal(form.get("size_value")),
            "size_unit": form.get("size_unit") or None,
            "land_use": form.get("land_use") or None,
            "title_number": clean(form.get("title_number"), 100),
        }
    if asset_type == "vehicle":
        return {
            "make": clean(form.get("make"), 50),
            "model": clean(form.get("model"), 50),
            "year_of_manufacture": to_int(form.get("year_of_manufacture")),
            "registration_number": clean((form.get("registration_number") or "").upper(), 20),
        }
    if asset_type == "shares":
        return {
            "company": clean(form.get("company"), 100),
            "quantity": to_int(form.get("quantity")),
        }
    return {}


ACRES_PER_HECTARE = Decimal("2.4710538")
LAND_UNITS = {"per acre": "acre", "acre": "acre", "acres": "acre",
              "per hectare": "hectare", "hectare": "hectare", "hectares": "hectare"}
FLAG_ORDER = {"high_priority": 0, "moderate": 1, "pass": 2}
DECLARATION_STATUSES = ("draft", "submitted", "returned", "accepted", "under_verification")
EDITABLE_STATUSES = ("draft", "returned")
DECISIONS = {
    "accept": ("accepted", "Accept as complete"),
    "return": ("returned", "Return for correction"),
    "refer": ("under_verification", "Refer for verification"),
}
COMMENT_REQUIRED_ACTIONS = ("return", "refer")
VERIFICATION_OUTCOMES = {
    "consistent": {"status": "verified", "action": "verify_consistent",
                   "label": "Consistent with the declaration"},
    "discrepancy_found": {"status": "discrepancy", "action": "verify_discrepancy",
                          "label": "Discrepancy found"},
}
HIDDEN_VERIFICATION_STATUSES = ("verified", "discrepancy")
COMMENT_MIN_LENGTH = 10
COMMENT_MAX_LENGTH = 1000


def size_in_unit(size, asset_unit, benchmark_unit):
    target = LAND_UNITS.get((benchmark_unit or "").strip().lower())
    source = LAND_UNITS.get((asset_unit or "").strip().lower())
    if target is None or source is None:
        return None
    if target == source:
        return size
    if target == "acre" and source == "hectare":
        return size * ACRES_PER_HECTARE
    if target == "hectare" and source == "acre":
        return size / ACRES_PER_HECTARE
    return None


def benchmark_summary(rows, label, multiplier):
    if not rows:
        return None
    latest = max(row.effective_date for row in rows)
    rows = [row for row in rows if row.effective_date == latest]
    low = high = None
    sources = []
    counted = 0
    for row in rows:
        factor = multiplier(row)
        if factor is None:
            continue
        row_low = Decimal(row.low_value) * factor
        row_high = Decimal(row.high_value) * factor
        low = row_low if low is None else min(low, row_low)
        high = row_high if high is None else max(high, row_high)
        counted += 1
        if row.source not in sources:
            sources.append(row.source)
    if low is None:
        return None
    return {
        "low": low.quantize(Decimal("0.01")),
        "high": high.quantize(Decimal("0.01")),
        "value": ((low + high) / 2).quantize(Decimal("0.01")),
        "source": " / ".join(sources)[:255],
        "effective_date": latest,
        "reference": f"{counted} {label} benchmark row" + ("" if counted == 1 else "s"),
    }


def model_tokens(text):
    cleaned = re.sub(r"[^a-z0-9.]+", " ", (text or "").lower())
    tokens = []
    for token in cleaned.split():
        if len(token) == 4 and token.isdigit() and 1950 <= int(token) <= 2100:
            continue
        tokens.append(token)
    return tokens


def groq_json(system_prompt, user_prompt):
    if not GROQ_API_KEY:
        return None
    payload = {
        "model": GROQ_MODEL,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    try:
        response = requests.post(
            GROQ_URL,
            json=payload,
            timeout=20,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
        )
        response.raise_for_status()
        return json.loads(response.json()["choices"][0]["message"]["content"])
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as exc:
        print(f"Model match failed: {exc}")
        return None


def vehicle_cache_key(asset):
    parts = [
        (asset.make or "").strip().lower(),
        (asset.model or "").strip().lower(),
        str(asset.year_of_manufacture or ""),
    ]
    return "|".join(parts)[:160]


def cached_vehicle_match(asset, allowed):
    entry = VehicleMatchCache.query.filter_by(lookup_key=vehicle_cache_key(asset)).first()
    if entry is None:
        return False, None
    if not (entry.matched_ids or "").strip():
        return True, None
    matched = []
    for value in entry.matched_ids.split(","):
        try:
            benchmark_id = int(value)
        except (TypeError, ValueError):
            continue
        if benchmark_id in allowed and allowed[benchmark_id] not in matched:
            matched.append(allowed[benchmark_id])
    if not matched:
        return False, None
    return True, (matched, float(entry.confidence or 0), entry.reason or "cached match")


def remember_vehicle_match(asset, matched, confidence, reason):
    entry = VehicleMatchCache.query.filter_by(lookup_key=vehicle_cache_key(asset)).first()
    if entry is None:
        entry = VehicleMatchCache(lookup_key=vehicle_cache_key(asset), date_created=datetime.now())
        db.session.add(entry)
    entry.make = (asset.make or "")[:50]
    entry.model = (asset.model or "")[:50]
    entry.year_of_manufacture = asset.year_of_manufacture
    entry.matched_ids = ",".join(str(row.benchmark_id) for row in (matched or []))
    entry.confidence = Decimal(str(confidence or 0)).quantize(Decimal("0.01"))
    entry.reason = (reason or "")[:255]
    db.session.flush()


def match_cache_key(kind, *parts):
    pieces = [kind] + [str(part or "").strip().lower() for part in parts]
    return "|".join(pieces)[:200]


def cached_match(lookup_key, allowed):
    entry = AssetMatchCache.query.filter_by(lookup_key=lookup_key).first()
    if entry is None:
        return False, None
    if not (entry.matched_ids or "").strip():
        return True, None
    matched = []
    for value in entry.matched_ids.split(","):
        try:
            benchmark_id = int(value)
        except (TypeError, ValueError):
            continue
        if benchmark_id in allowed and allowed[benchmark_id] not in matched:
            matched.append(allowed[benchmark_id])
    if not matched:
        return False, None
    return True, (matched, float(entry.confidence or 0), entry.reason or "cached match")


def remember_match(lookup_key, kind, matched, confidence, reason):
    entry = AssetMatchCache.query.filter_by(lookup_key=lookup_key).first()
    if entry is None:
        entry = AssetMatchCache(lookup_key=lookup_key, kind=kind, date_created=datetime.now())
        db.session.add(entry)
    entry.matched_ids = ",".join(str(row.benchmark_id) for row in (matched or []))
    entry.confidence = Decimal(str(confidence or 0)).quantize(Decimal("0.01"))
    entry.reason = (reason or "")[:255]
    db.session.flush()


def model_vehicle_match(asset):
    if not GROQ_API_KEY or not asset.make or not asset.model:
        return None
    rows = (VehicleBenchmark.query
            .filter(VehicleBenchmark.status == "active")
            .filter(func.lower(VehicleBenchmark.make) == asset.make.strip().lower())
            .all())
    if not rows:
        return None
    latest = max(row.effective_date for row in rows)
    rows = [row for row in rows if row.effective_date == latest]
    allowed = {row.benchmark_id: row for row in rows}
    found, cached = cached_vehicle_match(asset, allowed)
    if found:
        return cached
    wanted = set(model_tokens(asset.model)) - set(model_tokens(asset.make))
    ranked = sorted(
        rows,
        key=lambda row: (-len(wanted & set(model_tokens(row.model))), row.benchmark_id))
    offered = ranked[:60]
    sent = {row.benchmark_id: row for row in offered}
    candidates = "\n".join(
        f"{row.benchmark_id}: {row.model} ({row.body_type or 'body unknown'})" for row in offered)
    system_prompt = (
        "You match a declared vehicle to one line of an official price schedule. "
        "Reply with JSON only. Never invent an id and never state a price."
    )
    user_prompt = (
        f"Declared vehicle: make {asset.make}, model {asset.model}, "
        f"year {asset.year_of_manufacture or 'unknown'}.\n"
        f"Candidate schedule lines:\n{candidates}\n\n"
        "Choose every line that describes the same vehicle model, including its trim "
        "variants. If none is the same model, use an empty list. Reply as "
        '{"benchmark_ids": [<integers>], "confidence": <0 to 1>, "reason": "<short>"}.'
    )
    data = groq_json(system_prompt, user_prompt)
    chosen = model_choice(data, sent)
    if chosen is None:
        raw = data if isinstance(data, dict) else {}
        note = " ".join(str(raw.get("reason") or "").split())[:200]
        remember_vehicle_match(asset, [], raw.get("confidence", 0),
                               note or "no candidate line is the same model")
        return None
    matched, confidence, reason = chosen
    remember_vehicle_match(asset, matched, confidence, reason)
    return matched, confidence, reason


def vehicle_estimate(asset, allow_model=False):
    if not asset.make or not asset.model:
        return None
    make = asset.make.strip().lower()
    wanted = set(model_tokens(asset.model)) - set(model_tokens(asset.make))
    if wanted:
        rows = (VehicleBenchmark.query
                .filter(VehicleBenchmark.status == "active")
                .filter(func.lower(VehicleBenchmark.make) == make)
                .all())
        rows = [row for row in rows if wanted <= set(model_tokens(row.model))]
        summary = benchmark_summary(rows, "vehicle", lambda row: Decimal("1"))
        if summary:
            summary["match_method"] = "tokens"
            summary["match_reason"] = f"{len(rows)} schedule line(s) matched on make and model words"
            return summary
    if not allow_model:
        return None
    match = model_vehicle_match(asset)
    if match is None:
        return None
    matched, confidence, reason = match
    summary = benchmark_summary(matched, "vehicle", lambda row: Decimal("1"))
    if summary:
        summary["match_method"] = "model"
        summary["match_reason"] = f"{reason} (confidence {confidence:.2f})"
    return summary


def model_choice(data, sent):
    if not isinstance(data, dict):
        return None
    reason = " ".join(str(data.get("reason") or "").split())[:200]
    try:
        confidence = float(data.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0
    raw_ids = data.get("benchmark_ids")
    if raw_ids is None:
        raw_ids = data.get("benchmark_id")
    if not isinstance(raw_ids, list):
        raw_ids = [raw_ids]
    matched = []
    for value in raw_ids:
        try:
            key = int(value)
        except (TypeError, ValueError):
            continue
        if key in sent and sent[key] not in matched:
            matched.append(sent[key])
    if not matched or confidence < GROQ_MIN_CONFIDENCE:
        return None
    return matched, confidence, reason


def model_share_match(asset):
    if not GROQ_API_KEY or not asset.company:
        return None
    rows = SharesBenchmark.query.filter_by(status="active").all()
    if not rows:
        return None
    lookup_key = match_cache_key("shares", asset.company, len(rows))
    allowed = {row.benchmark_id: row for row in rows}
    found, cached = cached_match(lookup_key, allowed)
    if found:
        return cached
    wanted = set(model_tokens(asset.company))
    ranked = sorted(rows, key=lambda row: (-len(wanted & set(model_tokens(row.company))),
                                           row.benchmark_id))
    offered = ranked[:60]
    sent = {row.benchmark_id: row for row in offered}
    candidates = "\n".join(
        f"{row.benchmark_id}: {row.code or '-'} {row.company} "
        f"(KES {row.low_value:,.2f} to {row.high_value:,.2f} per share)" for row in offered)
    system_prompt = (
        "You match a declared shareholding to lines of a published price list. "
        "Reply with JSON only. Never invent an id and never state a price."
    )
    user_prompt = (
        f"Declared holding: {asset.company}, {asset.quantity} shares.\n"
        f"Candidate price list lines:\n{candidates}\n\n"
        "Choose the line for the same listed company. If no line is that company, return an "
        "empty list. "
        'Reply as {"benchmark_ids": [<integers>], "confidence": <0 to 1>, "reason": "<short>"}.'
    )
    data = groq_json(system_prompt, user_prompt)
    chosen = model_choice(data, sent)
    if chosen is None:
        raw = data if isinstance(data, dict) else {}
        note = " ".join(str(raw.get("reason") or "").split())[:200]
        remember_match(lookup_key, "shares", [], raw.get("confidence", 0),
                       note or "no price line is that company")
        return None
    matched, confidence, reason = chosen
    remember_match(lookup_key, "shares", matched, confidence, reason)
    return matched, confidence, reason


def model_land_match(asset, rows):
    if not GROQ_API_KEY or not rows:
        return None
    lookup_key = match_cache_key("land", asset.county, asset.land_use,
                                 asset.size_unit, len(rows))
    allowed = {row.benchmark_id: row for row in rows}
    found, cached = cached_match(lookup_key, allowed)
    if found:
        return cached
    offered = rows[:60]
    sent = {row.benchmark_id: row for row in offered}
    candidates = "\n".join(
        f"{row.benchmark_id}: {row.county} / {row.land_use or 'all uses'} / {row.unit} / "
        f"KES {row.low_value:,.2f} to {row.high_value:,.2f}" for row in offered)
    system_prompt = (
        "You match a declared piece of land to lines of an official land rate schedule. "
        "Reply with JSON only. Never invent an id and never state a rate."
    )
    user_prompt = (
        f"Declared land: county {asset.county}, land use {asset.land_use or 'not stated'}, "
        f"size {asset.size_value} {asset.size_unit}.\n"
        f"Candidate schedule lines:\n{candidates}\n\n"
        "Choose the lines for the same county and the same land use. A line marked 'all uses' is "
        "acceptable when no use specific line exists. Never substitute a different land use. "
        "Return an empty list if nothing applies. "
        'Reply as {"benchmark_ids": [<integers>], "confidence": <0 to 1>, "reason": "<short>"}.'
    )
    data = groq_json(system_prompt, user_prompt)
    chosen = model_choice(data, sent)
    if chosen is None:
        raw = data if isinstance(data, dict) else {}
        note = " ".join(str(raw.get("reason") or "").split())[:200]
        remember_match(lookup_key, "land", [], raw.get("confidence", 0),
                       note or "no schedule line fits this land use")
        return None
    matched, confidence, reason = chosen
    remember_match(lookup_key, "land", matched, confidence, reason)
    return matched, confidence, reason


def shares_estimate(asset, allow_model=False):
    if not asset.company or not asset.quantity:
        return None
    key = asset.company.strip().lower()
    rows = (SharesBenchmark.query
            .filter(SharesBenchmark.status == "active")
            .filter((func.lower(SharesBenchmark.company) == key)
                    | (func.lower(SharesBenchmark.code) == key))
            .all())
    if not rows:
        rows = (SharesBenchmark.query
                .filter(SharesBenchmark.status == "active")
                .filter(func.lower(SharesBenchmark.company).startswith(key))
                .all())
    summary = benchmark_summary(rows, "share", lambda row: Decimal(asset.quantity))
    if summary:
        summary["match_method"] = "tokens"
        summary["match_reason"] = f"held {asset.quantity} share(s) against {len(rows)} active price line(s)"
        return summary
    if not allow_model:
        return None
    match = model_share_match(asset)
    if match is None:
        return None
    matched, confidence, reason = match
    summary = benchmark_summary(matched, "share", lambda row: Decimal(asset.quantity))
    if summary:
        summary["match_method"] = "model"
        summary["match_reason"] = f"{reason} (confidence {confidence:.2f})"
    return summary


def land_estimate(asset, allow_model=False):
    if not (asset.county and asset.size_value and asset.size_unit):
        return None
    rows = (LandBenchmark.query
            .filter(LandBenchmark.status == "active")
            .filter(func.lower(LandBenchmark.county) == asset.county.strip().lower())
            .all())
    used = (asset.land_use or "").strip().lower()
    exact = [row for row in rows if (row.land_use or "").strip().lower() == used]
    if exact:
        chosen = exact
        label = asset.land_use or "county-wide"
    else:
        chosen = [row for row in rows if not (row.land_use or "").strip()]
        label = "county-wide"
    summary = benchmark_summary(
        chosen, "land",
        lambda row: size_in_unit(asset.size_value, asset.size_unit, row.unit))
    if summary:
        summary["match_method"] = "tokens"
        summary["match_reason"] = f"{asset.size_value} {asset.size_unit} at the {label} rate"
        return summary
    if not allow_model:
        return None
    usable = [row for row in rows
              if size_in_unit(asset.size_value, asset.size_unit, row.unit) is not None]
    match = model_land_match(asset, usable)
    if match is None:
        return None
    matched, confidence, reason = match
    summary = benchmark_summary(
        matched, "land",
        lambda row: size_in_unit(asset.size_value, asset.size_unit, row.unit))
    if summary:
        summary["match_method"] = "model"
        summary["match_reason"] = f"{reason} (confidence {confidence:.2f})"
    return summary


def benchmark_estimate(asset, allow_model=False):
    if asset.asset_type == "vehicle":
        return vehicle_estimate(asset, allow_model)
    if asset.asset_type == "shares":
        return shares_estimate(asset, allow_model)
    if asset.asset_type == "land":
        return land_estimate(asset, allow_model)
    return None


def gap_for_benchmark(declared, low, high):
    if low is not None and declared < low:
        reference = low
    elif high is not None and declared > high:
        reference = high
    else:
        return Decimal("0.00")
    if not reference:
        return Decimal("0.00")
    return ((declared - reference) / reference * 100).quantize(Decimal("0.01"))


def flag_for_gap(gap):
    magnitude = abs(gap)
    if magnitude > 60:
        return "high_priority"
    if magnitude >= 25:
        return "moderate"
    return "pass"


def justification_numbers(text):
    return {part.replace(",", "") for part in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def justification_safe(text, facts):
    return justification_numbers(text) <= justification_numbers(facts)


def reference_phrase(reference):
    text = (reference or "").strip()
    if not text:
        return "the price list"
    for old, new in (
        ("vehicle benchmark rows", "comparable models"),
        ("vehicle benchmark row", "comparable model"),
        ("share benchmark rows", "listed prices"),
        ("share benchmark row", "listed price"),
        ("land benchmark rows", "land rates"),
        ("land benchmark row", "land rate"),
    ):
        text = text.replace(old, new)
    return text


def selection_note(estimate):
    if estimate.get("match_method") == "model":
        return "picked by the AI assistant after reading the price list"
    return "matched from the asset details on the price list"


def price_range_text(low, high):
    if low == high:
        return f"KES {low:,.2f}"
    return f"KES {low:,.2f} to KES {high:,.2f}"


def model_justification(asset, estimate, declared, gap):
    if not GROQ_API_KEY:
        return None
    if gap > 0:
        difference = f"the declared amount is {abs(gap):,.2f}% above the price list"
    elif gap < 0:
        difference = f"the declared amount is {abs(gap):,.2f}% below the price list"
    else:
        difference = "the declared amount matches the price list figure"
    facts = (
        f"Asset: {asset_title(asset)} ({asset.asset_type}).\n"
        f"Amount the official declared: KES {declared:,.2f}.\n"
        f"Official price list figure: {price_range_text(estimate['low'], estimate['high'])}.\n"
        f"Difference: {difference}.\n"
        f"Price list: {estimate['source']}, dated {estimate['effective_date']:%d %B %Y}, "
        f"based on {reference_phrase(estimate['reference'])}.\n"
        f"Outcome: {flag_for_gap(gap).replace('_', ' ')}.\n"
        "Commission rule: a difference over 25% is worth checking, over 60% is a high priority.\n"
        f"How the price list line was picked: {selection_note(estimate)}."
    )
    system_prompt = (
        "You explain an asset valuation to a non-technical administrator at an anti-corruption "
        "commission. Write three or four short sentences in plain everyday English, as if briefing "
        "a colleague. Use only the figures given, copied exactly, and never calculate or add a "
        "number. Do not use the words benchmark, token, provenance, threshold, row or percentage "
        "point. Start with what was declared, then say what the official price list shows, then say "
        "what it means for the reviewer. No lists. "
        'Answer in JSON as {"explanation": "<text>"}.'
    )
    data = groq_json(system_prompt, facts)
    if not isinstance(data, dict):
        return None
    text = " ".join(str(data.get("explanation") or "").split())
    if not 40 <= len(text) <= 900:
        return None
    if not justification_safe(text, facts):
        return None
    return text


def asset_title(asset):
    if asset.asset_type == "vehicle":
        make = (asset.make or "").strip()
        model = (asset.model or "").strip()
        if make and model and not model.lower().startswith(make.lower()):
            return f"{make} {model}"
        return model or make or "Vehicle"
    if asset.asset_type == "land":
        parts = [part for part in (asset.county, asset.land_use) if part]
        return " ".join(parts) + " land" if parts else "Land"
    if asset.asset_type == "shares":
        return asset.company or "Shares"
    return "Other asset"


def asset_summary(asset):
    if asset.asset_type == "land":
        parts = [
            f"{asset.size_value} {asset.size_unit}" if asset.size_value else None,
            f"title {asset.title_number}" if asset.title_number else None,
            asset.description or None,
        ]
    elif asset.asset_type == "vehicle":
        parts = [
            f"made {asset.year_of_manufacture}" if asset.year_of_manufacture else None,
            f"registered {asset.registration_number}" if asset.registration_number else None,
            asset.description or None,
        ]
    elif asset.asset_type == "shares":
        parts = [
            f"{asset.quantity} shares" if asset.quantity else None,
            asset.description or None,
        ]
    else:
        parts = [asset.description or None]
    return " · ".join(part for part in parts if part)


def valuation_justification(asset, estimate, declared, gap):
    lines = [f"The official declared {asset_title(asset)} at KES {declared:,.2f}."]
    if asset.asset_type == "shares" and asset.quantity:
        lines.append(
            f"That covers {asset.quantity} shares. The official price list puts them at "
            f"{price_range_text(estimate['low'], estimate['high'])} in total."
        )
    elif asset.asset_type == "land" and asset.size_value:
        lines.append(
            f"That covers {asset.size_value} {asset.size_unit} of {asset.land_use} land. The official "
            f"price list puts it at {price_range_text(estimate['low'], estimate['high'])}."
        )
    else:
        lines.append(
            f"The official price list puts it at {price_range_text(estimate['low'], estimate['high'])}."
        )
    lines.append(
        f"The figure comes from {estimate['source']}, dated {estimate['effective_date']:%d %B %Y}, "
        f"and is based on {reference_phrase(estimate['reference'])}."
    )
    magnitude = abs(gap)
    if magnitude == 0:
        lines.append("The declared amount sits inside that range, so nothing unusual stands out.")
    elif gap > 0:
        if magnitude > 60:
            lines.append(
                f"The declared amount is {magnitude:,.2f}% above the price list. "
                "That is beyond the 60% mark, so it needs a closer look."
            )
        elif magnitude >= 25:
            lines.append(
                f"The declared amount is {magnitude:,.2f}% above the price list. "
                "That is beyond the 25% mark, so it is worth checking."
            )
        else:
            lines.append(
                f"The declared amount is {magnitude:,.2f}% above the price list, "
                "which is within the normal range."
            )
    else:
        if magnitude > 60:
            lines.append(
                f"The declared amount is {magnitude:,.2f}% below the price list. "
                "That is beyond the 60% mark, so it needs a closer look."
            )
        elif magnitude >= 25:
            lines.append(
                f"The declared amount is {magnitude:,.2f}% below the price list. "
                "That is beyond the 25% mark, so it is worth checking."
            )
        else:
            lines.append(
                f"The declared amount is {magnitude:,.2f}% below the price list, "
                "which is within the normal range."
            )
    if estimate.get("match_method") == "model":
        lines.append(
            "The AI assistant only picked which line of the price list applies; the price itself comes from the list."
        )
    return lines


def justification_lines(asset, valuation):
    if valuation is None:
        if asset.asset_type == "land" and asset.county:
            use = f" {asset.land_use}" if asset.land_use else ""
            return [
                f"No land rate is on file for {asset.county}{use}, so no comparison could be made. "
                "Record a rate for that county before deciding."
            ]
        return [
            "No benchmark line on file matches this asset, so no comparison could be made. "
            "Record a benchmark for it before deciding."
        ]
    if valuation.justification:
        return [line for line in valuation.justification.split("\n") if line.strip()]
    estimate = {
        "low": valuation.benchmark_low,
        "high": valuation.benchmark_high,
        "source": valuation.benchmark_source,
        "effective_date": valuation.benchmark_effective_date,
        "reference": valuation.benchmark_reference, "match_method": valuation.match_method,
        "match_reason": valuation.match_reason,
    }
    if valuation.benchmark_effective_date is None or valuation.benchmark_source is None:
        return ["This asset was valued before sources were recorded; revalue it to capture the reference."]
    return valuation_justification(asset, estimate, asset.self_declared_value, valuation.gap_percentage)


def canonical_value(value):
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return str(value.normalize())
    return str(value)


def valuation_inputs(asset):
    return {
        "asset_type": canonical_value(asset.asset_type),
        "self_declared_value": canonical_value(asset.self_declared_value),
        "make": canonical_value(asset.make),
        "model": canonical_value(asset.model),
        "year_of_manufacture": canonical_value(asset.year_of_manufacture),
        "county": canonical_value(asset.county),
        "size_value": canonical_value(asset.size_value),
        "size_unit": canonical_value(asset.size_unit),
        "land_use": canonical_value(asset.land_use),
        "company": canonical_value(asset.company),
        "quantity": canonical_value(asset.quantity),
    }


def valuation_input_hash(asset):
    payload = json.dumps(valuation_inputs(asset), sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def active_valuation(asset_id):
    return (Valuation.query.filter_by(asset_id=asset_id, status="active")
            .order_by(Valuation.valuation_id.desc()).first())


def ensure_valuations(declaration_id, allow_model=False):
    declaration = db.session.get(Declaration, declaration_id)
    version = declaration.current_version_no if declaration else None
    assets = Asset.query.filter_by(declaration_id=declaration_id).all()
    for asset in assets:
        if asset.self_declared_value is None or asset.self_declared_value <= 0:
            continue
        current_hash = valuation_input_hash(asset)
        current = active_valuation(asset.asset_id)
        if current is not None and current.input_hash == current_hash:
            if current.declaration_version is None:
                current.declaration_version = version
            continue
        if current is not None and not current.input_hash:
            current.input_hash = current_hash
            if current.declaration_version is None:
                current.declaration_version = version
            continue
        if current is not None:
            current.status = "superseded"
            db.session.flush()
        estimate = benchmark_estimate(asset, allow_model)
        if estimate is None:
            continue
        gap = gap_for_benchmark(asset.self_declared_value, estimate["low"], estimate["high"])
        text = None
        if allow_model:
            text = model_justification(asset, estimate, asset.self_declared_value, gap)
        if text is None:
            text = "\n".join(valuation_justification(asset, estimate, asset.self_declared_value, gap))
        db.session.add(Valuation(
            asset_id=asset.asset_id,
            benchmark_low=estimate["low"],
            benchmark_high=estimate["high"],
            benchmark_value=estimate["value"],
            benchmark_source=estimate["source"],
            benchmark_effective_date=estimate["effective_date"],
            benchmark_reference=estimate["reference"],
            match_method=estimate.get("match_method"),
            match_reason=estimate.get("match_reason"),
            justification=text,
            gap_percentage=gap,
            flag_tier=flag_for_gap(gap),
            status="active",
            declaration_version=version,
            input_hash=current_hash,
            date_generated=datetime.now(),
        ))

ASSET_DETAIL_COLUMNS = ("county", "size_value", "size_unit", "land_use", "title_number",
                        "make", "model", "year_of_manufacture", "registration_number",
                        "company", "quantity")


def save_asset(declaration_id):
    asset = (Asset.query.filter_by(declaration_id=declaration_id)
             .order_by(Asset.asset_id).first())
    asset_type = request.form.get("asset_type")
    if not asset_type:
        return
    values = {column: None for column in ASSET_DETAIL_COLUMNS}
    values.update(asset_details(asset_type))
    values["asset_type"] = asset_type
    values["description"] = request.form.get("asset_description", "")
    values["self_declared_value"] = to_decimal(request.form.get("asset_value"))
    if asset is None:
        db.session.add(Asset(declaration_id=declaration_id, **values))
        return
    for name, value in values.items():
        setattr(asset, name, value)


def save_liability(declaration_id):
    liability = (Liability.query.filter_by(declaration_id=declaration_id)
                 .order_by(Liability.liability_id).first())
    liability_type = request.form.get("liability_type")
    if not liability_type:
        return
    values = {
        "liability_type": liability_type,
        "description": request.form.get("liability_description", ""),
        "amount": to_decimal(request.form.get("liability_amount")),
    }
    if liability is None:
        db.session.add(Liability(declaration_id=declaration_id, **values))
        return
    for name, value in values.items():
        setattr(liability, name, value)


def declaration_snapshot(declaration_id):
    declaration = db.session.get(Declaration, declaration_id)
    if declaration is None:
        return None
    assets = Asset.query.filter_by(declaration_id=declaration_id).order_by(Asset.asset_id).all()
    liabilities = (Liability.query.filter_by(declaration_id=declaration_id)
                   .order_by(Liability.liability_id).all())
    asset_ids = [asset.asset_id for asset in assets]
    evidence = []
    if asset_ids:
        evidence = (Evidence.query.filter(Evidence.asset_id.in_(asset_ids))
                    .order_by(Evidence.evidence_id).all())
    return {
        "declaration": {
            "declaration_id": declaration.declaration_id,
            "filing_period": declaration.filing_period,
            "annual_income": str(declaration.annual_income or ""),
            "status": declaration.status,
            "date_submitted": declaration.date_submitted.isoformat() if declaration.date_submitted else None,
        },
        "assets": [{
            "asset_type": asset.asset_type,
            "description": asset.description,
            "self_declared_value": str(asset.self_declared_value or ""),
            "county": asset.county,
            "size_value": str(asset.size_value or ""),
            "size_unit": asset.size_unit,
            "land_use": asset.land_use,
            "title_number": asset.title_number,
            "make": asset.make,
            "model": asset.model,
            "year_of_manufacture": asset.year_of_manufacture,
            "registration_number": asset.registration_number,
            "company": asset.company,
            "quantity": asset.quantity,
        } for asset in assets],
        "liabilities": [{
            "liability_type": liability.liability_type,
            "description": liability.description,
            "amount": str(liability.amount or ""),
        } for liability in liabilities],
        "evidence": [{
            "evidence_id": item.evidence_id,
            "asset_id": item.asset_id,
            "original_name": item.original_name,
            "checksum": item.checksum,
            "removed_at": item.removed_at.isoformat() if item.removed_at else None,
            "date_uploaded": item.date_uploaded.isoformat() if item.date_uploaded else None,
        } for item in evidence],
    }


def version_history(declaration_id):
    rows = (DeclarationVersion.query.filter_by(declaration_id=declaration_id)
            .order_by(DeclarationVersion.version_number.desc()).all())
    history = []
    for row in rows:
        try:
            data = json.loads(row.snapshot or "{}")
        except (TypeError, ValueError):
            data = {}
        evidence = []
        for item in data.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            evidence.append({
                "evidence_id": item.get("evidence_id"),
                "original_name": item.get("original_name") or "evidence",
                "removed": bool(item.get("removed_at")),
            })
        history.append({
            "version_number": row.version_number,
            "date_created": row.date_created,
            "change_notes": row.change_notes,
            "evidence": evidence,
        })
    return history


def record_version(decl, notes=None):
    latest = (DeclarationVersion.query.filter_by(declaration_id=decl.declaration_id)
              .order_by(DeclarationVersion.version_number.desc()).first())
    number = (latest.version_number if latest else 0) + 1
    if notes is None:
        notes = "Initial submission" if number == 1 else f"Resubmission (version {number})"
    db.session.add(DeclarationVersion(
        declaration_id=decl.declaration_id,
        version_number=number,
        date_created=datetime.now(),
        change_notes=notes,
        snapshot=json.dumps(declaration_snapshot(decl.declaration_id)),
    ))
    decl.current_version_no = number
    db.session.commit()


def latest_review(declaration_id, action=None):
    query = ReviewLog.query.filter_by(declaration_id=declaration_id)
    if action is not None:
        query = query.filter_by(action=action)
    return query.order_by(ReviewLog.date_actioned.desc(), ReviewLog.log_id.desc()).first()


def returned_declarations(user_id):
    rows = (ReviewLog.query
            .join(Declaration, ReviewLog.declaration_id == Declaration.declaration_id)
            .filter(Declaration.user_id == user_id)
            .filter(Declaration.status == "returned")
            .filter(ReviewLog.action == "return")
            .order_by(ReviewLog.date_actioned.desc(), ReviewLog.log_id.desc())
            .all())
    notes = {}
    for row in rows:
        if row.declaration_id not in notes:
            notes[row.declaration_id] = row.comment or ""
    return notes


def referral_details():
    rows = (ReviewLog.query.filter_by(action="refer")
            .order_by(ReviewLog.date_actioned.desc(), ReviewLog.log_id.desc()).all())
    details = {}
    for row in rows:
        if row.declaration_id not in details:
            details[row.declaration_id] = {"date": row.date_actioned,
                                           "comment": row.comment or ""}
    return details


def official_status(status):
    if status in HIDDEN_VERIFICATION_STATUSES:
        return "under_verification"
    return status


def decision_email(decl, official, action, status, comment):
    labels = {"accept": "accepted as complete",
              "return": "returned for correction",
              "refer": "referred for verification"}
    lines = [f"Dear {official.full_name},", "",
             f"Your declaration #{decl.declaration_id} for the {decl.filing_period} filing "
             f"period has been {labels.get(action, status)}."]
    if action == "accept":
        lines.append("This does not verify the accuracy of the declaration.")
    if action in COMMENT_REQUIRED_ACTIONS and comment:
        lines += ["", "Reviewer comment:", comment]
    lines += ["", "ALTS Wealth Watch"]
    return send_email(official.email, f"Your declaration has been {labels.get(action, status)}",
                      "\n".join(lines))


def save_declaration(status, decl=None):
    if decl is None:
        decl = Declaration(user_id=session["user_id"], filing_period="2026", status=status)
        db.session.add(decl)

    decl.annual_income = to_decimal(request.form.get("annual_income"))
    decl.status = status
    if status == "submitted":
        decl.date_submitted = datetime.now()
        decl.confirmation_checked = True
    db.session.flush()
    save_asset(decl.declaration_id)
    save_liability(decl.declaration_id)
    db.session.commit()
    return decl


def declaration_form(decl):
    if request.method == "POST":
        action = request.form.get("action")
        error = (amount_error() or asset_detail_error(action == "submit")
                 or evidence_check(request.files.get("evidence_file")))
        if error:
            flash(error)
            return redirect(request.url)

        if action == "draft":
            keep = "returned" if decl and decl.status == "returned" else "draft"
            decl = save_declaration(keep, decl)
            attach_error = attach_evidence(decl)
            if attach_error:
                flash(attach_error)
            flash("Draft saved.")
            return redirect(url_for("dashboard"))

        if action == "submit":
            if not request.form.get("confirm"):
                flash("Please tick the confirmation box before submitting.")
                return redirect(request.url)
            if not request.form.get("annual_income"):
                flash("Enter your annual income before submitting.")
                return redirect(request.url)
            error = evidence_error(decl)
            if error:
                flash(error)
                return redirect(request.url)
            decl = save_declaration("submitted", decl)
            attach_error = attach_evidence(decl)
            if attach_error:
                flash(attach_error)
            record_version(decl)
            ensure_valuations(decl.declaration_id, allow_model=True)
            db.session.commit()
            flash("Declaration submitted.")
            return redirect(url_for("dashboard"))

    asset = liability = None
    evidence_rows = []
    returned_note = None
    history = []
    if decl:
        asset = Asset.query.filter_by(declaration_id=decl.declaration_id).first()
        liability = Liability.query.filter_by(declaration_id=decl.declaration_id).first()
        if asset:
            evidence_rows = (Evidence.query.filter_by(asset_id=asset.asset_id)
                             .filter(Evidence.removed_at.is_(None))
                             .order_by(Evidence.evidence_id).all())
        if decl.status == "returned":
            last_return = latest_review(decl.declaration_id, "return")
            returned_note = last_return.comment if last_return else None
        history = version_history(decl.declaration_id)
    return render_template("new_declaration.html", decl=decl, asset=asset, liability=liability,
                           counties=COUNTIES, evidence_rows=evidence_rows,
                           returned_note=returned_note, history=history)


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        user = User.query.filter_by(email=email).first()
        if (user and user.account_status == "active" and user.password_hash
                and check_password_hash(user.password_hash, password)):
            session.clear()
            session["pending_user_id"] = user.user_id
            session["pending_at"] = datetime.now().timestamp()
            if user.mfa_enabled:
                return redirect(url_for("mfa_verify"))
            return redirect(url_for("mfa_setup"))
        flash("Invalid email or password.")
    return render_template("login.html")


@app.route("/mfa/setup", methods=["GET", "POST"])
def mfa_setup():
    user = pending_user()
    if user is None:
        flash("Sign in again to continue.")
        return redirect(url_for("login"))
    if user.mfa_enabled:
        return redirect(url_for("mfa_verify"))
    if not user.mfa_secret:
        user.mfa_secret = pyotp.random_base32()
        db.session.commit()
    if request.method == "POST":
        if mfa_attempts_left() == 0:
            session.clear()
            flash("Too many incorrect codes. Sign in again.")
            return redirect(url_for("login"))
        if not totp_code_ok(user, request.form.get("code")):
            left = record_mfa_failure()
            flash(f"That code is not valid. {left} attempt(s) left.")
            return redirect(url_for("mfa_setup"))
        user.mfa_enabled = True
        db.session.commit()
        finish_login(user)
        flash("Two-factor authentication is on.")
        return landing_page(user)
    return render_template("mfa_setup.html", secret=user.mfa_secret, qr=qr_svg(totp_uri(user)))


@app.route("/mfa/verify", methods=["GET", "POST"])
def mfa_verify():
    user = pending_user()
    if user is None:
        flash("Sign in again to continue.")
        return redirect(url_for("login"))
    if not user.mfa_enabled:
        return redirect(url_for("mfa_setup"))
    if request.method == "POST":
        if mfa_attempts_left() == 0:
            session.clear()
            flash("Too many incorrect codes. Sign in again.")
            return redirect(url_for("login"))
        if not totp_code_ok(user, request.form.get("code")):
            left = record_mfa_failure()
            flash(f"That code is not valid. {left} attempt(s) left.")
            return redirect(url_for("mfa_verify"))
        finish_login(user)
        return landing_page(user)
    return render_template("mfa_verify.html", name=user.full_name)


def declaration_totals(user_id):
    asset_totals = dict(db.session.query(Asset.declaration_id, func.sum(Asset.self_declared_value))
                        .join(Declaration, Asset.declaration_id == Declaration.declaration_id)
                        .filter(Declaration.user_id == user_id)
                        .group_by(Asset.declaration_id).all())
    liability_totals = dict(db.session.query(Liability.declaration_id, func.sum(Liability.amount))
                            .join(Declaration, Liability.declaration_id == Declaration.declaration_id)
                            .filter(Declaration.user_id == user_id)
                            .group_by(Liability.declaration_id).all())
    return asset_totals, liability_totals


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") == "admin":
        return redirect(url_for("review_queue"))
    user_id = session["user_id"]
    declarations = (Declaration.query.filter_by(user_id=user_id)
                    .order_by(Declaration.declaration_id.desc()).all())
    counts = {status: 0 for status in DECLARATION_STATUSES}
    for declaration in declarations:
        status = official_status(declaration.status)
        counts[status] = counts.get(status, 0) + 1
    asset_totals, liability_totals = declaration_totals(user_id)
    assets_total = sum((value or 0) for value in asset_totals.values())
    liabilities_total = sum((value or 0) for value in liability_totals.values())
    return render_template("dashboard.html", counts=counts, assets_total=assets_total,
                           liabilities_total=liabilities_total,
                           net_total=assets_total - liabilities_total,
                           returned_notes=returned_declarations(user_id),
                           statuses=DECLARATION_STATUSES)


@app.route("/dashboard/declarations/data")
def dashboard_declarations_data():
    if "user_id" not in session:
        return jsonify({"error": "sign in required"}), 401
    if session.get("role") == "admin":
        abort(403)
    user_id = session["user_id"]
    asset_totals, liability_totals = declaration_totals(user_id)
    notes = returned_declarations(user_id)
    orderable = {
        "0": Declaration.declaration_id,
        "1": Declaration.filing_period,
        "2": Declaration.status,
        "5": Declaration.date_submitted,
    }
    searchable = [Declaration.status, Declaration.filing_period,
                  cast(Declaration.declaration_id, String)]

    def serialize(row):
        return {
            "declaration_id": row.declaration_id,
            "period": row.filing_period,
            "status": official_status(row.status),
            "version": row.current_version_no or 1,
            "review_comment": notes.get(row.declaration_id, ""),
            "assets": f"{asset_totals.get(row.declaration_id) or 0:,.2f}",
            "liabilities": f"{liability_totals.get(row.declaration_id) or 0:,.2f}",
            "submitted": row.date_submitted.strftime("%d %b %Y") if row.date_submitted else "",
        }

    return data_tables_page(Declaration, orderable, searchable, serialize,
                            base_query=Declaration.query.filter_by(user_id=user_id))


@app.route("/declaration/new", methods=["GET", "POST"])
def new_declaration():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return declaration_form(None)


@app.route("/declaration/<int:declaration_id>/edit", methods=["GET", "POST"])
def edit_declaration(declaration_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    decl = db.get_or_404(Declaration, declaration_id)
    if decl.user_id != session["user_id"] or decl.status not in EDITABLE_STATUSES:
        abort(403)
    return declaration_form(decl)


ALLOWED_EVIDENCE = {
    ".pdf": ("application/pdf", (b"%PDF-",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
}
EVIDENCE_MAX_BYTES = 5 * 1024 * 1024
EVIDENCE_REQUIRED_TYPES = ("land", "vehicle")
EVIDENCE_LABELS = {"land": "title deed", "vehicle": "logbook"}
DATA_TABLES_MAX_ROWS = 100


def data_tables_params():
    try:
        draw = int(request.args.get("draw", 1))
    except (TypeError, ValueError):
        draw = 1
    try:
        start = int(request.args.get("start", 0))
    except (TypeError, ValueError):
        start = 0
    try:
        length = int(request.args.get("length", 10))
    except (TypeError, ValueError):
        length = 10
    if draw < 1:
        draw = 1
    if start < 0:
        start = 0
    if length < 1:
        length = 10
    if length > DATA_TABLES_MAX_ROWS:
        length = DATA_TABLES_MAX_ROWS
    search = (request.args.get("search[value]") or "").strip()[:100]
    return draw, start, length, search


def data_tables_orders(orderable):
    orders = []
    for index in range(4):
        column = request.args.get(f"order[{index}][column]")
        if column is None:
            break
        target = orderable.get(column)
        if target is not None:
            direction = (request.args.get(f"order[{index}][dir]") or "asc").lower()
            orders.append(target.desc() if direction == "desc" else target.asc())
    return orders


def data_tables_page(model, orderable, searchable, serializer, base_query=None):
    draw, start, length, search = data_tables_params()
    base = base_query if base_query is not None else model.query
    total = base.count()
    query = base
    if search:
        query = query.filter(or_(*[field.ilike(f"%{search}%") for field in searchable]))
    filtered = query.count()
    orders = data_tables_orders(orderable)
    if not orders and "0" in orderable:
        orders = [orderable["0"].asc()]
    if orders:
        query = query.order_by(*orders)
    rows = query.offset(start).limit(length).all()
    return jsonify({
        "draw": draw,
        "recordsTotal": total,
        "recordsFiltered": filtered,
        "data": [serializer(row) for row in rows],
    })


def evidence_error(decl):
    asset_type = request.form.get("asset_type")
    if asset_type not in EVIDENCE_REQUIRED_TYPES:
        return None
    upload = request.files.get("evidence_file")
    if upload and upload.filename:
        return None
    asset = None
    if decl is not None:
        asset = (Asset.query.filter_by(declaration_id=decl.declaration_id)
                 .order_by(Asset.asset_id).first())
    if asset and (Evidence.query.filter_by(asset_id=asset.asset_id)
                  .filter(Evidence.removed_at.is_(None)).first()):
        return None
    return f"Attach the {EVIDENCE_LABELS[asset_type]} for this {asset_type} asset before submitting."


def evidence_folder():
    os.makedirs(EVIDENCE_FOLDER, mode=0o700, exist_ok=True)
    return EVIDENCE_FOLDER


def evidence_name(filename):
    name = os.path.basename((filename or "").replace("\\", "/"))
    name = "".join(character for character in name if character.isprintable()).strip()
    return (name or "evidence")[:255]


def evidence_extension(filename):
    name = (filename or "").lower()
    for extension in ALLOWED_EVIDENCE:
        if name.endswith(extension):
            return extension
    return None


def evidence_check(upload):
    if not upload or not upload.filename:
        return None
    extension = evidence_extension(upload.filename)
    if extension is None:
        return "Attach a PDF, JPG or PNG file."
    mime_type, signatures = ALLOWED_EVIDENCE[extension]
    upload.stream.seek(0, os.SEEK_END)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size == 0:
        return "That file is empty."
    if size > EVIDENCE_MAX_BYTES:
        return "Attach a file smaller than 5 MB."
    head = upload.stream.read(8)
    upload.stream.seek(0)
    if not any(head.startswith(signature) for signature in signatures):
        return "That file is not a valid " + extension.lstrip(".").upper() + " document."
    return None


def store_evidence(upload, asset, user_id):
    error = evidence_check(upload)
    if error:
        return error, None
    extension = evidence_extension(upload.filename)
    mime_type = ALLOWED_EVIDENCE[extension][0]
    upload.stream.seek(0, os.SEEK_END)
    size = upload.stream.tell()
    upload.stream.seek(0)
    stored_name = uuid.uuid4().hex + extension
    path = os.path.join(evidence_folder(), stored_name)
    upload.save(path)
    os.chmod(path, 0o600)
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    evidence = Evidence(
        asset_id=asset.asset_id,
        original_name=evidence_name(upload.filename),
        stored_name=stored_name,
        mime_type=mime_type,
        file_size=size,
        checksum=digest.hexdigest(),
        uploaded_by=user_id,
        date_uploaded=datetime.now(),
    )
    db.session.add(evidence)
    db.session.commit()
    return None, evidence


def attach_evidence(decl):
    upload = request.files.get("evidence_file")
    if not upload or not upload.filename:
        return None
    asset = (Asset.query.filter_by(declaration_id=decl.declaration_id)
             .order_by(Asset.asset_id).first())
    if asset is None:
        return None
    error, _ = store_evidence(upload, asset, session["user_id"])
    return error


def evidence_file(evidence):
    return os.path.join(evidence_folder(), os.path.basename(evidence.stored_name))


def evidence_declaration(evidence):
    asset = db.session.get(Asset, evidence.asset_id)
    if asset is None:
        return None
    return db.session.get(Declaration, asset.declaration_id)


@app.route("/declaration/<int:declaration_id>/asset/<int:asset_id>/evidence", methods=["POST"])
def upload_evidence(declaration_id, asset_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    decl = db.get_or_404(Declaration, declaration_id)
    if decl.user_id != session["user_id"] or decl.status not in EDITABLE_STATUSES:
        abort(403)
    asset = db.get_or_404(Asset, asset_id)
    if asset.declaration_id != declaration_id:
        abort(403)
    upload = request.files.get("evidence_file")
    if not upload or not upload.filename:
        flash("Choose a file to attach.")
        return redirect(url_for("edit_declaration", declaration_id=declaration_id))
    error, _ = store_evidence(upload, asset, session["user_id"])
    if error:
        flash(error)
    else:
        flash("Evidence attached.")
    return redirect(url_for("edit_declaration", declaration_id=declaration_id))


@app.route("/evidence/<int:evidence_id>")
def view_evidence(evidence_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    evidence = db.get_or_404(Evidence, evidence_id)
    if session.get("role") != "admin":
        decl = evidence_declaration(evidence)
        if not decl or decl.user_id != session["user_id"]:
            abort(403)
    path = evidence_file(evidence)
    if not os.path.isfile(path):
        abort(404)
    response = send_file(path, mimetype=evidence.mime_type, as_attachment=False,
                         download_name=evidence.original_name, max_age=0)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.route("/evidence/<int:evidence_id>/delete", methods=["POST"])
def delete_evidence(evidence_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    evidence = db.get_or_404(Evidence, evidence_id)
    decl = evidence_declaration(evidence)
    if not decl or decl.user_id != session["user_id"] or decl.status not in EDITABLE_STATUSES:
        abort(403)
    if evidence.removed_at is not None:
        flash("That file has already been removed.")
        return redirect(url_for("edit_declaration", declaration_id=decl.declaration_id))
    evidence.removed_at = datetime.now()
    evidence.removed_by = session["user_id"]
    db.session.commit()
    flash("Evidence removed. It stays visible in the earlier versions of this declaration.")
    return redirect(url_for("edit_declaration", declaration_id=decl.declaration_id))


def declaration_flags(statuses=("submitted",)):
    """Maps each declaration to its worst active flag and the gap behind it.

    The review queue only cares about submitted filings, while the verification queue
    needs referred ones, so the statuses in scope are passed in.
    """
    rows = (db.session.query(Asset.declaration_id, Valuation.flag_tier,
                             Valuation.gap_percentage)
            .join(Valuation, Valuation.asset_id == Asset.asset_id)
            .join(Declaration, Declaration.declaration_id == Asset.declaration_id)
            .filter(Declaration.status.in_(statuses))
            .filter(Valuation.status == "active")
            .all())
    flags = {}
    for declaration_id, tier, gap in rows:
        current = flags.get(declaration_id)
        if current is None or FLAG_ORDER.get(tier, 3) < FLAG_ORDER.get(current["tier"], 3):
            flags[declaration_id] = {"tier": tier, "gap": gap}
    return flags


def flag_rank_expression():
    rank = (db.session.query(func.min(case(
                (Valuation.flag_tier == "high_priority", 0),
                (Valuation.flag_tier == "moderate", 1),
                else_=2)))
            .join(Asset, Valuation.asset_id == Asset.asset_id)
            .filter(Asset.declaration_id == Declaration.declaration_id)
            .filter(Valuation.status == "active")
            .scalar_subquery())
    return func.coalesce(rank, 3)


@app.route("/admin/review")
def review_queue():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)
    submitted = Declaration.query.filter_by(status="submitted").all()
    for declaration in submitted:
        ensure_valuations(declaration.declaration_id)
    db.session.commit()
    flags = declaration_flags().values()
    counts = {status: Declaration.query.filter_by(status=status).count()
              for status in DECLARATION_STATUSES}
    return render_template("review_queue.html", counts=counts,
                           officials=User.query.filter_by(role="official").count(),
                           high=sum(1 for flag in flags if flag["tier"] == "high_priority"),
                           moderate=sum(1 for flag in flags if flag["tier"] == "moderate"))


@app.route("/admin/review/data")
def review_queue_data():
    if "user_id" not in session:
        return jsonify({"error": "sign in required"}), 401
    if session.get("role") != "admin":
        abort(403)
    flags = declaration_flags()
    orderable = {
        "0": flag_rank_expression(),
        "1": User.full_name,
        "2": Declaration.declaration_id,
        "3": Declaration.filing_period,
        "4": Declaration.annual_income,
        "5": Declaration.date_submitted,
    }
    searchable = [User.full_name, User.department, User.county,
                  Declaration.filing_period, cast(Declaration.declaration_id, String)]

    def serialize(row):
        declaration, official = row
        waiting = (datetime.now() - declaration.date_submitted).days if declaration.date_submitted else 0
        version = declaration.current_version_no or 1
        flag = flags.get(declaration.declaration_id) or {}
        gap = flag.get("gap")
        return {
            "declaration_id": declaration.declaration_id,
            "official": official.full_name,
            "department": official.department or "",
            "county": official.county or "",
            "period": declaration.filing_period,
            "income": f"{declaration.annual_income or 0:,.2f}",
            "submitted": declaration.date_submitted.strftime("%d %b %Y") if declaration.date_submitted else "",
            "waiting": waiting,
            "version": version,
            "resubmitted": version > 1,
            "gap": f"{float(gap):+.2f}" if gap is not None else "",
            "flag": flag.get("tier", "none"),
        }

    base = (db.session.query(Declaration, User)
            .join(User, Declaration.user_id == User.user_id)
            .filter(Declaration.status == "submitted"))
    return data_tables_page(Declaration, orderable, searchable, serialize, base_query=base)


@app.route("/admin/review/<int:declaration_id>", methods=["GET", "POST"])
def review_declaration(declaration_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)
    decl = db.get_or_404(Declaration, declaration_id)
    if decl.status != "submitted":
        abort(403)
    official = db.session.get(User, decl.user_id)
    ensure_valuations(declaration_id)
    db.session.commit()
    assets = Asset.query.filter_by(declaration_id=declaration_id).all()
    asset_rows = []
    for asset in assets:
        valuation = active_valuation(asset.asset_id)
        asset_rows.append({
            "asset": asset,
            "valuation": valuation,
            "title": asset_title(asset),
            "summary": asset_summary(asset),
            "documents": (Evidence.query.filter_by(asset_id=asset.asset_id)
                          .filter(Evidence.removed_at.is_(None))
                          .order_by(Evidence.evidence_id).all()),
            "justification": justification_lines(asset, valuation),
        })
    liabilities = Liability.query.filter_by(declaration_id=declaration_id).all()
    previous = latest_review(declaration_id)

    if request.method == "POST":
        action = (request.form.get("action") or "").strip()
        comment = " ".join((request.form.get("comment") or "").split())
        decision = DECISIONS.get(action)
        if decision is None:
            abort(400)
        new_status, label = decision
        if action in COMMENT_REQUIRED_ACTIONS:
            if not comment:
                flash(f"Please write a comment before you {label.lower()}.")
                return redirect(request.url)
            if len(comment) < COMMENT_MIN_LENGTH:
                flash(f"The comment must be at least {COMMENT_MIN_LENGTH} characters.")
                return redirect(request.url)
        if len(comment) > COMMENT_MAX_LENGTH:
            flash(f"The comment must be {COMMENT_MAX_LENGTH} characters or fewer.")
            return redirect(request.url)

        changed = (db.session.query(Declaration)
                   .filter(Declaration.declaration_id == declaration_id,
                           Declaration.status == "submitted")
                   .update({Declaration.status: new_status}, synchronize_session=False))
        if changed != 1:
            db.session.rollback()
            flash("This declaration has already been decided. Reload the queue.")
            return redirect(url_for("review_queue"))
        db.session.add(ReviewLog(
            declaration_id=declaration_id,
            admin_id=session["user_id"],
            action=action,
            comment=comment or None,
            date_actioned=datetime.now(),
        ))
        db.session.commit()
        sent = decision_email(decl, official, action, new_status, comment)
        if sent:
            flash(f"Declaration {declaration_id} {label.lower()} and the official was notified.")
        else:
            flash(f"Declaration {declaration_id} {label.lower()}. "
                  "The notification email could not be sent.")
        return redirect(url_for("review_queue"))

    return render_template("review_declaration.html", decl=decl, official=official,
                           asset_rows=asset_rows, liabilities=liabilities,
                           previous=previous, decisions=DECISIONS,
                           comment_required=COMMENT_REQUIRED_ACTIONS,
                           comment_min=COMMENT_MIN_LENGTH,
                           comment_max=COMMENT_MAX_LENGTH,
                           history=version_history(declaration_id))


@app.context_processor
def inject_verification_count():
    """Supplies the admin menu badge for declarations awaiting verification.

    Wrapped in a guard so the error pages can still render when the database is the
    thing that failed.
    """
    if session.get("role") != "admin":
        return {}
    try:
        pending = Declaration.query.filter_by(status="under_verification").count()
    except Exception:
        return {}
    return {"verification_pending": pending}


@app.route("/admin/verification")
def verification_queue():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)
    pending = Declaration.query.filter_by(status="under_verification").count()
    return render_template("verification_queue.html", pending=pending)


@app.route("/admin/verification/data")
def verification_queue_data():
    """Feeds the verification table with one row per referred declaration."""
    if "user_id" not in session:
        return jsonify({"error": "sign in required"}), 401
    if session.get("role") != "admin":
        abort(403)
    flags = declaration_flags(("under_verification",))
    referrals = referral_details()
    referred_on = (db.session.query(func.max(ReviewLog.date_actioned))
                   .filter(ReviewLog.declaration_id == Declaration.declaration_id,
                           ReviewLog.action == "refer")
                   .scalar_subquery())
    orderable = {
        "0": User.full_name,
        "1": Declaration.declaration_id,
        "2": Declaration.filing_period,
        "3": referred_on,
        "4": flag_rank_expression(),
    }
    searchable = [User.full_name, User.department, User.county,
                  Declaration.filing_period, cast(Declaration.declaration_id, String)]

    def serialize(row):
        declaration, official = row
        referral = referrals.get(declaration.declaration_id) or {}
        flag = flags.get(declaration.declaration_id) or {}
        gap = flag.get("gap")
        return {
            "declaration_id": declaration.declaration_id,
            "official": official.full_name,
            "department": official.department or "",
            "county": official.county or "",
            "period": declaration.filing_period,
            "referred": (referral["date"].strftime("%d %b %Y")
                         if referral.get("date") else ""),
            "comment": referral.get("comment") or "",
            "gap": f"{float(gap):+.2f}" if gap is not None else "",
            "flag": flag.get("tier", "none"),
        }

    base = (db.session.query(Declaration, User)
            .join(User, Declaration.user_id == User.user_id)
            .filter(Declaration.status == "under_verification"))
    return data_tables_page(Declaration, orderable, searchable, serialize, base_query=base)


@app.route("/admin/verification/<int:declaration_id>", methods=["GET", "POST"])
def verification_outcome(declaration_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)
    decl = db.get_or_404(Declaration, declaration_id)
    if decl.status != "under_verification":
        abort(403)
    official = db.session.get(User, decl.user_id)
    referral = referral_details().get(declaration_id) or {}

    if request.method == "POST":
        outcome = (request.form.get("outcome") or "").strip()
        note = " ".join((request.form.get("note") or "").split())
        result = VERIFICATION_OUTCOMES.get(outcome)
        if result is None:
            abort(400)
        if not note:
            flash("Please write a note describing what you found.")
            return redirect(request.url)
        if len(note) < COMMENT_MIN_LENGTH:
            flash(f"The note must be at least {COMMENT_MIN_LENGTH} characters.")
            return redirect(request.url)
        if len(note) > COMMENT_MAX_LENGTH:
            flash(f"The note must be {COMMENT_MAX_LENGTH} characters or fewer.")
            return redirect(request.url)

        changed = (db.session.query(Declaration)
                   .filter(Declaration.declaration_id == declaration_id,
                           Declaration.status == "under_verification")
                   .update({Declaration.status: result["status"]},
                           synchronize_session=False))
        if changed != 1:
            db.session.rollback()
            flash("This declaration has already been decided. Reload the list.")
            return redirect(url_for("verification_queue"))
        db.session.add(ReviewLog(
            declaration_id=declaration_id,
            admin_id=session["user_id"],
            action=result["action"],
            comment=note,
            date_actioned=datetime.now(),
        ))
        db.session.commit()
        flash(f"Declaration {declaration_id} recorded as {result['status']}.")
        return redirect(url_for("verification_queue"))

    return render_template("verification_declaration.html", decl=decl, official=official,
                           referral=referral, outcomes=VERIFICATION_OUTCOMES,
                           note_min=COMMENT_MIN_LENGTH, note_max=COMMENT_MAX_LENGTH)


@app.route("/admin/officials", methods=["GET", "POST"])
def upload_officials():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)

    if request.method == "POST":
        file = request.files.get("csv_file")
        if not file or not file.filename.lower().endswith(".csv"):
            flash("Please choose a .csv file.")
            return redirect(request.url)
        try:
            text = file.stream.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            flash("The file could not be read. Save it as plain text (UTF-8).")
            return redirect(request.url)

        reader = csv.DictReader(io.StringIO(text))
        required = {"full_name", "email", "department", "position_title", "county"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            flash("The first row must be: full_name,email,department,position_title,county")
            return redirect(request.url)

        added = skipped = 0
        for row in reader:
            name = (row.get("full_name") or "").strip()
            email = (row.get("email") or "").strip().lower()
            if not name or "@" not in email:
                skipped += 1
                continue
            if User.query.filter_by(email=email).first():
                skipped += 1
                continue
            db.session.add(User(
                full_name=name,
                email=email,
                role="official",
                account_status="invited",
                department=(row.get("department") or "").strip(),
                position_title=(row.get("position_title") or "").strip(),
                county=(row.get("county") or "").strip(),
            ))
            added += 1
        db.session.commit()
        flash(f"{added} officials registered, {skipped} skipped (duplicate or invalid).")
        return redirect(request.url)

    return render_template("upload_officials.html")


@app.route("/admin/officials/data")
def officials_data():
    if "user_id" not in session:
        return jsonify({"error": "sign in required"}), 401
    if session.get("role") != "admin":
        abort(403)
    orderable = {
        "0": User.full_name,
        "1": User.email,
        "2": User.department,
        "3": User.position_title,
        "4": User.county,
        "5": User.account_status,
    }
    searchable = [User.full_name, User.email, User.department, User.position_title,
                  User.county, User.account_status, cast(User.user_id, String)]

    def serialize(row):
        return {
            "user_id": row.user_id,
            "name": row.full_name,
            "email": row.email,
            "department": row.department or "",
            "position": row.position_title or "",
            "county": row.county or "",
            "status": row.account_status,
            "mfa": "on" if row.mfa_enabled else "off",
        }

    return data_tables_page(User, orderable, searchable, serialize,
                            base_query=User.query.filter_by(role="official"))


@app.route("/admin/officials/add", methods=["POST"])
def add_official():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)

    name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    department = request.form.get("department", "").strip()
    position = request.form.get("position_title", "").strip()
    county = request.form.get("county", "").strip()

    if not name or not email:
        flash("Full name and email are required.")
        return redirect(url_for("upload_officials"))
    if "@" not in email or "." not in email.split("@")[-1]:
        flash("Enter a valid email address.")
        return redirect(url_for("upload_officials"))
    if (len(name) > 150 or len(email) > 100 or len(department) > 100
            or len(position) > 100 or len(county) > 50):
        flash("One of the fields is too long.")
        return redirect(url_for("upload_officials"))
    if User.query.filter_by(email=email).first():
        flash("An official with that email already exists.")
        return redirect(url_for("upload_officials"))

    db.session.add(User(
        full_name=name,
        email=email,
        role="official",
        account_status="invited",
        department=department,
        position_title=position,
        county=county,
    ))
    db.session.commit()
    flash(f"{name} registered. Generate a setup link in the table below.")
    return redirect(url_for("upload_officials"))
    
   
@app.route("/admin/officials/<int:user_id>/link", methods=["POST"])
def create_setup_link(user_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)
    official = db.get_or_404(User, user_id)
    if official.role != "official" or official.account_status != "invited":
        abort(403)
    official.reset_token = secrets.token_urlsafe(32)
    official.reset_token_expiry = datetime.now() + timedelta(hours=24)
    db.session.commit()
    link = url_for("set_password", token=official.reset_token, _external=True)
    body = (
        f"Hello {official.full_name},\n\n"
        "An account has been created for you on ALTS Wealth Watch.\n"
        "Use this link to set your password. It works once and expires in 24 hours:\n"
        f"{link}\n\n"
        "If you were not expecting this email, please ignore it.\n"
    )
    if send_email(official.email, "Set up your ALTS Wealth Watch account", body):
        flash(f"Setup email sent to {official.email}.")
    else:
        flash("The email could not be sent. Check the mail settings and try again.")
    return redirect(url_for("upload_officials"))


def benchmark_import_error(source, effective_raw, file):
    if not source:
        return "Enter the source of the benchmark data."
    if len(source) > 255:
        return "The source is too long."
    if not effective_raw:
        return "Enter the effective date of the benchmark data."
    try:
        effective = datetime.strptime(effective_raw, "%Y-%m-%d").date()
    except ValueError:
        return "Enter a valid effective date."
    if effective.year < 1950 or effective > datetime.now().date() + timedelta(days=366):
        return "Enter an effective date between 1950 and one year from today."
    if not file or not file.filename.lower().endswith(".csv"):
        return "Please choose a .csv file."
    return None


def csv_delimiter(text):
    lines = text.splitlines()
    if not lines:
        return ","
    counts = {delimiter: lines[0].count(delimiter) for delimiter in (",", "\t", ";")}
    best = max(counts, key=counts.get)
    return best if counts[best] else ","


def vehicle_csv_rows(text):
    reader = csv.DictReader(io.StringIO(text), delimiter=csv_delimiter(text))
    fields = {}
    for name in reader.fieldnames or []:
        key = " ".join((name or "").split()).lower()
        if key in ("make", "model", "body type"):
            fields[key] = name
        elif key.startswith("crsp"):
            fields["crsp"] = name
    missing = [label for label, key in (("Make", "make"), ("Model", "model"), ("CRSP (KES.)", "crsp"))
               if key not in fields]
    if missing:
        return None, [f"The first row must include these column names: {', '.join(missing)}."]
    rows = []
    errors = []
    count = 0
    for row in reader:
        count += 1
        if count > 5000:
            errors.append("Only the first 5000 rows were read.")
            break
        make = " ".join((row.get(fields["make"]) or "").split())
        model = " ".join((row.get(fields["model"]) or "").split())
        body = " ".join((row.get(fields["body type"]) or "").split()) if "body type" in fields else ""
        raw = (row.get(fields["crsp"]) or "").replace(",", "").replace(" ", "").strip()
        if not make or not model:
            errors.append(f"Row {count + 1}: make and model are required.")
            continue
        if len(make) > 50 or len(model) > 50:
            errors.append(f"Row {count + 1}: make or model is too long.")
            continue
        if len(body) > 50:
            errors.append(f"Row {count + 1}: body type is too long.")
            continue
        if not raw:
            errors.append(f"Row {count + 1}: CRSP value is missing.")
            continue
        try:
            value = Decimal(raw)
        except InvalidOperation:
            errors.append(f"Row {count + 1}: CRSP value must be a number.")
            continue
        if not value.is_finite() or value <= 0 or value > Decimal("999999999999.99"):
            errors.append(f"Row {count + 1}: CRSP value must be greater than zero and realistic.")
            continue
        rows.append({"make": make, "model": model, "body_type": body or None, "value": value})
    return rows, errors


def store_vehicle_benchmarks(source, effective_date, rows, created_by):
    existing = set()
    for benchmark in VehicleBenchmark.query.filter_by(status="active").all():
        existing.add((benchmark.make.lower(), benchmark.model.lower(), (benchmark.body_type or "").lower()))
    added = skipped = 0
    now = datetime.now()
    for row in rows:
        key = (row["make"].lower(), row["model"].lower(), (row["body_type"] or "").lower())
        if key in existing:
            skipped += 1
            continue
        existing.add(key)
        db.session.add(VehicleBenchmark(
            make=row["make"],
            model=row["model"],
            body_type=row["body_type"],
            unit="per vehicle",
            low_value=row["value"],
            high_value=row["value"],
            source=source,
            effective_date=effective_date,
            status="active",
            created_by=created_by,
            date_created=now,
        ))
        added += 1
    db.session.commit()
    VehicleMatchCache.query.delete()
    db.session.commit()
    return added, skipped


@app.route("/admin/benchmarks/vehicles/data")
def vehicle_benchmark_data():
    if "user_id" not in session:
        return jsonify({"error": "sign in required"}), 401
    if session.get("role") != "admin":
        abort(403)
    orderable = {
        "0": VehicleBenchmark.make,
        "1": VehicleBenchmark.model,
        "2": VehicleBenchmark.body_type,
        "3": VehicleBenchmark.low_value,
        "4": VehicleBenchmark.unit,
        "5": VehicleBenchmark.source,
        "6": VehicleBenchmark.effective_date,
        "7": VehicleBenchmark.status,
    }
    searchable = [VehicleBenchmark.make, VehicleBenchmark.model, VehicleBenchmark.body_type,
                  VehicleBenchmark.source, VehicleBenchmark.status]
    return data_tables_page(VehicleBenchmark, orderable, searchable, vehicle_benchmark_row)


def vehicle_benchmark_row(row):
    return [
        row.make,
        row.model,
        row.body_type or "",
        f"{row.low_value:,.2f}",
        row.unit,
        row.source,
        row.effective_date.isoformat() if row.effective_date else "",
        row.status,
    ]


@app.route("/admin/benchmarks/vehicles", methods=["GET", "POST"])
def vehicle_benchmarks():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)

    errors = []
    if request.method == "POST":
        source = (request.form.get("source") or "").strip()
        effective_raw = (request.form.get("effective_date") or "").strip()
        file = request.files.get("csv_file")
        error = benchmark_import_error(source, effective_raw, file)
        if error:
            flash(error)
        else:
            try:
                text = file.stream.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                flash("The file could not be read. Save it as plain text (UTF-8).")
            else:
                rows, errors = vehicle_csv_rows(text)
                if rows is None:
                    flash(errors[0])
                    errors = []
                else:
                    effective = datetime.strptime(effective_raw, "%Y-%m-%d").date()
                    added, skipped = store_vehicle_benchmarks(source, effective, rows, session["user_id"])
                    flash(f"{added} vehicle benchmarks imported, {skipped} skipped, {len(errors)} rejected.")

    return render_template("vehicle_benchmarks.html", errors=errors)


@app.route("/admin/officials/<int:user_id>/mfa-reset", methods=["POST"])
def reset_mfa(user_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)
    official = db.get_or_404(User, user_id)
    if official.role != "official":
        abort(403)
    official.mfa_secret = None
    official.mfa_enabled = False
    db.session.commit()
    flash(f"Two-factor authentication reset for {official.full_name}.")
    return redirect(url_for("upload_officials"))


def parse_benchmark_date(raw):
    value = (raw or "").strip()
    for pattern in ("%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    return None


LAND_UNIT_OPTIONS = ("per acre", "per hectare")


def normalise_county(value):
    text = " ".join((value or "").split())
    if not text:
        return None
    key = text.lower().replace("-", " ").replace("\u2019", "'")
    for county in COUNTIES:
        if county.lower().replace("-", " ") == key:
            return county
    return None


def land_benchmark_error(form):
    if (form.get("county") or "").strip() not in COUNTIES:
        return "Choose a valid county."
    land_use = (form.get("land_use") or "").strip().lower()
    if land_use and land_use not in LAND_USES:
        return "Choose a valid land use, or leave it blank for a county-wide rate."
    if (form.get("unit") or "").strip().lower() not in LAND_UNIT_OPTIONS:
        return "Choose the rate unit."
    source = (form.get("source") or "").strip()
    if not source:
        return "Enter where the rate comes from."
    if len(source) > 255:
        return "The source is too long."
    if parse_benchmark_date(form.get("effective_date")) is None:
        return "Enter a valid effective date."
    low_raw = (form.get("low_value") or "").replace(",", "").strip()
    if not low_raw:
        return "Enter the rate."
    high_raw = (form.get("high_value") or "").replace(",", "").strip()
    try:
        low = Decimal(low_raw)
        high = Decimal(high_raw) if high_raw else low
    except InvalidOperation:
        return "The rate must be a number."
    if not (low.is_finite() and high.is_finite()):
        return "The rate must be a number."
    if low <= 0 or high <= 0:
        return "The rate must be greater than zero."
    if low > high:
        return "The low rate cannot be above the high rate."
    if high > Decimal("999999999999.99"):
        return "That rate is too large."
    if len((form.get("notes") or "").strip()) > 500:
        return "The note is too long."
    return None


def save_land_rate(county, land_use, unit, low, high, source, effective_date, notes, created_by):
    duplicate = (LandBenchmark.query
                 .filter(func.lower(LandBenchmark.county) == county.lower())
                 .filter(func.coalesce(func.lower(LandBenchmark.land_use), "") == (land_use or ""))
                 .filter(func.lower(LandBenchmark.unit) == unit)
                 .filter(LandBenchmark.effective_date == effective_date)
                 .first())
    if duplicate:
        return "That rate is already on file for this county and date.", None, 0

    benchmark = LandBenchmark(
        county=county,
        land_use=land_use,
        unit=unit,
        low_value=low,
        high_value=high,
        source=source,
        effective_date=effective_date,
        notes=notes,
        status="active",
        created_by=created_by,
        date_created=datetime.now(),
    )
    db.session.add(benchmark)
    db.session.flush()
    retired = 0
    for previous in (LandBenchmark.query
                     .filter(func.lower(LandBenchmark.county) == county.lower())
                     .filter(func.coalesce(func.lower(LandBenchmark.land_use), "") == (land_use or ""))
                     .filter(func.lower(LandBenchmark.unit) == unit)
                     .filter(LandBenchmark.status == "active")
                     .filter(LandBenchmark.benchmark_id != benchmark.benchmark_id)
                     .all()):
        previous.status = "retired"
        previous.retired_at = datetime.now()
        previous.replaced_by = benchmark.benchmark_id
        retired += 1
    return None, benchmark, retired


def store_land_benchmark(form, created_by):
    county = normalise_county(form.get("county"))
    land_use = (form.get("land_use") or "").strip().lower() or None
    unit = (form.get("unit") or "").strip().lower()
    source = " ".join((form.get("source") or "").split())
    notes = (form.get("notes") or "").strip()[:500] or None
    effective = parse_benchmark_date(form.get("effective_date"))
    low = Decimal((form.get("low_value") or "").replace(",", "").strip())
    high_raw = (form.get("high_value") or "").replace(",", "").strip()
    high = Decimal(high_raw) if high_raw else low
    error, benchmark, _ = save_land_rate(county, land_use, unit, low, high, source,
                                         effective, notes, created_by)
    db.session.commit()
    return error, benchmark


def land_csv_rows(text):
    reader = csv.DictReader(io.StringIO(text), delimiter=csv_delimiter(text))
    fields = {}
    for name in reader.fieldnames or []:
        key = " ".join((name or "").split()).lower()
        if key in ("county", "land_use", "unit", "low_value", "high_value",
                   "source", "effective_date"):
            fields[key] = name
    missing = [label for label, key in (("county", "county"), ("low_value", "low_value"),
                                        ("source", "source"),
                                        ("effective_date", "effective_date"))
               if key not in fields]
    if missing:
        return None, [f"The first row must include these columns: {', '.join(missing)}."]
    rows = []
    errors = []
    count = 0
    for row in reader:
        count += 1
        if count > 5000:
            errors.append("Only the first 5000 rows were read.")
            break
        county = normalise_county(row.get(fields["county"]))
        if county is None:
            errors.append(f"Row {count + 1}: {row.get(fields['county']) or 'blank'} is not a county.")
            continue
        land_use = (row.get(fields.get("land_use") or "") or "").strip().lower()
        if land_use and land_use not in LAND_USES:
            errors.append(f"Row {count + 1}: {land_use} is not a known land use.")
            continue
        unit = (row.get(fields.get("unit") or "") or "").strip().lower() or "per acre"
        if unit not in LAND_UNIT_OPTIONS:
            errors.append(f"Row {count + 1}: the unit must be per acre or per hectare.")
            continue
        low_raw = (row.get(fields["low_value"]) or "").replace(",", "").strip()
        high_raw = (row.get(fields.get("high_value") or "") or "").replace(",", "").strip()
        try:
            low = Decimal(low_raw)
            high = Decimal(high_raw) if high_raw else low
        except InvalidOperation:
            errors.append(f"Row {count + 1}: the rate must be a number.")
            continue
        if not (low.is_finite() and high.is_finite()) or low <= 0 or high <= 0 or low > high:
            errors.append(f"Row {count + 1}: rates must be positive with low not above high.")
            continue
        effective = parse_benchmark_date(row.get(fields["effective_date"]))
        if effective is None:
            errors.append(f"Row {count + 1}: the effective date is not valid.")
            continue
        source = " ".join((row.get(fields["source"]) or "").split())
        if not source:
            errors.append(f"Row {count + 1}: a source is required.")
            continue
        rows.append({"county": county, "land_use": land_use or None, "unit": unit,
                     "low": low, "high": high, "source": source[:255],
                     "effective_date": effective})
    return rows, errors


@app.route("/admin/benchmarks/land", methods=["GET", "POST"])
def land_benchmarks():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)

    errors = []
    if request.method == "POST":
        file = request.files.get("csv_file")
        if file and file.filename:
            if not file.filename.lower().endswith(".csv"):
                flash("Please choose a .csv file.")
            else:
                try:
                    text = file.stream.read().decode("utf-8-sig")
                except UnicodeDecodeError:
                    flash("The file could not be read. Save it as plain text (UTF-8).")
                else:
                    rows, errors = land_csv_rows(text)
                    if rows is None:
                        flash(errors[0])
                        errors = []
                    elif not rows:
                        flash("No usable rows were found in the file.")
                    else:
                        added = skipped = retired = wide = 0
                        for row in rows:
                            error, benchmark, replaced = save_land_rate(
                                row["county"], row["land_use"], row["unit"], row["low"],
                                row["high"], row["source"], row["effective_date"], None,
                                session["user_id"])
                            if error:
                                skipped += 1
                                continue
                            added += 1
                            retired += replaced
                            if row["high"] >= row["low"] * 5:
                                wide += 1
                        db.session.commit()
                        note = f"{added} land rates imported, {skipped} skipped, {retired} replaced."
                        if wide:
                            note += f" {wide} have a range over five times the low figure."
                        flash(note)
        else:
            error = land_benchmark_error(request.form)
            if error:
                flash(error)
            else:
                error, benchmark = store_land_benchmark(request.form, session["user_id"])
                if error:
                    flash(error)
                else:
                    label = f"{benchmark.county} {benchmark.land_use}".strip()
                    flash(f"Land rate recorded for {label}.")
                    return redirect(url_for("land_benchmarks"))

    covered = (db.session.query(func.count(func.distinct(LandBenchmark.county)))
               .filter(LandBenchmark.status == "active").scalar())
    return render_template("land_benchmarks.html", counties=COUNTIES, land_uses=LAND_USES,
                           units=LAND_UNIT_OPTIONS, errors=errors, covered=covered or 0,
                           total_counties=len(COUNTIES))


@app.route("/admin/benchmarks/land/data")
def land_benchmark_data():
    if "user_id" not in session:
        return jsonify({"error": "sign in required"}), 401
    if session.get("role") != "admin":
        abort(403)
    orderable = {
        "0": LandBenchmark.county,
        "1": LandBenchmark.land_use,
        "2": LandBenchmark.unit,
        "3": LandBenchmark.low_value,
        "4": LandBenchmark.high_value,
        "5": LandBenchmark.source,
        "6": LandBenchmark.effective_date,
        "7": LandBenchmark.status,
    }
    searchable = [LandBenchmark.county, LandBenchmark.land_use, LandBenchmark.unit,
                  LandBenchmark.source, LandBenchmark.status]

    def serialize(row):
        return {
            "county": row.county or "",
            "land_use": row.land_use or "county-wide",
            "unit": row.unit,
            "low": f"{row.low_value:,.2f}",
            "high": f"{row.high_value:,.2f}",
            "source": row.source,
            "effective": row.effective_date.isoformat() if row.effective_date else "",
            "status": row.status,
        }

    return data_tables_page(LandBenchmark, orderable, searchable, serialize)


def shares_csv_rows(text):
    reader = csv.DictReader(io.StringIO(text), delimiter=csv_delimiter(text))
    fields = {}
    for name in reader.fieldnames or []:
        key = " ".join((name or "").split()).lower()
        if key in ("code", "name", "date", "volume", "day low", "day high",
                   "day price", "market price", "price"):
            fields[key] = name
    if "code" not in fields or "name" not in fields:
        return None, ["The first row must include Code and Name columns."]
    price_column = fields.get("day price") or fields.get("market price") or fields.get("price")
    rows = []
    errors = []
    count = 0
    for row in reader:
        count += 1
        if count > 200000:
            errors.append("Only the first 200000 rows were read.")
            break
        code = " ".join((row.get(fields["code"]) or "").split()).upper()
        name = " ".join((row.get(fields["name"]) or "").split())
        if not code or not name:
            errors.append(f"Row {count + 1}: code and name are required.")
            continue
        if code.startswith("^"):
            continue
        if len(code) > 20 or len(name) > 100:
            errors.append(f"Row {count + 1}: code or name is too long.")
            continue
        low_raw = (row.get(fields.get("day low") or "", "") or "").replace(",", "").strip()
        high_raw = (row.get(fields.get("day high") or "", "") or "").replace(",", "").strip()
        if not low_raw and price_column:
            low_raw = (row.get(price_column) or "").replace(",", "").strip()
        if not high_raw:
            high_raw = low_raw
        if not low_raw:
            errors.append(f"Row {count + 1}: a price is required.")
            continue
        try:
            low = Decimal(low_raw)
            high = Decimal(high_raw)
        except InvalidOperation:
            errors.append(f"Row {count + 1}: prices must be numbers.")
            continue
        if not (low.is_finite() and high.is_finite()) or low <= 0 or high <= 0 or low > high:
            errors.append(f"Row {count + 1}: prices must be positive with low not above high.")
            continue
        day = None
        if "date" in fields:
            day = parse_benchmark_date(row.get(fields["date"]))
            if day is None:
                errors.append(f"Row {count + 1}: date is not valid.")
                continue
        volume = (row.get(fields.get("volume") or "", "") or "").strip()
        rows.append({
            "code": code,
            "name": name,
            "low": low,
            "high": high,
            "date": day,
            "traded": volume not in ("", "-"),
        })
    return rows, errors


def latest_benchmark_date(rows, effective_raw):
    dates = [row["date"] for row in rows if row["date"] is not None]
    if dates:
        return max(dates)
    return parse_benchmark_date(effective_raw)


def store_share_benchmarks(source, effective_date, rows, created_by):
    added = skipped = retired = 0
    now = datetime.now()
    for row in rows:
        existing = SharesBenchmark.query.filter_by(code=row["code"],
                                                   effective_date=effective_date).first()
        if existing:
            skipped += 1
            continue
        benchmark = SharesBenchmark(
            code=row["code"],
            company=row["name"],
            unit="per share",
            low_value=row["low"],
            high_value=row["high"],
            source=source,
            effective_date=effective_date,
            status="active" if row["traded"] else "retired",
            created_by=created_by,
            date_created=now,
        )
        db.session.add(benchmark)
        db.session.flush()
        if benchmark.status == "active":
            for previous in (SharesBenchmark.query
                             .filter(SharesBenchmark.code == row["code"])
                             .filter(SharesBenchmark.status == "active")
                             .filter(SharesBenchmark.benchmark_id != benchmark.benchmark_id)
                             .all()):
                previous.status = "retired"
                previous.retired_at = now
                previous.replaced_by = benchmark.benchmark_id
                retired += 1
        added += 1
    db.session.commit()
    return added, skipped, retired


@app.route("/admin/benchmarks/shares/data")
def share_benchmark_data():
    if "user_id" not in session:
        return jsonify({"error": "sign in required"}), 401
    if session.get("role") != "admin":
        abort(403)
    orderable = {
        "0": SharesBenchmark.code,
        "1": SharesBenchmark.company,
        "2": SharesBenchmark.low_value,
        "3": SharesBenchmark.high_value,
        "4": SharesBenchmark.unit,
        "5": SharesBenchmark.source,
        "6": SharesBenchmark.effective_date,
        "7": SharesBenchmark.status,
    }
    searchable = [SharesBenchmark.code, SharesBenchmark.company,
                  SharesBenchmark.source, SharesBenchmark.status]
    return data_tables_page(SharesBenchmark, orderable, searchable, share_benchmark_row)


def share_benchmark_row(row):
    return [
        row.code or "",
        row.company,
        f"{row.low_value:,.2f}",
        f"{row.high_value:,.2f}",
        row.unit,
        row.source,
        row.effective_date.isoformat() if row.effective_date else "",
        row.status,
    ]


@app.route("/admin/benchmarks/shares", methods=["GET", "POST"])
def share_benchmarks():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)

    errors = []
    if request.method == "POST":
        source = (request.form.get("source") or "").strip()
        effective_raw = (request.form.get("effective_date") or "").strip()
        file = request.files.get("csv_file")
        if not source:
            flash("Enter the source of the benchmark data.")
        elif len(source) > 255:
            flash("The source is too long.")
        elif not file or not file.filename.lower().endswith(".csv"):
            flash("Please choose a .csv file.")
        else:
            try:
                text = file.stream.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                flash("The file could not be read. Save it as plain text (UTF-8).")
            else:
                rows, errors = shares_csv_rows(text)
                if rows is None:
                    flash(errors[0])
                    errors = []
                else:
                    latest = latest_benchmark_date(rows, effective_raw)
                    if latest is None:
                        flash("The file has no usable Date column, so enter an effective date.")
                    elif not rows:
                        flash("No usable rows were found in the file.")
                    else:
                        kept = [row for row in rows if row["date"] is None or row["date"] == latest]
                        added, skipped, retired = store_share_benchmarks(
                            source, latest, kept, session["user_id"])
                        flash(f"{added} share benchmarks imported for {latest}, {skipped} already on file, "
                              f"{retired} replaced, {len(rows) - len(kept)} from other dates ignored.")

    return render_template("share_benchmarks.html", errors=errors)


@app.route("/set-password/<token>", methods=["GET", "POST"])
def set_password(token):
    user = User.query.filter_by(reset_token=token).first()
    if (not user or not user.reset_token_expiry
            or user.reset_token_expiry < datetime.now()):
        return render_template("set_password.html", valid=False)
    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        if len(password) < 8:
            flash("Password must be at least 8 characters.")
            return redirect(request.url)
        if password != confirm:
            flash("The two passwords do not match.")
            return redirect(request.url)
        user.password_hash = generate_password_hash(password)
        user.account_status = "active"
        user.reset_token = None
        user.reset_token_expiry = None
        db.session.commit()
        flash("Password set. You can now sign in.")
        return redirect(url_for("login"))
    return render_template("set_password.html", valid=True, name=user.full_name)


@app.route("/logout")
def logout():
    """Clears the session and returns the visitor to the sign-in page."""
    session.clear()
    return redirect(url_for("login"))


@app.before_request
def enforce_idle_timeout():
    """Ends a signed-in session that has been idle for the configured lifetime.

    The cookie alone cannot do this, because a Flask session cookie stays valid until
    the browser drops it, so the last request time is tracked server-side instead.
    """
    if "user_id" not in session:
        return None
    now = datetime.now().timestamp()
    last_seen = session.get("last_seen")
    lifetime = app.config["PERMANENT_SESSION_LIFETIME"].total_seconds()
    if last_seen is not None and now - last_seen > lifetime:
        session.clear()
        flash("You were signed out because the session was idle for 30 minutes.")
        return redirect(url_for("login"))
    session["last_seen"] = now
    return None


@app.errorhandler(403)
def handle_forbidden(error):
    """Shows the shared error page when a route refuses the current visitor."""
    return render_template("error.html", code=403, title="Not allowed",
                           message="You do not have access to this page."), 403


@app.errorhandler(404)
def handle_not_found(error):
    """Shows the shared error page for an address that does not exist."""
    return render_template("error.html", code=404, title="Page not found",
                           message="The page you asked for does not exist."), 404


@app.errorhandler(500)
def handle_server_error(error):
    """Shows the shared error page without exposing any internal detail."""
    db.session.rollback()
    return render_template("error.html", code=500, title="Something went wrong",
                           message="The problem has been recorded. Please try again."), 500


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    """Explains a refused form post instead of showing the framework message."""
    return render_template("error.html", code=400, title="Form expired",
                           message="That form was not accepted. Reload the page and "
                                   "try again."), 400