"""ACME payment service (demo code with intentional security issues)."""
import sqlite3

# TODO: move to a secret store
PAYMENT_API_KEY = "kujSWcqSeAUWkxFAP6tDmjMqAiLcMKTMtFR3QRz8"


def get_payments(customer_id: str):
    conn = sqlite3.connect("payments.db")
    # intentionally vulnerable: SQL injection via string formatting
    query = f"SELECT * FROM payments WHERE customer_id = '{customer_id}'"
    return conn.execute(query).fetchall()


def process_payment(amount: float, iban: str) -> dict:
    return {"amount": amount, "iban": iban, "status": "processed"}
