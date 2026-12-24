"""Supervise repeated kicks. robot.soccer stays latched even if the client vanishes."""

import logging
from math import hypot
from threading import Event, Thread
from time import monotonic

from behavior_adapter import schemas

from .ipc import SIM_SOCKET, channel, send
from .motion import SKILL_SETTLE, check_state


def switch_off():
    # A failed or stale subscription must never prevent an independent stop.
    with channel(SIM_SOCKET) as stream:
        send(stream, "robot.soccer", {"active": False, "autonomous": False})
        send(stream, "robot.stop", {})


class Soccer:
    def __init__(self, robot, arguments, guard):
        schemas.validate_arguments(schemas.EMPTY, arguments)
        self.robot = robot
        self.guard = guard
        self.status = "running"
        self.committed = False
        self.error = None
        self.cancelled = Event()
        self.stopped = Event()
        self.start = self.last_poll = monotonic()
        _, state = robot.latest()
        check_state(state)
        if state["policy"] != "walk" or state.get("soccer"):
            raise RuntimeError("Soccer needs a standing duck with soccer off")
        self.origin = state["odom"]["position"][:2]
        self.guard.target = "walk"
        self.guard.until = float("inf")
        Thread(target=self.supervise, daemon=True).start()

    def supervise(self):
        # Keep a watchdog independent of Studio and the controller TCP connection.
        try:
            self.robot.command("soccer", active=True, autonomous=True)
            self.play()
        except Exception as exc:
            self.error = str(exc)
        finally:
            for attempt in range(3):
                try:
                    switch_off()
                    break
                except Exception as exc:
                    logging.warning("Soccer stop attempt %s failed: %s", attempt + 1, exc)
                    self.stopped.wait(0.1)
            else:
                # Leave the guard locked across reconnects after a lost stop.
                self.error = "Soccer stop unconfirmed. Restart the simulator."
                self.stopped.set()
                return
            self.guard.until = monotonic() + (0.5 + SKILL_SETTLE if self.committed else 0)
            self.stopped.set()

    def play(self):
        approach = None
        observing = False
        last_kick = 0
        settle_until = 0
        while not self.cancelled.wait(0.025):
            now = monotonic()
            if now - self.last_poll > 1:
                raise RuntimeError("Soccer controller stopped polling")
            _, state = self.robot.latest()
            game = state.get("soccer") or {}
            policy = state["policy"]
            kicking = policy in ("kick_left", "kick_right")
            if game.get("kicks", 0) > last_kick:
                last_kick = game["kicks"]
                settle_until = now + 0.5 + SKILL_SETTLE
                approach = None
            self.committed = kicking or now < settle_until
            check_state(state, policy if kicking else None)
            if not kicking and policy != "walk":
                raise RuntimeError("Soccer interrupted")
            if not game.get("autonomous"):
                if now - self.start > 1:
                    raise RuntimeError("Soccer mode unavailable")
                continue
            # A fresh negative observation is normal during a search. Missing
            # observations indicate a stalled camera, even between games.
            if game.get("ball"):
                observing = True
            elif observing or now - self.start > 2:
                raise RuntimeError("Soccer camera stopped reporting")
            if game.get("target_m") is None or self.committed:
                approach = None
                self.origin = None
                continue
            x, y = state["odom"]["position"][:2]
            if approach is None:
                approach = now
                if self.origin is None:
                    self.origin = x, y
            if now - approach > 20:
                raise RuntimeError("Timed out lining up the kick")
            if hypot(x - self.origin[0], y - self.origin[1]) > 1.25:
                raise RuntimeError("Soccer approach exceeded the apartment play distance")

    def cancel(self):
        if self.status != "running":
            return
        self.cancelled.set()
        if not self.stopped.wait(2) or self.guard.until == float("inf"):
            raise RuntimeError("Soccer stop unconfirmed")
        self.status = "cancelled"
        self.committed = False

    def poll(self):
        self.last_poll = monotonic()
        if self.stopped.is_set() and self.guard.until == float("inf"):
            raise RuntimeError(self.error)
        if self.status == "running" and self.stopped.is_set() and self.last_poll >= self.guard.until:
            stamp, state = self.robot.latest()
            if stamp >= self.guard.until:
                check_state(state)
                if state.get("soccer") or state["policy"] != "walk":
                    raise RuntimeError("Soccer did not settle")
                self.status = "failed" if self.error else "completed"
                self.committed = False
        result = {"status": self.status,
                  "result": {"action": "play_soccer", "duration_s": self.last_poll - self.start}}
        if self.committed:
            result["committed"] = True
        if self.error:
            result["error"] = self.error
        return result
