"""Release one image with reversible traffic changes. Never mutate service IAM or secrets."""

import json
import os
import re
import subprocess
import sys
import time

import httpx

SERVICES = ("financial-worker", "financial-portal", "financial-api")


def cloud(*args):
    result = subprocess.run(
        [
            "gcloud",
            "run",
            *args,
            "--quiet",
            "--project=" + os.environ["PROJECT_ID"],
            "--region=" + os.getenv("GCP_REGION", "europe-west1"),
            "--format=json",
        ],
        check=True,
        stdout=subprocess.PIPE,
        timeout=330,
    )
    return json.loads(result.stdout or b"{}")


def describe(name):
    return cloud("services", "describe", name)


def serving(info):
    traffic = [x for x in info["status"]["traffic"] if x.get("percent", 0) > 0]
    if len(traffic) != 1 or traffic[0]["percent"] != 100:
        raise RuntimeError("Unexpected traffic split. Manual review required.")
    return traffic[0]["revisionName"]


def check_http(client, method, url, status, **kw):
    for attempt in range(4):
        try:
            r = client.request(method, url, **kw)
            if status == "iap":
                if r.status_code in (401, 403) or (
                    r.status_code in (302, 303)
                    and r.headers.get("location", "").startswith(
                        "https://accounts.google.com/"
                    )
                ):
                    return
            if r.status_code == status:
                return
            if r.status_code < 500:
                break
        except httpx.TransportError:
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Probe failed for {method} {url} (expected {status})")


def verify(revisions):
    with httpx.Client(timeout=45, trust_env=False) as client:
        for name, revision in revisions.items():
            info = describe(name)
            if serving(info) != revision:
                raise RuntimeError(f"Traffic mismatch on {name}")
            url = info["status"]["url"]
            if name == "financial-oauth":
                check_http(client, "GET", url + "/health", 200)
                check_http(client, "GET", url + "/v1/dashboard/services", 404)
            elif name == "financial-api":
                check_http(client, "GET", url + "/health", 200)
                check_http(client, "POST", url + "/v1/webhooks/telegram", 403, json={})
            else:
                iap = (
                    name == "financial-portal"
                    and info["metadata"]
                    .get("annotations", {})
                    .get("run.googleapis.com/iap-enabled")
                    == "true"
                )
                check_http(client, "GET", url + "/health", "iap" if iap else 403)
                if name == "financial-worker":
                    check_http(
                        client,
                        "GET",
                        url + "/health",
                        200,
                        headers={
                            "Authorization": "Bearer " + os.environ["WORKER_ID_TOKEN"]
                        },
                    )


def switch(revisions):
    failures = []
    for name, revision in revisions.items():
        try:
            cloud(
                "services",
                "update-traffic",
                name,
                "--to-revisions=" + revision + "=100",
            )
        except Exception:
            failures.append(name)
    if failures:
        raise RuntimeError(f"Traffic change failed on {failures}")
    verify(revisions)


def release(image, exercise=False):
    project = os.getenv("PROJECT_ID", "")
    region = os.getenv("GCP_REGION", "europe-west1")
    prefix = f"{region}-docker.pkg.dev/{project}/financial/agent@sha256:"
    if not project or not re.fullmatch(
        re.escape(prefix) + r"[a-f0-9]{64}",
        image,
    ):
        raise ValueError("Unexpected image digest")
    before = {}
    services = list(SERVICES)
    for name in services:
        info = describe(name)
        if (
            info["metadata"]
            .get("annotations", {})
            .get("run.googleapis.com/scalingMode")
            == "manual"
        ):
            raise RuntimeError(f"{name} is manually scaled. Release paused.")
        before[name] = serving(info)
        if name == "financial-worker" and any(
            item["name"] == "GOOGLE_URL"
            for item in info.get("spec", {})
            .get("template", {})
            .get("spec", {})
            .get("containers", [{}])[0]
            .get("env", [])
        ):
            services.append("financial-oauth")
    print("Rollback targets", before, flush=True)
    verify(before)
    after = {}
    for name in before:
        cloud("services", "update", name, "--image=" + image, "--no-traffic")
        info = describe(name)
        status = info["status"]
        if serving(info) != before[name]:
            raise RuntimeError(f"Unexpected rollout state on {name}")
        # With no traffic, latestReadyRevisionName can still be the serving revision.
        revision = status["latestCreatedRevisionName"]
        candidate = cloud("revisions", "describe", revision)
        if not any(
            condition["type"] == "Ready" and condition["status"] == "True"
            for condition in candidate["status"]["conditions"]
        ):
            raise RuntimeError(f"Revision not ready on {name}")
        if candidate["spec"]["containers"][0]["image"] != image:
            raise RuntimeError(f"Unexpected digest on {name}")
        after[name] = revision
    try:
        print("Promoting", after, flush=True)
        switch(after)
        if exercise:
            if after == before:
                raise RuntimeError("Exercise needs a distinct revision")
            switch(before)
            print(
                "Rollback exercise passed. Promoting verified release again.",
                flush=True,
            )
            switch(after)
    except BaseException:
        print("Restoring previous serving revisions", flush=True)
        switch(before)
        raise
    print("Release verified", image, flush=True)


if __name__ == "__main__":
    release(sys.argv[1], os.environ.get("EXERCISE") == "true")
