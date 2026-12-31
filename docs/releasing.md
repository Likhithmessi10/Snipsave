# Building and releasing

One script builds both apps. It needs Windows, Android Studio, the Python environment that `start.ps1` creates, and
`android/signing/`.

1. Fix the bug, then build the next version. The notes are what users will read:

   ```powershell
   powershell -ExecutionPolicy Bypass -File build-release.ps1 -Version 1.5 -Notes "Fixed Instagram albums"
   ```
2. Commit and push the code.
3. Publish it:

   ```powershell
   powershell -ExecutionPolicy Bypass -File publish-release.ps1
   ```

The first time, step 3 fetches GitHub's own command-line tool and asks you to sign in. To publish by hand instead, open
the link `build-release.ps1` prints, drop in all four files from `release` and press **Publish release**.

Both apps offer the update from then on, and the download buttons in the README serve it. Pushing code alone doesn't
notify anyone.

- Always include all four files and keep the tag as `v1.5`: installed apps download from that exact address.
- Don't mark the release as a pre-release. The apps only see the one GitHub calls latest.
- Don't make the repository private, or installed apps stop finding updates. It used to be called `Snapsave`, and versions up
  to 1.4 still look there: GitHub sends them on, but only while no other repository of yours takes that old name.
- **Back up `android/signing/`** somewhere private. Without that key phones refuse updates, and everyone would have to
  uninstall first. Never share or commit it; `.gitignore` keeps it out.

## The watermark remover

It isn't inside the apps. Each device fetches two files from the GitHub release `cleaner-2`: its own library, and the AI model
(LaMa) they all share. It only accepts the exact files recorded in `server/app/cleaner.json`. `publish-release.ps1` creates that
release when it doesn't exist yet. Never delete or change a `cleaner-` release: older versions of the apps still use theirs.

To change anything in `cleaner/`: raise `VERSION` in `cleaner/build.py`, run
`server\.venv\Scripts\python cleaner\build.py`, then release the apps as usual.

## Where things are

| Folder | What it holds |
|---|---|
| `web/` | The page every version shows |
| `server/app/` | Reading links, downloading and cutting (`sources.py`, `jobs.py`), plus the website's server |
| `cleaner/` | The optional watermark remover; `server/app/clean.py` uses it |
| `desktop/` | The Windows window (`Snipsave.cs`), its installer and `build.py` |
| `android/` | The Android app, and `engine/phone_server.py`, which both apps run on the device |

## Tests

```
cd server
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest            # offline
.venv\Scripts\python tests\live_check.py  # real downloads; start the server first
```
