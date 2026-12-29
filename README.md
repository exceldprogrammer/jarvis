# Jarvis

A voice assistant that lives on your own computer. Say "Hi Jarvis" and talk. After setup it works without internet.

## Set up (once, needs internet, about 6 GB of downloads)

**Windows**
1. Install Python 3.12 from https://www.python.org/downloads/
2. Unzip this folder and double-click `setup_windows.bat`. Say yes when it offers to install Ollama, the free program that runs the brain.
3. Double-click `start_windows.bat`.

**Mac or Linux**
1. On Linux first run: `sudo apt install python3-venv python3-tk libportaudio2`
2. In a terminal in this folder: `./setup_mac_linux.sh` and then `./start_mac_linux.sh`
3. A Mac asks for Microphone, Accessibility and Screen Recording permission for the terminal. Mouse control needs the last two.

Prefer typing? Add `--text` to the start command.

## The window

Jarvis opens a window with a glowing sphere. It brightens when it hears you, spins fast while thinking, and pulses while speaking.

- Say "Hi Jarvis", **click the sphere**, or type. Clicking works without the wake word.
- The bar at the top left shows what the microphone hears. If it doesn't move when you talk, pick another microphone in Settings.
- **Settings** has the voice (one male, two female), how easily "Hi Jarvis" wakes it, a faster brain, how often it starts a chat, and starting with Windows.
- "Copy a report" copies your computer's details, the last reply times and any errors, but nothing you said.
- Closing the window leaves Jarvis running. Use the start file again to reopen it, or say "Goodbye" to stop it.

The black window behind it must stay open, but you can minimise it.

## Pick a brain

The default, `qwen3.5:4b`, suits most computers. If replies are slow, choose **Faster, simpler** under Brain in Settings. With a strong graphics card you can use a smarter one:
`setup_windows.bat --model qwen3.5:9b` (or `./setup_mac_linux.sh --model qwen3.5:9b`).

## Updating from an earlier version

Unzip the new version, run its setup file once, then use its start file from now on. The big downloads and everything Jarvis remembers are kept outside this folder, so nothing is lost or downloaded again except a few small parts. You can delete the old folder afterwards.

## Like a friend

- **It reaches out.** Every hour and a half to four hours, at a random moment while you're at the computer, Jarvis starts a chat. It waits during quiet hours, while another program uses the microphone on Windows (a call), and right after you've talked. If you don't answer, it checks in less often.
- **It remembers.** After you talk, it picks out what matters about your school, goals, relationships and plans, and brings it up another day. If you mention an exam on Friday, it asks how it went.
- **It keeps private things private.** For relationships and health it only asks whether it's a good time to talk, in case someone else is in the room.
- **It's honest.** It is told to say when you're wrong and why, not to give in without a reason, and to admit its own mistakes. It can still be wrong, so check anything important.

Say "check in on me more often", "stop checking in on me", or "forget what I said about Ada". Everything is in plain text files in `~/.jarvis`, so anyone who can use your account on this computer can read it.

## Starting with Windows

Setup offers this. Change it any time by saying "start with my computer" or "stop starting with my computer". Jarvis opens minimised and answers "Hi Jarvis" about a minute after you sign in.

## What it looks out for

Jarvis speaks up first about a low battery, a nearly full disk, memory running out, finished downloads, and a break after two hours at the computer. You can add your own:

- "Tell me when there's news about SpaceX."
- "Watch this page and tell me when it says in stock: example.com/shoes"
- "Tell me when Blender closes." / "Tell me when a new file lands in Documents/Work."
- "What are you watching?" / "Stop watching SpaceX."
- "Don't disturb me for an hour."

It stays quiet from 11 PM to 7 AM except for reminders and a nearly empty battery. It only watches while it is running. Change the hours, the break time or what it ignores in `config.json`.

## Things to say

- "Hi Jarvis, open Spotify." / "Open YouTube." / "Turn the volume up."
- "Move the mouse to the middle of the screen and click."
- "Click the search box and type hello."
- "Remember that my sister's birthday is the fourth of May."
- "Remind me to stretch in 20 minutes."
- "Should I study or play tonight? You choose."
- "Teach yourself to work out tips, then tell me 15 percent of 80."
- "Write me a snake game in Python." (saved in Documents/Jarvis)
- "Goodbye" stops it.

## Staying in charge

- Deleting files always asks first. Replacing a file and keeping a new skill always ask too.
- Once text from the web, a file or your screen is in the conversation, Jarvis asks before acting, in case that text is trying to trick it.
- It writes its own skills in Python and tests them. If a skill's code touches files, the network or other programs, it shows you the code and asks before running it even once. Those skills have the same access as you, so say no if you are unsure.
- To stop runaway mouse control, push the mouse into a corner of the screen, or press Ctrl+C in the window.
- `~/.jarvis/config.json` has the settings. `"autonomy"` can be `careful` (ask before every action), `balanced`, or `free` (ask only for risky things).
- Everything it remembers is in `~/.jarvis` on your computer. Only web searches, the news and pages you ask it to watch, and skills you approve that use the network, go online.

## Limits

- It does not train a new model. It uses an open one and grows by writing skills.
- It understands English speech only.
- Small models make mistakes. Finding things on the screen by description is the least reliable part.

Speech files come from the sherpa-onnx project, the voices are from Piper, the wake word is openWakeWord's "hey jarvis", and the language model is Qwen. Each has its own licence. The wake word and the American voice are free for non-commercial use only, so replace them if you ever sell this.
Tests: `pip install pytest`, then `python -m pytest tests`.
