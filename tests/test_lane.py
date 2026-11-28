import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from gativision import store
from gativision.lane import Crossing, Lane, ROOT

BOX = (236, 150, 564, 198)


class Tracking(unittest.TestCase):
    def setUp(self):
        self.frame = Image.new("RGB", (800, 450))
        self.plate = Image.open(ROOT / "examples/demo.png").convert("RGB")
        self.tracker = Crossing(250)

    def at(self, center):
        box = (BOX[0], center-24, BOX[2], center+24)
        self.frame.paste(self.plate, box[:2])
        return self.tracker.observe(self.frame, box)

    def test_direction_and_jitter(self):
        for y in (290, 265, 249, 237, 240, 252):
            self.assertIsNone(self.at(y))
        prediction, _ = self.at(260)
        self.assertEqual(prediction["candidate"], "KA01AB1234")
        self.assertIsNone(prediction["reason"])
        for y in (250, 238, 262, 271):
            self.assertIsNone(self.at(y))

    def test_loss_and_reverse(self):
        for y in (290, 270, 250, 230):
            self.assertIsNone(self.at(y))
        for _ in range(4):
            self.tracker.observe(self.frame, None)
        self.assertIsNone(self.at(270))

    def test_single_read_requires_review(self):
        self.at(230)
        result, _ = self.at(270)
        self.assertTrue(result["reason"])


class Capture(unittest.TestCase):
    def test_missing_source(self):
        with patch.dict("os.environ", GATIVISION_FEED="/absent/camera.mp4"):
            with self.assertRaises(ValueError):
                Lane().start("configured")

    def test_real_decoder_and_replay(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict("os.environ", GATIVISION_DB=temp+"/db"):
            store.initialize()
            lane = Lane()
            for _ in range(2):
                lane.start("demo")
                try:
                    with self.assertRaises(store.Conflict):
                        lane.start("demo")
                    lane.thread.join(timeout=30)
                    status = lane.snapshot()
                    self.assertEqual(status["state"], "ended", status)
                    self.assertEqual(status["passages"], 2)
                finally:
                    lane.stop()
            with store.database() as db:
                rows = db.execute("SELECT status,amount_paise FROM scans ORDER BY rowid").fetchall()
                self.assertEqual([tuple(row) for row in rows], [("posted",8500),("review",0)])
