"""Checks that Nemotron/OpenRouter chunks are sent in parallel without changing the result.

    python -m unittest discover -s tests -v

No network: the request and ffmpeg are replaced.
"""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import transcribe_openrouter as tor  # noqa: E402


class ParallelChunkTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.lock = threading.Lock()
        self.running = self.peak = 0
        self.made = []

    def tearDown(self):
        self.tmpdir.cleanup()

    def fake_flac(self, audio, start, length):
        f = self.tmp / f"chunk_{start:.0f}.flac"
        f.write_bytes(b"x")
        self.made.append(f)
        return f

    def fake_request(self, key, path, model, prompt, delays=None):
        with self.lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
        start = float(path.stem.split("_", 1)[1])
        time.sleep((delays or {}).get(start, 0.05))
        with self.lock:
            self.running -= 1
        if start < 0:
            sys.exit("OpenRouter error 400: bad")
        return {"words": [{"word": f"w{start:.0f}"}], "usage": {"cost": 0.01}}

    def run_chunks(self, starts, delays=None):
        with mock.patch.object(tor, "to_mono_flac", self.fake_flac), \
             mock.patch.object(tor, "transcribe_chunk", lambda *a: self.fake_request(*a, delays=delays)), \
             mock.patch("builtins.print"):
            return tor.transcribe_chunks("key", Path("a.mp3"), "m", None, starts, max(starts) + 300)

    def test_sent_in_parallel_and_kept_in_timeline_order(self):
        starts = [0.0, 300.0, 600.0, 900.0, 1200.0, 1500.0]
        # earlier chunks finish last: the result must still be in timeline order
        delays = {0.0: 0.3, 300.0: 0.2, 600.0: 0.1, 900.0: 0.05, 1200.0: 0.05, 1500.0: 0.05}
        raws, cost = self.run_chunks(starts, delays)
        self.assertEqual([r["offset"] for r in raws], starts)
        self.assertEqual([r["response"]["words"][0]["word"] for r in raws], [f"w{s:.0f}" for s in starts])
        self.assertAlmostEqual(cost, 0.06)
        self.assertEqual(self.peak, tor.PARALLEL)   # really parallel, and never more than PARALLEL at once
        self.assertFalse([f for f in self.made if f.exists()])   # every temp chunk is deleted

    def test_a_failed_chunk_still_stops_the_run(self):
        with self.assertRaises(SystemExit):
            self.run_chunks([0.0, -300.0, 600.0])
        self.assertFalse([f for f in self.made if f.exists()])


if __name__ == "__main__":
    unittest.main()
