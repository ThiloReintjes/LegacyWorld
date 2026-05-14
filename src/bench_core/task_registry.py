from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Dict, List

from .benchmark import TaskDefinition


class TaskRegistry:
    def __init__(self, tasks_dir: Path | str = "tasks") -> None:
        self.tasks_dir = Path(tasks_dir)
        self._tasks: Dict[str, TaskDefinition] = {}
        self._loaded = False

    def _load(self) -> None:
        if self._loaded or not self.tasks_dir.exists():
            return
        
        for task_file in self.tasks_dir.rglob("task_*.py"):
            spec = importlib.util.spec_from_file_location(f"_task_{id(task_file)}", task_file)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = module
                spec.loader.exec_module(module)
                
                if hasattr(module, "create_task"):
                    task = module.create_task()
                    if task.id not in self._tasks:
                        self._tasks[task.id] = task
        
        self._loaded = True

    def get_task_by_id(self, task_id: str) -> TaskDefinition:
        self._load()
        if task_id not in self._tasks:
            available = ", ".join(sorted(self._tasks.keys()))
            raise KeyError(f"Task '{task_id}' not found. Available: {available or 'none'}")
        return self._tasks[task_id]

    def list_all_tasks(self) -> List[TaskDefinition]:
        self._load()
        return list(self._tasks.values())


_registry = TaskRegistry()

def get_task_by_id(task_id: str) -> TaskDefinition:
    return _registry.get_task_by_id(task_id)

def list_all_tasks() -> List[TaskDefinition]:
    return _registry.list_all_tasks()