"""Showcase live traffic (SHOWCASE=true): sample agent payments keep arriving while the server is awake.

The web server calls `LiveTraffic.tick()` every few seconds (main._showcase_traffic). Payments arrive at the
history's everyday pace, and every 20 to 60 seconds while someone has the console's live feed open, so a
visitor watches decisions come in. The fictional reviewer answers approvals within about two minutes.

Unlike the history (services/showcase_history.py) this runs at real time, with no moved clock, so it is safe
inside the server. Same pipeline, source and rules: nobody is emailed and orders are always simulated.
"""
from __future__ import annotations

import heapq
import random
from datetime import datetime, timedelta

from app import db
from app.db import utcnow
from app.models import PaymentStatus
from app.services import showcase_history as history
from app.services.events import bus

TICK_SECONDS = 5
WATCHED_GAP = (20, 60)    # seconds between payments while someone watches
REVIEW_DELAY = (45, 120)  # seconds until the reviewer answers an approval
REVIEWED = 0.85           # the rest wait until they expire, as some real approvals do


def someone_watching() -> bool:
    """Whether a console has the live feed open (on this server process)."""
    return bus.subscriber_count > 0


class LiveTraffic:
    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.queue: list[tuple] = []  # (due, seq, kind, item), soonest first
        self.seq = 0
        self.next_arrival: datetime | None = None

    def _push(self, due: datetime, kind: str, item) -> None:
        heapq.heappush(self.queue, (due, self.seq, kind, item))
        self.seq += 1

    def _gap(self, now: datetime, watched: bool) -> timedelta:
        if watched:
            return timedelta(seconds=self.rng.uniform(*WATCHED_GAP))
        return history.arrival_gap(self.rng, now)

    def tick(self, now: datetime | None = None, watched: bool = False) -> int:
        """Do whatever is due by `now`: a new agent payment, a retry, a review. Returns payments made."""
        now = now or utcnow()
        soon = now + timedelta(seconds=WATCHED_GAP[1])
        if self.next_arrival is None or (watched and self.next_arrival > soon):  # someone just started watching
            self.next_arrival = now + self._gap(now, watched)
        if now >= self.next_arrival:
            self.next_arrival = now + self._gap(now, watched)
            with db.session_scope() as session:
                world = history.load_world(session)  # fresh: an admin may have changed the policies
            if world.mandates and world.merchants:
                for at, req in history.attempt(self.rng, world, now):
                    self._push(at, "pay", (world, req))

        added = 0
        while self.queue and self.queue[0][0] <= now:
            due, _, kind, item = heapq.heappop(self.queue)
            if kind == "review":
                history.review(self.rng, item)
                continue
            payment = history.pay(self.rng, item[0], due, item[1])
            if payment is None:
                continue
            added += 1
            if payment.status == PaymentStatus.PENDING_APPROVAL and self.rng.random() < REVIEWED:
                self._push(now + timedelta(seconds=self.rng.uniform(*REVIEW_DELAY)), "review", payment.request_id)
        return added
