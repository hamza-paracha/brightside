# Keeping Brightside online

## Unattended Linux setup

Install the [monitor service](setup.md#optional-linux-service) first. Review the watchdog and backup units under `deploy/systemd/`, adjust their clone paths if necessary, and set the same private state path as the monitor. Copy their service and timer files into `~/.config/systemd/user/`, then run:

```sh
systemctl --user daemon-reload
systemctl --user enable --now brightside-watchdog.timer brightside-backup.timer
systemctl --user start brightside-backup.service
systemctl --user list-timers 'brightside-*'
```

If the host permits it, run `loginctl enable-linger` for operation after logout and reboot. Enable tunnel recovery only if you operate the matching local readiness endpoint. Keep tunnel credentials out of the templates.

Before intentional maintenance, stop the watchdog before the monitor. Restart both afterward.

```sh
systemctl --user stop brightside-watchdog.timer brightside-watchdog.service
systemctl --user stop brightside.service
# Perform maintenance, then:
systemctl --user start brightside.service brightside-watchdog.timer
```

## Backups and recovery

The catalog backup does not include downloads, configuration, or session data. It is on the same disk unless you arrange separate private storage.

To restore, stop the watchdog and monitor. Preserve the current database and its WAL/SHM sidecars in a private recovery folder, then copy the chosen snapshot to `catalog.sqlite3` with mode `600`. Leave downloads in place. Restart the monitor and watchdog and check status before relying on restored data.

## Verify coverage

Process health does not establish current course data. Check sign-in and scan coverage with `brightside status`. To recheck saved download bytes, use `brightside check --verify-files` and wait for the corresponding completed scan. File discovery or extraction can still be incomplete; check warnings before reporting complete results.
