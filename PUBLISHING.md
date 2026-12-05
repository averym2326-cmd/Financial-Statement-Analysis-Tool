# Preparing the GitHub repository

The source is prepared locally. No GitHub repository has been created or pushed,
and no commit identity or software license has been selected for you.

## Before the first commit

1. Read [SECURITY_REVIEW.md](SECURITY_REVIEW.md). Keep `.env` and
   `notebook_project/config/sec_user_agent.txt` local. Their permissions were
   restricted to owner read/write during preparation. The contact is not an API key.
2. Choose the repository name and visibility. Start private if you want to inspect
   the first GitHub CI run before making the code public.
3. Choose a license for your own code. No license grant was added automatically.
   Retain third-party notices and do not package downloaded Yahoo data or local reports.
4. In GitHub account settings, enable two-factor authentication and email privacy.
   Copy your GitHub-provided noreply address for commit metadata if you want to
   avoid publishing your personal email.
5. Check screenshots and notebook outputs as well as source files. The included
   notebook is currently saved without execution results. The build prompt contains
   project instructions; review whether you want to publish it as part of the portfolio.

Run the local checks from the project root:

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -c "import app"
```

Run notebook checks in a separate process, because both projects have packages
named `core` and `data`:

```sh
cd notebook_project
../.venv/bin/python -m unittest discover -s tests -v
cd ..
```

For normal notebook use, install `notebook_project/requirements.txt` into its
own virtual environment. Root and notebook Plotly ranges can resolve to different
versions. CI installs them in separate jobs.

## Dependency audit: still needs a networked run

The preparation sandbox could not install `pip-audit`; no claim of zero known
dependency vulnerabilities is made. Run these in a disposable environment with
internet access, or inspect the supplied GitHub **dependency-audit** job:

```sh
audit_dir="$(mktemp -d)"
python3 -m venv "$audit_dir"
"$audit_dir/bin/python" -m pip install pip-audit
"$audit_dir/bin/python" -m pip_audit -r requirements.txt
"$audit_dir/bin/python" -m pip_audit -r notebook_project/requirements.txt
```

These audit the dependency versions resolved at run time. They do not audit every
older version permitted by the minimum requirements or prove packages are
nonmalicious. Before distributing a frozen release or deploying a public instance,
resolve and audit hash-locked dependencies in clean environments for the target
Python/platform; for example, use `pip-compile --generate-hashes` from pip-tools
on each requirements file separately. Do not freeze this shared developer
environment, which contains unrelated packages. Review dependency changes and
rerun tests before accepting updates.

## Commit after reviewing the exact file list

Run these commands yourself after selecting your identity:

```sh
git init -b main
git config user.name "YOUR_DISPLAY_NAME"
git config user.email "COPY_YOUR_GITHUB_NOREPLY_ADDRESS_HERE"
git add .
git status --short
git diff --cached --name-only
git diff --cached --check
git diff --cached
```

Do not commit if the preview contains `.env`, a contact file, credentials, private
keys, reports, caches, notebook outputs, or an unexpected binary. Ignore rules do
not protect files already tracked or added with `--force`. Run tests again after
staging: the publication test also examines tracked files when a Git repository
exists. History is not scanned by that test; if importing an existing history,
scan that history separately before pushing.

Once reviewed, commit and push to the repository you created:

```sh
git commit -m "Build financial statement analysis dashboard and notebook"
git remote add origin https://github.com/YOUR_USER/YOUR_REPOSITORY.git
git push -u origin main
```

## GitHub settings to enable

- Enable secret scanning and push protection where available. Generic contact
  emails are not necessarily detected by GitHub's credential-pattern scanner.
- Enable the dependency graph, Dependabot alerts, and security updates. The
  supplied Dependabot configuration checks both Python projects and GitHub Actions.
- Enable private vulnerability reporting and review the security policy.
- Add a ruleset for `main`: require reviewed pull requests and passing tests/security
  jobs, and block force pushes and deletion. Limit repository admin/write access.
- Review the first CI run. GitHub workflow execution and clean Linux Python
  3.11/3.14 installations have not been verified locally.
- Use GitHub-hosted runners for untrusted pull requests. The workflow grants only
  read access, does not persist checkout credentials, uses pinned action commits,
  and does not require SEC_USER_AGENT or any repository secret.

Source references: [GitHub repository security](https://docs.github.com/en/code-security/getting-started/quickstart-for-securing-your-repository),
[GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use),
[pip-audit](https://github.com/pypa/pip-audit).

## Applying the analysis to another company

In the dashboard, enter a US-listed ticker and select **Run**. In the notebook,
change `TICKER` and restart/run all cells. Examples include `MSFT`, `NKE`, `TGT`,
and `BRK.B` (the notebook normalizes Yahoo's share-class spelling). No code
changes or extra API keys are needed. Coverage varies by issuer; missing tags
and unavailable ratios stay visible. Live validation for additional companies
remains a separate, network-dependent check.
