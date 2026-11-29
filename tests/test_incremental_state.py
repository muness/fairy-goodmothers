"""Synthetic tests for incremental_state. No real album or photo data."""

import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from incremental_state import LeaseLost, State  # noqa: E402

ALBUM = "albumA"
OTHER = "albumB"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def listing(n, prefix="p"):
    return [{"photo_id": "%s%02d" % (prefix, i), "photo_url": "https://example.invalid/%d" % i,
             "label": "Photo %d" % i} for i in range(n)]


def run_intake(state, album_id, fetch, owner="run", fail_on=()):
    """Reference caller loop: one fetch per photo, reusing the cache."""
    while True:
        got = state.claim_next(album_id, owner)
        if got is None:
            return
        photo, token = got
        pid = photo["photo_id"]
        try:
            path = state.cached(album_id, pid)
            if path is None:
                path = fetch(pid)
                state.record_cache(album_id, pid, path)
            if pid in fail_on:
                raise RuntimeError("synthetic failure")
            state.save_decision(album_id, pid, "no_inventory", {"notes": "synthetic"},
                                token=token)
        except RuntimeError as exc:
            state.record_failure(album_id, pid, str(exc), token=token)
            fail_on = tuple(x for x in fail_on if x != pid)  # fail once


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "state", "s.sqlite")
        self.clock = Clock()
        self.s = State(self.db, clock=self.clock)
        self.fetches = []

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()

    def fetch(self, pid):
        self.fetches.append(pid)
        path = os.path.join(self.tmp.name, pid + ".jpg")
        with open(path, "wb") as f:
            f.write(b"synthetic")
        return path

    def status(self, album_id=ALBUM):
        return {p["photo_id"]: p["status"] for p in self.s.photos(album_id)}


class ListingTests(Base):
    def test_listing_upserts_and_never_deletes(self):
        r = self.s.record_listing(ALBUM, listing(3), complete=True)
        self.assertEqual(r, {"new": 3, "known": 0, "listed": 3, "total_known": 3})
        r = self.s.record_listing(ALBUM, listing(2)[1:] + [{"photo_id": "p09"}], complete=False)
        self.assertEqual(r, {"new": 1, "known": 1, "listed": 2, "total_known": 4})
        ids = [p["photo_id"] for p in self.s.photos(ALBUM)]
        self.assertEqual(sorted(ids), ["p00", "p01", "p02", "p09"])
        first = {p["photo_id"]: p["first_seen"] for p in self.s.photos(ALBUM)}
        self.assertEqual(first["p01"], 1000.0)

    def test_rejects_links_as_ids(self):
        for bad in ("https://lh3.googleusercontent.com/x=w100", "a b", "x?y", ""):
            with self.assertRaises(ValueError):
                self.s.record_listing(ALBUM, [{"photo_id": bad}], complete=True)
        with self.assertRaises(ValueError):
            self.s.record_listing("https://photos.app.goo.gl/x", listing(1), complete=True)
        self.assertEqual(self.s.albums(), [])

    def test_durable_across_reopen(self):
        self.s.record_listing(ALBUM, listing(2), complete=True)
        self.s.save_decision(ALBUM, "p00", "item", {"item_key": "k1"})
        self.s.close()
        self.s = State(self.db, clock=self.clock)
        self.assertEqual(self.status(), {"p00": "processed", "p01": "pending"})


class IncrementalTests(Base):
    def test_second_run_makes_zero_fetches(self):
        self.s.record_listing(ALBUM, listing(5), complete=True)
        run_intake(self.s, ALBUM, self.fetch)
        self.assertEqual(len(self.fetches), 5)
        run_intake(self.s, ALBUM, self.fetch)
        self.assertEqual(len(self.fetches), 5)
        self.assertEqual(self.s.pending(ALBUM), [])

    def test_interruption_resumes_only_unfinished(self):
        self.s.record_listing(ALBUM, listing(4), complete=True)
        self.s.save_decision(ALBUM, "p00", "no_inventory", {})
        _, token = self.s.claim_next(ALBUM, "crashed-run")  # p01, never finished
        self.s.close()  # process dies holding the lease

        self.s = State(self.db, clock=self.clock)
        self.assertEqual([p["photo_id"] for p in self.s.pending(ALBUM)], ["p02", "p03"])
        self.clock.t += 601  # lease expires -> recovered
        self.assertEqual([p["photo_id"] for p in self.s.pending(ALBUM)], ["p01", "p02", "p03"])
        run_intake(self.s, ALBUM, self.fetch)
        self.assertEqual(self.fetches, ["p01", "p02", "p03"])
        with self.assertRaises(LeaseLost):  # the dead run cannot complete late
            self.s.save_decision(ALBUM, "p01", "item", {}, token=token)

    def test_failed_transaction_writes_nothing(self):
        self.s.record_listing(ALBUM, listing(1), complete=True)
        _, token = self.s.claim_next(ALBUM, "r")
        with self.assertRaises(KeyError):
            self.s.save_decision(ALBUM, "missing", "item", {}, token=token)
        with self.assertRaises(ValueError):
            self.s.save_decision(ALBUM, "p00", "dress", {}, token=token)
        self.assertEqual(self.status(), {"p00": "processing"})
        self.assertEqual(self.s.history(ALBUM, "p00"), [])


class ConcurrencyTests(Base):
    def test_claim_is_exclusive_across_connections(self):
        self.s.record_listing(ALBUM, listing(1), complete=True)
        other = State(self.db, clock=self.clock)
        try:
            self.assertIsNotNone(self.s.claim(ALBUM, "p00", "a"))
            self.assertIsNone(other.claim(ALBUM, "p00", "b"))
            with self.assertRaises(LeaseLost):
                other.save_decision(ALBUM, "p00", "item", {})
        finally:
            other.close()

    def test_parallel_runs_fetch_each_photo_once(self):
        self.s.record_listing(ALBUM, listing(20), complete=True)
        states = [State(self.db, clock=self.clock) for _ in range(4)]
        lock = threading.Lock()

        def fetch(pid):
            with lock:
                return self.fetch(pid)

        threads = [threading.Thread(target=run_intake, args=(st, ALBUM, fetch, "w%d" % i))
                   for i, st in enumerate(states)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for st in states:
            st.close()
        self.assertEqual(sorted(self.fetches), sorted(p["photo_id"] for p in listing(20)))
        self.assertEqual(set(self.status().values()), {"processed"})

    def test_stolen_lease_cannot_complete(self):
        self.s.record_listing(ALBUM, listing(1), complete=True)
        old = self.s.claim(ALBUM, "p00", "slow")
        self.clock.t += 601
        new = self.s.claim(ALBUM, "p00", "fast")
        with self.assertRaises(LeaseLost):
            self.s.heartbeat(ALBUM, "p00", old)
        with self.assertRaises(LeaseLost):
            self.s.save_decision(ALBUM, "p00", "item", {"item_key": "stale"}, token=old)
        with self.assertRaises(LeaseLost):
            self.s.record_failure(ALBUM, "p00", "x", token=old)
        self.assertFalse(self.s.release(ALBUM, "p00", old))
        self.assertEqual(self.status(), {"p00": "processing"})
        self.s.save_decision(ALBUM, "p00", "no_inventory", {}, token=new)
        self.assertEqual(self.s.photos(ALBUM)[0]["decision"], "no_inventory")
        self.assertEqual(len(self.s.history(ALBUM, "p00")), 1)


class CrossAlbumTests(Base):
    def test_same_photo_id_is_independent_per_album(self):
        self.s.record_listing(ALBUM, listing(2), complete=True)
        self.s.record_listing(OTHER, listing(2), complete=False)
        self.s.save_decision(ALBUM, "p00", "item", {"item_key": "k"})
        self.s.claim(OTHER, "p01", "r")
        self.assertEqual(self.status(ALBUM), {"p00": "processed", "p01": "pending"})
        self.assertEqual(self.status(OTHER), {"p00": "pending", "p01": "processing"})
        self.assertEqual(self.s.items(OTHER), [])
        albums = {a["album_id"]: a for a in self.s.albums()}
        self.assertEqual(albums[ALBUM]["processed"], 1)
        self.assertIsNone(albums[OTHER]["last_complete_listing_at"])


class RetryTests(Base):
    def test_failure_stays_pending_and_retries(self):
        self.s.record_listing(ALBUM, listing(3), complete=True)
        run_intake(self.s, ALBUM, self.fetch, fail_on=("p01",))
        p01 = [p for p in self.s.photos(ALBUM) if p["photo_id"] == "p01"][0]
        self.assertEqual(p01["status"], "processed")
        self.assertEqual(p01["attempts"], 1)
        self.assertEqual(p01["last_error"], "synthetic failure")
        self.assertEqual(self.fetches, ["p00", "p01", "p02"])  # retry reused cache

    def test_failure_never_marks_processed(self):
        self.s.record_listing(ALBUM, listing(1), complete=True)
        self.s.record_failure(ALBUM, "p00", "boom")
        self.s.record_failure(ALBUM, "p00", "boom")
        self.assertEqual(self.status(), {"p00": "pending"})
        self.assertEqual(self.s.photos(ALBUM)[0]["attempts"], 2)

    def test_forced_retry_fetches_exactly_once(self):
        self.s.record_listing(ALBUM, listing(3), complete=True)
        run_intake(self.s, ALBUM, self.fetch)
        self.s.reopen(ALBUM, "p02")
        run_intake(self.s, ALBUM, self.fetch)
        self.assertEqual(self.fetches, ["p00", "p01", "p02", "p02"])
        self.s.reopen(ALBUM, "p01", keep_cache=True)
        run_intake(self.s, ALBUM, self.fetch)
        self.assertEqual(len(self.fetches), 4)

    def test_review_state_is_intentional(self):
        self.s.record_listing(ALBUM, listing(2), complete=True)
        self.s.save_decision(ALBUM, "p00", "needs_review", {"notes": "blurry tag"})
        self.assertEqual(self.status(), {"p00": "review", "p01": "pending"})
        self.assertEqual([p["photo_id"] for p in self.s.pending(ALBUM)], ["p01"])
        self.s.reopen(ALBUM, "p00")
        self.assertIn("p00", [p["photo_id"] for p in self.s.pending(ALBUM)])


class AssociationTests(Base):
    def test_items_and_user_correction_survive_runs(self):
        self.s.record_listing(ALBUM, listing(4), complete=True)
        self.s.save_item(ALBUM, "k1", {"size": "8"})
        self.s.save_decision(ALBUM, "p00", "item", {"item_key": "k1", "role": "front"})
        self.s.save_decision(ALBUM, "p01", "item", {"item_key": "k1", "role": "tag"})
        self.s.save_decision(ALBUM, "p02", "item", {"item_key": "k2", "role": "front"})
        self.s.close()
        self.s = State(self.db, clock=self.clock)

        # User says p01 actually belongs with k2.
        self.s.save_decision(ALBUM, "p01", "item", {"item_key": "k2", "role": "tag"},
                             source="user")
        items = {i["item_key"]: i for i in self.s.items(ALBUM)}
        self.assertEqual(items["k1"]["fields"], {"size": "8"})
        self.assertEqual([p["photo_id"] for p in items["k1"]["photos"]], ["p00"])
        self.assertEqual([(p["photo_id"], p["role"]) for p in items["k2"]["photos"]],
                         [("p01", "tag"), ("p02", "front")])
        self.assertIsNone(items["k2"]["fields"])
        hist = self.s.history(ALBUM, "p01")
        self.assertEqual([(h["source"], h["observation"]["item_key"]) for h in hist],
                         [("agent", "k1"), ("user", "k2")])


if __name__ == "__main__":
    unittest.main()
