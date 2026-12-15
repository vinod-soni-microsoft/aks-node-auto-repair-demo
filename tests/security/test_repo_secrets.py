"""Repository hygiene: no secrets committed, secret-bearing files git-ignored."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT

BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".zip", ".gz", ".pyc", ".lock"}
SELF = Path(__file__).resolve()

# (name, regex). Every pattern targets real credential material, not words like "token" in prose.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private key block", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Azure/SQL connection string secret", re.compile(r"(?i)\b(?:AccountKey|SharedAccessKey|Password|Pwd)\s*=\s*[A-Za-z0-9+/=_\-]{16,}")),
    ("storage connection string", re.compile(r"DefaultEndpointsProtocol=")),
    ("SAS signature", re.compile(r"[?&]sig=[A-Za-z0-9%+/=]{20,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("kubeconfig credential data", re.compile(r"(?m)^\s*(?:client-key-data|client-certificate-data|certificate-authority-data)\s*:\s*\S{40,}")),
    ("kubeconfig bearer token", re.compile(r"(?m)^\s*token:\s*[A-Za-z0-9._\-]{40,}\s*$")),
    ("Azure client secret assignment", re.compile(r"(?i)(?:client_secret|AZURE_CLIENT_SECRET)\s*[=:]\s*[\"']?[A-Za-z0-9~._\-]{20,}")),
]

# RUNNER_TOKEN may only be documented with an empty/placeholder value or injected from a Secret.
RUNNER_TOKEN_ASSIGN = re.compile(r"""RUNNER_TOKEN["']?[ \t]*[=:][ \t]*["']?(<[^>\r\n]*>|[^\s"'`,)}]*)""")
PLACEHOLDER = re.compile(r"^(?:|<[^>]*>|\$.*|\{\{.*|\.\.\.|xxx+|\*+|changeme|\[.*|\(.*|None|null|token|<random>|secretKeyRef.*)$", re.I)

GUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
SUBSCRIPTION_GUID = re.compile(
    r"(?i)(?:/subscriptions/|subscription[_ -]?id[\"']?\s*[:=]\s*[\"']?)([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)
OBVIOUS_FAKE_GUID = re.compile(r"^(?:0{8}-0{4}-0{4}-0{4}-0{12}|1{8}-2{4}-3{4}-4{4}-5{12}|(.)\1{7}-(\1){4}-(\1){4}-(\1){4}-(\1){12}|[0-9a-f]{8}-0000-0000-0000-[0-9a-f]{12})$", re.I)


def candidate_files() -> list[Path]:
    """Everything git would commit: tracked + untracked, minus ignored (so .venv, node_modules, .env are excluded)."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode("utf-8", "replace")
    files = []
    for rel in filter(None, out.split("\0")):
        path = ROOT / rel
        if path.is_file() and path.suffix.lower() not in BINARY_SUFFIXES and path.stat().st_size < 3_000_000:
            files.append(path)
    return files


@pytest.fixture(scope="module")
def files() -> list[Path]:
    found = candidate_files()
    assert len(found) > 100, "git file listing looks wrong"
    return found


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def test_scan_covers_the_expected_tree_and_skips_vendored_dirs(files):
    rels = {p.relative_to(ROOT).as_posix() for p in files}
    assert "backend/app/main.py" in rels and "kubernetes/rbac/dashboard-api.yaml" in rels
    assert not any(r.startswith(("backend/.venv/", "frontend/node_modules/", "tests/node_modules/", ".git/")) for r in rels)


@pytest.mark.parametrize("name,pattern", PATTERNS, ids=[n for n, _ in PATTERNS])
def test_no_credential_material_committed(files, name, pattern):
    hits = [f"{p.relative_to(ROOT).as_posix()}: {m.group(0)[:40]}..." for p in files if p != SELF for m in [pattern.search(read(p))] if m]
    assert not hits, f"{name} found:\n" + "\n".join(hits)


def test_runner_token_is_never_given_a_literal_value(files):
    hits = []
    for p in files:
        if p == SELF:
            continue
        for m in RUNNER_TOKEN_ASSIGN.finditer(read(p)):
            value = m.group(1)
            if not PLACEHOLDER.match(value) and "TOKEN" not in value.upper():
                hits.append(f"{p.relative_to(ROOT).as_posix()}: RUNNER_TOKEN={value[:30]}")
    allowed = {h for h in hits if "test-double-runner-token-not-a-secret" in h}
    assert not (set(hits) - allowed), "literal RUNNER_TOKEN values:\n" + "\n".join(sorted(set(hits) - allowed))


def test_env_example_has_empty_token_and_subscription_id():
    values = dict(
        line.split("=", 1) for line in read(ROOT / ".env.example").splitlines() if "=" in line and not line.lstrip().startswith("#")
    )
    assert values["RUNNER_TOKEN"].strip() == ""
    assert values["EXPECTED_SUBSCRIPTION_ID"].strip() == ""


def test_no_real_subscription_id_is_hard_coded(files):
    hits = []
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        if p == SELF or rel.startswith("tests/"):  # tests use obviously fake GUIDs by design
            continue
        for m in SUBSCRIPTION_GUID.finditer(read(p)):
            if not OBVIOUS_FAKE_GUID.match(m.group(1)):
                hits.append(f"{rel}: {m.group(1)}")
    assert not hits, "possible real subscription ids:\n" + "\n".join(hits)


def test_no_secret_bearing_file_names_are_committable(files):
    bad = []
    for p in files:
        name = p.name.lower()
        rel = p.relative_to(ROOT).as_posix()
        if name == ".env.example":
            continue
        if (name.startswith(".env") or name in {"kubeconfig", "config.kubeconfig", "id_rsa", "id_ed25519", "runner-token"}
                or name.endswith((".kubeconfig", ".pem", ".pfx", ".p12", ".key", ".publishsettings"))
                or "/.kube/" in f"/{rel}" or rel.startswith("secrets/")):
            bad.append(rel)
    assert not bad, f"secret-looking files are not git-ignored: {bad}"


@pytest.mark.parametrize(
    "path",
    [".env", ".env.local", ".env.production", "kubeconfig", "kubeconfig-demo", "aks.kubeconfig", ".kube/config",
     "runner-token", "runner-token.txt", "secrets/runner.txt", "tls.key", "cert.pem", "cert.pfx", "backend/.env"],
)
def test_secret_paths_are_git_ignored(path):
    result = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT)
    assert result.returncode == 0, f"{path} is NOT ignored by .gitignore"


def test_env_example_is_not_ignored():
    assert subprocess.run(["git", "check-ignore", "-q", "--no-index", ".env.example"], cwd=ROOT).returncode == 1


def test_runtime_data_directories_are_git_ignored():
    for path in ("reports/events/2026-12-15.jsonl", "reports/telemetry/x.json", "logs/demo.log", "backend/.venv/x", "frontend/node_modules/x"):
        assert subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT).returncode == 0, path


def test_guid_helper_flags_real_looking_ids_only():
    assert OBVIOUS_FAKE_GUID.match("11111111-2222-3333-4444-555555555555")
    assert OBVIOUS_FAKE_GUID.match("00000000-0000-0000-0000-000000000000")
    assert not OBVIOUS_FAKE_GUID.match("6f1c7a52-9d3e-4b8a-8c11-2f7d5a9b0e34")
    assert GUID.search("x 6f1c7a52-9d3e-4b8a-8c11-2f7d5a9b0e34 y")
