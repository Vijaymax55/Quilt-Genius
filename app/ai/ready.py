"""Help written ahead of time, held in memory only.

While a learner reads a question, one background worker words the first two steps of help for it, one after the
other. The third step, the answer, is always the checked text and needs no writing. Nothing is shown until the learner asks. A step is removed when it is used, and everything for a question is removed when the
learner leaves it. After a wrong answer, the steps not yet used are written again with that answer in view.

If a step isn't ready (or the model wrote something it shouldn't), the authored step is shown instead, so help is always
instant. A learner's typed question always goes first: background writing stops at once and carries on afterwards."""
from __future__ import annotations

import heapq
import itertools
import logging
import threading
import time
from dataclasses import dataclass, field

from app.ai import llm

log = logging.getLogger("quilt.ready")
KEEP_SECONDS = 30 * 60      # a page left open: forget its help after this long
MOST_LEARNERS = 300         # a hard limit on memory, about 1 KB each


@dataclass
class Box:
    item: dict
    pet: str
    made: float = field(default_factory=time.monotonic)
    texts: dict[int, str] = field(default_factory=dict)


_boxes: dict[int, Box] = {}
_jobs: list = []            # (step, order, learner_id, box): everyone's first step comes before anyone's second
_order = itertools.count()
_lock = threading.Condition()
_worker: threading.Thread | None = None


def prepare(learner_id: int, item: dict, first_step: int, pet: str, seen: dict | None = None) -> None:
    """Start writing help for the question on screen. `seen`: the learner's latest answer, which replaces earlier drafts."""
    global _worker
    if settings_off():
        return
    with _lock:
        old = _boxes.get(learner_id)
        if old and old.item["id"] == item["id"] and seen is None:
            return                                    # the page was only reloaded
        t = time.monotonic()
        for lid in [k for k, b in _boxes.items() if t - b.made > KEEP_SECONDS]:
            del _boxes[lid]
        _boxes.pop(learner_id, None)
        while len(_boxes) >= MOST_LEARNERS:
            del _boxes[next(iter(_boxes))]            # the oldest
        box = _boxes[learner_id] = Box({**item, **(seen or {})}, pet)
        _jobs[:] = [j for j in _jobs if _boxes.get(j[2]) is j[3]]
        heapq.heapify(_jobs)
        for step in range(first_step, 3):
            heapq.heappush(_jobs, (step, next(_order), learner_id, box))
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True, name="quilt-ready-help")
            _worker.start()
        _lock.notify()


def take(learner_id: int, item_id: str, step: int) -> str | None:
    """The prepared text for this step, once. None when it isn't ready."""
    with _lock:
        box = _boxes.get(learner_id)
        return box.texts.pop(step, None) if box and box.item["id"] == item_id else None


def forget(learner_id: int) -> None:
    with _lock:
        _boxes.pop(learner_id, None)


def settings_off() -> bool:
    return not llm.available()


def _work() -> None:
    while True:
        with _lock:
            while not _jobs:
                if not _lock.wait(timeout=60) and not _jobs:
                    return                            # nothing to do: the thread ends and frees its memory
            step, order, lid, box = heapq.heappop(_jobs)
        gone = lambda lid=lid, box=box: _boxes.get(lid) is not box  # noqa: E731
        while llm.learner_waiting() and not gone():
            time.sleep(0.1)
        if gone():
            continue
        try:
            text = llm.prepared_step(lid, box.item, step, box.pet, stop=lambda: gone() or llm.learner_waiting())
        except llm.Stopped:
            if not gone():
                with _lock:
                    heapq.heappush(_jobs, (step, order, lid, box))   # someone was waiting: try again afterwards
            continue
        except Exception as e:  # noqa: BLE001  the authored step is shown instead
            log.info("help not prepared: %s", str(e)[:120])
            continue
        if text:
            with _lock:
                if not gone():
                    box.texts[step] = text
