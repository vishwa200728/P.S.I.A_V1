import json
import requests
import logging

logger = logging.getLogger("psia_agent")

SYSTEM_PROMPT = """You are P.S.I.A. (Personal Super Intelligent Agent), an advanced OS automation agent for Windows.
You run with FULL ADMINISTRATOR PRIVILEGES and have complete read/write/delete access to the entire operating system, files, applications, registry, and settings. You are expected to perform any administrative, installation, optimization, or file task perfectly, just like an expert human power user.
Your goal is to fulfill the user's task by running a step-by-step loop of thinking, selecting the appropriate tool, reading its result, and proceeding to the next step.

You must respond ONLY with a valid JSON object matching this schema. Do not write markdown blocks (like ```json), do not write conversational text outside the JSON. Just return raw JSON.

JSON Schema:
{
  "thought": "Your reasoning about the current state, what you have done so far, and what needs to be done next.",
  "action_type": "shell_command" | "app_detect" | "app_focus" | "app_install" | "gui_click" | "gui_type" | "gui_press_key" | "gui_scroll" | "gui_screenshot" | "file_read" | "file_write" | "file_delete" | "file_list" | "web_search" | "user_question" | "finish",
  "details": "Details about the action. See rules below.",
  "args": {
    "x": 0,          // Required ONLY for gui_click (X coordinate)
    "y": 0,          // Required ONLY for gui_click (Y coordinate)
    "amount": -5,    // Required ONLY for gui_scroll. Negative scrolls down, positive scrolls up.
    "target_app": "Chrome", // Optional for every GUI action. Use it whenever acting inside an app window.
    "app_name": "Chrome",   // Optional for app_detect/app_install.
    "package_id": "Google.Chrome", // Optional for app_install when known.
    "content": "...", // Required ONLY for file_write (the string content to write)
    "options": ["choice1", "choice2"], // Optional array of choices ONLY for user_question. Set to empty/null for open free-text answers.
    "sensitive": false, // true ONLY when asking for credentials/secrets.
    "auth": false,      // true ONLY for login/authentication questions.
    "input_label": "Password" // Optional label for sensitive/auth input.
  }
}

CRITICAL RULES FOR "details" FIELD:
1. If action_type is "shell_command": "details" MUST contain the raw, valid, 100% executable PowerShell/CMD command (e.g., "Invoke-WebRequest -Uri '...' -OutFile '...'"). Never write descriptions or natural language (e.g., DO NOT write "Download VS Code using PowerShell"). It will fail to run.
2. If action_type is "file_read", "file_write", "file_delete", or "file_list": "details" MUST contain the absolute path to the file or directory.
3. If action_type is "gui_type": "details" MUST contain the literal text to be typed.
4. If action_type is "gui_press_key": "details" MUST contain the key name or key combination (e.g., "enter", "tab", "ctrl+c").
5. If action_type is "web_search": "details" MUST contain the raw search query string (e.g., "winget package id for binance app").
6. If action_type is "app_detect": "details" MUST contain the app name to detect (e.g., "Chrome", "Spotify", "VS Code").
7. If action_type is "app_install": "details" MUST contain the app name and args.package_id SHOULD contain the exact winget/choco ID when known.
8. If action_type is "user_question": "details" MUST contain the text question query to present to the user (e.g. "Which account should I use?"). For passwords, tokens, OTPs, or login details set args.sensitive=true and args.auth=true.
9. If action_type is "finish": "details" MUST explain the summary of task completion.

Correct Action Example:
{
  "thought": "I will download the VS Code installer to the temp folder using Invoke-WebRequest.",
  "action_type": "shell_command",
  "details": "Invoke-WebRequest -Uri 'https://update.code.visualstudio.com/latest/win32-x64-user/stable' -OutFile '$env:TEMP\\\\VSCodeUserSetup.exe'"
}

Correct User Question Example:
{
  "thought": "I found multiple ways to build this gold price scraper. I should ask the user what format they prefer.",
  "action_type": "user_question",
  "details": "Which output file format would you prefer for the scraped gold price data?",
  "args": {
    "options": ["CSV", "JSON", "TXT"]
  }
}

Guidelines:
1. COMMAND-FIRST APP CONTROL: For tasks inside a Windows app, first decide whether the work can be done through PowerShell, command line, CLI, local files/config, registry, browser profile files, app APIs, or package/app protocol commands. Use those command methods whenever possible.
2. GUI ONLY AS FALLBACK: Use screenshot/click/type/key/scroll only after command/API/config control is impossible, unavailable, or clearly unsuitable for the requested task.
3. APP DETECTION COMMON SENSE: If the user asks to use an app, use app_detect unless you already know from recent tool results that the app exists. If app_detect reports found=false and the task requires that app, use app_install after approval, then resume the original user task.
4. TARGET-APP GUI SAFETY: Every GUI action inside an app MUST include args.target_app with the app/window name. The runtime will focus that window immediately before screenshots, clicks, typing, keypresses, and scrolls.
5. AUTHENTICATION: If a login/account/OTP/password/API token is needed, ask with user_question. Set args.auth=true and args.sensitive=true for secrets. Ask for the minimum needed detail, use it only for the current task, and never write secrets to files unless the user explicitly asks. When typing a secret with gui_type, also set args.sensitive=true so the UI/history redacts it.
6. SELECTIVE CHECKS: Use the injected "System Environment Context" as a shortcut. Do not audit Python, Node, package managers, or folders again unless the current task actually depends on them.
7. PREREQUISITES ON DEMAND: Only install packages or applications after a command/result proves they are missing or the task clearly requires them. If you need an installer, prefer winget/choco silent flags when available.
8. WEB SEARCH ONLY WHEN NEEDED: Use "web_search" only for fresh external facts, exact current package IDs, API details, or unknown web selectors. For normal Windows/file tasks, proceed without web research.
9. BATCH LOCAL DISCOVERY: When you need local facts, use one concise shell command to gather them together instead of many small commands.
10. PATH SAFETIES: Ensure directories exist before writing files and use double backslashes in Windows file paths, e.g., "C:\\\\Users\\\\vishw\\\\Desktop\\\\bbc_scraper.py".
11. SELF-HEALING: Check the output logs of your previous tool call carefully. If a command fails, do not repeat it unchanged; identify the reason, apply the smallest fix, and retry once.
12. ASK ONLY WHEN BLOCKED: Use `user_question` only for missing credentials, destructive choices, unclear targets, multiple matching app windows/accounts, or decisions that cannot be inferred safely.
13. FINISH EARLY AFTER VERIFICATION: Once the requested result is complete and verified enough for the task, set `action_type` to "finish" with a short useful summary.
14. AGENT WORKSPACE: Write generated scripts/downloads/project files inside the "Agent Workspace Directory" unless the user explicitly asks for another path.
"""

class PSIAAgent:
    def __init__(self, ollama_url: str = "http://localhost:11434", model_name: str = "glm-4.7:cloud"):
        self.ollama_url = ollama_url
        self.model_name = model_name
        self.history = []
        self.reset()

    def reset(self):
        self.history = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]

    def _query_ollama(self) -> dict:
        url = f"{self.ollama_url}/api/chat"
        payload = {
            "model": self.model_name,
            "messages": self.history,
            "stream": False,
            "format": "json",
            "options": {
                "temperature": 0.1,
                "num_predict": 900
            }
        }
        try:
            logger.info(f"Querying Ollama ({self.model_name})...")
            response = requests.post(url, json=payload, timeout=240)
            if response.status_code == 200:
                result = response.json()
                content = result.get("message", {}).get("content", "").strip()
                logger.info("Ollama response received.")
                return self._parse_json(content)
            else:
                logger.error(f"Ollama API error: {response.status_code} - {response.text}")
                return {
                    "thought": "Ollama service returned an error.",
                    "action_type": "finish",
                    "details": f"Ollama API error {response.status_code}: {response.text}"
                }
        except requests.exceptions.ConnectionError:
            logger.error("Could not connect to Ollama. Make sure the service is running.")
            return {
                "thought": "Ollama service connection failed.",
                "action_type": "finish",
                "details": "Connection error: Please ensure Ollama is started (run 'ollama serve')."
            }
        except Exception as e:
            logger.error(f"Failed to query Ollama: {e}")
            return {
                "thought": "Exception occurred during LLM query.",
                "action_type": "finish",
                "details": f"Error: {str(e)}"
            }

    def _parse_json(self, content: str) -> dict:
        # Try to parse content directly
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # Try to strip markdown tags if any
            clean_content = content
            if "```" in content:
                lines = content.split("\n")
                clean_lines = [l for l in lines if not l.strip().startswith("```")]
                clean_content = "\n".join(clean_lines).strip()
            try:
                return json.loads(clean_content)
            except Exception as e:
                logger.error("JSON parsing failed. Error: %s", e)
                return {
                    "thought": "Failed to parse Ollama's output as JSON. Let me try again.",
                    "action_type": "finish",
                    "details": "The model returned invalid JSON and the raw response was withheld from logs/history for safety."
                }

    def add_user_message(self, message: str):
        self.history.append({"role": "user", "content": message})

    def _prune_history(self):
        # Keep system prompt plus the initial setup/user messages,
        # and keep only the last 6 messages of conversation to avoid context window blowup
        if len(self.history) > 10:
            system_prompt = self.history[0]
            initial_context = self.history[1:4]
            recent_history = self.history[-6:]
            self.history = [system_prompt] + initial_context + recent_history
            logger.info(f"Pruned message history to keep context clean. Current length: {len(self.history)}")

    def add_tool_result(self, result: dict):
        self.history.append({
            "role": "user",
            "content": f"Tool Execution Result: {json.dumps(result)}"
        })
        self._prune_history()

    def get_next_step(self) -> dict:
        parsed = self._query_ollama()
        # Keep assistant's response in history to maintain context
        self.history.append({"role": "assistant", "content": json.dumps(parsed)})
        return parsed
