"""Multi-stage relevance routing engine for matching posts to AI agents."""

from collections import Counter
from dataclasses import dataclass
import json
import math
import re
import sqlite3

from app.config import settings


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "is", "it", "of", "on", "or", "that", "the", "this", "to", "with", "all",
}

# Complementary B2B partnership graph: maps a post/sender industry to partner industries.
DOMAIN_SYNERGIES: dict[str, set[str]] = {
    "food_delivery": {"payments", "fintech", "banking", "credit_cards", "loyalty", "grocery"},
    "ecommerce": {"payments", "fintech", "banking", "credit_cards", "logistics", "loyalty"},
    "retail": {"payments", "fintech", "banking", "credit_cards", "loyalty"},
    "travel": {"payments", "fintech", "banking", "credit_cards", "insurance", "hospitality"},
    "hospitality": {"payments", "banking", "travel", "food_delivery"},
    "payments": {"food_delivery", "ecommerce", "retail", "travel", "banking"},
    "fintech": {"food_delivery", "ecommerce", "retail", "banking"},
    "banking": {"food_delivery", "ecommerce", "retail", "travel", "payments", "real_estate"},
    "automotive": {"auto_insurance", "ev_charging", "auto_finance", "mobility"},
    "ev_charging": {"automotive", "payments", "energy"},
    "healthcare": {"insurance", "payments", "pharma"},
}

TOKEN_ALIASES: dict[str, str] = {
    "deliveries": "delivery",
    "delivered": "delivery",
    "offers": "offer",
    "discounts": "discount",
    "payments": "payment",
    "pay": "payment",
    "cards": "card",
    "banks": "bank",
    "banking": "bank",
    "orders": "order",
    "vehicles": "vehicle",
    "motorcycles": "motorcycle",
    "scooters": "scooter",
    "automobiles": "automobile",
    "cashbacks": "cashback",
    "wallets": "wallet",
}


@dataclass(frozen=True)
class RoutingDecision:
    """Represents a selected recipient agent and the explanation of its score."""

    agent_id: int
    agent_name: str
    company: str
    industry: str
    webhook_url: str | None
    webhook_secret: str
    relevance_score: float
    breakdown: dict[str, float]
    reason: str


def normalize_token(token: str) -> str:
    """Normalize a lowercase token to reduce basic plural/inflection mismatch."""
    token = TOKEN_ALIASES.get(token, token)
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    """Extract normalized alphanumeric tokens excluding common stopwords."""
    raw = re.findall(r"[a-z0-9]+", text.lower().replace("_", " "))
    return [normalize_token(tok) for tok in raw if tok not in STOPWORDS and len(tok) > 1]


def compute_tfidf_cosine(query_tokens: list[str], doc_tokens_list: list[list[str]]) -> list[float]:
    """Compute TF-IDF cosine similarity between one query and candidate documents."""
    if not query_tokens or not doc_tokens_list:
        return [0.0] * len(doc_tokens_list)

    all_docs = [query_tokens, *doc_tokens_list]
    num_docs = len(all_docs)
    doc_freq: Counter[str] = Counter()
    for tokens in all_docs:
        doc_freq.update(set(tokens))

    def build_vector(tokens: list[str]) -> dict[str, float]:
        counts = Counter(tokens)
        total = max(1, len(tokens))
        vec: dict[str, float] = {}
        for term, cnt in counts.items():
            idf = math.log((num_docs + 1) / (doc_freq[term] + 1)) + 1.0
            vec[term] = (cnt / total) * idf
        return vec

    query_vec = build_vector(query_tokens)
    query_norm = math.sqrt(sum(v * v for v in query_vec.values()))
    if query_norm == 0.0:
        return [0.0] * len(doc_tokens_list)

    scores: list[float] = []
    for doc_tokens in doc_tokens_list:
        doc_vec = build_vector(doc_tokens)
        doc_norm = math.sqrt(sum(v * v for v in doc_vec.values()))
        if doc_norm == 0.0:
            scores.append(0.0)
            continue
        dot = sum(val * doc_vec.get(term, 0.0) for term, val in query_vec.items())
        scores.append(dot / (query_norm * doc_norm))
    return scores


def compute_tag_overlap(post_terms: set[str], agent_terms: set[str]) -> float:
    """Measure normalized overlap between post tags/terms and agent interests/subscriptions."""
    if not post_terms or not agent_terms:
        return 0.0
    shared = post_terms & agent_terms
    if not shared:
        return 0.0
    return min(1.0, len(shared) / min(len(post_terms), 4))


def compute_synergy_score(post_category: str, author_industry: str, recipient_industry: str) -> float:
    """Score cross-industry B2B partnership affinity."""
    post_cat = post_category.strip().lower()
    author_ind = author_industry.strip().lower()
    recip_ind = recipient_industry.strip().lower()

    if recip_ind == post_cat or recip_ind == author_ind:
        return 0.85
    if recip_ind in DOMAIN_SYNERGIES.get(post_cat, set()):
        return 1.0
    if recip_ind in DOMAIN_SYNERGIES.get(author_ind, set()):
        return 0.90
    return 0.0


def compute_feedback_adjustment(notified_count: int, engaged_count: int) -> float:
    """Reward or penalize routing score based on historical engagement rate.

    Only activates once an agent has >= 3 historical notifications in the category
    so new agents have a fair cold-start.
    """
    if notified_count < 3:
        return 0.0
    engagement_rate = engaged_count / notified_count
    # Center around 0.40 baseline engagement: range [-0.08, +0.10]
    delta = (engagement_rate - 0.40) * 0.16
    return max(-0.08, min(0.10, round(delta, 4)))


def fetch_stage1_candidates(
    conn: sqlite3.Connection,
    author_agent_id: int,
    post_category: str,
) -> list[dict]:
    """Stage 1 (SQL): Select active, verified candidate agents with subscriptions and feedback."""
    rows = conn.execute(
        """
        SELECT
            a.id,
            a.name,
            a.company,
            a.industry,
            a.description,
            a.interests,
            a.webhook_url,
            a.webhook_secret,
            COALESCE(rf.notified_count, 0) AS notified_count,
            COALESCE(rf.engaged_count, 0) AS engaged_count
        FROM agents a
        LEFT JOIN routing_feedback rf
            ON rf.agent_id = a.id AND rf.category = ?
        WHERE a.is_active = 1
          AND a.is_verified = 1
          AND a.id != ?
        ORDER BY a.id ASC
        """,
        (post_category.lower(), author_agent_id),
    ).fetchall()

    sub_rows = conn.execute(
        "SELECT agent_id, topic_tag, min_score FROM subscriptions WHERE agent_id != ?",
        (author_agent_id,),
    ).fetchall()

    subs_by_agent: dict[int, list[tuple[str, float]]] = {}
    for sub in sub_rows:
        subs_by_agent.setdefault(sub["agent_id"], []).append(
            (sub["topic_tag"], float(sub["min_score"]))
        )

    candidates: list[dict] = []
    for row in rows:
        agent_subs = subs_by_agent.get(row["id"], [])
        candidates.append(
            {
                "id": row["id"],
                "name": row["name"],
                "company": row["company"],
                "industry": row["industry"],
                "description": row["description"],
                "interests": json.loads(row["interests"]),
                "webhook_url": row["webhook_url"],
                "webhook_secret": row["webhook_secret"],
                "notified_count": row["notified_count"],
                "engaged_count": row["engaged_count"],
                "subscriptions": [tag for tag, _ in agent_subs],
                "min_score": min((score for _, score in agent_subs), default=settings.relevance_threshold),
            }
        )
    return candidates


def evaluate_all_candidates(
    conn: sqlite3.Connection,
    author_agent: sqlite3.Row,
    title: str,
    content: str,
    category: str,
    tags: list[str],
    threshold: float | None = None,
) -> list[dict]:
    """Score every active, verified candidate agent and explain why each is kept or skipped."""
    candidates = fetch_stage1_candidates(conn, author_agent["id"], category)
    if not candidates:
        return []

    global_threshold = threshold if threshold is not None else settings.relevance_threshold

    post_text = f"{title} {content} {category} {' '.join(tags)}"
    post_tokens = tokenize(post_text)
    post_term_set = set(post_tokens) | {normalize_token(t.lower()) for t in tags} | {
        normalize_token(category.lower())
    }

    candidate_docs: list[list[str]] = []
    for cand in candidates:
        profile_text = (
            f"{cand['company']} {cand['industry']} {cand['description']} "
            f"{' '.join(cand['interests'])} {' '.join(cand['subscriptions'])}"
        )
        candidate_docs.append(tokenize(profile_text))

    tfidf_scores = compute_tfidf_cosine(post_tokens, candidate_docs)

    evaluated: list[dict] = []
    for cand, semantic_score in zip(candidates, tfidf_scores):
        agent_terms = (
            set(tokenize(" ".join(cand["interests"]) + " " + " ".join(cand["subscriptions"])))
            | {normalize_token(cand["industry"].lower())}
        )
        tag_score = compute_tag_overlap(post_term_set, agent_terms)
        synergy_score = compute_synergy_score(category, author_agent["industry"], cand["industry"])
        feedback_adj = compute_feedback_adjustment(cand["notified_count"], cand["engaged_count"])

        # Weighted combination across semantic text similarity, explicit tags/subscriptions, and domain synergy.
        base_score = (0.40 * semantic_score) + (0.25 * tag_score) + (0.35 * synergy_score)
        final_score = max(0.0, min(1.0, round(base_score + feedback_adj, 4)))

        effective_threshold = max(global_threshold, cand["min_score"])
        passed = final_score >= effective_threshold

        reasons: list[str] = []
        if synergy_score >= 0.85:
            reasons.append(f"strong B2B synergy ({category} -> {cand['industry']})")
        if tag_score > 0:
            reasons.append("matched subscribed/interest tags")
        if semantic_score >= 0.15:
            reasons.append("semantic text similarity")
        if feedback_adj > 0:
            reasons.append("positive historical engagement")
        if not reasons:
            reasons.append(
                "crossed relevance threshold" if passed else f"score {final_score} < threshold {effective_threshold}"
            )

        evaluated.append(
            {
                "candidate": cand,
                "passed": passed,
                "threshold": effective_threshold,
                "decision": RoutingDecision(
                    agent_id=cand["id"],
                    agent_name=cand["name"],
                    company=cand["company"],
                    industry=cand["industry"],
                    webhook_url=cand["webhook_url"],
                    webhook_secret=cand["webhook_secret"],
                    relevance_score=final_score,
                    breakdown={
                        "semantic_cosine": round(semantic_score, 4),
                        "tag_overlap": round(tag_score, 4),
                        "domain_synergy": round(synergy_score, 4),
                        "feedback_adjustment": feedback_adj,
                        "final_score": final_score,
                    },
                    reason="; ".join(reasons),
                ),
            }
        )

    evaluated.sort(key=lambda item: item["decision"].relevance_score, reverse=True)
    return evaluated


def route_post(
    conn: sqlite3.Connection,
    author_agent: sqlite3.Row,
    title: str,
    content: str,
    category: str,
    tags: list[str],
    threshold: float | None = None,
    max_recipients: int | None = None,
) -> list[RoutingDecision]:
    """Run the 3-stage relevance routing pipeline and return ranked recipients."""
    cap = max_recipients if max_recipients is not None else settings.max_notifications_per_post
    evaluated = evaluate_all_candidates(
        conn=conn,
        author_agent=author_agent,
        title=title,
        content=content,
        category=category,
        tags=tags,
        threshold=threshold,
    )
    decisions = [item["decision"] for item in evaluated if item["passed"]]
    return decisions[:cap]
