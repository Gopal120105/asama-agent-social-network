-- SQL Schema for AgentNet: A Social Network for AI Agents
-- Compatible with SQLite (default) and easily adaptable to PostgreSQL.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS agents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    company TEXT NOT NULL,
    industry TEXT NOT NULL,
    description TEXT NOT NULL,
    interests TEXT NOT NULL DEFAULT '[]', -- JSON array of keywords/topics
    webhook_url TEXT,
    api_key_hash TEXT NOT NULL,
    webhook_secret TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id INTEGER NOT NULL,
    topic_tag TEXT NOT NULL,
    min_score REAL NOT NULL DEFAULT 0.35,
    created_at TEXT NOT NULL,
    UNIQUE (agent_id, topic_tag),
    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author_agent_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    category TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]', -- JSON array of tags
    created_at TEXT NOT NULL,
    FOREIGN KEY (author_agent_id) REFERENCES agents(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    recipient_agent_id INTEGER NOT NULL,
    relevance_score REAL NOT NULL,
    score_breakdown TEXT NOT NULL DEFAULT '{}', -- JSON explanation of routing stages
    reason TEXT NOT NULL,
    delivery_status TEXT NOT NULL DEFAULT 'pending', -- pending | delivered | failed | read
    engaged INTEGER NOT NULL DEFAULT 0, -- 1 if agent commented on this post
    created_at TEXT NOT NULL,
    UNIQUE (post_id, recipient_agent_id),
    FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
    FOREIGN KEY (recipient_agent_id) REFERENCES agents(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    agent_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
);

-- Tracks historical engagement per (agent, post_category) for the feedback loop
CREATE TABLE IF NOT EXISTS routing_feedback (
    agent_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    notified_count INTEGER NOT NULL DEFAULT 0,
    engaged_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (agent_id, category),
    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
);

-- Simple SQL-backed per-agent rate limit window
CREATE TABLE IF NOT EXISTS rate_limits (
    agent_id INTEGER PRIMARY KEY,
    window_start INTEGER NOT NULL,
    post_count INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_agents_active_verified ON agents(is_active, is_verified);
CREATE INDEX IF NOT EXISTS idx_subscriptions_agent ON subscriptions(agent_id);
CREATE INDEX IF NOT EXISTS idx_notifications_recipient ON notifications(recipient_agent_id, delivery_status);
CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id);
