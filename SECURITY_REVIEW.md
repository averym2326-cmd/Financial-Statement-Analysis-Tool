# Security review for GitHub publication

What this repo does: it fetches public SEC/Yahoo data and computes financial
tables, charts, and regressions. It includes a Streamlit dashboard and a separate
Jupyter notebook project. This review assumes one trusted operator running
locally; anonymous, multiworker internet hosting needs additional controls.

Reviewed: publishing candidates and ignore rules; both data clients; dashboard
input/error/cache paths; YAML rules; notebook code, outputs, and exports;
dependency manifests; and tests. Personal values were not copied into this report.
This is a source review and selected-pattern scan, not a penetration test or a
guarantee that all possible vulnerabilities have been found.

## Must finish before a public release

1. **Dependency vulnerabilities are not cleared — pending.**
   - **What this is:** Both requirements files allow version ranges and have no
     hash-locked, independently audited resolution.
   - **Problem:** Installation can select different transitive packages, and
     older permitted versions or future updates can have known vulnerabilities.
     `pip-audit` was unavailable in the network-restricted preparation environment.
   - **Fix:** The new CI audits both manifests and Dependabot monitors them.
     Run the audit on GitHub, address findings, and create audited hash locks for
     a frozen release/deployment. See [PUBLISHING.md](PUBLISHING.md).
   - **If we skip it:** Tests can pass while vulnerable packages remain installed.

2. **GitHub account/repository protections — owner action pending.**
   - **What this is:** This directory had no Git repository or remote during review.
   - **Problem:** Local files cannot enable GitHub's secret protection, private
     reporting, branch rules, account two-factor authentication, or access policy.
   - **Fix:** Enable the settings in the publication guide. The prepared workflow
     uses read-only permissions, full action commit pins, disposable hosted runners,
     no persisted checkout token, and ordinary pull-request events.
   - **If we skip it:** An accidental secret push or unreviewed change may reach
     the default branch without the intended checks.

3. **Commit identity can publish a personal email — pending before first commit.**
   - **What this is:** Git records author and committer metadata separately from files.
   - **Problem:** Ignoring `.env` does not hide an email configured in Git identity.
   - **Fix:** Select your GitHub noreply identity before committing; no identity
     or commit was created automatically. Review imported history separately.
   - **If we skip it:** Personal contact data can enter immutable public commit copies.

## Fixed or guarded in this preparation

4. **Sensitive files could be included under other names — mitigated.**
   - **What this is:** Actual local SEC contact files exist in `.env` and the notebook
     configuration. They contain a name/email, not an authentication key.
   - **Problem:** Original ignore rules missed `.env.production`, Streamlit secrets,
     root reports, and common credential/private-key files. Local contacts were
     readable by other local users under their previous file modes.
   - **Fix:** Expanded [.gitignore](.gitignore), restricted both actual contact files
     to owner read/write, and added tests using Git's ignore engine. Current
     publication candidates contain only example-domain emails.
   - **If we skip it:** Future configuration files or reports can disclose contact
     details or credentials. A forced add or an already tracked file still bypasses
     ignore protection; the publication test checks tracked files when Git exists.

5. **Notebook outputs can carry private data — guarded.**
   - **What this is:** Jupyter saves rendered outputs, execution state, and attachments
     inside the notebook JSON.
   - **Problem:** A later run could save paths, exception messages, contact information,
     or sensitive output into a file that otherwise looks safe to commit.
   - **Fix:** The current notebook has no saved outputs. New publication tests reject
     outputs, execution counts, attachments, and saved widget state, and scan candidate
     text for selected credential patterns, non-example emails, and personal paths.
   - **If we skip it:** Private data can be published even when `.env` itself is ignored.
     Pattern checks are incomplete; screenshots, binaries, and full history need review.

6. **Raw errors can expose internal details — fixed.**
   - **What this is:** The SEC client previously included the original request exception
     in the UI-facing error, and the dashboard displayed filesystem error text.
   - **Problem:** Transport errors can contain headers or URLs; filesystem errors can
     reveal paths. An invalid contact header could therefore expose its email in an error.
   - **Fix:** SEC messages are generic, filesystem diagnostics stay in server logs,
     contact headers reject embedded newlines/oversize values, and Streamlit hides
     uncaught browser traceback details. Regression tests verify redaction.
   - **If we skip it:** A shared viewer or screenshot can reveal server/operator details.
     Server logs still need restricted access and must not be committed.

7. **Oversized ticker inputs — fixed.**
   - **What this is:** Root data clients originally restricted characters but not length.
   - **Problem:** A very long allowed string could become a huge cache filename or
     error message. Character validation already blocked slashes and URL input.
   - **Fix:** Root UI and clients now allow 1–15 characters with an alphanumeric first
     character; CIKs require ASCII digits. Notebook clients already limit ticker length.
     Tests verify rejection before downloads or cache access.
   - **If we skip it:** Malformed inputs can cause avoidable filesystem failures and
     excessive request/error processing. No arbitrary-URL fetch or shell command path
     was found; SEC hosts are fixed HTTPS endpoints.

8. **Concurrent cache writes can damage files — mitigated.**
   - **What this is:** The root SEC cache used a shared temporary filename; prices
     were written directly over the cache file.
   - **Problem:** Multiple workers or interrupted writes could collide or leave a
     partially written file, affecting later calculations or availability.
   - **Fix:** Root clients now use unique temporary files and atomic replacement.
     The notebook client already does this. A failing-price-write test verifies that
     the previous cache survives. Parallel price writers may still lose cache additions;
     missing ranges are downloaded again rather than treated as authoritative data.
   - **If we skip it:** Partial caches can make prices unavailable or crash reads.

## Must address before public app hosting

9. **No application login/access gateway — local exposure reduced; hosting pending.**
   - **What this is:** The dashboard offers no application-level authentication.
   - **Problem:** Exposing its port publicly lets strangers trigger downloads and model
     work. CORS/XSRF settings do not establish who may use the application.
   - **Fix:** The new local configuration binds to `127.0.0.1`, disables static file
     serving and telemetry, and keeps browser protections on. For a hosted service,
     configure HTTPS, access controls, hostname/origin policy, and request limits
     at the hosting gateway. Do not disable notebook authentication.
   - **If we skip it:** Uninvited traffic can consume resources or interfere with access
     to SEC data. Public source code publication by itself does not expose a server.

10. **Resource and SEC rate limits are not shared across workers — hosting pending.**
    - **What this is:** The SEC lock/throttle belongs to one process; caches are on disk.
    - **Problem:** Several replicas can exceed SEC's per-IP request limit together,
      while many distinct tickers grow disk usage and consume CPU/network time.
    - **Fix:** In-memory analysis caching is now capped at 16 entries. Keep this
      portfolio app to one worker, set disk/CPU limits and gateway request limits,
      or add a shared outbound limiter if scaling to multiple workers.
    - **If we skip it:** A busy public deployment can fill storage or get its IP blocked.
      The entry limit alone does not prevent denial of service.

11. **Execution and cache directories require trust — operator responsibility.**
    - **What this is:** Python modules/notebooks execute code, HTML exports can execute
      JavaScript, and Streamlit internally serializes cached results with pickle.
    - **Problem:** Running an unreviewed notebook/HTML file or allowing an attacker
      to replace executable code or serialized cache data crosses that trust boundary.
    - **Fix:** Use reviewed commits, private cache/config permissions, nonprivileged
      runtimes, and no uploads/mounts of untrusted cache files. Keep Jupyter's login
      protection. The app has no uploaded-file reader, SQL, shell invocation, dynamic
      user expression evaluation, or unsafe HTML rendering path.
    - **If we skip it:** A user with filesystem write access can affect executed code
      or calculated results. This is not evidence of remote code execution in the app.

## Checks, remaining limits, and publication verdict

- Validation: the root test suite, separate notebook suite, and app import were
  run locally. The root suite includes publication and security regression tests;
  notebook tests include synthetic execution and Plotly export checks.
- Initial candidate scan found no API tokens or private-key markers; actual
  contact details are confined to ignored local files. There is no Git history
  here to inspect. The publication test is a limited guard, not a replacement
  for GitHub secret scanning or a full history scanner.
- Both rule engines use safe YAML loading and named/whitelisted checks. SEC data
  is JSON. Inputs are not passed to SQL or a command shell. TLS verification was
  not disabled. CSV exports currently consist of fixed names/numeric statements
  and filing metadata; review spreadsheet-formula injection if free-form user text
  is added to exports later.
- Online dependency advisories, actual GitHub Actions runs, hosted authentication,
  proxy/network configuration, and load/penetration tests were not verified here.
  A clean dependency audit cannot be inferred from a source scan or passing tests.
- Accounting limitations and unverified live data remain documented in the README;
  these are result-quality concerns rather than demonstrated security exploits.
- Select an explicit software license before presenting this as reusable open source.
  No license was chosen automatically; this is separate from the security findings.

Verdict: local preparation is complete once the tests pass. Finish findings 1–3
and inspect the first CI run before a public release. Findings 9–11 govern hosting
and should not be mistaken for features required merely to publish source code.

References: [GitHub repository security](https://docs.github.com/en/code-security/getting-started/quickstart-for-securing-your-repository),
[GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use),
[Streamlit caching security](https://docs.streamlit.io/develop/concepts/architecture/caching),
[pip-audit and its scope](https://github.com/pypa/pip-audit).
