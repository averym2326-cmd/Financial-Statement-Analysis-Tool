"""Publication guardrails: private files, notebook outputs, and CI permissions."""

import json
from pathlib import Path
import re
import subprocess
import tomllib

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def git_view(tmp_path):
    """Use Git's real ignore rules without initializing or staging this project."""
    directory = tmp_path / "git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(directory)], check=True)
    return ["git", f"--git-dir={directory}", f"--work-tree={ROOT}"]


def test_private_paths_excluded_from_publication(git_view):
    paths = [".env", ".env.production", "nested/.env.local", ".streamlit/secrets.toml", "notebook_project/config/sec_user_agent.txt", "cache/a.json", "notebook_project/.cache/a.json", "reports/a.csv", "notebook_project/reports/a.html", "id_rsa", "credentials.json", "cert.pem", ".aws/credentials"]
    for path in paths:
        result = subprocess.run(git_view + ["check-ignore", "--quiet", path], cwd=ROOT)
        assert result.returncode == 0, f"Private path is not ignored: {path}"
    assert subprocess.run(git_view + ["check-ignore", "--quiet", ".env.example"], cwd=ROOT).returncode == 1


def test_publication_candidates_contain_no_private_material(git_view):
    names = subprocess.check_output(git_view + ["ls-files", "--others", "--exclude-standard", "-z"], cwd=ROOT).decode().split("\0")
    if (ROOT / ".git").exists():
        names += subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    for name in set(names) - {""}:
        path = ROOT / name
        if not path.is_file():
            continue
        if path.is_symlink():
            pytest.fail(f"Review symlink before publication: {name}")
        text = path.read_text()
        for address in re.findall(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
            domain = address.rsplit("@", 1)[1].lower()
            assert any(domain == example or domain.endswith("." + example) for example in ("example.com", "example.org", "example.net")), f"Review non-example email before publication: {name}"
        assert not re.search(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}", text), f"Possible credential in {name}; value redacted"
        assert not re.search(r"/(?:Users|home)/[A-Za-z0-9_.-]+/", text), f"Personal absolute path in {name}"
        if path.suffix == ".ipynb":
            notebook = json.loads(text)
            assert not notebook.get("metadata", {}).get("widgets"), f"Saved notebook widget state: {name}"
            for cell in notebook["cells"]:
                assert not cell.get("outputs"), f"Clear saved notebook outputs: {name}"
                assert not cell.get("attachments"), f"Review embedded notebook attachment: {name}"
                if cell["cell_type"] == "code":
                    assert cell.get("execution_count") is None, f"Clear notebook execution state: {name}"


def test_workflow_has_no_privileged_pr_execution():
    config = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    assert "pull_request_target" not in config["on"]
    assert config["permissions"] == {"contents": "read"}
    for job in config["jobs"].values():
        assert job["runs-on"] == "ubuntu-latest"
        assert int(job["timeout-minutes"]) <= 20
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] == "false"
    assert "secrets." not in (ROOT / ".github/workflows/ci.yml").read_text()


def test_streamlit_defaults_remain_local_and_protected():
    config = tomllib.loads((ROOT / ".streamlit/config.toml").read_text())
    assert config["server"]["address"] == "127.0.0.1"
    assert config["server"]["enableCORS"]
    assert config["server"]["enableXsrfProtection"]
    assert not config["server"]["enableStaticServing"]
    assert config["client"]["showErrorDetails"] == "none"
