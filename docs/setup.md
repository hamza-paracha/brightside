# Setup and reference

Use the [quick start](../README.md#quick-start) on your macOS or Linux computer. For agent-assisted setup, see [AGENTS.md](../AGENTS.md). On Windows, use WSL with a graphical browser; native Windows is unsupported.

## Sign in and select courses

From a clone:

```sh
uv sync --locked
uv run brightside setup
```

On Linux, if Chromium cannot start because libraries are missing, run `uv run playwright install --with-deps chromium`. Enter your school name or its Brightspace URL. A non-preset name can be sent to D2L's public directory; use a direct URL if you prefer not to search. If results are ambiguous, confirm your institution's URL.

Sign in and complete MFA in the dedicated browser. Select the courses you want monitored, then wait for the first scan. Use `brightside status` to check for sign-in or scan errors. The first discovery is a baseline, not evidence that the instructor just uploaded the files.

For a second school, use a separate state directory and port rather than replacing an existing catalog. Apply the same `BRIGHTSIDE_STATE_DIR` in the shell, monitor, and client. Keep legacy state and downloads in place when upgrading.

## Connect an MCP client

```sh
brightside connect --client claude-desktop --client cursor
```

For a client without automatic registration, run `brightside mcp-config` and merge its entry into the private client configuration without changing the executable or other servers. See [an example](../examples/mcp-client.json). Reload the client and confirm Brightside is connected. Use `brightside --help` for the available commands.

In Claude Desktop, restart the app and check connection status in Developer settings, then enable Brightside under **+ → Connectors** in the chat. See [Anthropic's local setup guide](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop).

Claude on the web cannot reach your localhost. If you separately arrange authenticated HTTPS access, follow [Anthropic's remote connector guide](https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp) and configure Brightside's bearer token in the connector's private request headers. Your organization may require administrator approval.

## Understand what you see

Use cached results for routine questions. An empty result after a partial scan or with an expired session does not establish that nothing changed. Check freshness and coverage; request a rescan only when you need a fresh check, and wait for it to finish. Grades are checked separately from material scans, and unreleased or unknown grades are not zero.

Text extraction can miss scanned pages, diagrams, tables, and truncated text. Consult the original file when those details matter. See [quiz status](quizzes.md) and [submission history](submissions.md) for interpretation limits.

Use `open_login` to renew a running monitor's session. Cached material can still be read while signed out. Only the user should complete sign-in. Keep browser profiles, session files, tokens, logs and course data private; connect only clients you trust. Do not expose the local listener directly to the internet.

## Optional Linux service

Set up and sign in first. Review [the user service template](../deploy/systemd/brightside.service), adjust its clone path if necessary, and set the same private state path as your CLI if you use a custom location:

```sh
mkdir -p ~/.config/systemd/user
cp deploy/systemd/brightside.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now brightside.service
journalctl --user -u brightside.service -n 50 --no-pager
```

Stop and disable the old CourseLink service and timers before enabling replacements against the same state. See [watchdog and backups](reliability.md) for unattended operation.

For a headless host, initialize private server state, set `"headless": true`, and sign in from a local clone with Chromium installed:

```sh
uv run python scripts/remote-login.py --host your-ssh-host --state-dir /absolute/server/state/path
```

The local and server states must use the same school. Keep SSH details and session files private. For remote clients, use the server's `brightside stdio` over SSH; returned paths refer to the server. For a private local sync, configure your local course folders first:

```sh
export BRIGHTSIDE_REMOTE_HOST=your-ssh-host
export BRIGHTSIDE_REMOTE_STATE_DIR=/absolute/server/state/path
export BRIGHTSIDE_REMOTE_EXECUTABLE=/absolute/server/clone/.venv/bin/brightside
uv run brightside sync
```

### Completed-work mailbox

Use the private mailbox only for a requested ZIP deliverable, not to submit work to Brightspace. To copy a saved result into a configured local course folder, run `brightside sync-results`.
