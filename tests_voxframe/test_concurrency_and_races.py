"""Integration, concurrency, and race-condition tests for VoxFrameAgent."""

from __future__ import annotations

import asyncio
import time
import unittest

from voxframe.agent import SequentialBaselineAgent, VoxFrameAgent, should_infer, validate_action_candidate
from voxframe.asr import TextInputASR
from voxframe.elements import StaticElementMapProvider
from voxframe.model import MockStreamingModel
from voxframe.scenarios import (
    benchmark_scenario,
    cancel_command_scenario,
    noisy_banner,
    repeat_command_scenario,
    simultaneous_race,
)
from voxframe.screen import SimulatedScreenSource, SimulatedWorld
from voxframe.types import Action, Frame, Instruction, SafetyPolicy


class TestConcurrencyAndRaces(unittest.TestCase):
    def test_scenario_1_backpressure_30fps_vs_slow_consumer(self):
        async def run():
            world = SimulatedWorld()
            source = SimulatedScreenSource(world)
            model = MockStreamingModel(latency=0.50, action_at=0.25, seed=3)
            agent = VoxFrameAgent(source, model, world=world, fps=30.0, time_scale=1.0)
            scen = benchmark_scenario()
            res = await agent.run_scenario(scen)
            return res

        res = asyncio.run(run())
        self.assertGreater(res["frames_observed"], 100)
        self.assertGreater(res["frames_dropped"], 80)
        self.assertEqual(res["mailbox"]["capacity"], 1)
        self.assertEqual(res["stale_actions_executed"], 0)
        self.assertEqual(res["tasks_completed"], "4/4")

    def test_scenario_2_and_3_target_move_vs_irrelevant_banner(self):
        # Banner bumps version without moving target -> MUST remain valid.
        action = Action("a1", 1, "click", "submit", 800, 600, frame_version=1)
        banner_frame = Frame(2, 2, 0.0, {"submit": (800, 600), "banner": (600, 40)}, 0.9)
        self.assertEqual(validate_action_candidate(action, banner_frame, 1), [])

        moved_frame = Frame(3, 3, 0.0, {"submit": (860, 640)}, 0.9)
        self.assertEqual(validate_action_candidate(action, moved_frame, 1), ["target_moved"])

        async def run():
            world = SimulatedWorld()
            agent = VoxFrameAgent(
                SimulatedScreenSource(world),
                MockStreamingModel(latency=0.22, action_at=0.11, seed=5),
                world=world,
                time_scale=0.5,
            )
            return await agent.run_scenario(noisy_banner())

        res = asyncio.run(run())
        self.assertEqual(res["tasks_completed"], "3/3")
        self.assertEqual(res["stale_actions_executed"], 0)
        self.assertGreaterEqual(res["gated_skips"], 1)

    def test_scenario_4_stop_cancel_command_and_mind_change(self):
        async def run():
            world = SimulatedWorld()
            agent = VoxFrameAgent(
                SimulatedScreenSource(world),
                MockStreamingModel(latency=0.45, action_at=0.22, seed=7),
                world=world,
                time_scale=0.5,
            )
            return await agent.run_scenario(cancel_command_scenario())

        res = asyncio.run(run())
        self.assertEqual(res["stale_actions_executed"], 0)
        self.assertEqual(res["cancel_commands"], 1)
        self.assertEqual(res["tasks_completed"], "1/1")
        executed_targets = [a["target"] for a in res["actions"]]
        self.assertEqual(executed_targets, ["save"])  # Submit NEVER clicked!

    def test_scenario_5_simultaneous_race_and_late_action_after_cancel(self):
        async def run():
            world = SimulatedWorld()
            # Model ignores cancel token until it emits the stale action!
            model = MockStreamingModel(
                latency=0.40, action_at=0.20, seed=9, ignore_cancel_until_action=True
            )
            agent = VoxFrameAgent(SimulatedScreenSource(world), model, world=world, time_scale=0.5)
            return await agent.run_scenario(simultaneous_race())

        res = asyncio.run(run())
        self.assertEqual(res["stale_actions_executed"], 0)
        self.assertEqual(res["tasks_completed"], "2/2")
        self.assertGreaterEqual(res["invalidated_before_execution"], 1)

    def test_repeat_identical_command_executes_twice(self):
        async def run():
            world = SimulatedWorld()
            agent = VoxFrameAgent(
                SimulatedScreenSource(world),
                MockStreamingModel(latency=0.20, action_at=0.10, seed=4),
                world=world,
                time_scale=0.5,
            )
            return await agent.run_scenario(repeat_command_scenario())

        res = asyncio.run(run())
        self.assertEqual(res["tasks_completed"], "2/2")
        self.assertEqual(res["stale_actions_executed"], 0)
        self.assertEqual(len(res["actions"]), 2)

    def test_transient_model_error_recovers_within_retry_budget(self):
        async def run():
            world = SimulatedWorld()
            model = MockStreamingModel(latency=0.15, action_at=0.07, fail_first_n=2, seed=2)
            agent = VoxFrameAgent(
                SimulatedScreenSource(world),
                model,
                world=world,
                max_attempts_per_generation=3,
                time_scale=0.5,
            )
            return await agent.run_scenario(repeat_command_scenario())

        res = asyncio.run(run())
        self.assertEqual(res["model_errors"], 2)
        self.assertEqual(res["tasks_completed"], "2/2")
        self.assertEqual(res["stale_actions_executed"], 0)

    def test_instruction_before_first_frame_does_not_strand_on_static_screen(self):
        async def run():
            world = SimulatedWorld()

            class DelayedStaticSource:
                name = "delayed-static"

                def __init__(self):
                    self.n = 0

                def capture(self):
                    self.n += 1
                    if self.n == 1:
                        time.sleep(0.08)
                    return world.snapshot(diff_score=0.0)  # strictly static

            q: asyncio.Queue = asyncio.Queue()
            await q.put("click Save")
            agent = VoxFrameAgent(
                screen_source=DelayedStaticSource(),
                model=MockStreamingModel(latency=0.06, action_at=0.03, seed=1),
                asr_provider=TextInputASR(queue=q),
                policy=SafetyPolicy(execute_real=False),
                fps=20.0,
            )
            stats = await agent.run_continuous(duration=0.45)
            await q.put(None)
            return stats

        stats = asyncio.run(run())
        self.assertEqual(stats["model_calls"], 1)
        self.assertEqual(stats["dry_run_actions"], 1)

    def test_continuous_mode_with_semantic_provider_and_pause_resume(self):
        async def run():
            world = SimulatedWorld()
            source = SimulatedScreenSource(world)
            sem = StaticElementMapProvider(lambda _f: dict(world.elements))
            q: asyncio.Queue = asyncio.Queue()
            agent = VoxFrameAgent(
                screen_source=source,
                model=MockStreamingModel(latency=0.08, action_at=0.04, seed=1),
                asr_provider=TextInputASR(queue=q),
                element_provider=sem,
                policy=SafetyPolicy(execute_real=False, require_semantic=True),
                fps=30.0,
            )

            async def feed():
                await q.put("click Save")
                await asyncio.sleep(0.25)
                agent.pause()
                await q.put("click Submit")  # ignored while paused
                await asyncio.sleep(0.15)
                agent.resume()
                await q.put("click Profile")
                await asyncio.sleep(0.25)
                await q.put(None)

            feeder = asyncio.create_task(feed())
            stats = await agent.run_continuous(duration=0.9)
            await feeder
            return stats

        stats = asyncio.run(run())
        self.assertEqual(stats["dry_run_actions"], 2)
        self.assertEqual(stats["real_actions"], 0)
        self.assertGreater(stats["frames_observed"], 5)

    def test_gating_helper_and_strong_sequential_baseline(self):
        instr = Instruction(1, "click", "submit", "click Submit", 0.0, is_final=True)
        low = Frame(1, 1, time.monotonic(), {"submit": (800, 600)}, 0.02)
        self.assertEqual(should_infer(instr, low, {}, attempted_generation=1), (False, "gated_low_diff"))
        self.assertEqual(should_infer(instr, low, {1: (800, 600)}, attempted_generation=1), (False, "already_executed_at_current_coords"))

        async def run_seq():
            world = SimulatedWorld()
            seq = SequentialBaselineAgent(
                world,
                MockStreamingModel(latency=0.22, action_at=0.11, seed=7),
                revalidate=True,
                early_exit=True,
                time_scale=0.5,
            )
            return await seq.run_scenario(benchmark_scenario())

        res = asyncio.run(run_seq())
        self.assertEqual(res["stale_actions_executed"], 0)
        self.assertEqual(res["tasks_completed"], "4/4")

    def test_ground_truth_scoring_catches_sequential_superseded_cancel(self):
        async def run():
            world = SimulatedWorld()
            seq = SequentialBaselineAgent(
                world,
                MockStreamingModel(latency=0.45 * 0.5, action_at=0.22 * 0.5, seed=7),
                revalidate=False,
                early_exit=False,
                time_scale=0.5,
            )
            return await seq.run_scenario(benchmark_scenario())

        res = asyncio.run(run())
        self.assertLessEqual(res["success_rate"], 1.0)
        self.assertEqual(res["tasks_completed"], "4/4")
        # 2 moved targets + 1 superseded 'cancel' click after user said 'actually click Save' = 3 stale!
        self.assertEqual(res["stale_actions_executed"], 3)

    def test_finished_generation_latch_prevents_vanish_button_reinfer(self):
        instr = Instruction(1, "click", "submit", "click Submit", 0.0, is_final=True)
        vanished = Frame(2, 2, time.monotonic(), {"save": (720, 600)}, 0.8)
        # Without latch: target missing != (800, 600) used to trigger re-infer.
        self.assertEqual(
            should_infer(instr, vanished, {1: (800, 600)}, attempted_generation=1, finished_generations={1}),
            (False, "already_executed"),
        )

    def test_pre_inference_staleness_requests_fresh_frame_without_stalling(self):
        from voxframe.screen import ScreenSource
        from voxframe.types import CapturedFrame

        class StaleThenFreshSource(ScreenSource):
            name = "stale-then-fresh"

            def __init__(self) -> None:
                self.n = 0

            def capture(self) -> CapturedFrame:
                self.n += 1
                if self.n == 1:
                    # Old frame (> 0.1s)
                    ts = time.monotonic() - 1.0
                    diff = 0.9
                else:
                    # Fresh STATIC frame (diff=0.01 < threshold) — would stall without _need_fresh_frame!
                    ts = time.monotonic()
                    diff = 0.01
                return CapturedFrame(
                    frame_id=self.n,
                    layout_version=1,
                    captured_at=ts,
                    image_png=None,
                    width=1280,
                    height=800,
                    frame_hash="abcd" * 4,
                    diff_score=diff,
                    source="test-real",
                    elements={"save": (720, 600)},
                )

        async def run():
            q: asyncio.Queue = asyncio.Queue()
            src = StaleThenFreshSource()
            model = MockStreamingModel(latency=0.05, action_at=0.02, seed=1)
            agent = VoxFrameAgent(
                screen_source=src,
                model=model,
                asr_provider=TextInputASR(queue=q),
                policy=SafetyPolicy(execute_real=False, max_pre_inference_frame_age_s=0.1, max_post_inference_frame_age_s=2.0),
                fps=30.0,
            )

            async def feed():
                await asyncio.sleep(0.02)
                await q.put("click Save")
                await asyncio.sleep(0.35)
                await q.put(None)

            feeder = asyncio.create_task(feed())
            stats = await agent.run_continuous(duration=0.45)
            await feeder
            return stats, agent.attempts.get(1, 0)

        stats, attempts = asyncio.run(run())
        self.assertEqual(stats["dry_run_actions"], 1)
        self.assertEqual(attempts, 1)


if __name__ == "__main__":
    unittest.main()
