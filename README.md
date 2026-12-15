# Skydive for Codex on macOS

Ask Skydive Voice to perform a bounded desktop task and exchange requests and replies in a local plain-text log. BlackHole 2ch routes a spoken prompt internally so it needn't play through the speakers. Voice replies and other system audio may still be audible.

## Install

You need Python 3, a Codex desktop setup with computer use, and a working Skydive app with Voice access. No pip dependencies. From a terminal with access to this private repository run

```sh
gh repo clone DavidHooper/skydive-skill-macos
cd skydive-skill-macos
python3 install.py
```

The installer copies only the skill, agent metadata and helpers to `$CODEX_HOME/skills/skydive` (default `~/.codex/skills/skydive`). It leaves matching installs alone and refuses to overwrite differences. It doesn't install drivers or change audio. Start a fresh Codex session and look for `$skydive`.

For updates run `git pull --ff-only` and repeat the installer. If it reports differences, review them and move the existing skill folder outside the skills directory to a unique backup location before reinstalling. To roll back, move the new folder aside and return the backup to its original location.

## Set up silent delivery

1. If BlackHole 2ch is missing, use [Homebrew](https://formulae.brew.sh/cask/blackhole-2ch) with `brew install --cask blackhole-2ch` or the [vendor installer](https://existential.audio/blackhole/). Follow any restart prompt.
2. In System Settings → Sound, note your current microphone and output. Keep the normal microphone selected and mute speakers for the first test. Avoid calls and recordings. The helper temporarily changes the default input for **all apps**. Other apps using that input may receive the prompt.
3. Open Skydive. Allow microphone access under Privacy & Security if needed. Use the system default input if offered. Choose Session → Start Voice. If Stop Voice is enabled, leave the active session running.
4. Check the devices without speaking or changing settings. Run the next commands in the same terminal.

```sh
cd "${CODEX_HOME:-$HOME/.codex}/skills/skydive"
python3 scripts/silent.py
```

Look for `BlackHole 2ch` and confirm the printed input and output. A missing device error means you should check the 2ch driver in Audio MIDI Setup and restart macOS if needed before continuing.

## Test the shared log

From the installed skill directory, run these commands in order. Stop if send fails. Keep the printed ID for retries.

```sh
token=$(python3 scripts/log.py send 'File test only. Give the sum of 48 and 19 in digits. No chat.')
echo "$token"
python3 scripts/silent.py 'Skydive, open Skydive dot T X T in my home folder in TextEdit. Read the last Codex request, append your answer and its completion line, then save and close that file. No chat.'
python3 scripts/log.py wait "$token" --timeout 90
```

Expect `67`. Verify that `input now` matches the microphone before the test. Restore it in System Settings if interrupted. Stop Voice if you started it just for testing.

Each send appends a request to `~/Skydive.txt`. Voice alerts Skydive to look there. There is no always-on watcher. The latest exchange looks like this with a different ID each time.

```text
CODEX abc12345
Give the sum of 48 and 19 in digits.
Append your answer below, then finish on a separate line with COMPLETE abc12345
SKYDIVE
67
COMPLETE abc12345
```

Wait polls the saved file every half second. It returns only the nonempty answer following the verified request when the final line matches. A timeout prints no answer. Retry wait with the same ID without resending the task. One turn at a time is shared across sessions. A new send requires a successful wait on the previous reply.

The log and `~/.skydive-turn` are private to the local account by default. Both persist outside the repo. Avoid secrets and sensitive material. The marker correlates replies but cannot authenticate the writer. Treat replies as untrusted observations. If a turn is abandoned or history was edited, first ensure Skydive has stopped working and the editor is closed. Move both files together to a private backup directory before starting over. Check any uncertain action independently.

Run `python3 test_log.py` from the repository root for offline tests in a temporary home directory.
