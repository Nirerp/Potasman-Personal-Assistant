"""Control only this deployment and project-owned Linux process groups."""

import fcntl
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".data" / "lifecycle"
PROJECT = os.getenv("PROJECT_ID", "")
REGION = os.getenv("GCP_REGION", "europe-west1")
REPO = os.getenv("DEPLOY_REPO", "")
SERVICES = ("financial-worker", "financial-portal", "financial-api")
PORTS = {"portal": 8800, "dev": 8080}
JOB = ("scheduler", "jobs", "agent-tick")
QUEUE = ("tasks", "queues", "financial")
FLAG = STATE / "restore-releases"


def run(*args):
    return subprocess.run(
        args, check=True, text=True, stdout=subprocess.PIPE, timeout=180
    ).stdout.strip()


def cloud(*args):
    if not PROJECT:
        raise RuntimeError("Set PROJECT_ID before using cloud controls")
    return run("gcloud", *args, "--project=" + PROJECT, "--quiet")


def control(resource, action):
    group, kind, name = resource
    return cloud(
        group, kind, action, name, "--location=" + REGION, "--format=value(state)"
    )


def scale(name):
    data = json.loads(
        cloud(
            "run",
            "services",
            "describe",
            name,
            "--region=" + REGION,
            "--format=json(metadata.annotations)",
        )
    )
    a = data["metadata"].get("annotations", {})
    if a.get("run.googleapis.com/scalingMode") == "manual":
        return "manual:" + str(
            a.get("run.googleapis.com/manualInstanceCount", "unknown")
        )
    return "auto"


def release_enabled():
    if not REPO:
        return False
    return (
        run(
            "gh",
            "api",
            f"repos/{REPO}/actions/variables/RELEASES_ENABLED",
            "--jq",
            ".value",
        )
        == "true"
    )


def releases(enable):
    if not REPO:
        return False
    if enable:
        if not FLAG.exists():
            return
        if (
            run("gh", "api", f"repos/{REPO}/branches/main", "--jq", ".protected")
            != "true"
        ):
            raise RuntimeError("Branch protection is inactive. Releases stay disabled.")
        run(
            "gh",
            "variable",
            "set",
            "RELEASES_ENABLED",
            "--body",
            "true",
            "--repo",
            REPO,
        )
        if not release_enabled():
            raise RuntimeError("Release switch did not resume")
        FLAG.unlink()
    else:
        if release_enabled():
            FLAG.touch()
            run(
                "gh",
                "variable",
                "set",
                "RELEASES_ENABLED",
                "--body",
                "false",
                "--repo",
                REPO,
            )
        if release_enabled():
            raise RuntimeError("Could not pause production releases")
        # Do not interrupt an already active rollout.
        for _ in range(90):
            active = run(
                "gh",
                "api",
                f"repos/{REPO}/actions/workflows/deploy.yml/runs?status=in_progress",
                "--jq",
                ".total_count",
            )
            if active == "0":
                return
            print("Waiting for the running release to finish...", flush=True)
            time.sleep(10)
        raise RuntimeError(
            "Deployment still running. Retry make stop when it finishes."
        )


def change_service(name, enable):
    target = "auto" if enable else "manual:0"
    current = scale(name)
    if current == target:
        return
    if current not in ("auto", "manual:0"):
        raise RuntimeError(f"Unexpected scaling on {name}: {current}")
    cloud(
        "run",
        "services",
        "update",
        name,
        "--region=" + REGION,
        "--scaling=" + ("auto" if enable else "0"),
        "--format=value(metadata.name)",
    )
    if scale(name) != target:
        raise RuntimeError(f"{name} did not reach {target}")


def change_resource(resource, enable):
    target = ("ENABLED" if resource == JOB else "RUNNING") if enable else "PAUSED"
    if control(resource, "describe") != target:
        control(resource, "resume" if enable else "pause")
        if control(resource, "describe") != target:
            raise RuntimeError(f"{resource[-1]} did not reach {target}")


def services() -> tuple[str, ...]:
    settings = ROOT / "terraform/workspace.auto.tfvars.json"
    if settings.exists() and json.loads(settings.read_text()).get("oauth_image"):
        return (*SERVICES, "financial-oauth")
    return SERVICES


def transition(enable, *, keep_portal=False):
    if enable:
        for name in services():
            change_service(name, True)
        change_resource(QUEUE, True)
        change_resource(JOB, True)
        releases(True)
        return
    releases(False)
    failures = []
    for obj in (JOB, QUEUE, *reversed(services())):
        try:
            if keep_portal and obj == "financial-portal":
                continue
            if isinstance(obj, tuple):
                change_resource(obj, False)
            else:
                change_service(obj, False)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
            failures.append(f"{obj}: {exc}")
    if failures:
        raise RuntimeError("Incomplete pause. Retry make stop. " + " / ".join(failures))


def birth(pid):
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] != "Z" and os.getpgid(pid) == pid:
            return fields[19]
    except (FileNotFoundError, ProcessLookupError):
        pass
    return None


def owned(name):
    path = STATE / name
    if path.exists():
        pid, started = json.loads(path.read_text())
        if pid > 1 and started and birth(pid) == started:
            return pid
    return None


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def halt(name):
    pid = owned(name)
    if pid:
        os.killpg(pid, signal.SIGTERM)
        for _ in range(50):
            if not owned(name):
                break
            time.sleep(0.1)
        if owned(name):
            raise RuntimeError(f"{name} did not exit cleanly")
    (STATE / name).unlink(missing_ok=True)


def start_local(name):
    port = PORTS[name]
    if owned(name) and listening(port):
        return
    if listening(port):
        raise RuntimeError(
            f"Port {port} is occupied by an unmanaged process. Left it untouched."
        )
    if owned(name):
        halt(name)
    env = os.environ.copy()
    if name == "portal":
        if scale("financial-portal") != "auto":
            raise RuntimeError("Portal paused. Use make start.")
        env["PATH"] = (
            str(ROOT / ".venv/proxy/usr/lib/google-cloud-sdk/bin")
            + os.pathsep
            + env["PATH"]
        )
        cmd = [
            "gcloud",
            "run",
            "services",
            "proxy",
            "financial-portal",
            "--project=" + PROJECT,
            "--region=" + REGION,
            "--port=8800",
            "--quiet",
        ]
    else:
        for k in (
            "PROJECT_ID",
            "TELEGRAM_TOKEN",
            "TELEGRAM_SECRET",
            "CHAT_ID",
            "DEVICE_AUTH",
        ):
            env.pop(k, None)
        password = STATE / "dev-password"
        if not password.exists():
            password.write_text(secrets.token_urlsafe(24))
        env.update(
            ROLE="local",
            OWNER="sandbox",
            AI_ENABLED="0",
            LOCAL_PASSWORD=password.read_text(),
            PORT=str(port),
        )
        cmd = ["uv", "run", "--frozen", "financial-agent"]
    log = STATE / (name + ".log")
    with log.open("w") as out:
        proc = subprocess.Popen(
            cmd,
            env=env,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
        )
    (STATE / name).write_text(json.dumps([proc.pid, birth(proc.pid)]))
    for _ in range(200):
        if proc.poll() is not None:
            break
        if listening(port) and owned(name):
            return
        time.sleep(0.15)
    halt(name)
    raise RuntimeError(f"{name} failed to start. See {log}")


def status(remote=True):
    for name, port in PORTS.items():
        state = (
            f"http://127.0.0.1:{port}"
            if owned(name) and listening(port)
            else ("unmanaged port in use" if listening(port) else "off")
        )
        print(name, state)
    if remote:
        print(PROJECT, REGION)
        for name in services():
            print(name, scale(name))
        for obj in (QUEUE, JOB):
            print(obj[-1], control(obj, "describe"))
        print("Automatic releases", "enabled" if release_enabled() else "disabled")


def main(action):
    if action not in ("dev", "local-stop") and not PROJECT:
        raise RuntimeError("Set PROJECT_ID before using cloud controls")
    if action in ("stop", "stop-all", "local-stop"):
        for name in PORTS:
            halt(name)
    if action in ("start", "cloud-start", "stop", "stop-all"):
        transition(action in ("start", "cloud-start"), keep_portal=action == "stop")
    if action in ("start", "portal", "dashboard"):
        info = json.loads(
            cloud(
                "run",
                "services",
                "describe",
                "financial-portal",
                "--region=" + REGION,
                "--format=json(status.url,metadata.annotations)",
            )
        )
        iap = (
            info["metadata"]
            .get("annotations", {})
            .get("run.googleapis.com/iap-enabled")
            == "true"
        )
        if not iap:
            start_local("portal")
        if action == "dashboard":
            webbrowser.open(info["status"]["url"] if iap else "http://127.0.0.1:8800")
    if action == "dev":
        start_local("dev")
        print(
            "SQLite sandbox user owner. Password stored in .data/lifecycle/dev-password"
        )
    status(action not in ("local-stop", "dev", "portal"))
    if action in ("stop", "stop-all"):
        print("Workload paused. Stored data, secrets and images remain billable.")


if __name__ == "__main__":
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with (STATE / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            main(sys.argv[1])
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        raise SystemExit(f"Lifecycle operation failed: {exc}") from None
