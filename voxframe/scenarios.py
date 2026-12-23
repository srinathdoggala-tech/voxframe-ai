"""Deterministic simulation scenarios and driver for VoxFrame AI."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Any

from .screen import SimulatedWorld
from .types import TranscriptEvent

TARGETS = ("submit", "save", "settings", "profile", "cancel")
ALT_POSITIONS = (
    (300, 300),
    (500, 420),
    (900, 300),
    (1000, 650),
    (200, 650),
    (760, 180),
)


@dataclass
class Scenario:
    name: str
    duration: float
    events: list[tuple[Any, ...]]
    intended_targets: list[str]


def demo_scenario() -> Scenario:
    return Scenario(
        name="demo",
        duration=3.6,
        intended_targets=["submit", "save"],
        events=[
            (0.25, "voice", "click Subm", False, "u1"),
            (0.40, "voice", "click Submit", True, "u1"),
            (0.43, "move", "submit", (860, 640)),
            (1.75, "voice", "click Can", False, "u2"),
            (1.88, "voice", "click Cancel", True, "u2"),
            (1.94, "voice", "actually click Sa", False, "u3"),
            (2.08, "voice", "actually click Save", True, "u3"),
        ],
    )


def benchmark_scenario() -> Scenario:
    return Scenario(
        name="benchmark",
        duration=6.4,
        intended_targets=["submit", "save", "settings", "profile"],
        events=[
            (0.30, "voice", "click Subm", False, "u1"),
            (0.45, "voice", "click Submit", True, "u1"),
            (0.48, "move", "submit", (860, 640)),
            (1.80, "voice", "click Can", False, "u2"),
            (1.92, "voice", "click Cancel", True, "u2"),
            (1.98, "voice", "actually click Sa", False, "u3"),
            (2.10, "voice", "actually click Save", True, "u3"),
            (3.40, "voice", "open Sett", False, "u4"),
            (3.52, "voice", "open Settings", True, "u4"),
            (4.15, "add", "banner", (600, 40)),
            (4.90, "voice", "click Prof", False, "u5"),
            (5.05, "voice", "click Profile", True, "u5"),
            (5.08, "move", "profile", (1120, 90)),
        ],
    )


def rapid_mind_changes() -> Scenario:
    return Scenario(
        name="rapid_mind_changes",
        duration=4.6,
        intended_targets=["save", "profile", "submit"],
        events=[
            (0.30, "voice", "click Subm", False, "u1"),
            (0.42, "voice", "no, click Save not Submit", True, "u2"),
            (1.60, "voice", "open Sett", False, "u3"),
            (1.72, "voice", "actually open Profile instead", True, "u4"),
            (3.00, "voice", "click Can", False, "u5"),
            (3.12, "voice", "wait, click Submit", True, "u6"),
        ],
    )


def moving_targets() -> Scenario:
    return Scenario(
        name="moving_targets",
        duration=5.4,
        intended_targets=["save", "settings", "profile"],
        events=[
            (0.30, "voice", "click Save", True, "u1"),
            (0.40, "move", "save", (500, 420)),
            (1.80, "voice", "click Settings", True, "u2"),
            (1.90, "move", "settings", (300, 300)),
            (3.30, "voice", "click Profile", True, "u3"),
            (3.38, "move", "profile", (1000, 650)),
            (3.55, "move", "profile", (900, 300)),
        ],
    )


def noisy_banner() -> Scenario:
    return Scenario(
        name="noisy_banner",
        duration=4.6,
        intended_targets=["submit", "save", "settings"],
        events=[
            (0.30, "voice", "click Submit", True, "u1"),
            (0.90, "add", "banner", (600, 40)),
            (1.30, "add", "toast", (1100, 700)),
            (1.90, "voice", "click Save", True, "u2"),
            (2.60, "add", "popup", (640, 400)),
            (3.20, "voice", "open Settings", True, "u3"),
        ],
    )


def simultaneous_race() -> Scenario:
    return Scenario(
        name="simultaneous_race",
        duration=3.6,
        intended_targets=["save", "settings"],
        events=[
            (0.30, "voice", "click Submit", True, "u1"),
            (0.45, "move", "submit", (860, 640)),
            (0.45, "voice", "no, click Save not Submit", True, "u2"),
            (1.90, "voice", "click Profile", True, "u3"),
            (2.02, "move", "profile", (900, 300)),
            (2.02, "voice", "actually click Settings instead", True, "u4"),
        ],
    )


def cancel_command_scenario() -> Scenario:
    return Scenario(
        name="cancel_command",
        duration=2.4,
        intended_targets=["save"],
        events=[
            (0.25, "voice", "click Submit", True, "u1"),
            (0.33, "voice", "stop", True, "u2"),
            (1.10, "voice", "click Save", True, "u3"),
        ],
    )


def repeat_command_scenario() -> Scenario:
    return Scenario(
        name="repeat_command",
        duration=2.8,
        intended_targets=["save", "save"],
        events=[
            (0.25, "voice", "click Save", True, "u1"),
            (1.30, "voice", "click Save", True, "u2"),
        ],
    )


def random_scenario(seed: int, n_tasks: int = 4) -> Scenario:
    rng = random.Random(seed)
    events: list[tuple[Any, ...]] = []
    intended: list[str] = []
    t = 0.30
    pool = list(TARGETS)
    rng.shuffle(pool)
    utt = 1
    for i in range(n_tasks):
        target = pool[i % len(pool)]
        if rng.random() < 0.70:
            prefix = target[: max(2, len(target) - 2)].title()
            events.append((round(t, 3), "voice", f"click {prefix}", False, f"u{utt}"))
            t += rng.uniform(0.08, 0.16)
        if rng.random() < 0.35:
            other = rng.choice([x for x in TARGETS if x != target])
            events.append((round(t, 3), "voice", f"click {other.title()}", True, f"u{utt}"))
            utt += 1
            t += rng.uniform(0.05, 0.14)
            events.append((
                round(t, 3),
                "voice",
                f"no, click {target.title()} not {other.title()}",
                True,
                f"u{utt}",
            ))
        else:
            events.append((round(t, 3), "voice", f"click {target.title()}", True, f"u{utt}"))
        utt += 1
        if rng.random() < 0.55:
            events.append((round(t + rng.uniform(0.03, 0.15), 3), "move", target, rng.choice(ALT_POSITIONS)))
        if rng.random() < 0.30:
            events.append((round(t + 0.50, 3), "add", f"banner{i}", (600, 40)))
        intended.append(target)
        t += rng.uniform(1.25, 1.55)
    events.sort(key=lambda e: e[0])
    return Scenario(name=f"random_seed{seed}", duration=round(t + 0.6, 3), events=events, intended_targets=intended)


def all_named_scenarios() -> dict[str, Scenario]:
    items = [
        benchmark_scenario(),
        rapid_mind_changes(),
        moving_targets(),
        noisy_banner(),
        simultaneous_race(),
        cancel_command_scenario(),
        repeat_command_scenario(),
    ]
    return {s.name: s for s in items}


class ScenarioDriver:
    """Plays timed voice and UI mutation events against an agent and world."""

    def __init__(self, scenario: Scenario, world: SimulatedWorld | None, agent: Any) -> None:
        self.scenario = scenario
        self.world = world
        self.agent = agent

    async def run(self) -> None:
        from .intent import parse_intent

        start = time.monotonic()
        self.agent.start_time = start
        scale = getattr(self.agent, "time_scale", 1.0)
        last_utt_id: str | None = None
        last_is_final = False
        # Track intended utterance indices by scanning sorted voice events.
        for event in sorted(self.scenario.events, key=lambda e: e[0]):
            delay = start + event[0] * scale - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            kind = event[1]
            if kind == "voice":
                ts = event[0]
                text = event[2]
                is_final = event[3]
                utt_id = event[4] if len(event) > 4 else ""
                if self.world is not None:
                    intent = parse_intent(text)
                    if intent.is_cancel:
                        self.world.register_ground_truth(text, ts, is_cancel=True)
                    elif not intent.ambiguous and intent.target is not None:
                        if last_is_final and utt_id and last_utt_id and utt_id != last_utt_id and intent.target == self.world.gt_target:
                            self.world.register_repeat_ground_truth(intent.target, ts)
                        else:
                            self.world.register_ground_truth(text, ts, target=intent.target)
                    if utt_id:
                        last_utt_id = utt_id
                        last_is_final = is_final
                voice = TranscriptEvent(
                    text=text,
                    is_final=is_final,
                    confidence=0.95 if is_final else 0.72,
                    provider="sim-voice",
                    timestamp=ts,
                    utterance_id=utt_id,
                    is_true_streaming_partial=True,
                )
                self.agent.log(f"VOICE {'final' if is_final else 'partial'}: {text!r}")
                self.agent.voice_queue.put_nowait(voice)
            elif kind == "move" and self.world is not None:
                name, pos = event[2], event[3]
                ver = self.world.move_element(name, pos)
                self.agent.log(f"UI    {name} moved to {pos} (layout v{ver})")
            elif kind == "add" and self.world is not None:
                name, pos = event[2], event[3]
                ver = self.world.add_element(name, pos)
                self.agent.log(f"UI    {name} appeared at {pos} (layout v{ver})")
            elif kind == "remove" and self.world is not None:
                name = event[2]
                ver = self.world.remove_element(name)
                self.agent.log(f"UI    {name} removed (layout v{ver})")
        remaining = start + self.scenario.duration * scale - time.monotonic()
        if remaining > 0:
            await asyncio.sleep(remaining)
        self.agent.done = True
