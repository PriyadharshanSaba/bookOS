# userdata/: your personal data (never in git, never in an OS image)

Copy this folder to `userdata/` (gitignored) and fill it in:

```
cp -R userdata.example userdata && chmod 700 userdata
```

| Path | What | Used by |
|---|---|---|
| `books/*.epub` | your ebooks | `make os-books`, `make app-books`, `make phone-sync` |
| `contacts.txt` | `Name \| number`, one per line | `make phone-sync` (phone: `/home/reader/Contacts.txt`) |
| `wifi.env` | `WIFI_SSID=`, `WIFI_PSK=` (parsed, never executed) | `make phone-sync` (phone: NetworkManager, root-only) |
| `mobile.env` | `APN=` of your SIM's carrier (mobile data over 2G) | `make phone-sync` (phone: NetworkManager, root-only) |
| `device/` | per-device backups, e.g. `efs-backup/` (IMEI, radio calibration) | recovery only |
| `backups/` | copies of the phone's user state: reading progress, settings, field guide "seen" marks, contacts | `make phone-backup` / `make phone-restore` |

The OS image (`make phone-build`) contains none of this. After a flash:
`make phone-sync && make phone-restore`. Before a flash: `make phone-backup`.
`make check-private` (and the pre-commit hook from `make hooks`) fails if any
value from `userdata/` shows up in a file git tracks.
