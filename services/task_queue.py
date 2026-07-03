"""
Simple in-process threaded task queue.
Note: tasks are local to the worker process — not suitable for multi-worker setups
without sticky sessions or Redis-backed state.
"""
import threading
import time
import uuid
from typing import Callable

_tasks: dict = {}
_task_lock = threading.Lock()


def submit(fn: Callable, *args, **kwargs) -> str:
    """Submit a task and return its task_id."""
    task_id = str(uuid.uuid4())
    with _task_lock:
        _tasks[task_id] = {'status': 'pending', 'result': None, 'error': None, 'created': time.time()}

    def run():
        with _task_lock:
            _tasks[task_id]['status'] = 'running'
        try:
            result = fn(*args, **kwargs)
            with _task_lock:
                _tasks[task_id]['result'] = result
                _tasks[task_id]['status'] = 'done'
        except Exception as e:
            import logging
            logging.getLogger(__name__).exception("background task %s failed", task_id)
            with _task_lock:
                _tasks[task_id]['status'] = 'error'
                _tasks[task_id]['error'] = str(e)

    threading.Thread(target=run, daemon=True).start()
    return task_id


def get_status(task_id: str) -> dict:
    with _task_lock:
        return dict(_tasks.get(task_id, {'status': 'not_found'}))
