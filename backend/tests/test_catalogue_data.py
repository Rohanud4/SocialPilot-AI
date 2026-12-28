from app.models import Product, ResponseExample, Session
from app.services.catalogue_data import guidance, import_data, inr, product_answer


def test_import_idempotent_and_grounded():
    with Session.begin() as db:
        initial = db.query(Product).count()
        assert import_data(db) == (101, 206)
        assert import_data(db) == (101, 206)
        assert db.query(Product).count() == initial + 101
        assert db.query(ResponseExample).count() == 206
        assert guidance(db, "price please", "English")
        product = next(p for p in db.query(Product) if (p.details or {}).get("price"))
        assert product_answer(product, "price?", "English")
        assert not product_answer(product, "hello", "English")


def test_currency_missing_and_format():
    assert inr("₹6,999.00") == "6999.00"
    assert inr("Contact for price") == ""
