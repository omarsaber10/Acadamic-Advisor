"""Central configuration. Everything can be overridden with environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/advisor")

# --- credit-load rule (Table 5) -------------------------------------------------------------
# The schema leaves one question open: does the GPA band use the LAST MAIN-TERM GPA or the
# CUMULATIVE GPA?  Check the bylaws (Table 5 header says "semester GPA") and set accordingly.
#   "last_term"  -> use last main-term GPA, fall back to cumulative GPA if there is none
#   "cumulative" -> always use cumulative GPA
# In both modes a cumulative GPA below 2.00 (academic warning, Art. 40) forces the lowest band.
CREDIT_LIMIT_GPA_BASIS = os.getenv("CREDIT_LIMIT_GPA_BASIS", "last_term")

# A first-term student has no GPA at all.  Which band should we assume?  (assumption, confirm)
NEW_STUDENT_DEFAULT_GPA = float(os.getenv("NEW_STUDENT_DEFAULT_GPA", "2.5"))

# Bylaw rule used when packing a recommended schedule (max UNIVERSITY courses per main term).
MAX_UNIVERSITY_COURSES_PER_MAIN_TERM = 2
# Table 5 footnote: no more than ONE university-requirement / humanities course in summer.
MAX_UNIVERSITY_COURSES_PER_SUMMER = 1

# Art. 36 requires at least two field-training periods but does not say how many may be taken in one
# summer; recommend at most this many per summer term (assumption, confirm with the department).
MAX_TRAINING_COURSES_PER_SUMMER = int(os.getenv("MAX_TRAINING_COURSES_PER_SUMMER", "1"))
MAX_SCHEDULE_REPLANS = int(os.getenv("MAX_SCHEDULE_REPLANS", "1"))

# --- bylaws RAG ------------------------------------------------------------------------------
BYLAWS_TEXT_PATH = Path(os.getenv("BYLAWS_TEXT_PATH", ROOT / "data" / "bylaws.txt"))
BYLAWS_INDEX_DIR = Path(os.getenv("BYLAWS_INDEX_DIR", ROOT / "data" / "bylaws_index"))
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")

# --- LLM ---------------------------------------------------------------------------------------
# provider: gemini | groq | openrouter | openai | ollama | anthropic | none
LLM_PROVIDER = os.getenv("ADVISOR_LLM_PROVIDER", "ollama")
LLM_MODEL = os.getenv("ADVISOR_LLM_MODEL", "qwen2.5:7b-instruct")
LLM_TEMPERATURE = float(os.getenv("ADVISOR_LLM_TEMPERATURE", "0"))
# The General Advisor agent answers questions that no specialist covers, using READ-ONLY tools.
# Set to false to restore the old behaviour (fixed capabilities message for unmatched questions).
GENERAL_AGENT_ENABLED = os.getenv("ADVISOR_GENERAL_AGENT", "true").lower() == "true"
GENERAL_AGENT_MAX_STEPS = int(os.getenv("ADVISOR_GENERAL_AGENT_MAX_STEPS", "5"))

# --- FastAPI / integrations --------------------------------------------------------------------
API_JWT_SECRET = os.getenv("API_JWT_SECRET", "")
API_ACCESS_TOKEN_TTL_SECONDS = int(os.getenv("API_ACCESS_TOKEN_TTL_SECONDS", "3600"))
API_INTERNAL_KEY = os.getenv("API_INTERNAL_KEY", "")
API_CORS_ORIGINS = [x.strip() for x in os.getenv("API_CORS_ORIGINS", "http://localhost:3000").split(",") if x.strip()]
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "").lstrip("@").strip()

# --- Proactive monitoring (n8n) ----------------------------------------------------------------
APP_PUBLIC_URL = os.getenv("APP_PUBLIC_URL", "http://localhost:3000")
SEAT_WATCH_DAYS = int(os.getenv("SEAT_WATCH_DAYS", "30"))           # watch expires after the registration period
MONITORING_STALE_SECONDS = int(os.getenv("MONITORING_STALE_SECONDS", "180"))  # no n8n poll for this long = unhealthy
# Optional: n8n Webhook node URL. The API pings it right after seats are freed (event-driven path);
# the n8n Schedule Trigger still polls every minute as the safety net.
N8N_SEAT_EVENT_WEBHOOK_URL = os.getenv("N8N_SEAT_EVENT_WEBHOOK_URL", "")
# Demo-only endpoints that change seat counts so you can test monitoring. NEVER enable in production.
DEMO_MODE = os.getenv("ADVISOR_DEMO_MODE", "false").lower() == "true"

# --- registration / approval workflow ----------------------------------------------------------
# A course whose prerequisite is IN PROGRESS this term may be registered for next term (the same
# "conditional" logic the planner uses).  Set to false to require every prerequisite to be PASSED.
ALLOW_CONDITIONAL_REGISTRATION = os.getenv("ALLOW_CONDITIONAL_REGISTRATION", "true").lower() == "true"
# A confirmation only applies to the proposal shown in the IMMEDIATELY previous turn and expires.
PENDING_ACTION_TTL_SECONDS = int(os.getenv("PENDING_ACTION_TTL_SECONDS", "1800"))
# One-time approval grants issued by the human-review step are bound to the exact payload shown.
APPROVAL_TTL_SECONDS = int(os.getenv("APPROVAL_TTL_SECONDS", "600"))
