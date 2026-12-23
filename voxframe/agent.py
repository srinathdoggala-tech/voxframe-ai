"""Four-loop concurrent agent and fair sequential baseline.

VoxFrameAgent runs four decoupled asyncio loops:
  1. observe_loop  — captures into a thread-safe capacity-1 LatestFrameMailbox
  2. listen_loop   — consumes streaming partial/final TranscriptEvents, handles
                     stop/cancel immediately, bumps agent-owned generation IDs,
                     cancels superseded inference tokens, supports repeat commands
  3. infer_loop    — gates model calls (new generation / meaningful change /
                     not yet done), streams responses, exits early once a valid
                     Action token arrives, validates generation + bounds, queues
                     (action, exact_grounded_frame) into a bounded action queue
  4. execute_loop  — calls SafeExecutor with the EXACT grounded_frame (not
                     latest_frame!), re-captures fresh, verifies semantic target
                     identity + generation + bounds, executes or aborts safely
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Callable

from .asr import ASRProvider
from .elements import ElementMapProvider
from .executor import SafeExecutor, validate_coordinates
from .intent import parse_intent
from .metrics import AgentMetrics
from .model import VisionModel
from .screen import ScreenSource, SimulatedScreenSource, SimulatedWorld
from .types import (
    DEFAULT_DIFF_THRESHOLD,
    DEFAULT_SCREEN_FPS,
    Action,
    CancellationToken,
    Frame,
    InferenceCancelled,
    Instruction,
    LatestFrameMailbox,
    SafetyPolicy,
    TranscriptEvent,
)


def should_infer(
    instruction: Instruction | None,
    frame: Frame,
    executed_coords: dict[int, tuple[int | None, int | None]],
    attempted_generation: int,
    diff_threshold: float = DEFAULT_DIFF_THRESHOLD,
    finished_generations: set[int] | None = None,
) -> tuple[bool, str]:
    """Keyframe and relevance gating to avoid wasteful vision model calls."""
    if instruction is None:
        return False, "no_instruction"
    if finished_generations is not None and instruction.generation_id in finished_generations:
        return False, "already_executed"
    if instruction.generation_id in executed_coords:
        done_pos = executed_coords[instruction.generation_id]
        if instruction.action in ("press_key", "hotkey", "scroll"):
            return False, "already_executed"
        if instruction.target and frame.elements.get(instruction.target) == done_pos:
            return False, "already_executed_at_current_coords"
        if not instruction.target:
            return False, "already_executed"
    if instruction.generation_id != attempted_generation:
        return True, "new_instruction"
    if frame.diff_score >= diff_threshold:
        return True, "meaningful_change"
    return False, "gated_low_diff"


def validate_action_candidate(
    action: Action,
    latest_frame: Frame | None,
    current_generation: int,
) -> list[str]:
    """Pre-queue staleness check.

    A frame layout_version bump alone NEVER invalidates an action; only a
    superseded generation ID or the intended target actually moving does.
    """
    reasons: list[str] = []
    if action.generation_id != current_generation:
        reasons.append("superseded_instruction")
    if action.action == "click" and latest_frame is not None and action.target:
        if action.target in latest_frame.elements:
            if tuple(latest_frame.elements[action.target]) != (action.x, action.y):
                reasons.append("target_moved")
    return reasons


class VoxFrameAgent:
    """Concurrent observe / listen / infer / execute computer-use agent."""

    def __init__(
        self,
        screen_source: ScreenSource,
        model: VisionModel,
        *,
        asr_provider: ASRProvider | None = None,
        policy: SafetyPolicy | None = None,
        element_provider: ElementMapProvider | None = None,
        executor: SafeExecutor | None = None,
        fps: float = DEFAULT_SCREEN_FPS,
        diff_threshold: float = DEFAULT_DIFF_THRESHOLD,
        speculative: bool = True,
        enable_gating: bool = True,
        enable_cancellation: bool = True,
        enable_early_exit: bool = True,
        enable_revalidation: bool = True,
        use_latest_mailbox: bool = True,
        max_attempts_per_generation: int = 3,
        action_queue_size: int = 8,
        allow_freeform_labels: bool = False,
        time_scale: float = 1.0,
        verbose: bool = False,
        on_event: Callable[[str], None] | None = None,
        world: SimulatedWorld | None = None,
        intended_targets: list[str] | None = None,
    ) -> None:
        self.screen_source = screen_source
        self.model = model
        self.asr_provider = asr_provider
        self.policy = policy or SafetyPolicy()
        self.element_provider = element_provider
        self.fps = max(0.5, fps)
        self.diff_threshold = diff_threshold
        self.speculative = speculative
        self.enable_gating = enable_gating
        self.enable_cancellation = enable_cancellation
        self.enable_early_exit = enable_early_exit
        self.enable_revalidation = enable_revalidation
        self.use_latest_mailbox = use_latest_mailbox
        self.max_attempts_per_generation = max(1, max_attempts_per_generation)
        self.allow_freeform_labels = allow_freeform_labels
        self.time_scale = max(0.05, time_scale)
        self.verbose = verbose
        self._on_event = on_event
        self.world = world
        self._intended_targets = intended_targets or []

        self.mailbox = LatestFrameMailbox()
        # Optional FIFO queue strictly for ablation study comparing mailbox vs FIFO backlog.
        self._fifo_frames: asyncio.Queue[Frame] = asyncio.Queue(maxsize=256)
        self.voice_queue: asyncio.Queue[TranscriptEvent] = asyncio.Queue(maxsize=128)
        self.action_queue: asyncio.Queue[tuple[Action, Frame]] = asyncio.Queue(
            maxsize=max(1, action_queue_size)
        )
        self.wake = asyncio.Event()

        self.latest_frame: Frame | None = None
        self.instruction: Instruction | None = None
        self.instructions: dict[int, Instruction] = {}
        self.generation_id: int = 0
        self.attempted_generation: int = 0
        self.attempts: dict[int, int] = {}
        self.executed_coords: dict[int, tuple[int | None, int | None]] = {}
        self.finished_generations: set[int] = set()
        self._need_fresh_frame = False
        self._last_executed_key: tuple | None = None
        self._current_token: CancellationToken | None = None
        self._active_action_token: CancellationToken | None = None
        self._last_utterance_id: str | None = None

        self.paused = False
        self.done = False
        self.start_time = time.monotonic()
        self.log_lines: list[str] = []
        self.metrics = AgentMetrics()
        self._rng = random.Random(17)

        self.executor = executor or SafeExecutor(
            screen_source=screen_source,
            policy=self.policy,
            current_generation=lambda: self.generation_id,
            element_provider=element_provider,
            log=self.log,
        )
        self.executor.current_generation = lambda: self.generation_id

    def elapsed(self) -> float:
        """Logical seconds (equals wall seconds when time_scale == 1.0)."""
        return (time.monotonic() - self.start_time) / self.time_scale

    def log(self, message: str) -> None:
        line = f"[{self.elapsed():6.2f}s] {message}"
        self.log_lines.append(line)
        if self.verbose:
            print(line, flush=True)
        if self._on_event is not None:
            self._on_event(line)

    def pause(self) -> None:
        self.paused = True
        self.cancel_active("paused by user")

    def resume(self) -> None:
        self.paused = False
        self.wake.set()

    def stop(self) -> None:
        self.done = True
        self.cancel_active("stopped by user")
        self.wake.set()

    def cancel_active(self, reason: str = "superseded") -> None:
        if self._current_token is not None and self.enable_cancellation:
            self._current_token.cancel()
            self.log(f"CANCEL token gen={self._current_token.generation_id} ({reason})")

    def _next_generation(self) -> int:
        self.generation_id += 1
        return self.generation_id

    def _push_frame(self, frame: Frame) -> None:
        self.latest_frame = frame
        if self.use_latest_mailbox:
            self.mailbox.put(frame)
        else:
            if self._fifo_frames.full():
                try:
                    self._fifo_frames.get_nowait()
                    self.metrics.dropped_frames += 1
                except asyncio.QueueEmpty:
                    pass
            self._fifo_frames.put_nowait(frame)
        self.metrics.frames_observed += 1

    def _pop_frame(self) -> Frame | None:
        if self.use_latest_mailbox:
            frame = self.mailbox.take()
            if frame is not None:
                self.metrics.latencies.queue_age_s.append(max(0.0, time.monotonic() - frame.captured_at))
                return frame
            return self.latest_frame
        try:
            frame = self._fifo_frames.get_nowait()
            self.metrics.latencies.queue_age_s.append(max(0.0, time.monotonic() - frame.captured_at))
            return frame
        except asyncio.QueueEmpty:
            return self.latest_frame

    def _handle_transcript(self, event: TranscriptEvent) -> None:
        self.metrics.transcripts_seen += 1
        if not self.speculative and not event.is_final:
            return
        intent = parse_intent(event.text, allow_freeform=self.allow_freeform_labels)
        now_logical = event.timestamp if self.world is not None else self.elapsed()

        if intent.is_cancel:
            self.metrics.cancel_commands += 1
            self.cancel_active(f"user said {event.text!r}")
            # Bump generation to invalidate any already-queued actions from prior gen.
            self._next_generation()
            self.instruction = None
            self.log(f"LISTEN CANCEL gen->{self.generation_id}: {event.text!r}")
            return

        if intent.ambiguous or intent.action == "none":
            if event.is_final:
                self.log(f"LISTEN ignored/ambiguous: {event.text!r} ({intent.reason})")
            return

        # Determine if this starts a NEW generation:
        # - No active instruction
        # - Action or target changed
        # - Previous utterance was already finalized AND a brand-new final/partial arrives
        #   with a different utterance_id (fixes repeat-command bug!).
        same_target = (
            self.instruction is not None
            and self.instruction.action == intent.action
            and self.instruction.target == intent.target
            and self.instruction.text_input == intent.text_input
            and self.instruction.key == intent.key
            and self.instruction.keys == intent.keys
        )
        is_new_utterance = (
            self.instruction is not None
            and self.instruction.is_final
            and event.utterance_id
            and self._last_utterance_id
            and event.utterance_id != self._last_utterance_id
        )
        if not same_target or is_new_utterance:
            if self._current_token is not None and self.enable_cancellation:
                self._current_token.cancel()
                self.log(
                    f"LISTEN cancelling in-flight gen {self.generation_id} -> superseded"
                )
            gid = self._next_generation()
            instr = Instruction(
                generation_id=gid,
                action=intent.action,  # type: ignore[arg-type]
                target=intent.target,
                text=event.text,
                speech_onset_at=now_logical,
                actionable_partial_at=(None if event.is_final else now_logical),
                final_transcript_at=(now_logical if event.is_final else None),
                is_final=event.is_final,
                text_input=intent.text_input,
                key=intent.key,
                keys=intent.keys,
                scroll_dx=intent.scroll_dx,
                scroll_dy=intent.scroll_dy,
                negated_targets=intent.negated_targets,
                confidence=intent.confidence,
            )
            self.instruction = instr
            self.instructions[gid] = instr
            self.metrics.instructions_created += 1
            if event.utterance_id:
                self._last_utterance_id = event.utterance_id
            self.log(
                f"LISTEN NEW gen={gid} {intent.action} {intent.target!r} "
                f"({'final' if event.is_final else 'partial'}): {event.text!r}"
            )
            self.wake.set()
        else:
            assert self.instruction is not None
            self.instruction.text = event.text
            if event.is_final and self.instruction.final_transcript_at is None:
                self.instruction.final_transcript_at = now_logical
            self.instruction.is_final = self.instruction.is_final or event.is_final
            if event.utterance_id:
                self._last_utterance_id = event.utterance_id

    async def observe_loop(self) -> None:
        interval = self.time_scale / self.fps
        last_sim_ver = self.world.layout_version if self.world is not None else None
        while not self.done:
            if self.paused:
                await asyncio.sleep(0.05)
                continue
            started = time.monotonic()
            try:
                if self.world is not None and isinstance(self.screen_source, SimulatedScreenSource):
                    if self.world.layout_version != last_sim_ver:
                        diff = 0.90
                        last_sim_ver = self.world.layout_version
                    else:
                        diff = self._rng.uniform(0.01, 0.06)
                    cap = self.world.snapshot(timestamp=time.monotonic(), diff_score=diff)
                else:
                    cap = await asyncio.to_thread(self.screen_source.capture)
            except Exception as exc:
                self.log(f"OBSERVE capture error: {exc}")
                await asyncio.sleep(max(interval, 0.25))
                continue
            frame = cap.to_frame()
            first_frame = self.latest_frame is None
            self._push_frame(frame)
            need_fresh = self._need_fresh_frame
            if need_fresh:
                self._need_fresh_frame = False
            if (
                not self.enable_gating
                or frame.diff_score >= self.diff_threshold
                or need_fresh
                or (first_frame and self.instruction is not None)
            ):
                self.wake.set()
            sleep_for = interval - (time.monotonic() - started)
            if sleep_for > 0:
                await asyncio.sleep(sleep_for)

    async def _pump_asr_to_voice_queue(self) -> None:
        if self.asr_provider is None:
            return
        try:
            async for event in self.asr_provider.stream():
                if self.done:
                    break
                if self.voice_queue.full():
                    try:
                        self.voice_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                self.voice_queue.put_nowait(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.log(f"LISTEN ASR stream error: {exc}")

    async def listen_loop(self) -> None:
        while not self.done:
            try:
                event = await asyncio.wait_for(self.voice_queue.get(), timeout=0.05)
            except asyncio.TimeoutError:
                continue
            if self.paused:
                continue
            self._handle_transcript(event)

    def _enrich_elements(self, frame: Frame) -> Frame:
        if frame.elements or self.element_provider is None:
            return frame
        try:
            elem_map = self.element_provider.element_map(frame)
        except Exception:
            return frame
        return Frame(
            frame_id=frame.frame_id,
            layout_version=frame.layout_version,
            captured_at=frame.captured_at,
            elements=elem_map.as_coord_dict(),
            diff_score=frame.diff_score,
            image_png=frame.image_png,
            width=frame.width,
            height=frame.height,
            frame_hash=frame.frame_hash,
            source=frame.source,
            grid_sig=frame.grid_sig,
            origin_x=frame.origin_x,
            origin_y=frame.origin_y,
            scale_factor=frame.scale_factor,
            capture_ms=frame.capture_ms,
            active_window=frame.active_window,
        )

    async def infer_loop(self) -> None:
        while not self.done:
            if self.paused:
                await asyncio.sleep(0.05)
                continue
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=0.05)
            except asyncio.TimeoutError:
                continue
            self.wake.clear()
            instr = self.instruction
            frame = self._pop_frame()
            if instr is None or frame is None:
                continue

            if self.enable_gating:
                ok, reason = should_infer(
                    instr,
                    frame,
                    self.executed_coords,
                    self.attempted_generation,
                    self.diff_threshold,
                    finished_generations=self.finished_generations,
                )
                if not ok:
                    if reason in ("gated_low_diff", "already_executed_at_current_coords", "already_executed"):
                        self.metrics.gated_skips += 1
                    continue
            else:
                reason = "ungated"
                if instr.generation_id in self.finished_generations or instr.generation_id in self.executed_coords:
                    continue

            att = self.attempts.get(instr.generation_id, 0)
            if att >= self.max_attempts_per_generation:
                continue

            # Pre-inference frame age check (queue staleness) - tight for fresh grounding.
            # Do NOT burn retry budget or stall permanently on a static screen: request a
            # fresh capture from observe_loop and retry on the next wake.
            max_pre_age = getattr(self.policy, "max_pre_inference_frame_age_s", self.policy.max_frame_age_s)
            if frame.source != "simulated" and frame.age_seconds() > max_pre_age:
                self.metrics.gated_skips += 1
                self.log(f"INFER skipped: frame too stale ({frame.age_seconds():.2f}s > {max_pre_age}s)")
                self.attempted_generation = 0
                self._need_fresh_frame = True
                await asyncio.sleep(min(0.05, max(0.005, max_pre_age * 0.2)))
                continue

            self.attempts[instr.generation_id] = att + 1
            self.attempted_generation = instr.generation_id

            if not frame.elements and self.element_provider is not None:
                frame = await asyncio.to_thread(self._enrich_elements, frame)

            token = CancellationToken(generation_id=instr.generation_id)
            self._current_token = token
            t_infer_start = time.monotonic()
            self.log(
                f"INFER gen={instr.generation_id} {instr.action} {instr.target!r} "
                f"on frame #{frame.frame_id}/v{frame.layout_version} ({reason})"
            )
            action_queued: Action | None = None
            try:
                async for chunk in self.model.stream(frame, instr, token):
                    if chunk.get("type") != "action":
                        continue
                    action = chunk["action"]
                    if action_queued is not None:
                        continue
                    # Always validate cancellation token & generation even if a misbehaving
                    # model ignored the token mid-stream.
                    if token.cancelled or action.generation_id != self.generation_id:
                        self.metrics.invalidated_before_execution += 1
                        self.log(
                            f"INFER discarding late/superseded action gen={action.generation_id} "
                            f"(current={self.generation_id})"
                        )
                        if not self.enable_early_exit:
                            continue
                        break
                    self.metrics.latencies.inference_action_s.append(
                        (time.monotonic() - t_infer_start) / self.time_scale
                    )
                    stale_reasons = (
                        validate_action_candidate(action, self.latest_frame, self.generation_id)
                        if self.enable_revalidation
                        else []
                    )
                    if stale_reasons:
                        self.metrics.invalidated_before_execution += 1
                        self.log(
                            f"INFER invalidated ({', '.join(stale_reasons)}); re-grounding on latest frame"
                        )
                        self.attempted_generation = 0
                        # Allow re-ground attempt on the moved frame without exhausting retry budget.
                        self.attempts[instr.generation_id] = max(0, self.attempts[instr.generation_id] - 1)
                        self.wake.set()
                        if self.enable_early_exit:
                            break
                        continue
                    if action.action == "click" and action.found:
                        bounds = validate_coordinates(
                            action.x, action.y, frame.width, frame.height,
                            self.policy.edge_margin_px,
                            origin_x=frame.origin_x, origin_y=frame.origin_y,
                        )
                        if bounds:
                            self.metrics.bounds_rejections += 1
                            self.log(f"INFER rejected out-of-bounds ({', '.join(bounds)})")
                            if self.enable_early_exit:
                                break
                            continue
                    # Enqueue with the EXACT frame the model grounded on (never latest_frame!).
                    if self.action_queue.full():
                        try:
                            self.action_queue.get_nowait()
                            self.metrics.aborted_before_execution += 1
                        except asyncio.QueueEmpty:
                            pass
                    self.action_queue.put_nowait((action, frame))
                    action_queued = action
                    if self.enable_early_exit:
                        break
            except InferenceCancelled:
                self.metrics.cancelled_inferences += 1
                self.log(f"INFER gen={instr.generation_id} cancelled")
                self.wake.set()
            except Exception as exc:
                self.metrics.model_errors += 1
                self.log(f"INFER error gen={instr.generation_id}: {exc}")
                if self.attempts.get(instr.generation_id, 0) < self.max_attempts_per_generation:
                    self.attempted_generation = 0  # bypass diff gate so retry actually runs
                    await asyncio.sleep(0.05 * self.time_scale)
                    self.wake.set()
            finally:
                if self._current_token is token:
                    self._current_token = None

    async def execute_loop(self) -> None:
        while not self.done:
            try:
                action, grounded_frame = await asyncio.wait_for(self.action_queue.get(), timeout=0.05)
            except asyncio.TimeoutError:
                continue
            if self.paused:
                continue
            if action.generation_id in self.finished_generations or action.generation_id in self.executed_coords:
                continue
            # Fast generation check before blocking re-capture.
            if action.generation_id != self.generation_id:
                self.metrics.invalidated_before_execution += 1
                self.metrics.aborted_before_execution += 1
                self.log(
                    f"EXECUTE dropped stale queued action gen={action.generation_id} "
                    f"(current={self.generation_id})"
                )
                continue

            if self.enable_revalidation:
                result = await asyncio.to_thread(
                    self.executor.execute_action, action, grounded_frame
                )
                self.metrics.revalidations = self.executor.revalidations
                self.metrics.destructive_blocks = self.executor.destructive_blocks
                self.metrics.bounds_rejections = self.executor.bounds_rejections
                self.metrics.regrounded_actions = self.executor.regrounded_count
                self.metrics.latencies.execution_s.append(result.exec_latency_ms / 1000.0)
                if result.status == "aborted":
                    self.metrics.aborted_before_execution += 1
                    self.metrics.invalidated_before_execution += 1
                    if action.generation_id == self.generation_id:
                        self.attempted_generation = 0
                        self.wake.set()
                    continue
                if result.status == "dry_run":
                    self.metrics.dry_run_actions += 1
                else:
                    self.metrics.real_actions += 1
                final_x, final_y = result.final_x, result.final_y
                fresh_ver = result.fresh_layout_version or action.frame_version
            else:
                final_x, final_y = action.x, action.y
                fresh_ver = action.frame_version
                self.metrics.dry_run_actions += 1

            # Simulation scoring against ground-truth world state (when running in sim)
            self._record_execution(action, final_x, final_y, fresh_ver)
            self.wake.set()

    def _record_execution(
        self, action: Action, x: int | None, y: int | None, frame_version: int
    ) -> None:
        key = (action.generation_id, action.action, action.target, x, y)
        if key == self._last_executed_key:
            return
        self._last_executed_key = key
        elapsed_now = self.elapsed()
        correct = True
        if self.world is not None:
            instr = self.instructions.get(action.generation_id)
            if self.world.gt_enabled:
                gen_ok = action.generation_id == self.generation_id and action.target == self.world.gt_target
            else:
                gen_ok = action.generation_id == self.generation_id
            if action.action == "click" and action.target:
                pos_ok = tuple(self.world.elements.get(action.target, (None, None))) == (x, y)
            else:
                pos_ok = True
            target_ok = instr is not None and (action.target == instr.target or not action.target)
            correct = gen_ok and pos_ok and target_ok

        self.metrics.actions_executed.append({
            "t": round(elapsed_now, 4),
            "action_id": action.action_id,
            "generation_id": action.generation_id,
            "action": action.action,
            "target": action.target,
            "x": x,
            "y": y,
            "frame_id": action.frame_id,
            "frame_version": frame_version,
            "correct": correct,
        })
        if correct:
            self.executed_coords[action.generation_id] = (x, y)
            self.finished_generations.add(action.generation_id)
            instr = self.instructions.get(action.generation_id)
            if instr is not None and action.generation_id not in self.metrics.latencies.speech_onset_to_action_s:
                self.metrics.latencies.speech_onset_to_action_s[action.generation_id] = max(
                    0.0, elapsed_now - instr.speech_onset_at
                )
                if instr.actionable_partial_at is not None:
                    self.metrics.latencies.partial_to_action_s[action.generation_id] = max(
                        0.0, elapsed_now - instr.actionable_partial_at
                    )
                if instr.final_transcript_at is not None:
                    self.metrics.latencies.final_to_action_s[action.generation_id] = max(
                        0.0, elapsed_now - instr.final_transcript_at
                    )
            self.log(f"RECORD {action.action} {action.target!r} @ ({x},{y}) [OK]")
        else:
            self.metrics.stale_actions_executed += 1
            self.log(f"RECORD {action.action} {action.target!r} @ ({x},{y}) [STALE]")
            if not self.enable_revalidation and action.generation_id == self.generation_id:
                self.attempted_generation = 0
                self.wake.set()

    async def run_scenario(self, scenario) -> dict[str, Any]:
        """Run a deterministic simulated scenario and return structured metrics."""
        from .scenarios import ScenarioDriver

        self._intended_targets = list(scenario.intended_targets)
        self.start_time = time.monotonic()
        driver = ScenarioDriver(scenario, self.world, self)
        tasks = [
            asyncio.create_task(driver.run()),
            asyncio.create_task(self.observe_loop()),
            asyncio.create_task(self.listen_loop()),
            asyncio.create_task(self.infer_loop()),
            asyncio.create_task(self.execute_loop()),
        ]
        try:
            await tasks[0]
        finally:
            self.done = True
            for task in tasks[1:]:
                task.cancel()
            await asyncio.gather(*tasks[1:], return_exceptions=True)
            if self.use_latest_mailbox:
                self.metrics.dropped_frames = self.mailbox.dropped_count
                self.metrics.mailbox_stats = self.mailbox.stats()
        return self.metrics.summarise_simulation(
            intended_targets=scenario.intended_targets,
            instructions=self.instructions,
            model=self.model,
            scenario_name=scenario.name,
        )

    async def run_continuous(self, duration: float | None = None) -> dict[str, Any]:
        """Run continuously against real screen/ASR/model until duration or EOF."""
        self.start_time = time.monotonic()
        tasks = [
            asyncio.create_task(self.observe_loop()),
            asyncio.create_task(self.listen_loop()),
            asyncio.create_task(self.infer_loop()),
            asyncio.create_task(self.execute_loop()),
        ]
        asr_task = (
            asyncio.create_task(self._pump_asr_to_voice_queue())
            if self.asr_provider is not None
            else None
        )
        try:
            if duration is not None:
                await asyncio.sleep(duration)
            elif asr_task is not None:
                await asr_task
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    pending = (
                        self.instruction is not None
                        and self.instruction.generation_id not in self.executed_coords
                        and self.attempts.get(self.instruction.generation_id, 0)
                        < self.max_attempts_per_generation
                    )
                    if not pending and self.voice_queue.empty() and self.action_queue.empty():
                        break
                    await asyncio.sleep(0.05)
            else:
                while not self.done:
                    await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            raise
        finally:
            self.done = True
            all_tasks = tasks + ([asr_task] if asr_task is not None else [])
            for t in all_tasks:
                t.cancel()
            await asyncio.gather(*all_tasks, return_exceptions=True)
            self.metrics.dropped_frames = self.mailbox.dropped_count
            self.metrics.mailbox_stats = self.mailbox.stats()
        return {
            "frames_observed": self.metrics.frames_observed,
            "frames_dropped": self.metrics.dropped_frames,
            "mailbox": self.metrics.mailbox_stats,
            "transcripts_seen": self.metrics.transcripts_seen,
            "instructions_created": self.metrics.instructions_created,
            "cancel_commands": self.metrics.cancel_commands,
            "cancelled_inferences": self.metrics.cancelled_inferences,
            "model_calls": getattr(self.model, "calls", 0),
            "model_errors": self.metrics.model_errors,
            "revalidations": self.metrics.revalidations,
            "aborted_before_execution": self.metrics.aborted_before_execution,
            "regrounded_actions": self.metrics.regrounded_actions,
            "bounds_rejections": self.metrics.bounds_rejections,
            "destructive_blocks": self.metrics.destructive_blocks,
            "dry_run_actions": self.metrics.dry_run_actions,
            "real_actions": self.metrics.real_actions,
            "latency_summary": self.metrics.latencies.summary(),
        }


class SequentialBaselineAgent:
    """Fair configurable sequential baseline: waits for final transcript,
    captures one frame, calls model, optionally revalidates / exits early,
    executes, repeats. No concurrency, no speculation, no mid-stream cancel.
    """

    def __init__(
        self,
        world: SimulatedWorld,
        model: VisionModel,
        *,
        revalidate: bool = False,
        early_exit: bool = False,
        confirm_call: bool = True,
        time_scale: float = 1.0,
        verbose: bool = False,
    ) -> None:
        self.world = world
        self.model = model
        self.revalidate = revalidate
        self.early_exit = early_exit
        self.confirm_call = confirm_call
        self.time_scale = max(0.05, time_scale)
        self.verbose = verbose

        self.voice_queue: asyncio.Queue[TranscriptEvent] = asyncio.Queue(maxsize=128)
        self.done = False
        self.start_time = time.monotonic()
        self.generation_id = 0
        self.instructions: dict[int, Instruction] = {}
        self.metrics = AgentMetrics()
        self._last_exec_key: tuple | None = None
        self.log_lines: list[str] = []

    def elapsed(self) -> float:
        return (time.monotonic() - self.start_time) / self.time_scale

    def log(self, msg: str) -> None:
        line = f"[{self.elapsed():6.2f}s] {msg}"
        self.log_lines.append(line)
        if self.verbose:
            print(line, flush=True)

    async def run_scenario(self, scenario) -> dict[str, Any]:
        from .scenarios import ScenarioDriver

        self.start_time = time.monotonic()
        driver = ScenarioDriver(scenario, self.world, self)
        driver_task = asyncio.create_task(driver.run())
        active: Instruction | None = None
        idle = True
        captures = 0
        last_onset_by_target: dict[str, float] = {}

        while not self.done:
            while not self.voice_queue.empty():
                ev = self.voice_queue.get_nowait()
                self.metrics.transcripts_seen += 1
                intent = parse_intent(ev.text)
                if intent.is_cancel:
                    self.metrics.cancel_commands += 1
                    self.generation_id += 1
                    active = None
                    idle = True
                    continue
                if intent.ambiguous or intent.action == "none":
                    continue
                if not ev.is_final:
                    if intent.target and intent.target not in last_onset_by_target:
                        last_onset_by_target[intent.target] = ev.timestamp
                    continue
                onset = last_onset_by_target.pop(intent.target or "", ev.timestamp)
                self.generation_id += 1
                active = Instruction(
                    generation_id=self.generation_id,
                    action=intent.action,  # type: ignore[arg-type]
                    target=intent.target,
                    text=ev.text,
                    speech_onset_at=onset,
                    final_transcript_at=ev.timestamp,
                    is_final=True,
                    text_input=intent.text_input,
                    key=intent.key,
                    keys=intent.keys,
                    scroll_dx=intent.scroll_dx,
                    scroll_dy=intent.scroll_dy,
                )
                self.instructions[self.generation_id] = active
                self.metrics.instructions_created += 1
                idle = False

            if active is None or idle:
                await asyncio.sleep(0.01 * self.time_scale)
                continue

            frame = self.world.snapshot(timestamp=time.monotonic(), diff_score=1.0).to_frame()
            captures += 1
            self.metrics.frames_observed = captures
            t_inf = time.monotonic()
            action: Action | None = None
            async for chunk in self.model.stream(frame, active, CancellationToken(active.generation_id)):
                if chunk.get("type") == "action":
                    action = chunk["action"]
                    self.metrics.latencies.inference_action_s.append(
                        (time.monotonic() - t_inf) / self.time_scale
                    )
                    if self.early_exit:
                        break

            if action is not None and self.revalidate:
                # Strong sequential baseline: also inspect newly arrived transcripts
                # at pre-click revalidation time so the comparison is completely fair.
                while not self.voice_queue.empty():
                    ev = self.voice_queue.get_nowait()
                    self.metrics.transcripts_seen += 1
                    intent = parse_intent(ev.text)
                    if intent.is_cancel:
                        self.metrics.cancel_commands += 1
                        self.generation_id += 1
                        active = None
                        idle = True
                        break
                    if intent.ambiguous or intent.action == "none":
                        continue
                    if not ev.is_final:
                        if intent.target and intent.target not in last_onset_by_target:
                            last_onset_by_target[intent.target] = ev.timestamp
                        if intent.target and active is not None and intent.target != active.target:
                            self.generation_id += 1
                            active = None
                        continue
                    onset = last_onset_by_target.pop(intent.target or "", ev.timestamp)
                    if active is None or intent.target != active.target or not active.is_final:
                        self.generation_id += 1
                        active = Instruction(
                            generation_id=self.generation_id,
                            action=intent.action,  # type: ignore[arg-type]
                            target=intent.target,
                            text=ev.text,
                            speech_onset_at=onset,
                            final_transcript_at=ev.timestamp,
                            is_final=True,
                            text_input=intent.text_input,
                            key=intent.key,
                            keys=intent.keys,
                            scroll_dx=intent.scroll_dx,
                            scroll_dy=intent.scroll_dy,
                        )
                        self.instructions[self.generation_id] = active
                        self.metrics.instructions_created += 1
                        idle = False
                fresh = self.world.snapshot(timestamp=time.monotonic(), diff_score=1.0).to_frame()
                self.metrics.revalidations += 1
                reasons = validate_action_candidate(action, fresh, self.generation_id)
                if reasons:
                    self.metrics.invalidated_before_execution += 1
                    self.metrics.aborted_before_execution += 1
                    continue

            if action is not None:
                key = (action.generation_id, action.target, action.x, action.y)
                if key == self._last_exec_key:
                    idle = True
                    continue
                self._last_exec_key = key
                now_el = self.elapsed()
                if self.world.gt_enabled:
                    target_ok = (action.action != "click" or action.target == self.world.gt_target)
                else:
                    target_ok = action.generation_id == self.generation_id
                correct = (
                    target_ok
                    and (
                        action.action != "click"
                        or tuple(self.world.elements.get(action.target, (None, None))) == (action.x, action.y)
                    )
                )
                self.metrics.actions_executed.append({
                    "t": round(now_el, 4),
                    "action_id": action.action_id,
                    "generation_id": action.generation_id,
                    "action": action.action,
                    "target": action.target,
                    "x": action.x,
                    "y": action.y,
                    "frame_version": action.frame_version,
                    "correct": correct,
                })
                if correct:
                    if action.generation_id not in self.metrics.latencies.speech_onset_to_action_s:
                        self.metrics.latencies.speech_onset_to_action_s[action.generation_id] = max(
                            0.0, now_el - active.speech_onset_at
                        )
                        if active.final_transcript_at is not None:
                            self.metrics.latencies.final_to_action_s[action.generation_id] = max(
                                0.0, now_el - active.final_transcript_at
                            )
                    if not self.confirm_call:
                        idle = True
                else:
                    self.metrics.stale_actions_executed += 1

        await driver_task
        total_frames = int(scenario.duration * DEFAULT_SCREEN_FPS)
        self.metrics.dropped_frames = max(0, total_frames - captures)
        return self.metrics.summarise_simulation(
            intended_targets=scenario.intended_targets,
            instructions=self.instructions,
            model=self.model,
            scenario_name=scenario.name,
        )
