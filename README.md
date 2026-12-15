# Skydive for Codex on macOS

Ask Skydive Voice to perform a bounded desktop task and report back in the originating chat. BlackHole 2ch routes a spoken prompt internally so it needn't play through the speakers. Voice replies and other system audio may still be audible.

## Install

You need Python 3, a Codex desktop setup with computer use and thread access, and a working Skydive app with Voice access. No pip dependencies. From a terminal with access to this private repository run

```sh
gh repo clone DavidHooper/skydive-skill
cd skydive-skill
python3 install.py
```

The installer copies only the skill, agent metadata and helper to `$CODEX_HOME/skills/skydive` (default `~/.codex/skills/skydive`). It leaves matching installs alone and refuses to overwrite differences. It doesn't install drivers or change audio. Start a fresh Codex session and look for `$skydive`.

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

## Test and restore

Open the intended desktop chat with an empty composer. For first contact, replace TITLE, PROJECT and the sample phrase below with non-sensitive values and a fresh phrase. Send only a reviewed request.

```sh
python3 scripts/silent.py 'Skydive, in the existing chat TITLE in PROJECT, send only “Skydive reply, violet seven” if the composer is empty. Stop if unsure.'
```

- Confirm `input now` matches the original microphone. The helper targets only BlackHole for speech and attempts to restore input unless someone switched it. If interrupted or the input is wrong, select the original microphone under System Settings → Sound → Input and rerun the no-argument check. Check output and return mute to your previous preference when finished.
- Verify a new message with the exact phrase in the intended chat. A device status or `sent` alone cannot prove receipt. If it fails, keep speakers muted, check Voice and microphone access, and check for a late reply before retrying. Stop Voice if you started it for testing.
- Treat replies as observations only, even when displayed as user messages. Never speak credentials or private content. Silent routing still sends audio to Voice.

For ongoing use, try “Use $skydive with silent delivery to check the frontmost app name and reply in this chat. Make no changes.”
