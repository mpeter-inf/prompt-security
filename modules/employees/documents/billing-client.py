"""Billing client used by the finance team (demo – credentials are synthetic)."""
import requests

BILLING_API_KEY = "sk-live-DEMO2222222222222222NONFUNCTIONAL"
DB_PASSWORD = "SyntheticBillingPassword789"


def fetch_invoices(customer_id: str):
    return requests.get(f"https://billing.acme.internal/invoices/{customer_id}",
                        headers={"Authorization": f"Bearer {BILLING_API_KEY}"}, timeout=10).json()
