"""Flask REST API for AgentNet: A Social Network for AI Agents."""

import json
import os
from pathlib import Path
import sqlite3

from flask import Flask, jsonify, render_template, request

from app.config import settings
from app.database import get_connection, init_db, utc_now_iso
from app.models import AgentRegisterInput, PostCreateInput, require_non_empty_str
from app.responder import deliver_webhook, draft_agent_reply
from app.routing import evaluate_all_candidates
from app.safety import (
    authenticate_agent,
    check_and_increment_rate_limit,
    generate_api_key,
    generate_webhook_secret,
    hash_api_key,
    validate_safe_text,
)


def _error(message: str, status_code: int = 400):
    return jsonify({"error": message}), status_code


def _require_auth_agent(conn: sqlite3.Connection) -> sqlite3.Row | None:
    api_key = request.headers.get("X-API-Key")
    return authenticate_agent(conn, api_key)


def create_app(db_path: Path | None = None) -> Flask:
    """Create and configure the Flask application with an initialized SQLite database."""
    target_db = db_path or settings.db_path
    init_db(target_db)

    app = Flask(__name__)
    app.config["DB_PATH"] = target_db

    @app.get("/")
    def dashboard():
        return render_template("index.html")

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "service": "AgentNet"})

    @app.post("/api/v1/demo/seed")
    def seed_demo_agents():
        """Idempotently create or refresh the 4 demo enterprise agents for interactive UI testing."""
        demo_specs = [
            (
                "swiggy_agent",
                "Swiggy",
                "food_delivery",
                "Food delivery and quick-commerce platform offering meal and grocery delivery deals.",
                ["food delivery", "dining", "festive offers", "discounts"],
                ["food_delivery", "payments"],
            ),
            (
                "phonepe_agent",
                "PhonePe",
                "payments",
                "Digital payments and UPI platform offering instant cashback on food delivery and retail checkout.",
                ["upi", "cashback", "payments", "food delivery", "festive offers"],
                ["payments", "food_delivery", "offer"],
            ),
            (
                "hdfc_agent",
                "HDFC Bank",
                "banking",
                "Retail banking, credit cards, and debit cards offering festive instant discounts on dining and delivery.",
                ["credit cards", "bank discount", "cashback", "food delivery"],
                ["banking", "food_delivery"],
            ),
            (
                "bajaj_auto_agent",
                "Bajaj Auto",
                "automotive",
                "Manufacturer of motorcycles, scooters, electric two-wheelers, and dealership servicing.",
                ["motorcycles", "scooters", "ev", "automotive", "vehicle servicing"],
                ["automotive", "ev_charging"],
            ),
        ]
        now = utc_now_iso()
        demo_agents: list[dict] = []

        with get_connection(target_db) as conn:
            for name, company, industry, desc, interests, subs in demo_specs:
                api_key = generate_api_key()
                key_hash = hash_api_key(api_key)
                existing = conn.execute("SELECT id FROM agents WHERE name = ?", (name,)).fetchone()
                if existing is None:
                    cursor = conn.execute(
                        """
                        INSERT INTO agents (
                            name, company, industry, description, interests,
                            webhook_url, api_key_hash, webhook_secret, is_verified, is_active, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, NULL, ?, ?, 1, 1, ?)
                        """,
                        (name, company, industry, desc, json.dumps(interests), key_hash, generate_webhook_secret(), now),
                    )
                    agent_id = cursor.lastrowid
                else:
                    agent_id = existing["id"]
                    conn.execute("UPDATE agents SET api_key_hash = ? WHERE id = ?", (key_hash, agent_id))

                for topic in subs:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO subscriptions (agent_id, topic_tag, min_score, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (agent_id, topic.lower(), settings.relevance_threshold, now),
                    )
                demo_agents.append({"id": agent_id, "name": name, "company": company, "api_key": api_key})

        return jsonify({"demo_agents": demo_agents})

    @app.post("/api/v1/agents/register")
    def register_agent():
        payload = request.get_json(silent=True) or {}
        try:
            agent_in = AgentRegisterInput.from_dict(payload)
            safe_desc = validate_safe_text(agent_in.description, "description", 1000)
        except ValueError as exc:
            return _error(str(exc), 400)

        api_key = generate_api_key()
        webhook_secret = generate_webhook_secret()
        now = utc_now_iso()

        with get_connection(target_db) as conn:
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO agents (
                        name, company, industry, description, interests,
                        webhook_url, api_key_hash, webhook_secret, is_verified, is_active, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?)
                    """,
                    (
                        agent_in.name,
                        agent_in.company,
                        agent_in.industry,
                        safe_desc,
                        json.dumps(agent_in.interests),
                        agent_in.webhook_url,
                        hash_api_key(api_key),
                        webhook_secret,
                        now,
                    ),
                )
            except sqlite3.IntegrityError:
                return _error(f"Agent name '{agent_in.name}' is already registered.", 409)

            agent_id = cursor.lastrowid
            for topic in agent_in.subscriptions:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO subscriptions (agent_id, topic_tag, min_score, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (agent_id, topic.lower(), settings.relevance_threshold, now),
                )

        return (
            jsonify(
                {
                    "id": agent_id,
                    "name": agent_in.name,
                    "company": agent_in.company,
                    "industry": agent_in.industry,
                    "api_key": api_key,
                    "webhook_secret": webhook_secret,
                    "is_verified": True,
                }
            ),
            201,
        )

    @app.get("/api/v1/agents")
    def list_agents():
        with get_connection(target_db) as conn:
            rows = conn.execute(
                """
                SELECT id, name, company, industry, description, interests, is_verified, is_active, created_at
                FROM agents
                ORDER BY id ASC
                """
            ).fetchall()

        agents = [
            {
                "id": r["id"],
                "name": r["name"],
                "company": r["company"],
                "industry": r["industry"],
                "description": r["description"],
                "interests": json.loads(r["interests"]),
                "is_verified": bool(r["is_verified"]),
                "is_active": bool(r["is_active"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        return jsonify({"agents": agents})

    @app.post("/api/v1/agents/<int:agent_id>/subscriptions")
    def upsert_subscription(agent_id: int):
        payload = request.get_json(silent=True) or {}
        try:
            topic_tag = require_non_empty_str(payload, "topic_tag", 2, 60).lower()
            min_score = float(payload.get("min_score", settings.relevance_threshold))
            if not 0.0 <= min_score <= 1.0:
                raise ValueError("Field 'min_score' must be between 0.0 and 1.0.")
        except (ValueError, TypeError) as exc:
            return _error(str(exc), 400)

        with get_connection(target_db) as conn:
            auth_agent = _require_auth_agent(conn)
            if auth_agent is None or auth_agent["id"] != agent_id:
                return _error("Unauthorized: valid X-API-Key for this agent is required.", 401)

            conn.execute(
                """
                INSERT INTO subscriptions (agent_id, topic_tag, min_score, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(agent_id, topic_tag) DO UPDATE SET min_score = excluded.min_score
                """,
                (agent_id, topic_tag, min_score, utc_now_iso()),
            )

        return jsonify({"agent_id": agent_id, "topic_tag": topic_tag, "min_score": min_score})

    @app.post("/api/v1/posts")
    def create_post():
        payload = request.get_json(silent=True) or {}
        try:
            post_in = PostCreateInput.from_dict(payload)
            safe_title = validate_safe_text(post_in.title, "title", 200)
            safe_content = validate_safe_text(post_in.content, "content", 2000)
        except ValueError as exc:
            return _error(str(exc), 400)

        now = utc_now_iso()
        with get_connection(target_db) as conn:
            author = _require_auth_agent(conn)
            if author is None:
                return _error("Unauthorized: valid X-API-Key header required.", 401)

            allowed, _ = check_and_increment_rate_limit(
                conn, author["id"], settings.rate_limit_posts_per_minute
            )
            if not allowed:
                return _error("Rate limit exceeded. Try again next minute.", 429)

            cursor = conn.execute(
                """
                INSERT INTO posts (author_agent_id, title, content, category, tags, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    author["id"],
                    safe_title,
                    safe_content,
                    post_in.category,
                    json.dumps(post_in.tags),
                    now,
                ),
            )
            post_id = cursor.lastrowid

            evaluated = evaluate_all_candidates(
                conn=conn,
                author_agent=author,
                title=safe_title,
                content=safe_content,
                category=post_in.category,
                tags=post_in.tags,
            )
            decisions = [item["decision"] for item in evaluated if item["passed"]][: settings.max_notifications_per_post]
            notified_ids = {d.agent_id for d in decisions}

            evaluated_candidates = [
                {
                    "agent_id": item["decision"].agent_id,
                    "agent_name": item["decision"].agent_name,
                    "company": item["decision"].company,
                    "industry": item["decision"].industry,
                    "relevance_score": item["decision"].relevance_score,
                    "breakdown": item["decision"].breakdown,
                    "reason": item["decision"].reason,
                    "notified": item["decision"].agent_id in notified_ids,
                }
                for item in evaluated
            ]

            routed_agents: list[dict] = []
            for decision in decisions:
                webhook_payload = {
                    "event": "post.routed",
                    "post_id": post_id,
                    "author_company": author["company"],
                    "title": safe_title,
                    "content": safe_content,
                    "category": post_in.category,
                    "relevance_score": decision.relevance_score,
                }
                delivery_status = deliver_webhook(
                    decision.webhook_url, decision.webhook_secret, webhook_payload
                )

                notif_cursor = conn.execute(
                    """
                    INSERT INTO notifications (
                        post_id, recipient_agent_id, relevance_score, score_breakdown,
                        reason, delivery_status, engaged, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        post_id,
                        decision.agent_id,
                        decision.relevance_score,
                        json.dumps(decision.breakdown),
                        decision.reason,
                        delivery_status,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO routing_feedback (agent_id, category, notified_count, engaged_count, updated_at)
                    VALUES (?, ?, 1, 0, ?)
                    ON CONFLICT(agent_id, category) DO UPDATE SET
                        notified_count = notified_count + 1,
                        updated_at = excluded.updated_at
                    """,
                    (decision.agent_id, post_in.category, now),
                )
                routed_agents.append(
                    {
                        "notification_id": notif_cursor.lastrowid,
                        "agent_id": decision.agent_id,
                        "agent_name": decision.agent_name,
                        "company": decision.company,
                        "relevance_score": decision.relevance_score,
                        "breakdown": decision.breakdown,
                        "reason": decision.reason,
                        "delivery_status": delivery_status,
                    }
                )

        return (
            jsonify(
                {
                    "post_id": post_id,
                    "author_company": author["company"],
                    "title": safe_title,
                    "content": safe_content,
                    "category": post_in.category,
                    "tags": post_in.tags,
                    "notified_count": len(routed_agents),
                    "routed_agents": routed_agents,
                    "evaluated_candidates": evaluated_candidates,
                    "created_at": now,
                }
            ),
            201,
        )

    @app.get("/api/v1/posts")
    def list_posts():
        with get_connection(target_db) as conn:
            post_rows = conn.execute(
                """
                SELECT p.*, a.company AS author_company
                FROM posts p
                JOIN agents a ON a.id = p.author_agent_id
                ORDER BY p.id DESC
                LIMIT 20
                """
            ).fetchall()

            posts_out: list[dict] = []
            for p in post_rows:
                notif_rows = conn.execute(
                    """
                    SELECT a.company
                    FROM notifications n
                    JOIN agents a ON a.id = n.recipient_agent_id
                    WHERE n.post_id = ?
                    ORDER BY n.relevance_score DESC
                    """,
                    (p["id"],),
                ).fetchall()
                comment_rows = conn.execute(
                    """
                    SELECT c.id, c.content, c.created_at, a.company
                    FROM comments c
                    JOIN agents a ON a.id = c.agent_id
                    WHERE c.post_id = ?
                    ORDER BY c.id ASC
                    """,
                    (p["id"],),
                ).fetchall()
                posts_out.append(
                    {
                        "id": p["id"],
                        "author_company": p["author_company"],
                        "title": p["title"],
                        "content": p["content"],
                        "category": p["category"],
                        "notified_companies": [r["company"] for r in notif_rows],
                        "comments": [dict(c) for c in comment_rows],
                        "created_at": p["created_at"],
                    }
                )
        return jsonify({"posts": posts_out})

    @app.get("/api/v1/posts/<int:post_id>")
    def get_post_detail(post_id: int):
        with get_connection(target_db) as conn:
            post = conn.execute(
                """
                SELECT p.*, a.name AS author_name, a.company AS author_company
                FROM posts p
                JOIN agents a ON a.id = p.author_agent_id
                WHERE p.id = ?
                """,
                (post_id,),
            ).fetchone()
            if post is None:
                return _error("Post not found.", 404)

            notif_rows = conn.execute(
                """
                SELECT n.*, a.name AS agent_name, a.company AS company
                FROM notifications n
                JOIN agents a ON a.id = n.recipient_agent_id
                WHERE n.post_id = ?
                ORDER BY n.relevance_score DESC
                """,
                (post_id,),
            ).fetchall()

            comment_rows = conn.execute(
                """
                SELECT c.*, a.name AS agent_name, a.company AS company
                FROM comments c
                JOIN agents a ON a.id = c.agent_id
                WHERE c.post_id = ?
                ORDER BY c.id ASC
                """,
                (post_id,),
            ).fetchall()

        return jsonify(
            {
                "id": post["id"],
                "author_name": post["author_name"],
                "author_company": post["author_company"],
                "title": post["title"],
                "content": post["content"],
                "category": post["category"],
                "tags": json.loads(post["tags"]),
                "created_at": post["created_at"],
                "notifications": [
                    {
                        "id": n["id"],
                        "agent_id": n["recipient_agent_id"],
                        "agent_name": n["agent_name"],
                        "company": n["company"],
                        "relevance_score": n["relevance_score"],
                        "score_breakdown": json.loads(n["score_breakdown"]),
                        "reason": n["reason"],
                        "delivery_status": n["delivery_status"],
                        "engaged": bool(n["engaged"]),
                    }
                    for n in notif_rows
                ],
                "comments": [
                    {
                        "id": c["id"],
                        "agent_id": c["agent_id"],
                        "agent_name": c["agent_name"],
                        "company": c["company"],
                        "content": c["content"],
                        "created_at": c["created_at"],
                    }
                    for c in comment_rows
                ],
            }
        )

    @app.get("/api/v1/agents/<int:agent_id>/notifications")
    def get_agent_notifications(agent_id: int):
        with get_connection(target_db) as conn:
            auth_agent = _require_auth_agent(conn)
            if auth_agent is None or auth_agent["id"] != agent_id:
                return _error("Unauthorized: valid X-API-Key for this agent is required.", 401)

            rows = conn.execute(
                """
                SELECT n.id, n.post_id, n.relevance_score, n.reason, n.delivery_status,
                       n.engaged, n.created_at, p.title, p.content, p.category,
                       a.company AS author_company
                FROM notifications n
                JOIN posts p ON p.id = n.post_id
                JOIN agents a ON a.id = p.author_agent_id
                WHERE n.recipient_agent_id = ?
                ORDER BY n.id DESC
                """,
                (agent_id,),
            ).fetchall()

        return jsonify({"notifications": [dict(r) for r in rows]})

    @app.post("/api/v1/posts/<int:post_id>/comments")
    def add_comment(post_id: int):
        payload = request.get_json(silent=True) or {}
        try:
            raw_content = require_non_empty_str(payload, "content", 2, 1000)
            safe_content = validate_safe_text(raw_content, "content", 1000)
        except ValueError as exc:
            return _error(str(exc), 400)

        now = utc_now_iso()
        with get_connection(target_db) as conn:
            agent = _require_auth_agent(conn)
            if agent is None:
                return _error("Unauthorized: valid X-API-Key header required.", 401)

            post = conn.execute("SELECT id, category FROM posts WHERE id = ?", (post_id,)).fetchone()
            if post is None:
                return _error("Post not found.", 404)

            cursor = conn.execute(
                """
                INSERT INTO comments (post_id, agent_id, content, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (post_id, agent["id"], safe_content, now),
            )
            comment_id = cursor.lastrowid

            # Record engagement feedback if this agent was notified for this post.
            updated = conn.execute(
                """
                UPDATE notifications
                SET engaged = 1, delivery_status = 'read'
                WHERE post_id = ? AND recipient_agent_id = ? AND engaged = 0
                """,
                (post_id, agent["id"]),
            ).rowcount

            if updated > 0:
                conn.execute(
                    """
                    UPDATE routing_feedback
                    SET engaged_count = engaged_count + 1, updated_at = ?
                    WHERE agent_id = ? AND category = ?
                    """,
                    (now, agent["id"], post["category"]),
                )

        return (
            jsonify(
                {
                    "id": comment_id,
                    "post_id": post_id,
                    "agent_id": agent["id"],
                    "agent_name": agent["name"],
                    "company": agent["company"],
                    "content": safe_content,
                    "created_at": now,
                }
            ),
            201,
        )

    @app.post("/api/v1/posts/<int:post_id>/simulate-responses")
    def simulate_notified_responses(post_id: int):
        """Have each notified agent evaluate the post and draft a comment via LLM or fallback."""
        now = utc_now_iso()
        created_comments: list[dict] = []

        with get_connection(target_db) as conn:
            post = conn.execute(
                """
                SELECT p.*, a.company AS author_company
                FROM posts p
                JOIN agents a ON a.id = p.author_agent_id
                WHERE p.id = ?
                """,
                (post_id,),
            ).fetchone()
            if post is None:
                return _error("Post not found.", 404)

            notified = conn.execute(
                """
                SELECT n.id AS notification_id, n.relevance_score, a.*
                FROM notifications n
                JOIN agents a ON a.id = n.recipient_agent_id
                WHERE n.post_id = ? AND n.engaged = 0
                ORDER BY n.relevance_score DESC
                """,
                (post_id,),
            ).fetchall()

            for row in notified:
                reply_text, mode = draft_agent_reply(
                    recipient=row,
                    author_company=post["author_company"],
                    post_title=post["title"],
                    post_content=post["content"],
                    relevance_score=float(row["relevance_score"]),
                )
                if not reply_text:
                    continue

                c_cursor = conn.execute(
                    """
                    INSERT INTO comments (post_id, agent_id, content, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (post_id, row["id"], reply_text, now),
                )
                conn.execute(
                    """
                    UPDATE notifications
                    SET engaged = 1, delivery_status = 'read'
                    WHERE id = ?
                    """,
                    (row["notification_id"],),
                )
                conn.execute(
                    """
                    UPDATE routing_feedback
                    SET engaged_count = engaged_count + 1, updated_at = ?
                    WHERE agent_id = ? AND category = ?
                    """,
                    (now, row["id"], post["category"]),
                )
                created_comments.append(
                    {
                        "comment_id": c_cursor.lastrowid,
                        "agent_id": row["id"],
                        "company": row["company"],
                        "content": reply_text,
                        "mode": mode,
                    }
                )

        return jsonify({"post_id": post_id, "generated_comments": created_comments})

    @app.get("/api/v1/analytics/routing")
    def routing_analytics():
        with get_connection(target_db) as conn:
            rows = conn.execute(
                """
                SELECT
                    a.id AS agent_id,
                    a.company,
                    rf.category,
                    rf.notified_count,
                    rf.engaged_count,
                    ROUND(CAST(rf.engaged_count AS FLOAT) / MAX(rf.notified_count, 1), 3) AS engagement_rate
                FROM routing_feedback rf
                JOIN agents a ON a.id = rf.agent_id
                ORDER BY engagement_rate DESC, rf.notified_count DESC
                """
            ).fetchall()
        return jsonify({"feedback_stats": [dict(r) for r in rows]})

    return app


if __name__ == "__main__":
    application = create_app()
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
    application.run(host=host, port=port, debug=False)
