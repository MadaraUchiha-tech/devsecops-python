"""Simultaneous bookings on real PostgreSQL. SQLite can't show this race, so the test needs POSTGRES_TEST_URL."""

import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, get_db
from app.main import app

POSTGRES_URL = os.getenv("POSTGRES_TEST_URL")
REQUESTS = 20

pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="POSTGRES_TEST_URL is not set")


@pytest.fixture()
def pg_client():
    engine = create_engine(POSTGRES_URL, pool_size=REQUESTS)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        with session() as db:
            yield db

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_simultaneous_bookings_take_the_slot_once(pg_client):
    doctor = pg_client.post(
        "/api/doctors", json={"full_name": "Dr. Test House", "specialty": "Cardiology", "room": "12"}
    ).json()
    patient = pg_client.post(
        "/api/patients", json={"full_name": "Jane Patient", "email": "jane@example.com", "phone": "555"}
    ).json()

    for day in range(1, 11):
        start_together = Barrier(REQUESTS)

        def book(_, day=day, start_together=start_together):
            start_together.wait()
            return pg_client.post(
                "/api/appointments",
                json={
                    "patient_id": patient["id"],
                    "doctor_id": doctor["id"],
                    "scheduled_at": f"2030-01-{day:02d}T10:00:00Z",
                    "duration_minutes": 30,
                    "reason": "Consultation",
                },
            ).status_code

        with ThreadPoolExecutor(REQUESTS) as pool:
            assert Counter(pool.map(book, range(REQUESTS))) == {201: 1, 409: REQUESTS - 1}
