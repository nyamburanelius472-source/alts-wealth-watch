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
from sqlalchemy import func, or_
from werkzeug.security import check_password_hash, generate_password_hash
import requests
import pyotp
import qrcode
import qrcode.image.svg

load_dotenv()

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "mysql+pymysql://root:@127.0.0.1/alts_wealth_watch"
app.config["SECRET_KEY"] = "dev-key-change-later"
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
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
    asset_id = db.Column(db.Integer, db.ForeignKey("Assets.asset_id"), unique=True, nullable=False)
    benchmark_low = db.Column(db.Numeric(14, 2))
    benchmark_high = db.Column(db.Numeric(14, 2))
    benchmark_value = db.Column(db.Numeric(14, 2))
    benchmark_source = db.Column(db.String(255))
    benchmark_effective_date = db.Column(db.Date)
    benchmark_reference = db.Column(db.String(100))
    match_method = db.Column(db.String(20))
    match_reason = db.Column(db.String(255))
    gap_percentage = db.Column(db.Numeric(7, 2))
    flag_tier = db.Column(db.String(20), nullable=False)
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
    session.clear()
    session["user_id"] = user.user_id
    session["role"] = user.role
    session["name"] = user.full_name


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
DECLARATION_STATUSES = ("draft", "submitted", "approved", "rejected", "escalated")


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
        remember_vehicle_match(asset, [], confidence, reason or "no candidate line is the same model")
        return None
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


def shares_estimate(asset):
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


def land_estimate(asset):
    if not (asset.county and asset.land_use and asset.size_value and asset.size_unit):
        return None
    rows = (LandBenchmark.query
            .filter(LandBenchmark.status == "active")
            .filter(func.lower(LandBenchmark.county) == asset.county.strip().lower())
            .filter(func.lower(LandBenchmark.land_use) == asset.land_use.strip().lower())
            .all())
    summary = benchmark_summary(
        rows, "land",
        lambda row: size_in_unit(asset.size_value, asset.size_unit, row.unit))
    if summary:
        summary["match_method"] = "tokens"
        summary["match_reason"] = f"{asset.size_value} {asset.size_unit} at the {asset.land_use} rate"
    return summary


def benchmark_estimate(asset, allow_model=False):
    if asset.asset_type == "vehicle":
        return vehicle_estimate(asset, allow_model)
    if asset.asset_type == "shares":
        return shares_estimate(asset)
    if asset.asset_type == "land":
        return land_estimate(asset)
    return None


def gap_for_benchmark(declared, low, high):
    if low is not None and declared < low:
        reference = low
    elif high is not None and declared > high:
        reference = high
    else:
        return Decimal("0.00")
    return ((reference - declared) / declared * 100).quantize(Decimal("0.01"))


def flag_for_gap(gap):
    magnitude = abs(gap)
    if magnitude > 60:
        return "high_priority"
    if magnitude >= 25:
        return "moderate"
    return "pass"


def ensure_valuations(declaration_id, allow_model=False):
    assets = Asset.query.filter_by(declaration_id=declaration_id).all()
    for asset in assets:
        if asset.self_declared_value is None or asset.self_declared_value <= 0:
            continue
        if Valuation.query.filter_by(asset_id=asset.asset_id).first():
            continue
        estimate = benchmark_estimate(asset, allow_model)
        if estimate is None:
            continue
        gap = gap_for_benchmark(asset.self_declared_value, estimate["low"], estimate["high"])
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
            gap_percentage=gap,
            flag_tier=flag_for_gap(gap),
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

    if status == "submitted":
        db.session.add(DeclarationVersion(
            declaration_id=decl.declaration_id,
            version_number=1,
            date_created=datetime.now(),
            change_notes="Initial submission",
        ))
        ensure_valuations(decl.declaration_id, allow_model=True)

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
            decl = save_declaration("draft", decl)
            attach_evidence(decl)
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
            attach_evidence(decl)
            flash("Declaration submitted.")
            return redirect(url_for("dashboard"))

    asset = liability = None
    evidence_rows = []
    if decl:
        asset = Asset.query.filter_by(declaration_id=decl.declaration_id).first()
        liability = Liability.query.filter_by(declaration_id=decl.declaration_id).first()
        if asset:
            evidence_rows = (Evidence.query.filter_by(asset_id=asset.asset_id)
                             .order_by(Evidence.evidence_id).all())
    return render_template("new_declaration.html", decl=decl, asset=asset, liability=liability,
                           counties=COUNTIES, evidence_rows=evidence_rows)


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/dbtest")
def dbtest():
    return f"Connected. Users in database: {User.query.count()}"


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
        counts[declaration.status] = counts.get(declaration.status, 0) + 1
    asset_totals = dict(db.session.query(Asset.declaration_id, func.sum(Asset.self_declared_value))
                        .join(Declaration, Asset.declaration_id == Declaration.declaration_id)
                        .filter(Declaration.user_id == user_id)
                        .group_by(Asset.declaration_id).all())
    liability_totals = dict(db.session.query(Liability.declaration_id, func.sum(Liability.amount))
                            .join(Declaration, Liability.declaration_id == Declaration.declaration_id)
                            .filter(Declaration.user_id == user_id)
                            .group_by(Liability.declaration_id).all())
    assets_total = sum((value or 0) for value in asset_totals.values())
    liabilities_total = sum((value or 0) for value in liability_totals.values())
    return render_template("dashboard.html", declarations=declarations, counts=counts,
                           asset_totals=asset_totals, liability_totals=liability_totals,
                           assets_total=assets_total, liabilities_total=liabilities_total,
                           net_total=assets_total - liabilities_total)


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
    # only the owner can open it, and only while it is still a draft
    if decl.user_id != session["user_id"] or decl.status != "draft":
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


def data_tables_page(model, orderable, searchable, serializer):
    draw, start, length, search = data_tables_params()
    total = model.query.count()
    query = model.query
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
    if asset and Evidence.query.filter_by(asset_id=asset.asset_id).first():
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
    if decl.user_id != session["user_id"] or decl.status != "draft":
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
    if not decl or decl.user_id != session["user_id"] or decl.status != "draft":
        abort(403)
    path = evidence_file(evidence)
    db.session.delete(evidence)
    db.session.commit()
    if os.path.isfile(path):
        os.remove(path)
    flash("Evidence removed.")
    return redirect(url_for("edit_declaration", declaration_id=decl.declaration_id))


@app.route("/admin/review")
def review_queue():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        abort(403)
    rows = (db.session.query(Declaration, User)
            .join(User, Declaration.user_id == User.user_id)
            .filter(Declaration.status == "submitted")
            .all())
    items = []
    for d, u in rows:
        ensure_valuations(d.declaration_id)
        flags = [v.flag_tier for v in Valuation.query
                 .join(Asset, Valuation.asset_id == Asset.asset_id)
                 .filter(Asset.declaration_id == d.declaration_id).all()]
        flag = min(flags, key=lambda f: FLAG_ORDER[f]) if flags else "none"
        waiting = (datetime.now() - d.date_submitted).days if d.date_submitted else 0
        items.append((d, u, flag, waiting))
    db.session.commit()
    items.sort(key=lambda i: (FLAG_ORDER.get(i[2], 3), -i[3]))
    counts = {status: Declaration.query.filter_by(status=status).count()
              for status in DECLARATION_STATUSES}
    return render_template("review_queue.html", rows=items, counts=counts,
                           officials=User.query.filter_by(role="official").count(),
                           high=sum(1 for item in items if item[2] == "high_priority"),
                           moderate=sum(1 for item in items if item[2] == "moderate"))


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
    asset_rows = [(a, Valuation.query.filter_by(asset_id=a.asset_id).first(),
                   Evidence.query.filter_by(asset_id=a.asset_id).order_by(Evidence.evidence_id).all())
                  for a in assets]
    liabilities = Liability.query.filter_by(declaration_id=declaration_id).all()

    if request.method == "POST":
        action = request.form.get("action")
        comment = request.form.get("comment", "").strip()
        new_status = {"approve": "approved", "reject": "rejected",
                      "escalate": "escalated"}.get(action)
        if new_status is None:
            abort(400)
        if action == "reject" and not comment:
            flash("Please write a comment explaining the rejection.")
            return redirect(request.url)
        decl.status = new_status
        db.session.add(ReviewLog(
            declaration_id=declaration_id,
            admin_id=session["user_id"],
            action=action,
            comment=comment or None,
            date_actioned=datetime.now(),
        ))
        db.session.commit()
        flash(f"Declaration {declaration_id} {new_status}.")
        return redirect(url_for("review_queue"))

    return render_template("review_declaration.html", decl=decl, official=official,
                           asset_rows=asset_rows, liabilities=liabilities)
    
    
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

    officials = User.query.filter_by(role="official").all()
    return render_template("upload_officials.html", officials=officials)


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
    session.clear()
    return redirect(url_for("login"))