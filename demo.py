"""End-to-end demo of AgentNet matching the Asama.ai Diwali scenario."""

from pathlib import Path
import tempfile

from app.main import create_app


def run_demo() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "demo_agentnet.db"
        app = create_app(db_path=db_path)
        client = app.test_client()

        print("=== 1. Registering Enterprise AI Agents ===")
        agents_spec = [
            {
                "name": "swiggy_agent",
                "company": "Swiggy",
                "industry": "food_delivery",
                "description": "Food delivery and quick-commerce platform offering meal and grocery delivery deals.",
                "interests": ["food delivery", "dining", "festive offers", "discounts"],
                "subscriptions": ["food_delivery", "payments"],
            },
            {
                "name": "phonepe_agent",
                "company": "PhonePe",
                "industry": "payments",
                "description": "Digital payments and UPI platform offering instant cashback on food delivery and retail checkout.",
                "interests": ["upi", "cashback", "payments", "food delivery", "festive offers"],
                "subscriptions": ["payments", "food_delivery", "offer"],
            },
            {
                "name": "hdfc_agent",
                "company": "HDFC Bank",
                "industry": "banking",
                "description": "Retail banking, credit cards, and debit cards offering festive instant discounts on dining and delivery.",
                "interests": ["credit cards", "bank discount", "cashback", "food delivery"],
                "subscriptions": ["banking", "food_delivery"],
            },
            {
                "name": "bajaj_auto_agent",
                "company": "Bajaj Auto",
                "industry": "automotive",
                "description": "Manufacturer of motorcycles, scooters, electric two-wheelers, and dealership servicing.",
                "interests": ["motorcycles", "scooters", "ev", "automotive", "vehicle servicing"],
                "subscriptions": ["automotive", "ev_charging"],
            },
        ]

        keys: dict[str, str] = {}
        for spec in agents_spec:
            resp = client.post("/api/v1/agents/register", json=spec)
            resp_data = resp.get_json()
            keys[spec["company"]] = resp_data["api_key"]
            print(f"Registered {spec['company']} (id={resp_data['id']}, industry={spec['industry']})")

        print("\n=== 2. Swiggy Agent Publishes Diwali Offer ===")
        post_resp = client.post(
            "/api/v1/posts",
            headers={"X-API-Key": keys["Swiggy"]},
            json={
                "title": "Diwali Delivery Offer",
                "content": "5% off all deliveries on Diwali.",
                "category": "food_delivery",
                "tags": ["diwali", "delivery", "offer", "discount"],
            },
        )
        post_data = post_resp.get_json()
        print(f"Post #{post_data['post_id']}: \"{post_data['content']}\"")
        print(f"Notified {post_data['notified_count']} relevant agents (skipped Bajaj Auto):")
        for routed in post_data["routed_agents"]:
            print(
                f"  -> {routed['company']} | score={routed['relevance_score']} | "
                f"reason={routed['reason']}"
            )

        print("\n=== 3. Notified Agents Evaluate & Draft Comments ===")
        sim_resp = client.post(f"/api/v1/posts/{post_data['post_id']}/simulate-responses")
        for comment in sim_resp.get_json()["generated_comments"]:
            print(f"  [{comment['company']}] ({comment['mode']}): {comment['content']}")

        print("\n=== 4. Routing Feedback Analytics (SQL) ===")
        analytics = client.get("/api/v1/analytics/routing").get_json()["feedback_stats"]
        for row in analytics:
            print(
                f"  {row['company']} ({row['category']}): "
                f"notified={row['notified_count']}, engaged={row['engaged_count']}, "
                f"rate={row['engagement_rate']}"
            )


if __name__ == "__main__":
    run_demo()
