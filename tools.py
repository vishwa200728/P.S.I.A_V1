import subprocess
import os
import shutil
import re
import json
import time
import pyautogui
import logging
from PIL import Image

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("psia_tools")

# Disable PyAutoGUI fail-safe pause to ensure automation doesn't hang indefinitely, but keep corner fallback
pyautogui.FAILSAFE = True

# High-risk patterns in shell commands
HIGH_RISK_COMMANDS = [
    r"\bdel\b", r"\brmdir\b", r"\brd\b", r"\bformat\b", r"\bshutdown\b", r"\breboot\b", 
    r"\breg\b\s+delete", r"\btaskkill\b", r"\bnet\b\s+user", r"\bnet\b\s+localgroup",
    r"\bpowershell\b.*-nop\b", r"\bpowershell\b.*-w\s+hidden\b", r"\bpowershell\b.*iex\b",
    r"downloadstring", r"downloadfile", r"curl\b.*-o", r"wget\b.*-O", r"diskpart\b",
    r"\brm\s+-rf\b"
]

# Sensitive system directories on Windows
SENSITIVE_DIRS = [
    r"c:\\windows", r"c:\\program files", r"c:\\program files (x86)", 
    r"c:\\users\\default", r"c:\\users\\all users", r"c:\\programdata"
]

def analyze_action_risk(action_type: str, details: str) -> tuple[bool, str]:
    """
    Analyzes whether a proposed action is high-risk.
    Returns (is_high_risk, warning_message).
    """
    if action_type == "shell_command":
        cmd_lower = details.lower()
        # Check high-risk command patterns
        for pattern in HIGH_RISK_COMMANDS:
            if re.search(pattern, cmd_lower):
                return True, f"High-risk command pattern detected: '{pattern}'"
        
        # Check system file modification
        for sdir in SENSITIVE_DIRS:
            if sdir in cmd_lower and any(write_op in cmd_lower for write_op in ["mkdir", "del", "copy", "move", "rmdir", ">>", ">"]):
                return True, f"Attempting write operation in sensitive system directory: '{sdir}'"

    elif action_type == "file_delete":
        # Check if trying to delete outside the current workspace or in system folders
        path_lower = details.lower()
        for sdir in SENSITIVE_DIRS:
            if path_lower.startswith(sdir):
                return True, "Attempting to delete a file or directory in a system folder."
        # If trying to delete any file, it warrants a warning
        return True, f"Requesting to delete file/directory: {details}"

    elif action_type == "file_write":
        path_lower = details.lower()
        for sdir in SENSITIVE_DIRS:
            if path_lower.startswith(sdir):
                return True, f"Attempting to write to a sensitive system path: {details}"
                
    elif action_type in ("gui_type", "gui_press_key", "gui_keyboard"):
        # Writing commands to CMD or PowerShell via GUI typing can bypass command filters
        text_lower = details.lower()
        for pattern in HIGH_RISK_COMMANDS:
            if re.search(pattern, text_lower):
                return True, f"High-risk typing detected via GUI keyboard simulation: '{text_lower}'"

    elif action_type == "app_install":
        return True, "Application installation changes this PC and requires explicit approval."
                
    return False, ""

def execute_shell_command(command: str, timeout: int = 30) -> dict:
    """Executes a CMD/PowerShell command and returns the stdout, stderr, and return code."""
    logger.info(f"Executing command: {command}")
    try:
        # Run using powershell or cmd
        # We run via PowerShell for better standard Windows capabilities
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False
        )
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "code": result.returncode
        }
    except subprocess.TimeoutExpired:
        logger.error(f"Command timed out: {command}")
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Command execution timed out ({timeout} seconds limit).",
            "code": -1
        }
    except Exception as e:
        logger.error(f"Failed to execute command: {e}")
        return {
            "success": False,
            "stdout": "",
            "stderr": str(e),
            "code": -1
        }

def _ps_quote(value: str) -> str:
    return "'" + str(value or "").replace("'", "''") + "'"


def _parse_json_output(text: str):
    try:
        return json.loads(text or "{}")
    except Exception:
        return {}


def _window_info(window) -> dict:
    return {
        "title": getattr(window, "title", ""),
        "left": getattr(window, "left", None),
        "top": getattr(window, "top", None),
        "width": getattr(window, "width", None),
        "height": getattr(window, "height", None),
        "is_minimized": bool(getattr(window, "isMinimized", False)),
        "is_active": bool(getattr(window, "isActive", False)),
    }


def _find_windows_by_title(target_app: str):
    target = (target_app or "").strip()
    if not target:
        return []
    try:
        return [
            window for window in pyautogui.getAllWindows()
            if target.lower() in (getattr(window, "title", "") or "").lower()
        ]
    except Exception:
        try:
            return pyautogui.getWindowsWithTitle(target)
        except Exception:
            return []


def _focus_with_win32(target_app: str) -> dict:
    try:
        import win32con
        import win32gui
    except Exception as exc:
        return {"success": False, "stderr": f"win32 focus fallback unavailable: {exc}"}

    target = (target_app or "").lower()
    matches = []

    def enum_handler(hwnd, _ctx):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title and target in title.lower():
            matches.append((hwnd, title))

    try:
        win32gui.EnumWindows(enum_handler, None)
        if not matches:
            return {"success": False, "stderr": f"No visible window title matched '{target_app}'."}
        hwnd, title = matches[0]
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        else:
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        return {"success": True, "focused_window": title, "method": "win32"}
    except Exception as exc:
        return {"success": False, "stderr": str(exc)}


def app_focus(target_app: str) -> dict:
    """Restore and focus a visible window matching the target app/title."""
    target = (target_app or "").strip()
    if not target:
        return {"success": True, "message": "No target app supplied; kept current foreground window."}

    logger.info("Focusing target app/window: %s", target)
    windows = _find_windows_by_title(target)
    if windows:
        window = windows[0]
        try:
            if getattr(window, "isMinimized", False):
                window.restore()
                time.sleep(0.1)
            window.activate()
            time.sleep(0.15)
            return {
                "success": True,
                "focused_window": getattr(window, "title", target),
                "window": _window_info(window),
                "method": "pyautogui",
            }
        except Exception as exc:
            logger.warning("PyAutoGUI window focus failed: %s", exc)

    fallback = _focus_with_win32(target)
    if fallback.get("success"):
        return fallback
    return {"success": False, "stderr": fallback.get("stderr") or f"No open window matched '{target}'."}


def _focus_before_gui(target_app: str):
    if not target_app:
        return {"success": True, "message": "No target app supplied; current foreground window will be used."}
    focus_result = app_focus(target_app)
    if not focus_result.get("success"):
        return focus_result
    return focus_result


def app_detect(app_name: str) -> dict:
    """Detect whether an app appears installed, running, or already has an open window."""
    app_name = (app_name or "").strip()
    if not app_name:
        return {"success": False, "stderr": "app_detect requires an app_name/details value."}

    logger.info("Detecting app: %s", app_name)
    windows = [_window_info(window) for window in _find_windows_by_title(app_name)]
    ps_name = _ps_quote(app_name)
    command = f"""
$name = {ps_name}
$ErrorActionPreference = 'SilentlyContinue'
$processes = Get-Process | Where-Object {{ $_.ProcessName -like "*$name*" -or $_.MainWindowTitle -like "*$name*" }} | Select-Object -First 8 ProcessName,Id,MainWindowTitle
$uninstallRoots = @(
  'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',
  'HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',
  'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*'
)
$installed = Get-ItemProperty $uninstallRoots | Where-Object {{ $_.DisplayName -like "*$name*" }} | Select-Object -First 8 DisplayName,DisplayVersion,InstallLocation,Publisher
$appx = Get-AppxPackage | Where-Object {{ $_.Name -like "*$name*" -or $_.PackageFullName -like "*$name*" }} | Select-Object -First 8 Name,PackageFullName
$commands = Get-Command "*$name*" -CommandType Application | Select-Object -First 8 Name,Source,CommandType
$whereMatches = @(where.exe $name 2>$null | ForEach-Object {{ [pscustomobject]@{{ Name = (Split-Path $_ -Leaf); Source = $_; CommandType = 'Application' }} }})
$shortcutRoots = @("$env:ProgramData\\Microsoft\\Windows\\Start Menu\\Programs", "$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs")
$shortcuts = Get-ChildItem $shortcutRoots -Filter *.lnk -Recurse | Where-Object {{ $_.BaseName -like "*$name*" }} | Select-Object -First 8 BaseName,FullName
[pscustomobject]@{{
  processes = @($processes)
  installed = @($installed)
  appx = @($appx)
  commands = @($commands)
  whereMatches = @($whereMatches)
  shortcuts = @($shortcuts)
}} | ConvertTo-Json -Depth 5 -Compress
"""
    ps_result = execute_shell_command(command)
    payload = _parse_json_output(ps_result.get("stdout", ""))
    processes = payload.get("processes") or []
    installed = payload.get("installed") or []
    appx = payload.get("appx") or []
    commands = payload.get("commands") or []
    where_matches = payload.get("whereMatches") or []
    shortcuts = payload.get("shortcuts") or []

    if isinstance(processes, dict):
        processes = [processes]
    if isinstance(installed, dict):
        installed = [installed]
    if isinstance(appx, dict):
        appx = [appx]
    if isinstance(commands, dict):
        commands = [commands]
    if isinstance(where_matches, dict):
        where_matches = [where_matches]
    if isinstance(shortcuts, dict):
        shortcuts = [shortcuts]

    command_matches = commands or where_matches
    found = bool(windows or processes or installed or appx or command_matches or shortcuts)
    return {
        "success": True,
        "app_name": app_name,
        "found": found,
        "running": bool(processes or windows),
        "installed": bool(installed or appx or command_matches or shortcuts),
        "windows": windows,
        "processes": processes,
        "installed_matches": installed,
        "appx_matches": appx,
        "command_matches": command_matches,
        "shortcut_matches": shortcuts,
        "stderr": "" if ps_result.get("success") else ps_result.get("stderr", ""),
    }


def app_install(app_name: str, package_id: str = None, source: str = None) -> dict:
    """Install an app through winget first, then Chocolatey as fallback."""
    app_name = (app_name or "").strip()
    package_id = (package_id or "").strip()
    source = (source or "").strip()
    install_target = package_id or app_name
    if not install_target:
        return {"success": False, "stderr": "app_install requires an app name or package_id."}

    logger.info("Installing app. app_name=%s package_id=%s source=%s", app_name, package_id, source)
    winget_check = execute_shell_command("Get-Command winget -ErrorAction SilentlyContinue")
    if winget_check.get("success") and winget_check.get("stdout", "").strip():
        if package_id:
            selector = f"--id {_ps_quote(package_id)} --exact"
        else:
            selector = f"--query {_ps_quote(app_name)}"
        source_arg = f" --source {_ps_quote(source)}" if source else ""
        command = (
            f"winget install {selector}{source_arg} --silent "
            "--accept-package-agreements --accept-source-agreements"
        )
        result = execute_shell_command(command, timeout=900)
        result["installer"] = "winget"
        result["app_name"] = app_name or package_id
        return result

    choco_check = execute_shell_command("Get-Command choco -ErrorAction SilentlyContinue")
    if choco_check.get("success") and choco_check.get("stdout", "").strip():
        command = f"choco install {_ps_quote(package_id or app_name)} -y"
        result = execute_shell_command(command, timeout=900)
        result["installer"] = "chocolatey"
        result["app_name"] = app_name or package_id
        return result

    return {"success": False, "stderr": "No supported package manager found. Install winget or Chocolatey first."}


def gui_click(x: int, y: int, target_app: str = None) -> dict:
    """Simulates a mouse click at coordinates (x, y)."""
    logger.info(f"GUI Click at: ({x}, {y})")
    try:
        focus_result = _focus_before_gui(target_app)
        if not focus_result.get("success"):
            return focus_result
        pyautogui.click(x, y)
        return {"success": True, "message": f"Clicked at ({x}, {y})", "focus": focus_result}
    except Exception as e:
        logger.error(f"GUI Click failed: {e}")
        return {"success": False, "stderr": str(e)}

def gui_type(text: str, target_app: str = None) -> dict:
    """Simulates keyboard typing."""
    logger.info(f"GUI Typing text of length {len(text)}")
    try:
        focus_result = _focus_before_gui(target_app)
        if not focus_result.get("success"):
            return focus_result
        pyautogui.write(text, interval=0.01)
        return {"success": True, "message": "Typed text successfully", "focus": focus_result}
    except Exception as e:
        logger.error(f"GUI Typing failed: {e}")
        return {"success": False, "stderr": str(e)}

def gui_press_key(key: str, target_app: str = None) -> dict:
    """Simulates pressing a key (e.g. 'enter', 'tab', 'ctrl', 'c')."""
    logger.info(f"GUI Press Key: {key}")
    try:
        focus_result = _focus_before_gui(target_app)
        if not focus_result.get("success"):
            return focus_result
        # Support hotkeys if multiple keys are combined with '+'
        if "+" in key:
            keys = [k.strip() for k in key.split("+")]
            pyautogui.hotkey(*keys)
        else:
            pyautogui.press(key)
        return {"success": True, "message": f"Pressed key '{key}' successfully", "focus": focus_result}
    except Exception as e:
        logger.error(f"GUI Press Key failed: {e}")
        return {"success": False, "stderr": str(e)}

def gui_scroll(amount: int, x: int = None, y: int = None, target_app: str = None) -> dict:
    """Scrolls the mouse wheel, focusing the target app first when provided."""
    logger.info("GUI Scroll amount=%s x=%s y=%s", amount, x, y)
    try:
        focus_result = _focus_before_gui(target_app)
        if not focus_result.get("success"):
            return focus_result
        if x is not None and y is not None:
            pyautogui.moveTo(int(x), int(y))
        pyautogui.scroll(int(amount))
        return {"success": True, "message": f"Scrolled {amount}", "focus": focus_result}
    except Exception as e:
        logger.error("GUI Scroll failed: %s", e)
        return {"success": False, "stderr": str(e)}


def gui_screenshot(save_path: str = "current_screen.png", target_app: str = None) -> dict:
    """Takes a screenshot of the main screen and saves it."""
    logger.info(f"Taking screenshot and saving to: {save_path}")
    try:
        focus_result = _focus_before_gui(target_app)
        if not focus_result.get("success"):
            return focus_result
        screenshot = pyautogui.screenshot()
        # Save as standard RGB PNG
        screenshot.save(save_path)
        return {"success": True, "path": save_path, "focus": focus_result}
    except Exception as e:
        logger.error(f"GUI Screenshot failed: {e}")
        return {"success": False, "stderr": str(e)}

def file_read(path: str) -> dict:
    """Reads file contents."""
    logger.info(f"Reading file: {path}")
    try:
        if not os.path.exists(path):
            return {"success": False, "stderr": f"File does not exist: {path}"}
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        return {"success": True, "content": content}
    except Exception as e:
        logger.error(f"File read failed: {e}")
        return {"success": False, "stderr": str(e)}

def file_write(path: str, content: str) -> dict:
    """Writes content to file, creating directory structure if missing."""
    logger.info(f"Writing to file: {path}")
    try:
        directory = os.path.dirname(path)
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return {"success": True, "message": f"File written successfully to {path}"}
    except Exception as e:
        logger.error(f"File write failed: {e}")
        return {"success": False, "stderr": str(e)}

def file_delete(path: str) -> dict:
    """Deletes a file or directory."""
    logger.info(f"Deleting path: {path}")
    try:
        if not os.path.exists(path):
            return {"success": False, "stderr": f"Path does not exist: {path}"}
        if os.path.isdir(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
        return {"success": True, "message": f"Successfully deleted {path}"}
    except Exception as e:
        logger.error(f"Deletion failed: {e}")
        return {"success": False, "stderr": str(e)}

def file_list(path: str) -> dict:
    """Lists files and directories at a given path."""
    logger.info(f"Listing directory: {path}")
    try:
        if not os.path.exists(path):
            return {"success": False, "stderr": f"Directory does not exist: {path}"}
        if not os.path.isdir(path):
            return {"success": False, "stderr": f"Path is not a directory: {path}"}
        items = os.listdir(path)
        details = []
        for item in items:
            item_path = os.path.join(path, item)
            is_dir = os.path.isdir(item_path)
            details.append({
                "name": item,
                "type": "directory" if is_dir else "file",
                "size": os.path.getsize(item_path) if not is_dir else 0
            })
        return {"success": True, "items": details}
    except Exception as e:
        logger.error(f"Listing directory failed: {e}")
        return {"success": False, "stderr": str(e)}

def web_search(query: str, api_key: str = None) -> dict:
    """Performs a web search using Tavily search API."""
    logger.info(f"Performing Web Search for: {query}")
    import requests
    try:
        resolved_key = api_key or os.environ.get("TAVILY_API_KEY", "").strip()
        if not resolved_key:
            return {
                "success": False,
                "stderr": "Tavily API key is not configured. Add it in P.S.I.A. Settings > API Keys or set TAVILY_API_KEY."
            }
        url = "https://api.tavily.com/search"
        payload = {
            "api_key": resolved_key,
            "query": query,
            "search_depth": "basic",
            "include_answer": False
        }
        headers = {
            "Content-Type": "application/json"
        }
        response = requests.post(url, json=payload, headers=headers, timeout=15)
        if response.status_code != 200:
            return {"success": False, "stderr": f"Tavily API returned status code {response.status_code}: {response.text}"}
        
        data = response.json()
        raw_results = data.get("results", [])
        
        results = []
        for item in raw_results:
            results.append({
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "snippet": item.get("content", "")
            })
            if len(results) >= 5:
                break
        return {"success": True, "results": results}
    except Exception as e:
        logger.error(f"Tavily Search failed: {e}")
        return {"success": False, "stderr": str(e)}

def get_system_profile() -> str:
    """Gathers critical system profile specifications including tools and versions."""
    import platform
    profile = []
    profile.append(f"Operating System: {platform.system()} {platform.release()} (Version: {platform.version()})")
    profile.append(f"Architecture: {platform.machine()}")
    
    # Check winget availability
    winget_check = execute_shell_command("Get-Command winget -ErrorAction SilentlyContinue")
    if winget_check.get("success") and winget_check.get("stdout").strip():
        profile.append("winget package manager: Available")
    else:
        profile.append("winget package manager: Not Available")
        
    # Check choco availability
    choco_check = execute_shell_command("Get-Command choco -ErrorAction SilentlyContinue")
    if choco_check.get("success") and choco_check.get("stdout").strip():
        profile.append("chocolatey package manager: Available")
    else:
        profile.append("chocolatey package manager: Not Available")

    # Check git version
    git_check = execute_shell_command("git --version")
    if git_check.get("success"):
        profile.append(f"git CLI: Available ({git_check.get('stdout').strip()})")
    else:
        profile.append("git CLI: Not Available")

    # Check python version
    python_check = execute_shell_command("python --version")
    if python_check.get("success"):
        profile.append(f"python environment: Available ({python_check.get('stdout').strip()})")
    else:
        profile.append("python environment: Not Available")

    # Check node version
    node_check = execute_shell_command("node --version")
    if node_check.get("success"):
        profile.append(f"node environment: Available ({node_check.get('stdout').strip()})")
    else:
        profile.append("node environment: Not Available")

    # Active workspace
    workspace_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_workspace")
    profile.append(f"Agent Workspace Directory: {workspace_path}")
    return "\n".join(profile)
