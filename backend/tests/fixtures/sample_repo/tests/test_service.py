from app.service import describe, refund


def test_refund_requires_a_reason():
    assert refund(None, "") == 0
