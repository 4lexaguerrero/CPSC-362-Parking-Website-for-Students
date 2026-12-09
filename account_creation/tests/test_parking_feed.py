import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import ParkingFeed, create_app
from account_creation.account_creation.accountlogic import AccountService
from account_creation.account_creation.parking import SQLiteParkingRepository
from account_creation.account_creation.storage import InMemoryUserRepository

ROWS = [{"LotID": 1, "LevelID": 0, "Available": 100, "TotalSpots": 500}]


class ParkingFeedTests(unittest.TestCase):
    def test_feed_caches_for_sixty_seconds(self):
        calls, now = [], [0.0]
        feed = ParkingFeed(lambda: calls.append(1) or ROWS, clock=lambda: now[0])
        feed.get(); feed.get()
        self.assertEqual(len(calls), 1)
        now[0] = 61
        feed.get()
        self.assertEqual(len(calls), 2)

    def test_upstream_failure_returns_502_not_a_crash(self):
        def boom():
            raise OSError("down")
        body, status = ParkingFeed(boom).get()
        self.assertEqual(status, 502)

    def test_route_serves_rows_and_pages_include_hooks(self):
        with TemporaryDirectory() as directory:
            app = create_app(
                AccountService(InMemoryUserRepository()),
                SQLiteParkingRepository(str(Path(directory) / "p.db")),
                parking_feed=ParkingFeed(lambda: ROWS),
            )
            client = app.test_client()
            response = client.get("/api/parking")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), ROWS)
            home = client.get("/").data
            self.assertIn(b'data-parking-lot="1"', home)
            self.assertIn(b"js/parking.js", home)


if __name__ == "__main__":
    unittest.main()
