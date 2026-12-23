"""Latency, correctness, backpressure, and cost metrics for VoxFrame AI."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any


def compute_percentiles(values: list[float]) -> dict[str, float | None]:
    """Compute descriptive statistics and nearest-rank percentiles with 95% CI."""
    if not values:
        return {
            "n": 0,
            "mean": None,
            "std": None,
            "ci95_half_width": None,
            "min": None,
            "p50": None,
            "p90": None,
            "p95": None,
            "p99": None,
            "max": None,
        }
    ordered = sorted(values)
    n = len(ordered)

    def rank_pct(p: float) -> float:
        idx = max(0, min(n - 1, math.ceil(p / 100.0 * n) - 1))
        return round(ordered[idx], 4)

    mean = statistics.fmean(ordered)
    std = statistics.stdev(ordered) if n >= 2 else 0.0
    ci95 = (1.96 * std / math.sqrt(n)) if n >= 2 else None
    return {
        "n": n,
        "mean": round(mean, 4),
        "std": round(std, 4) if n >= 2 else None,
        "ci95_half_width": round(ci95, 4) if ci95 is not None else None,
        "min": round(ordered[0], 4),
        "p50": rank_pct(50),
        "p90": rank_pct(90),
        "p95": rank_pct(95),
        "p99": rank_pct(99),
        "max": round(ordered[-1], 4),
    }


@dataclass
class LatencyStats:
    """Stores stage-by-stage timing records per task/generation."""

    speech_onset_to_action_s: dict[int, float] = field(default_factory=dict)
    partial_to_action_s: dict[int, float] = field(default_factory=dict)
    final_to_action_s: dict[int, float] = field(default_factory=dict)
    inference_action_s: list[float] = field(default_factory=list)
    execution_s: list[float] = field(default_factory=list)
    queue_age_s: list[float] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "speech_onset_to_action_s": compute_percentiles(
                list(self.speech_onset_to_action_s.values())
            ),
            "partial_to_action_s": compute_percentiles(
                list(self.partial_to_action_s.values())
            ),
            "final_to_action_s": compute_percentiles(
                list(self.final_to_action_s.values())
            ),
            "inference_action_s": compute_percentiles(self.inference_action_s),
            "execution_s": compute_percentiles(self.execution_s),
            "queue_age_s": compute_percentiles(self.queue_age_s),
        }


@dataclass
class AgentMetrics:
    """Comprehensive runtime metrics recorded during an agent run."""

    actions_executed: list[dict[str, Any]] = field(default_factory=list)
    stale_actions_executed: int = 0
    invalidated_before_execution: int = 0
    cancelled_inferences: int = 0
    cancel_commands: int = 0
    gated_skips: int = 0
    frames_observed: int = 0
    dropped_frames: int = 0
    revalidations: int = 0
    aborted_before_execution: int = 0
    regrounded_actions: int = 0
    bounds_rejections: int = 0
    destructive_blocks: int = 0
    dry_run_actions: int = 0
    real_actions: int = 0
    model_errors: int = 0
    transcripts_seen: int = 0
    instructions_created: int = 0
    latencies: LatencyStats = field(default_factory=LatencyStats)
    mailbox_stats: dict[str, Any] = field(default_factory=dict)

    def summarise_simulation(
        self,
        *,
        intended_targets: list[str],
        instructions: dict[int, Any],
        model: Any,
        scenario_name: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # Match each intended target instance at most once in chronological order
        # so superseded mind-changes can NEVER inflate tasks_completed > total!
        remaining = list(intended_targets)
        matched_gens: list[int] = []
        for gid in sorted(instructions):
            instr = instructions[gid]
            if gid not in self.latencies.speech_onset_to_action_s:
                continue
            if instr.target in remaining:
                remaining.remove(instr.target)
                matched_gens.append(gid)

        by_task: dict[str, float] = {}
        onset_vals: list[float] = []
        partial_vals: list[float] = []
        final_vals: list[float] = []
        for gid in matched_gens:
            lat = self.latencies.speech_onset_to_action_s[gid]
            onset_vals.append(lat)
            label = instructions[gid].target or f"gen_{gid}"
            if label in by_task:
                label = f"{label}#{gid}"
            by_task[label] = round(lat, 4)
            if gid in self.latencies.partial_to_action_s:
                partial_vals.append(self.latencies.partial_to_action_s[gid])
            if gid in self.latencies.final_to_action_s:
                final_vals.append(self.latencies.final_to_action_s[gid])

        completed = len(onset_vals)
        total = len(intended_targets)
        out: dict[str, Any] = {
            "scenario": scenario_name,
            "tasks_completed": f"{completed}/{total}",
            "success_rate": round(completed / total, 4) if total else 0.0,
            "latency_s_by_task": by_task,
            "end_to_end_latency_s": compute_percentiles(onset_vals),
            "partial_latency_s": compute_percentiles(partial_vals),
            "final_latency_s": compute_percentiles(final_vals),
            "inference_latency_s": compute_percentiles(self.latencies.inference_action_s),
            "execution_latency_s": compute_percentiles(self.latencies.execution_s),
            "queue_age_s": compute_percentiles(self.latencies.queue_age_s),
            "actions_executed": len(self.actions_executed),
            "stale_actions_executed": self.stale_actions_executed,
            "invalidated_before_execution": self.invalidated_before_execution,
            "regrounded_actions": self.regrounded_actions,
            "cancelled_inferences": self.cancelled_inferences,
            "cancel_commands": self.cancel_commands,
            "model_calls": getattr(model, "calls", 0),
            "model_calls_completed": getattr(model, "completed", 0),
            "model_calls_cancelled": getattr(model, "cancelled", 0),
            "model_errors": self.model_errors,
            "gated_skips": self.gated_skips,
            "frames_observed": self.frames_observed,
            "frames_dropped": self.dropped_frames,
            "pre_exec_revalidations": self.revalidations,
            "aborted_before_execution": self.aborted_before_execution,
            "bounds_rejections": self.bounds_rejections,
            "destructive_blocks": self.destructive_blocks,
            "dry_run_actions": self.dry_run_actions,
            "real_actions": self.real_actions,
            "cost_proxy_tokens": getattr(model, "cost_proxy_tokens", 0),
            "estimated_cost_usd": getattr(model, "estimated_cost_usd", None),
            "mailbox": self.mailbox_stats,
            "actions": self.actions_executed,
        }
        if extra:
            out.update(extra)
        return out
