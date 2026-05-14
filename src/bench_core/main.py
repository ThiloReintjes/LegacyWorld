from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import dotenv
dotenv.load_dotenv()

import logging
from logging import getLogger

if __package__ in (None, ""):
    # Allow running the module directly via `python src/bench_core/main.py`.
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from bench_core import (
    Bench,
    BenchSvcClient,
    LegacyUseAgentHandler,
    TaskRunStatus,
    save_report,
)
from bench_core.agents import (
    AgentHandler,
    NoOpAgentHandler,
    MODE_CUSTOM,
    MODE_GENERATED_PROMPT,
)
from bench_core.task_registry import get_task_by_id, list_all_tasks
from bench_core.vm import VM

# Paths for VM management. Override via environment for non-Homebrew installs or
# x86 hosts (e.g. QEMU_SYSTEM_PATH=/usr/bin/qemu-system-x86_64).
QEMU_IMG_PATH = os.getenv("QEMU_IMG_PATH", "/opt/homebrew/bin/qemu-img")
QEMU_SYSTEM_PATH = os.getenv("QEMU_SYSTEM_PATH", "/opt/homebrew/bin/qemu-system-aarch64")
BASE_IMAGE_PATH = os.getenv("BASE_IMAGE_PATH", "snapshots/win-base.qcow2")


DEFAULT_BENCH_SVC_PORT = 5000
DEFAULT_RDP_HOST_PORT = 3389

BENCHMARK_MODE = os.getenv("BENCHMARK_MODE", MODE_CUSTOM)


_logger = getLogger(__name__)


def pick_host_port(preferred_port: int, *, avoid: set[int] | None = None) -> int:
    """Return an available TCP port, preferring ``preferred_port`` if free."""

    avoid = avoid or set()

    def _is_listening(port: int) -> bool:
        hosts = ["127.0.0.1"]
        if socket.has_ipv6:
            hosts.append("::1")
        for host in hosts:
            try:
                with socket.socket(socket.AF_INET6 if host == "::1" else socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.settimeout(0.1)
                    if sock.connect_ex((host, port)) == 0:
                        return True
            except OSError:
                continue
        return False

    def _can_bind_all(port: int) -> bool:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", port))
        except OSError:
            return False

        if socket.has_ipv6:
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
                    sock.bind(("::1", port))
            except OSError:
                return False
        return True

    def _port_free(port: int) -> bool:
        if port in avoid:
            return False
        if _is_listening(port):
            return False
        return _can_bind_all(port)

    if _port_free(preferred_port):
        return preferred_port

    _logger.info("Preferred port %s unavailable; selecting an alternative", preferred_port)

    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if _port_free(port):
            return port

def configure_legacy_use_agent(
    model: str | None = None,
    provider: str | None = None,
    region: str | None = None,
    *,
    mode: str = MODE_CUSTOM,
) -> Optional[LegacyUseAgentHandler]:
    api_host = os.getenv("LEGACY_AGENT_HOST")
    api_key = os.getenv("LEGACY_AGENT_KEY")
    target_id = os.getenv("LEGACY_AGENT_TARGET_ID")

    if not (api_host and api_key and target_id):
        logging.info(
            "Legacy agent configuration not provided; running without agent handler: "
            "api_host_set=%s, api_key_set=%s, target_id_set=%s",
            bool(api_host),
            bool(api_key),
            bool(target_id),
        )
        return None

    handler = LegacyUseAgentHandler(
        api_host=api_host,
        api_key=api_key,
        target_id=target_id,
        model=model,
        provider=provider,
        mode=mode,
        region=region,
    )
    logging.info("Configured legacy agent handler targeting %s", target_id)
    return handler


# Define agents to benchmark
# Each entry should have:
#   - label: Human-readable name for the agent
#   - handler_factory: Callable that returns an AgentHandler or None
def _create_baseline_agent() -> NoOpAgentHandler:
    return NoOpAgentHandler(name="baseline")


def normalize_mode(mode: Optional[str]) -> str:
    if not mode:
        return MODE_CUSTOM
    normalized = str(mode).strip().lower()
    if normalized in {"gen", "generated", MODE_GENERATED_PROMPT}:
        return MODE_GENERATED_PROMPT
    if normalized in {"default", "normal", MODE_CUSTOM}:
        return MODE_CUSTOM
    return normalized


AGENTS: list[dict[str, Any]] = [
    # {
    #     "label": "baseline",
    #     "handler_factory": _create_baseline_agent,
    # },
    # {
    #     "label": "kimi-k2.5",
    #     "handler_factory": lambda: configure_legacy_use_agent(
    #         model="moonshotai.kimi-k2.5", 
    #         provider="kimi_bedrock",
    #         region="eu-west-2"
    #     ),
    # },
    # {
    #     "label": "gemini-2.5",
    #     "handler_factory": lambda: configure_legacy_use_agent(
    #         model="gemini-2.5-computer-use-preview-10-2025", 
    #         provider="gemini"
    #     ),
    # },
    {
        "label": "sonnet-4-6",
        "handler_factory": lambda: configure_legacy_use_agent(
            model="global.anthropic.claude-sonnet-4-6", 
            provider="bedrock",
            region="eu-west-1"
        ),
    },
    # {
    #     "label": "gpt-5-4",
    #     "handler_factory": lambda: configure_legacy_use_agent(
    #             model="gpt-5.4",
    #             provider="openai",
    #         ),
    # },
    # {
    #     "label": "haiku-4-5",
    #     "handler_factory": lambda: configure_legacy_use_agent(
    #         model="global.anthropic.claude-haiku-4-5-20251001-v1:0", 
    #         provider="bedrock",
    #         region="eu-west-1"
    #     ),
    # },
    # {
    #     "label": "opus-4-6",
    #     "handler_factory": lambda: configure_legacy_use_agent(
    #         model="global.anthropic.claude-opus-4-5-20251101-v1:0", 
    #         provider="bedrock",
    #         region="eu-west-1"
    #     ),
    # },
]


def run_benchmark_for_agent(
    mode: Optional[str],
    agent_label: str,
    agent_handler: Optional[AgentHandler],
    tasks: list,
    task_id: Optional[str],
    bench_host_port: int,
    rdp_host_port: int,
    bench_svc_url: str,
    parent_run_dir: Path,
) -> dict[str, Any]:
    """Run benchmark suite for a single agent and return run summary."""
    mode = normalize_mode(mode)
    run_started_at = datetime.now(timezone.utc)
    run_start_time = time.time()
    run_timestamp = run_started_at.strftime("%Y%m%dT%H%M%SZ")
    run_dir_name = f"agent_{agent_label}"
    if mode != MODE_CUSTOM:
        run_dir_name = f"{run_dir_name}_{mode}"
    run_dir = parent_run_dir / run_dir_name
    run_dir.mkdir(parents=True, exist_ok=True)

    # filter tasks by mode
    if mode == MODE_GENERATED_PROMPT:
        tasks = [task for task in tasks if task.generated_prompt_available]
    
    agent_name = agent_handler.name if agent_handler else "no-agent"
    logging.info("="*60)
    logging.info("Running benchmark for agent: %s (%s) [mode=%s]", agent_label, agent_name, mode)
    logging.info("Running %d task(s)", len(tasks))
    logging.info("Results will be saved to: %s", run_dir)

    results = []
    try:
        for i, task in enumerate(tasks):
            for variant_name in task.variant_names():
                logging.info("="*60)
                logging.info(
                    "Starting VM for task %s variant %s: %s",
                    task.id,
                    variant_name,
                    task.name,
                )
                logging.info("Task %s / %s: %s", i+1, len(tasks), task.name)
                vm_start_time = time.time()

                vm = VM(
                    base_image_path=BASE_IMAGE_PATH,
                    vm_runner_path=QEMU_SYSTEM_PATH,
                    qemu_img_path=QEMU_IMG_PATH,
                    bench_svc_host_port=bench_host_port,
                    rdp_host_port=rdp_host_port,
                    enable_qemu_vnc=False,
                )

                try:
                    with vm:
                        vm_ready_time = time.time()
                        logging.info("VM ready in %.1f seconds", vm_ready_time - vm_start_time)

                        client = BenchSvcClient(bench_svc_url)
                        bench = Bench(client)

                        logging.info("Running task %s variant %s: %s", task.id, variant_name, task.name)
                        result = bench.bench_task(task, variant_name=variant_name, agent_handler=agent_handler)
                        report_path = save_report(result, task, output_dir=run_dir, mode=mode)
                        results.append(
                            {
                                "task": task,
                                "variant_name": variant_name,
                                "result": result,
                                "report_path": str(report_path),
                            }
                        )

                        print(f"\nTask {result.task_id} ({task.name}) variant '{variant_name}': {result.status.value}")
                        print(f"  Message: {result.message}")
                        print(f"  Report: {report_path}")
                finally:
                    vm_stop_time = time.time()
                    logging.info("VM stopped. Total VM lifetime: %.1f seconds", vm_stop_time - vm_start_time)
    finally:
        if agent_handler is not None:
            agent_handler.close()

    # Summary
    run_end_time = time.time()
    run_completed_at = datetime.now(timezone.utc)
    run_wall_time_seconds = run_end_time - run_start_time

    status_counts: dict[str, int] = {}
    total_success = 0
    total_cost = 0.0
    total_input_tokens = 0
    total_output_tokens = 0
    agent_runs = 0
    total_agent_duration = 0.0
    tasks_summary = []

    for entry in results:
        task = entry["task"]
        variant_name = entry["variant_name"]
        result = entry["result"]
        status_value = result.status.value
        status_counts[status_value] = status_counts.get(status_value, 0) + 1
        if result.status is TaskRunStatus.AGENT_SUCCESS_STATE_VALID:
            total_success += 1

        agent_result = result.agent_result
        agent_summary = None
        if agent_result is not None:
            agent_runs += 1
            agent_summary = agent_result.to_dict()
            if agent_result.total_input_tokens is not None:
                total_input_tokens += agent_result.total_input_tokens
            if agent_result.total_output_tokens is not None:
                total_output_tokens += agent_result.total_output_tokens
            if agent_result.cost is not None:
                total_cost += agent_result.cost
            if agent_result.duration_seconds is not None:
                total_agent_duration += agent_result.duration_seconds

        tasks_summary.append(
            {
                "task_id": result.task_id,
                "task_name": task.name,
                "variant_name": variant_name,
                "mode": mode,
                "status": status_value,
                "message": result.message,
                "report_path": entry["report_path"],
                "agent": agent_summary,
            }
        )

    successful = total_success
    failed = len(results) - successful
    run_summary = {
        "agent_label": agent_label,
        "agent_name": agent_name,
        "mode": mode,
        "run_timestamp": run_timestamp,
        "run_started_at": run_started_at.replace(microsecond=0).isoformat() + "Z",
        "run_completed_at": run_completed_at.replace(microsecond=0).isoformat() + "Z",
        "run_wall_time_seconds": run_wall_time_seconds,
        "hostname": socket.gethostname(),
        "task_filter": task_id,
        "tasks_total": len(results),
        "tasks_successful": successful,
        "tasks_failed": failed,
        "tasks_by_status": status_counts,
        "agent_metrics": {
            "runs_with_agent": agent_runs,
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "total_cost": total_cost,
            "average_cost_per_run": (total_cost / agent_runs) if agent_runs else 0.0,
            "total_agent_duration_seconds": total_agent_duration,
            "average_agent_duration_seconds": (total_agent_duration / agent_runs) if agent_runs else 0.0,
        },
        "results_directory": str(run_dir.resolve()),
        "bench_service_url": bench_svc_url,
        "tasks": tasks_summary,
    }

    summary_path = run_dir / "run_summary.json"
    summary_path.write_text(json.dumps(run_summary, indent=2, default=str))

    print(f"\n{'='*60}")
    print(f"Agent: {agent_label} ({agent_name})")
    print(f"Completed {len(results)} task variant run(s)")
    print(f"Results directory: {run_dir}")
    print(f"Run started: {run_summary['run_started_at']}")
    print(f"Run completed: {run_summary['run_completed_at']}")
    print(f"Wall-clock duration: {run_wall_time_seconds:.1f} seconds")
    print(f"Successful variants: {successful}")
    print(f"Failed or incomplete variants: {failed}")
    for entry in results:
        task = entry["task"]
        variant_name = entry["variant_name"]
        result = entry["result"]
        status_symbol = "✓" if result.status is TaskRunStatus.AGENT_SUCCESS_STATE_VALID else "✗"
        print(f"  {status_symbol} {task.id} [{variant_name}]: {result.status.value}")

    if agent_runs:
        print("Agent usage:")
        print(f"  Runs: {agent_runs}")
        print(f"  Total tokens (in/out): {total_input_tokens}/{total_output_tokens}")
        print(f"  Total cost: ${total_cost:.4f}")

    print(f"Run summary JSON: {summary_path}")

    return run_summary


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    parser = argparse.ArgumentParser(description="Run the benchmark suite.")
    parser.add_argument("task_id", nargs="?", default=None, help="Task id to run (default: all)")
    parser.add_argument(
        "--mode",
        default=BENCHMARK_MODE,
        help="Benchmark mode: custom or generated-prompt (also accepts gen)",
    )
    args = parser.parse_args()

    # Get tasks to run: specific task ID or all tasks
    task_id = args.task_id
    tasks = [get_task_by_id(task_id)] if task_id else list_all_tasks()
    
    if not tasks:
        raise RuntimeError("No tasks available")

    benchmark_mode = normalize_mode(args.mode)
    logging.info("Benchmark mode set to: %s", benchmark_mode)
    
    # Create parent run directory for all agents
    overall_start_time = time.time()
    overall_started_at = datetime.now(timezone.utc)
    overall_timestamp = overall_started_at.strftime("%Y%m%dT%H%M%SZ")
    parent_run_dir = Path("bench_results") / f"run_{overall_timestamp}"
    parent_run_dir.mkdir(parents=True, exist_ok=True)
    logging.info("Multi-agent benchmark run directory: %s", parent_run_dir)
    
    # Pick ports once for all agent runs
    bench_host_port = pick_host_port(DEFAULT_BENCH_SVC_PORT)
    rdp_host_port = pick_host_port(DEFAULT_RDP_HOST_PORT, avoid={bench_host_port})
    bench_svc_url = f"http://localhost:{bench_host_port}"
    logging.info(
        "Using BenchSvc host port %s and RDP host port %s",
        bench_host_port,
        rdp_host_port,
    )

    # Run benchmark for each agent
    all_run_summaries = []
    
    for agent_config in AGENTS:
        agent_label = agent_config["label"]
        handler_factory = agent_config["handler_factory"]
        mode = benchmark_mode
        
        try:
            agent_handler = handler_factory()
            if agent_handler is None:
                logging.warning("Skipping agent '%s' - handler factory returned None", agent_label)
                continue
            if hasattr(agent_handler, "mode"):
                agent_handler.mode = mode
        except Exception as exc:
            logging.error("Failed to create handler for agent '%s': %s", agent_label, exc, exc_info=True)
            continue
        
        try:
            run_summary = run_benchmark_for_agent(
                mode=mode,
                agent_label=agent_label,
                agent_handler=agent_handler,
                tasks=tasks,
                task_id=task_id,
                bench_host_port=bench_host_port,
                rdp_host_port=rdp_host_port,
                bench_svc_url=bench_svc_url,
                parent_run_dir=parent_run_dir,
            )
            all_run_summaries.append(run_summary)
        except Exception as exc:
            logging.error("Failed to run benchmark for agent '%s': %s", agent_label, exc, exc_info=True)
            continue

    # Generate CSV comparison report
    if all_run_summaries:
        from bench_core.reporting import write_agent_comparison_csv
        
        overall_end_time = time.time()
        csv_path = write_agent_comparison_csv(all_run_summaries, overall_timestamp, parent_run_dir)
        
        print(f"\n{'='*60}")
        print(f"Multi-agent benchmark completed")
        print(f"Total agents tested: {len(all_run_summaries)}")
        print(f"Total wall-clock time: {overall_end_time - overall_start_time:.1f} seconds")
        print(f"Results directory: {parent_run_dir}")
        print(f"Agent comparison CSV: {csv_path}")
        
        # Determine overall success (all agents succeeded on all tasks)
        total_failed = sum(run_summary.get("tasks_failed", 0) for run_summary in all_run_summaries)
        return 0 if total_failed == 0 else 1
    else:
        logging.error("No agents were successfully benchmarked")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
