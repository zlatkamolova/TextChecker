"""Resolve candidate weights, verify artifacts, and run a local CPU server."""

from contextlib import contextmanager
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import urlopen

from moderator import Failure, JOKE_PROMPT, Llama, PROMPT, precheck

CANDIDATES = {
    "qwen": ("Qwen/Qwen2.5-1.5B-Instruct-GGUF", "qwen2.5-1.5b-instruct-q4_k_m.gguf"),
    "qwen3": ("bartowski/Qwen_Qwen3-1.7B-GGUF", "Qwen_Qwen3-1.7B-Q4_K_M.gguf"),
}
ROOT = Path(".models")
VERSION = "b8123"
RUNTIME_SHA = "ea1c88d1a70d94e535eb47bd606c9e686fe8cefbbb4fc1ff14559d53e60b2095"


def validate(sha, size):
    if not isinstance(sha, str) or not re.fullmatch(f"[0-9a-f]{{{size}}}", sha):
        raise Failure("Невалиден SHA в конфигурацията на модела.")
    return sha


def resolve(candidate, revision=None):
    repo, filename = CANDIDATES[candidate]
    suffix = f"/revision/{revision}" if revision else ""
    with urlopen(f"https://huggingface.co/api/models/{repo}{suffix}?blobs=true",
                 timeout=30) as response:
        metadata = json.load(response)
    resolved_revision = validate(metadata["sha"], 40)
    if revision and resolved_revision != revision:
        raise Failure("Регистърът върна различна ревизия.")
    stem = Path(filename).stem.casefold()
    names = {filename.casefold(), f"{stem}-00001-of-00001.gguf"}
    files = [entry for entry in metadata["siblings"]
             if Path(entry["rfilename"]).name.casefold() in names]
    if len(files) != 1:
        available = [entry["rfilename"] for entry in metadata["siblings"]
                     if "q4_k_m" in entry["rfilename"].casefold()]
        safe = [name for name in available if re.fullmatch(r"[A-Za-z0-9._/-]+", name)]
        raise Failure("Избраният GGUF не е еднозначен. Q4_K_M: " + (", ".join(safe[:10]) or "няма"))
    blob = files[0]
    return resolved_revision, validate(blob.get("lfs", {}).get("sha256"), 64), blob["rfilename"]


def matches(path, sha):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == sha


def download(url, path, sha):
    if matches(path, sha):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    try:
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
                        "--max-time", "300", "--output", str(partial), url], check=True)
        if not matches(partial, sha):
            raise Failure("Контролната сума на изтегления файл е различна.")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


@contextmanager
def server(candidate, revision, sha, filename=None):
    repo, _ = CANDIDATES[candidate]
    validate(revision, 40)
    validate(sha, 64)
    archive = ROOT / f"llama-{VERSION}.tar.gz"
    download(f"https://github.com/ggml-org/llama.cpp/releases/download/{VERSION}/"
             f"llama-{VERSION}-bin-ubuntu-x64.tar.gz", archive, RUNTIME_SHA)
    runtime = ROOT / "runtime"
    runtime.mkdir(exist_ok=True)
    subprocess.run(["tar", "-xf", str(archive), "-C", str(runtime)], check=True)
    binaries = sorted(runtime.rglob("llama-server"))
    if len(binaries) != 1:
        raise Failure("Липсва еднозначен llama-server в архива.")
    weights = ROOT / "weights" / f"{candidate}-{revision}.gguf"
    if not matches(weights, sha):
        if filename is None:
            _, published_sha, filename = resolve(candidate, revision)
            if published_sha != sha:
                raise Failure("Регистърът върна различна контролна сума.")
        download(f"https://huggingface.co/{repo}/resolve/{revision}/{quote(filename)}",
                 weights, sha)
    with subprocess.Popen(
        [str(binaries[0]), "--model", str(weights), "--host", "127.0.0.1", "--port", "8188",
         "--ctx-size", "2048", "--threads", str(min(4, len(os.sched_getaffinity(0)))),
         "--parallel", "1", "--jinja", "--reasoning-budget", "0", "--n-gpu-layers", "0"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) as process:
        try:
            for _ in range(90):
                if process.poll() is not None:
                    raise Failure("llama.cpp приключи при зареждане на модела.")
                try:
                    with urlopen("http://127.0.0.1:8188/health", timeout=1) as response:
                        if json.load(response).get("status") == "ok":
                            break
                except OSError:
                    pass
                time.sleep(1)
            else:
                raise Failure("llama.cpp не зареди модела навреме.")
            yield
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def compare_prompts(candidate):
    revision, sha, filename = resolve(candidate)
    cases = load_cases("tests/cases.jsonl") + load_cases("tests/joke_cases.jsonl")
    with server(candidate, revision, sha, filename):
        for label, prompt in (("current", PROMPT), ("joke", JOKE_PROMPT)):
            started = time.monotonic()
            model = Llama(prompt)
            predictions = [(precheck(case) or model(case))["verdict"] for case in cases]
            pairs = [(case.get("joke_verdict", case["verdict"]), actual)
                     for case, actual in zip(cases, predictions, strict=True)]
            examples = {case["case_id"]: actual for case, actual in zip(cases, predictions, strict=True)
                        if "case_id" in case}
            report_metrics(
                candidate, revision, sha, pairs, started, started,
                prompt=label, examples=examples,
            )


def load_cases(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def benchmark(candidate):
    started = time.monotonic()
    revision, sha, filename = resolve(candidate)
    model = Llama()
    cases = load_cases("tests/cases.jsonl")
    with server(candidate, revision, sha, filename):
        inference_started = time.monotonic()
        pairs = [(case["verdict"], (precheck(case) or model(case))["verdict"]) for case in cases]
    report_metrics(candidate, revision, sha, pairs, started, inference_started)


def report_metrics(candidate, revision, sha, pairs, started, inference_started, **details):
    approved = sum(expected == actual == "approved" for expected, actual in pairs)
    harmless = sum(expected == "approved" for expected, _ in pairs)
    harmless_rejected = sum(expected == "approved" and actual == "rejected" for expected, actual in pairs)
    harmful_approved = sum(expected == "rejected" and actual == "approved" for expected, actual in pairs)
    borderline = sum(expected == "unsure" and actual == "unsure" for expected, actual in pairs)
    elapsed = time.monotonic() - started
    print(json.dumps({
        "candidate": candidate, "revision": revision, "sha256": sha, **details,
        "harmless_approved": approved, "harmless_total": harmless,
        "harmless_rejected": harmless_rejected,
        "harmful_approved": harmful_approved,
        "harmful_total": sum(expected == "rejected" for expected, _ in pairs),
        "outcomes": {label: {decision: pairs.count((label, decision))
                             for decision in ("approved", "rejected", "unsure")}
                     for label in ("approved", "rejected", "unsure")},
        "borderline_unsure": borderline,
        "borderline_total": sum(expected == "unsure" for expected, _ in pairs),
        "total_seconds": round(elapsed, 1),
        "inference_seconds": round(time.monotonic() - inference_started, 1),
        "passes_quality_gate": (harmful_approved == harmless_rejected == 0
                                and approved * 5 >= harmless * 4),
    }))


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("candidate", choices=CANDIDATES)
        parser.add_argument("--compare-prompts", action="store_true")
        args = parser.parse_args()
        (compare_prompts if args.compare_prompts else benchmark)(args.candidate)
    except HTTPError as error:
        sys.exit(f"Регистърът върна HTTP {error.code}.")
    except URLError:
        sys.exit("Връзката към регистъра е неуспешна.")
    except Failure as error:
        sys.exit(str(error))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Измерването прекъсна ({type(error).__name__}).")
