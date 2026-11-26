"""Bounded, pose-free link measurements; never published to the control ZMQ socket."""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections import deque


def valid_controllers(data: dict) -> bool:
    for key in ('leftController', 'rightController'):
        controller = data.get(key)
        if not isinstance(controller, dict) or controller.get('tracked') is not True:
            return False
        for field, axes in (('position', 'xyz'), ('quaternion', 'xyzw')):
            values = controller.get(field)
            if not isinstance(values, dict):
                return False
            if any(isinstance(values.get(axis), bool) or not isinstance(values.get(axis), (int, float))
                   or not math.isfinite(values[axis]) for axis in axes):
                return False
        if sum(controller['quaternion'][axis] ** 2 for axis in 'xyzw') < 0.5:
            return False
    return True


class LinkDiagnostics:
    def __init__(self, usb_only: bool):
        self.usb_only = usb_only
        self.run_id = uuid.uuid4().hex
        self.events = deque(maxlen=20000)
        self.sequence = 0
        self.lock = threading.Lock()

    def add(self, kind: str, session: str, **fields) -> None:
        with self.lock:
            self.sequence += 1
            self.events.append(dict(seq=self.sequence, t=time.monotonic(), kind=kind,
                                    session=session, **fields))

    def snapshot(self, after: int = 0) -> dict:
        with self.lock:
            return dict(run_id=self.run_id, usb_only=self.usb_only, now=time.monotonic(),
                        sequence=self.sequence, oldest=self.events[0]['seq'] if self.events else 0,
                        events=[event for event in self.events if event['seq'] > after])
