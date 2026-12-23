"""Any task module can be the first one a process loads (#964).

A web process may load its first task module inside a request: with
create_app alone nothing has loaded one where the `experiments` folder is
absent, as in the Docker image. That module starts by importing
backend.celery_app, which imports every other task module; one of those
that asks the first by name for something it has not defined yet fails,
and the request with it (the pre-fill check, an archive import).
"""
import ast
import os
import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

CODE = """
    import sys
    sys.path.insert(0, sys.argv[1])
    sys.modules["experiments"] = None  # absent, as in the Docker image
    from backend import create_app
    create_app()
    assert "backend.celery_app" not in sys.modules
    from backend.tasks.imports import (
        import_twitter_archive, prefill_community_archive, snapshot_dir_for)
    print("ok")
"""


def test_the_import_tasks_load_first_in_a_fresh_process():
    env = {**os.environ, "DATABASE_URL": "sqlite://", "SECRET_KEY": "test",
           "ENCRYPTION_DISABLED": "true", "ANTHROPIC_API_KEY": "",
           "OPENAI_API_KEY": ""}
    out = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(CODE), str(REPO)],
        capture_output=True, text=True, cwd=REPO, env=env, timeout=120)
    assert out.stdout.strip().endswith("ok"), out.stderr[-2000:]


def test_no_task_module_takes_a_name_from_another_while_it_loads():
    """The same for all of them, read from their source: a name another
    task module defines is imported inside a function, or lives in a
    module under backend/utils. (`from backend.tasks import exports`
    takes the module, not a name of it, and is fine.)"""
    found = []
    for path in sorted((REPO / "backend" / "tasks").glob("*.py")):
        for node in ast.parse(path.read_text()).body:
            if (isinstance(node, ast.ImportFrom)
                    and (node.module or "").startswith("backend.tasks.")):
                found.append(f"{path.name}:{node.lineno} from {node.module}")
    assert found == []
