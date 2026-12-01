import pytest

from app import auth, create_app
from app.auth import create_user
from app.db import connect

PW = "test-pass-123"   # только для тестовой базы во временной папке
auth.BCRYPT_ROUNDS = 4


@pytest.fixture
def app(tmp_path):
    app = create_app({
        "DATA_DIR": tmp_path, "SECRET_KEY": "test-secret", "TESTING": True, "WTF_CSRF_ENABLED": False,
        "TELEGRAM_BOT_TOKEN": "", "BASE_URL": "https://crm.example.test", "FORM_MIN_SECONDS": 0,
    })
    conn = connect(app.config["DATABASE"])
    ids = {
        "admin": create_user(conn, "Anna Admin", "admin@t.de", PW, "admin"),
        "manager": create_user(conn, "Max Manager", "manager@t.de", PW, "manager"),
        "master1": create_user(conn, "Mira Meister", "m1@t.de", PW, "master"),
        "master2": create_user(conn, "Paul Profi", "m2@t.de", PW, "master"),
    }
    svc = {}
    for key, title, price, unit, dur in (("sofa", "Sofa", 3500, "seat", 25), ("carpet", "Teppich", 1200, "m2", 4),
                                          ("mattress", "Matratze", 5900, "piece", 40)):
        svc[key] = conn.execute(
            "INSERT INTO services(title, price_cents, unit, duration_min) VALUES (?, ?, ?, ?)",
            (title, price, unit, dur)).lastrowid
    conn.close()
    app.ids = ids
    app.svc = svc
    yield app


@pytest.fixture
def db(app):
    conn = connect(app.config["DATABASE"])
    yield conn
    conn.close()


def login(client, email):
    resp = client.post("/login", data={"email": email, "password": PW})
    assert resp.status_code == 302, resp.data
    return client


@pytest.fixture
def admin(app):
    return login(app.test_client(), "admin@t.de")


@pytest.fixture
def manager(app):
    return login(app.test_client(), "manager@t.de")


@pytest.fixture
def master1(app):
    return login(app.test_client(), "m1@t.de")


@pytest.fixture
def master2(app):
    return login(app.test_client(), "m2@t.de")


def make_lead(app, conn, phone="+4917612345678", name="Klara Kunde", services=None, source="phone"):
    from app.logic import leads as L
    with app.app_context():
        cid, _ = L.find_or_create_client(conn, name=name, phone=phone)
        return L.create_lead(conn, client_id=cid, source=source, services=services or [(app.svc["sofa"], 3)],
                             address="Am Wall 1", postal_code="28195")
