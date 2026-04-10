"""
WhatsApp Handler for LP Agent
==============================

UPDATED: January 14, 2026
FIXES APPLIED:
  - Issue 3: Removed singleton pattern, agent per-request
  - Issue 2: Integrated feedback loop  
  - Issue 1: Updated prompt for graceful conversation
  - Added verbose logging for tool usage verification
  
CODE REVIEW CONFIRMED:
  - Database connection correct (Aurora, not localhost)
  - load_dotenv() present
  - Root cause was singleton pattern (now removed)
"""

from flask import Flask, request, jsonify
import requests
import psycopg2
import json
import logging
import os
from datetime import datetime, timedelta
from typing import Optional, Dict
from dotenv import load_dotenv

# Load environment variables FIRST
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Initialize Flask app
app = Flask(__name__)


# ============================================================================
# Configuration
# ============================================================================

class Config:
    """Application configuration"""
    
    # Database
    DB_CONNECTION_STRING = os.getenv(
        'DB_CONNECTION_STRING',
        f"postgresql://{os.getenv('RDS_USERNAME')}:{os.getenv('RDS_PASSWORD')}@{os.getenv('RDS_HOST')}:{os.getenv('RDS_PORT', '5432')}/{os.getenv('RDS_DATABASE', 'postgres')}"
    )
    
    # Hilos API (WhatsApp)
    HILOS_API_KEY = os.getenv('HILOS_API_KEY')
    HILOS_API_URL = os.getenv('HILOS_API_URL', 'https://api.hilos.io/v1')
    
    # OpenAI
    OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')


# ============================================================================
# Feedback Loop Infrastructure (Issue 2 Fix)
# ============================================================================

# Session cache for feedback tracking
conversation_cache = {}
CACHE_EXPIRY_HOURS = 24


def clean_expired_cache():
    """Remove cache entries older than CACHE_EXPIRY_HOURS"""
    now = datetime.now()
    expired = [phone for phone, data in conversation_cache.items() 
               if (now - data['timestamp']).total_seconds() > (CACHE_EXPIRY_HOURS * 3600)]
    
    for phone in expired:
        del conversation_cache[phone]
    
    if expired:
        logger.info(f"Cleaned {len(expired)} expired cache entries")


def store_for_feedback(phone_number: str, question: str, answer: str):
    """Store conversation for potential feedback"""
    if len(conversation_cache) > 100:
        clean_expired_cache()
    
    conversation_cache[phone_number] = {
        "question": question,
        "answer": answer,
        "timestamp": datetime.now()
    }
    logger.info(f"Stored conversation for feedback: {phone_number}")


def log_feedback_to_db(user_id: str, question: str, answer: str, rating: str) -> bool:
    """Log feedback to Aurora DB"""
    try:
        conn = psycopg2.connect(Config.DB_CONNECTION_STRING)
        cur = conn.cursor()
        
        # Create table if doesn't exist
        cur.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR(50) NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                rating VARCHAR(20) NOT NULL CHECK (rating IN ('positive', 'negative')),
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)
        
        # Insert feedback
        cur.execute("""
            INSERT INTO feedback (user_id, question, answer, rating, created_at)
            VALUES (%s, %s, %s, %s, NOW())
        """, (user_id, question, answer, rating))
        
        conn.commit()
        cur.close()
        conn.close()
        
        logger.info(f"Feedback logged for {user_id}: {rating}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to log feedback: {e}")
        return False


def log_feedback_event(from_number: str, query: str, response: str, rating: str) -> bool:
    """Log thumbs feedback to Aurora DB (feedback_events)."""
    try:
        conn = psycopg2.connect(Config.DB_CONNECTION_STRING)
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS feedback_events (
                id SERIAL PRIMARY KEY,
                from_number VARCHAR(50),
                query TEXT,
                response TEXT,
                rating VARCHAR(20),
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)

        cur.execute("""
            INSERT INTO feedback_events (from_number, query, response, rating, created_at)
            VALUES (%s, %s, %s, %s, NOW())
        """, (from_number, query, response, rating))

        conn.commit()
        cur.close()
        conn.close()
        logger.info(f"Feedback event stored: {rating} from {from_number}")
        return True
    except Exception as e:
        logger.error(f"Failed to store feedback event: {e}")
        return False


def send_feedback_buttons(phone_number: str):
    """
    Send WhatsApp interactive buttons via Hilos API
    
    Note: This is a placeholder for Hilos Interactive Messages API
    Actual implementation depends on Hilos API capabilities
    """
    if not Config.HILOS_API_KEY:
        logger.warning("HILOS_API_KEY not set - cannot send feedback buttons")
        return False
    
    # TODO: Implement Hilos Interactive Messages API when available
    # For now, this is a stub
    logger.info(f"Feedback buttons would be sent to {phone_number}")
    return True


# ============================================================================
# Health Check
# ============================================================================

@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    try:
        # Test database connection
        conn = psycopg2.connect(Config.DB_CONNECTION_STRING)
        conn.close()
        
        return jsonify({
            "status": "healthy",
            "service": "LP Agent",
            "timestamp": datetime.now().isoformat()
        }), 200
    except Exception as e:
        return jsonify({
            "status": "unhealthy",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }), 500


# ============================================================================
# WhatsApp Webhook Handler
# ============================================================================

@app.route('/webhook/hilos', methods=['POST'])
def webhook():
    """
    Handle incoming WhatsApp messages from Hilos
    
    CRITICAL FIX: Agent is initialized INSIDE this function (per-request)
    instead of globally. This ensures:
    1. Fresh agent instance on each request
    2. Updated prompt loaded after file changes + restart
    3. No stale cached agent with old prompt
    
    Why this matters:
    - Global agent = initialized once at Flask startup, never reloads
    - Per-request agent = initialized fresh, uses current LP_AGENT_MVP_PROMPT
    - Even though Python caches the MODULE, the agent CONSTRUCTOR runs fresh
    - Constructor reads current LP_AGENT_MVP_PROMPT from cached module
    
    Performance: ~100ms overhead per request (negligible vs 1-3s API calls)
    """
    try:
        raw_body = request.get_data(as_text=True) or ""
        try:
            payload = json.loads(raw_body, strict=False)
        except Exception as parse_err:
            # Fallback to Flask parser (silent)
            payload = request.get_json(silent=True) or {}
            if not payload:
                logger.error(f"Webhook bad JSON: {parse_err}; raw={raw_body[:200]}")
                return jsonify({"status": "error", "message": "Invalid JSON payload"}), 400

        logger.info(f"Received Hilos webhook: {json.dumps(payload)[:200]}...")
        
        # Extract message details
        event_type = payload.get('event')
        if event_type != 'message.received':
            return jsonify({"status": "ignored"}), 200
        
        event_data = payload.get('event_data', {})
        phone_number = (
            event_data.get('from_number')
            or event_data.get('from')
            or event_data.get('sender')
            or event_data.get('phone')
            or event_data.get('wa_id')
        )
        user_message = event_data.get('body') or event_data.get('message', '')

        if not user_message:
            logger.error("Missing message text in Hilos payload")
            return jsonify({"status": "error", "message": "Missing fields"}), 400

        if not phone_number:
            logger.warning("from_number missing in payload; using 'unknown'")
            phone_number = 'unknown'
        
        logger.info(f"Processing message from {phone_number}: {user_message}")

        # =============================
        # Text-based feedback (no buttons)
        # =============================
        msg_clean = user_message.strip().lower()
        is_thumb_up = msg_clean in {"👍", "+", "ok", "gracias", "thanks", "thumbs up", "thumbsup", "good", "bueno"}
        is_thumb_down = msg_clean in {"👎", "-", "mal", "bad", "no", "thumbs down", "thumbsdown"}
        if is_thumb_up or is_thumb_down:
            last = conversation_cache.get(phone_number)
            rating = 'thumbs_up' if is_thumb_up else 'thumbs_down'
            if last:
                log_feedback_event(phone_number, last.get('question', ''), last.get('answer', ''), rating)
                store_for_feedback(phone_number, last.get('question', ''), last.get('answer', ''))
            logger.info(f"Logged text feedback {rating} for {phone_number}")
            return jsonify({"status": "success", "message": "Thanks for the feedback!"}), 200
        
        # ===================================================================
        # CRITICAL: Create FRESH agent on EACH request (no singleton!)
        # ===================================================================
        from restricted_sql_skill import RestrictedSQLSkill
        from lp_agent_orchestrator_mvp import LPAgentSimple
        
        logger.info("Initializing fresh agent for this request...")
        sql_skill = RestrictedSQLSkill(Config.DB_CONNECTION_STRING)
        agent = LPAgentSimple(
            db_connection_string=Config.DB_CONNECTION_STRING,
            sql_skill=sql_skill,
            openai_api_key=Config.OPENAI_API_KEY
        )
        logger.info("Agent initialized successfully")
        
        # Get response from agent
        logger.info(f"Sending query to agent: {user_message}")
        agent_response = agent.run(user_message)
        logger.info(f"Agent response received (length: {len(agent_response)})")
        
        # Store for feedback (Issue 2)
        if phone_number != 'unknown':
            store_for_feedback(phone_number, user_message, agent_response)

        response_payload = {
            "status": "success",
            "message": agent_response,
            "from_number": phone_number,
            "query": user_message,
            # Optional feedback metadata for Hilos flow to render buttons
            "feedback": {
                "prompt": "Rate this answer",
                "options": [
                    {"label": "👍", "value": "thumbs_up"},
                    {"label": "👎", "value": "thumbs_down"}
                ]
            }
        }

        # Return response directly (no outbound Hilos call)
        return jsonify(response_payload), 200
        
    except Exception as e:
        logger.error(f"Webhook error: {e}", exc_info=True)
        return jsonify({"status": "error", "message": str(e)}), 500


def send_response(phone_number: str, message: str):
    """Send message via Hilos API"""
    if not Config.HILOS_API_KEY:
        logger.warning("HILOS_API_KEY not set - cannot send message")
        return False


@app.route('/feedback/hilos', methods=['POST'])
def feedback_hilos():
    """Receive thumbs feedback from Hilos buttons (if wired)."""
    data = request.get_json(force=True, silent=True) or {}
    rating = data.get('rating')
    query = data.get('query', '')
    response = data.get('response', '')
    from_number = data.get('from_number', '')

    if rating not in ['thumbs_up', 'thumbs_down', 'positive', 'negative']:
        return jsonify({"status": "error", "message": "Invalid rating"}), 400

    stored = log_feedback_event(from_number, query, response, rating)
    return jsonify({"status": "success", "stored": stored}), 200


# ============================================================================
# Startup
# ============================================================================

if __name__ == '__main__':
    # Validate environment
    if not Config.OPENAI_API_KEY:
        logger.error("OPENAI_API_KEY not set - agent will not work!")
    else:
        logger.info("OPENAI_API_KEY configured")
        
    if not Config.HILOS_API_KEY:
        logger.warning("HILOS_API_KEY not set - WhatsApp won't work")
    else:
        logger.info("HILOS_API_KEY configured")
    
    logger.info(f"DB connection: {Config.DB_CONNECTION_STRING[:50]}...")
    logger.info("Starting LP Agent MVP on port 5001...")
    logger.info("Agent initialization: PER-REQUEST (no singleton caching)")
    
    app.run(host='0.0.0.0', port=5001, debug=False)
