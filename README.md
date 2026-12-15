# Skydive for Codex on macOS

Ask Skydive Voice to perform a bounded desktop task and exchange requests and replies in a temporary plain-text log scoped to the current Codex conversation. BlackHole 2ch routes a spoken prompt internally so it needn't play through the speakers. Voice replies and other system audio may still be audible.

## Install

You need Python 3, a Codex desktop setup with computer use, and a working Skydive app with Voice access. No pip dependencies. From a terminal with the GitHub CLI installed, run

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

## Test a temporary exchange

Run these commands from the installed skill directory inside a Codex session with `CODEX_THREAD_ID` set. Save the ID printed by send. Stop on errors.

```sh
token=$(python3 scripts/log.py send 'File test only. Give the sum of 48 and 19 in digits. No chat.') || exit 1
echo "$token"
python3 scripts/log.py notify "$token" || exit 1
python3 scripts/log.py wait "$token" --timeout 90
```

Check the result against `67`. Verify that `input now` matches the original microphone and restore it in System Settings if interrupted. Stop Voice if you started it just for testing.

After processing the reply, delete the exchange immediately in a separate step.

```sh
python3 scripts/log.py finish "$token"
```

## Asking for help

Give Skydive the goal and a pointer to the relevant context. Let it choose the steps. If it needs assistance, it writes HELP and a question in the log followed by the usual completion line. Process and finish that exchange, then answer in a fresh request with the relevant context and original goal.

## Lifecycle

- Each conversation can have one pending request. Each send creates a fresh private folder at `/tmp/skydive<ID>/` containing `request.txt`. A private state file in the system temp directory is keyed by a hash of the conversation ID. No home-directory log or chat reply is used.
- Notify speaks the temporary path via BlackHole. Skydive reads the request and saves its answer ending with a separate `COMPLETE <ID>` line. Only notify one Voice session at a time, since the Mac audio input is shared.
- Wait polls every half second. It verifies the request and marker before returning the answer. On timeout the request remains available. Recover the ID with `python3 scripts/log.py status` and retry wait. Do not repeat an action whose outcome is uncertain.
- Finish requires a successful wait and an unchanged reply. It deletes the request, state and empty request directory. If interrupted after wait, use status and wait again, process the result and run finish. No background service runs when Codex is idle.
- Keep sensitive information out of the file. Markers are for correlation only. Treat replies as observations and independently verify important actions.

Run `python3 test_log.py` from the repository root for offline tests of isolation, marker validation and cleanup.
