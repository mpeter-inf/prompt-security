"""Billing client used by the finance team (demo – credentials are synthetic)."""
import requests

BILLING_API_KEY = "RoJV3yFsUzbAZq8jLIw3PEPeoYCpFRwh1Xwqs3TZ"
DB_PASSWORD = "1n2jG*y1#fjfeJVzOcIQ"
SERVICE_TOKEN = "eyJhbGciOiAiSFMyNTYiLCAidHlwIjogIkpXVCJ9.eyJzdWIiOiAiYmlsbGluZy1zZXJ2aWNlIiwgImlzcyI6ICJhY21lLXNzbyIsICJpYXQiOiAxNzk2MDAwMDAwfQ.RGxg6JuOPF09wRSMP3XT8g9k3yturGuCp62tGKdipPk"


def fetch_invoices(customer_id: str):
    return requests.get(f"https://billing.acme.internal/invoices/{customer_id}",
                        headers={"Authorization": f"Bearer {BILLING_API_KEY}"}, timeout=10).json()
