# Security policy

This project analyzes public SEC and market data. It needs no trading account,
paid API key, or user financial records. SEC_USER_AGENT is contact information,
not an authentication credential, but must remain outside public source files.

## Supported code

Security fixes target the current default branch. There are no versioned releases
or supported public hosting service yet. Review [the security findings](SECURITY_REVIEW.md)
and [publication steps](PUBLISHING.md) before publishing or deploying.

## Reporting a vulnerability

Use **Security → Report a vulnerability** on the GitHub repository when private
vulnerability reporting is enabled. The repository owner must enable this when
creating the repository. If that option is unavailable, open a minimal issue
requesting a private reporting channel; omit credentials, personal information,
exploit payloads, and details that would expose users.

Do not post secrets or private contact information in public issues or logs.
If a real credential was published, revoke or rotate it first; deleting a file
or adding it to `.gitignore` does not remove existing commits or copies.

## Safe local use

- Keep `.env`, `.streamlit/secrets.toml`, SEC contact files, caches, and generated
  reports out of version control. Never force-add ignored files.
- Run notebooks only from a reviewed source. Notebook cells are executable code;
  exported HTML can contain JavaScript. Clear outputs before committing notebooks.
- Use a separate virtual environment for the dashboard and notebook project.
  Their dependency ranges and accounting conventions are documented separately.
- Install updates and run the tests and dependency audit. A passing test suite
  is not a vulnerability scan.
- Keep source, configuration, and cache directories writable only by trusted
  operators. Streamlit caching uses pickle internally; do not load cache files
  supplied by someone else. The app does not accept uploaded cache files.
- The checked-in Streamlit configuration binds to loopback, keeps CORS/XSRF
  protection enabled, disables static file serving, and hides browser tracebacks.
  Server logs can still contain internal diagnostic details; keep them private.

## Public hosting

Publishing code on GitHub does not deploy a Python service. Before exposing a
running app, use HTTPS, an authentication/access gateway where access should be
restricted, request-rate limits, resource limits, and a nonprivileged runtime.
Configure allowed hostnames/origins for the actual domain using the deployment's
Streamlit version. CORS and XSRF protections do not provide authentication.

The in-memory cache has a size limit, but requests, CPU work, and disk downloads
are not globally quota controlled. SEC throttling is process-local. Use one
worker for this portfolio app, or enforce a shared outgoing limit if multiple
workers/replicas share an IP. Do not mount private documents into the runtime or
make its cache directory publicly writable.

## Checks and limits

CI runs offline calculation tests, publication checks, notebook tests, and
networked `pip-audit` jobs. The publication check catches selected credential
patterns, non-example email addresses, personal paths, and saved notebook state.
It is deliberately conservative and is not a comprehensive secret scanner.
Enable GitHub secret scanning/push protection and dependency alerts separately.
No dependency-vulnerability clearance is claimed until the audit actually runs.
