# P.S.I.A. - Personal Super Intelligent Agent

**P.S.I.A.** means **Personal Super Intelligent Agent**. It is a native Windows desktop automation command center built to control the PC through a local AI agent, FastAPI backend, WebSocket telemetry, and a modern Python GUI.

**Made by Vishwa.**

## Overview

P.S.I.A. is designed as a personal AI automation assistant for Windows. The app can receive a user task, reason through the fastest safe method, execute commands, inspect files, control app windows, ask for approvals, request authentication details when required, and stream the full process back to the GUI.

The current version focuses on a command-first automation model:

- It tries PowerShell, CLI tools, local files, app configuration, APIs, and package managers first.
- It falls back to screen capture and GUI automation only when command-based control is not enough.
- Before every GUI screenshot, click, keypress, type, or scroll, it can focus the target app window so another foreground window does not steal the action.
- If a required app is missing, it can pause the original task, request install approval, install with `winget` or Chocolatey, and continue the task.

## Key Features

- Native Python desktop GUI built with CustomTkinter.
- Local FastAPI backend with WebSocket live telemetry.
- Ollama model support with selectable pulled models.
- Command-first Windows automation through PowerShell.
- App detection for installed, running, shortcut, AppX, and executable matches.
- Target-window focus before GUI automation.
- Screen capture preview inside the desktop UI.
- Task history with execution steps and results.
- Safety approval modals for system-changing actions.
- Install approval for app installation tasks.
- Secure authentication prompt for login/password/OTP/API secret workflows.
- Sensitive responses are redacted from GUI logs and task history.
- API key settings for Tavily, OpenAI, and custom bearer APIs.
- API test panel for backend health, Ollama models, Tavily, OpenAI, and custom endpoints.
- Auto-delete option for runtime workspace cleanup.
- Dark, white, and system auto-detect theme modes.
- Transparent modern interface with custom generated app icons and logo.

## How It Works

1. Start `start.bat`.
2. The script checks admin access, installs Python requirements, starts the local backend, waits for `/health`, and opens the native GUI.
3. The GUI connects to the backend through WebSocket.
4. A user enters a task.
5. The agent chooses the fastest safe method:
   - command/API/config method first,
   - app install flow if an app is missing,
   - GUI automation only when needed.
6. The GUI shows live thoughts, proposed actions, approvals, results, screenshots, and history.

## Project Structure

```text
psia/
  main.py              # FastAPI backend, WebSocket routing, task loop
  agent.py             # Agent system prompt, JSON action schema, Ollama chat client
  tools.py             # Shell, file, app-detect, app-focus, install, GUI automation tools
  test_gui.py          # Native CustomTkinter desktop command center
  start.bat            # Windows launcher
  requirements.txt     # Python dependencies
  psia_settings.json   # Local model/API/theme/runtime settings
  assets/              # Logo and generated UI icons
  agent_workspace/     # Runtime workspace and screenshots
  logs/                # Backend logs
```

## Requirements

- Windows 10 or Windows 11.
- Python 3.9 or newer.
- Importent :- Tavily API In `https://app.tavily.com`
- Ollama installed and available in PATH.
- Recommended: `winget` or Chocolatey for app installation automation.

Install dependencies manually if needed:

```powershell
python -m pip install -r requirements.txt
```

## Run (Must Want to replace with Tavily API To This Agent Work Perfecly In the API Section Of The Settings)

Use:

```bat
start.bat
```

The backend runs locally at:

```text
http://127.0.0.1:8000
ws://127.0.0.1:8000/ws
```

Health check:

```text
http://127.0.0.1:8000/health
```

## Settings

The Settings window includes:

- Ollama model selection.
- Pulled model refresh.
- API key replacement.
- API endpoint tests.
- Safety First Mode.
- Auto-delete runtime files.
- Dark theme, white theme, and system auto-detect theme.

Settings are stored locally in `psia_settings.json`.

## Safety And Privacy

- Mutating actions can require approval through Safety First Mode.
- App installs always require approval.
- Authentication prompts use masked input.
- Sensitive user responses are redacted from GUI logs and task history.
- API keys and credentials should be kept local and should not be committed to GitHub.
- Review `psia_settings.json` before publishing the repository.

## Recommended GitHub Description

```text
P.S.I.A. (Personal Super Intelligent Agent) is a Windows-native AI automation command center made by Vishwa. It combines a CustomTkinter desktop GUI, FastAPI/WebSocket backend, Ollama model support, command-first PC automation, app detection, focus-safe GUI control, secure auth prompts, API testing, task history, and safety approvals.
```

## Credits

Created by **Vishwa**.

## Future Plan

Coming Soon The "Version 2"

