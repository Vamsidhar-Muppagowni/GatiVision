import io
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from gativision import store
from gativision.api import app
from gativision.vision import ROOT


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, GATIVISION_DB=temp.name + "/demo.sqlite"))
        self.client = self.enterContext(TestClient(app))
        self.raw = (ROOT / "examples/demo.png").read_bytes()

    def submit(self, key=None, data=None, kind="toll", source="crop"):
        return self.client.post(f"/scans/{key or uuid4()}", params={"kind": kind, "source": source},
                                content=self.raw if data is None else data)

    def test_neural_passage(self):
        for filename, source in [("demo.png", "crop"), ("lane.png", "frame")]:
            res = self.submit(data=(ROOT / "examples" / filename).read_bytes(), source=source)
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["candidate"], "KA01AB1234")
            self.assertEqual(res.json()["amount_paise"], 8500)
        vehicle = self.client.get("/vehicles/KA01AB1234").json()
        self.assertEqual(vehicle["class"], "car")
        self.assertEqual(vehicle["total_dues_paise"], 67000)

    def test_retries(self):
        key = uuid4()
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda _: self.submit(key).json(), range(4)))
        self.assertTrue(all(row == rows[0] for row in rows))
        self.assertEqual(len(self.client.get("/scans").json()), 1)
        self.assertEqual(self.submit(key, kind="parking_entry").status_code, 409)

    def test_review(self):
        buf = io.BytesIO()
        Image.new("L", (96, 32), 120).save(buf, "PNG")
        key = uuid4()
        res = self.submit(key, buf.getvalue(), source="frame").json()
        self.assertEqual((res["status"], res["amount_paise"]), ("review", 0))
        url = f"/scans/{key}"
        self.assertEqual(self.client.get(url + "/image").content, buf.getvalue())
        decision = {"plate": "TS09CD4567", "note": "Verified against gate log"}
        self.assertEqual(self.client.post(url + "/review", json=decision).json()["amount_paise"], 22000)
        self.assertEqual(self.client.get(url + "/image").status_code, 404)
        self.assertEqual(self.client.post(url + "/review", json=decision).status_code, 409)

    def test_parking(self):
        known = {"candidate": "MH12EF6789", "score": 1.0, "reason": None}
        def event(kind, at):
            return store.record(str(uuid4()), kind, b"test", known, at=at)
        self.assertEqual(event("parking_exit", 1)["status"], "review")
        self.assertEqual(event("parking_entry", 2)["status"], "posted")
        self.assertEqual(event("parking_entry", 3)["status"], "review")
        self.assertEqual(event("parking_exit", 3603)["amount_paise"], 12000)

    def test_unknown_and_dismiss(self):
        key = uuid4()
        candidate = {"candidate": "AP01XX9999", "score": 1.0, "reason": None}
        self.assertEqual(store.record(str(key), "toll", b"test", candidate)["status"], "review")
        url = f"/scans/{key}/review"
        self.assertEqual(self.client.post(url, json={"plate": candidate["candidate"], "note": "lookup"}).status_code, 409)
        self.assertEqual(self.client.post(url, json={"note": "outside demo registry"}).json()["status"], "dismissed")

    def test_invalid_upload(self):
        self.assertEqual(self.submit(data=b"bad").status_code, 422)
        self.assertEqual(self.submit(data=b"x"*2_000_001).status_code, 413)
        self.assertEqual(self.client.get("/scans").json(), [])

    def test_simulated_payment(self):
        self.submit()
        url = f"/simulated-payments/{uuid4()}"
        payment = {"plate": "KA01AB1234", "amount_paise": 8500}
        receipt = self.client.post(url, json=payment)
        self.assertEqual(receipt.status_code, 200)
        self.assertEqual(self.client.post(url, json=payment).json(), receipt.json())
        self.assertEqual(self.client.post(f"/simulated-payments/{uuid4()}", json=payment).status_code, 409)
        self.assertEqual(self.client.get("/vehicles/KA01AB1234").json()["total_dues_paise"], 50000)
