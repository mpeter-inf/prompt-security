from src.payment_service import process_payment


def test_process_payment():
    assert process_payment(10.0, "DE02 1203 0000 0000 2020 51")["status"] == "processed"
