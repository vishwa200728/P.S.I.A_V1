import os
import json
import socket
import subprocess
import time
import asyncio
import logging
import shutil
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from tools import (
    analyze_action_risk,
    execute_shell_command,
    app_detect,
    app_focus,
    app_install,
    gui_click,
    gui_type,
    gui_press_key,
    gui_scroll,
    gui_screenshot,
    file_read,
    file_write,
    file_delete,
    file_list,
    web_search,
    get_system_profile
)
from agent import PSIAAgent

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("psia_main")

app = FastAPI(title="P.S.I.A. API")
APP_CREATOR = "Vishwa"

base_dir = os.path.dirname(os.path.abspath(__file__))

# Ensure static assets can be loaded by the native Python GUI.
assets_dir = os.path.join(base_dir, "assets")
os.makedirs(assets_dir, exist_ok=True)

# Ensure agent workspace folder can be used
agent_workspace_dir = os.path.join(base_dir, "agent_workspace")
os.makedirs(agent_workspace_dir, exist_ok=True)

screenshots_dir = os.path.join(agent_workspace_dir, "screenshots")
os.makedirs(screenshots_dir, exist_ok=True)

def start_ollama_if_needed():
    """Checks if Ollama is running, and attempts to start it if not."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1)
        s.connect(("127.0.0.1", 11434))
        s.close()
        logger.info("Ollama service is already active on port 11434.")
        return True
    except Exception:
        logger.info("Ollama is not running. Attempting to start Ollama background process...")
        try:
            # Spawn ollama serve in a separate system session, minimizing windows interference
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            logger.info("Ollama spawn signal sent. Waiting for port listener initialization...")
            
            # Check availability loop (10 seconds timeout)
            for i in range(10):
                time.sleep(1.0)
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(1)
                    s.connect(("127.0.0.1", 11434))
                    s.close()
                    logger.info("Ollama started successfully and listening on port 11434.")
                    return True
                except Exception:
                    pass
            logger.warning("Ollama process launched but port 11434 is still unresponsive. Verify installation.")
            return False
        except FileNotFoundError:
            logger.error("Ollama executable not found in path. Please install Ollama on Windows.")
            return False
        except Exception as e:
            logger.error(f"Failed to start Ollama: {e}")
            return False

# Trigger Ollama check on startup
start_ollama_if_needed()

@app.get("/")
def api_root():
    return {
        "service": "P.S.I.A. API",
        "creator": APP_CREATOR,
        "ui": "Native desktop GUI",
        "websocket": "/ws",
        "health": "/health",
        "assets": "/assets",
        "screenshots": "/screenshots"
    }

@app.get("/health")
def health_check():
    return {"ok": True, "service": "P.S.I.A. API", "creator": APP_CREATOR}

tasks_history = []
_system_profile_cache = {
    "value": None,
    "timestamp": 0,
}


def get_cached_system_profile(max_age_seconds: int = 900):
    now = time.time()
    if _system_profile_cache["value"] and now - _system_profile_cache["timestamp"] < max_age_seconds:
        return _system_profile_cache["value"]
    profile = get_system_profile()
    _system_profile_cache["value"] = profile
    _system_profile_cache["timestamp"] = now
    return profile


def is_sensitive_question(args) -> bool:
    if not isinstance(args, dict):
        return False
    return bool(args.get("sensitive") or args.get("auth") or args.get("secret") or args.get("mask_input"))


def redact_sensitive_result(result: dict) -> dict:
    if not isinstance(result, dict):
        return result
    redacted = dict(result)
    if redacted.get("sensitive") or redacted.get("auth"):
        if "user_response" in redacted:
            redacted["user_response"] = "[REDACTED]"
        redacted["message"] = "Sensitive user response received and redacted."
    return redacted


def redact_sensitive_args(args: dict) -> dict:
    if not isinstance(args, dict):
        return {}
    redacted = dict(args)
    if is_sensitive_question(redacted):
        for key in ("content", "text", "value", "password", "secret", "token", "api_key"):
            if key in redacted:
                redacted[key] = "[REDACTED]"
        redacted["redacted"] = True
    return redacted


def safe_ws_message_for_log(message: dict, current_question_sensitive: bool = False) -> dict:
    safe_message = dict(message)
    if isinstance(safe_message.get("api_keys"), dict):
        safe_message["api_keys"] = {key: "[REDACTED]" if value else "" for key, value in safe_message["api_keys"].items()}
    if safe_message.get("type") == "user_question_response" and (
        current_question_sensitive or safe_message.get("sensitive") or safe_message.get("auth")
    ):
        safe_message["response"] = "[REDACTED]"
    return safe_message

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    logger.info("WebSocket connection established with client.")
    
    # Send current history to newly connected client
    try:
        await websocket.send_json({
            "type": "history_update",
            "history": tasks_history
        })
    except Exception as e:
        logger.error(f"Failed to send initial history: {e}")
    
    # Session state
    state = {
        "safety_first": True,
        "auto_delete": True,
        "model_name": "glm-4.7:cloud",
        "api_keys": {},
        "current_approval_future": None,
        "current_question_future": None,
        "current_question_sensitive": False,
        "current_question_auth": False,
        "running_task": None
    }

    async def send_history_update():
        try:
            await websocket.send_json({
                "type": "history_update",
                "history": tasks_history
            })
        except Exception as e:
            logger.error(f"Failed to send history update: {e}")

    async def check_approval_from_client(action_type: str, details: str, warning: str) -> bool:
        state["current_approval_future"] = asyncio.get_running_loop().create_future()
        
        # Send safety request alert to the client
        await websocket.send_json({
            "type": "safety_approval_required",
            "action_type": action_type,
            "details": details,
            "warning": warning
        })
        
        logger.info(f"Waiting for safety approval for action: {action_type}")
        try:
            # Wait for user input response from websocket channel
            approved = await state["current_approval_future"]
            return approved
        finally:
            state["current_approval_future"] = None

    async def ask_question_to_client(question: str, options: list = None, sensitive: bool = False, auth: bool = False, input_label: str = "") -> str:
        state["current_question_future"] = asyncio.get_running_loop().create_future()
        state["current_question_sensitive"] = bool(sensitive)
        state["current_question_auth"] = bool(auth)
        
        # Send question request alert to the client
        await websocket.send_json({
            "type": "user_question_required",
            "question": question,
            "options": options or [],
            "sensitive": bool(sensitive),
            "auth": bool(auth),
            "input_label": input_label
        })
        
        logger.info("Waiting for user response for question: %s", question)
        try:
            # Wait for user input response from websocket channel
            response = await state["current_question_future"]
            return response
        finally:
            state["current_question_future"] = None
            state["current_question_sensitive"] = False
            state["current_question_auth"] = False

    async def run_agent_task(task_content: str):
        task_id = f"task_{int(time.time() * 1000)}"
        current_task = {
            "id": task_id,
            "task": task_content,
            "status": "in_progress",
            "steps": [],
            "summary": "",
            "error_message": ""
        }
        tasks_history.append(current_task)
        await send_history_update()
        
        try:
            await websocket.send_json({"type": "status", "message": "Planning the fastest reliable method..."})
            
            # Profile host system environment and inject it as context
            loop = asyncio.get_running_loop()
            system_profile = await loop.run_in_executor(None, get_cached_system_profile)
            
            # Create a fresh agent session with profile context followed by user task instruction
            model_name = state.get("model_name") or "glm-4.7:cloud"
            agent = PSIAAgent(model_name=model_name)
            agent.add_user_message(f"System Environment Context:\n{system_profile}")
            agent.add_user_message(
                "Execution policy: solve this task with the fastest safe method. "
                "Skip unnecessary audits and web searches; use direct local tools first."
            )
            agent.add_user_message(task_content)
            
            max_iterations = 14
            for step_idx in range(max_iterations):
                await asyncio.sleep(0.01) # Yield control
                await websocket.send_json({"type": "status", "message": f"Thinking (Step {step_idx+1})..."})
                
                # Run LLM prediction in executor to prevent event loop freeze
                next_step = await loop.run_in_executor(None, agent.get_next_step)
                
                thought = next_step.get("thought", "Determining next steps...")
                action_type = next_step.get("action_type", "finish")
                details = next_step.get("details", "")
                args = next_step.get("args", {})
                if not isinstance(args, dict):
                    args = {}
                action_sensitive = is_sensitive_question(args)
                sensitive_question = action_type == "user_question" and action_sensitive
                redact_action_details = action_sensitive and action_type != "user_question"
                
                # Track this thought step in task history
                current_step = {
                    "step_number": step_idx + 1,
                    "thought": "[SENSITIVE STEP REDACTED]" if redact_action_details else thought,
                    "action_type": action_type,
                    "details": "[REDACTED]" if redact_action_details else details,
                    "args": redact_sensitive_args(args),
                    "result": None
                }
                current_task["steps"].append(current_step)
                await send_history_update()
                
                await websocket.send_json({
                    "type": "step_thought",
                    "thought": "[SENSITIVE STEP REDACTED]" if redact_action_details else thought
                })
                
                # If model decides to finish
                if action_type == "finish":
                    current_task["status"] = "completed"
                    current_task["summary"] = details or "Task has been finished."
                    await send_history_update()
                    await websocket.send_json({
                        "type": "task_finished",
                        "message": details or "Task has been finished."
                    })
                    break
                
                proposed_details = "[REDACTED]" if redact_action_details else details
                if not proposed_details and args:
                    proposed_details = json.dumps(redact_sensitive_args(args))
                await websocket.send_json({
                    "type": "step_proposed",
                    "action_type": action_type,
                    "details": proposed_details
                })
                
                # Analyze action safety and check threshold settings
                is_high_risk, warning_message = analyze_action_risk(action_type, details or json.dumps(args))
                # Only require safety confirmation for state-mutating actions (shell, file write/delete, GUI input)
                mutating_actions = [
                    "shell_command",
                    "file_write",
                    "file_delete",
                    "gui_click",
                    "gui_type",
                    "gui_press_key",
                    "gui_scroll",
                    "app_install",
                ]
                is_mutating = action_type in mutating_actions
                needs_approval = action_type == "app_install" or (state["safety_first"] and is_mutating) or is_high_risk
                
                # If high risk but in Full Auto, we still warn
                warning_detail = warning_message
                if action_type == "app_install":
                    warning_detail = "Install approval required before changing this PC."
                elif not state["safety_first"] and is_high_risk:
                    warning_detail = f"[HIGH RISK WARNING] {warning_message}"
                elif state["safety_first"] and is_mutating:
                    warning_detail = f"[SAFETY FIRST MODE] {warning_message or 'Confirm execution of this action'}"
                
                approved = True
                if needs_approval and action_type != "user_question":
                    await websocket.send_json({"type": "status", "message": "Awaiting your approval..."})
                    approval_payload = "[REDACTED]" if redact_action_details else (details or json.dumps(args))
                    approved = await check_approval_from_client(action_type, approval_payload, warning_detail)
                
                if not approved:
                    await websocket.send_json({"type": "status", "message": "Action rejected by user. Relaying feedback to agent."})
                    
                    # Record rejection in history step result
                    current_step["result"] = {"success": False, "stderr": "User explicitly rejected this action step."}
                    await send_history_update()
                    
                    agent.add_tool_result({
                        "success": False,
                        "stderr": "User explicitly rejected this step. Please try an alternative approach or command."
                    })
                    continue
                
                # Execute tool after approval / safety clearance
                await websocket.send_json({"type": "status", "message": f"Executing tool: {action_type}..."})
                result = {"success": False, "stderr": "Unknown tool invocation"}
                
                try:
                    if action_type == "user_question":
                        options_arg = args.get("options", [])
                        user_reply = await ask_question_to_client(
                            details,
                            options_arg,
                            sensitive=sensitive_question,
                            auth=bool(args.get("auth")),
                            input_label=args.get("input_label", ""),
                        )
                        result = {
                            "success": True,
                            "user_response": user_reply,
                            "sensitive": sensitive_question,
                            "auth": bool(args.get("auth")),
                        }
                    elif action_type == "shell_command":
                        result = await loop.run_in_executor(None, execute_shell_command, details)
                    elif action_type == "app_detect":
                        app_name = args.get("app_name") or details
                        result = await loop.run_in_executor(None, app_detect, app_name)
                    elif action_type == "app_focus":
                        target_app = args.get("target_app") or args.get("app_name") or details
                        result = await loop.run_in_executor(None, app_focus, target_app)
                    elif action_type == "app_install":
                        app_name = args.get("app_name") or details
                        package_id = args.get("package_id") or args.get("id")
                        source = args.get("source")
                        result = await loop.run_in_executor(None, app_install, app_name, package_id, source)
                    elif action_type == "gui_click":
                        x = args.get("x", 0)
                        y = args.get("y", 0)
                        target_app = args.get("target_app")
                        if target_app:
                            await websocket.send_json({"type": "status", "message": f"Focusing target app: {target_app}"})
                        result = await loop.run_in_executor(None, gui_click, x, y, target_app)
                    elif action_type == "gui_type":
                        target_app = args.get("target_app")
                        if target_app:
                            await websocket.send_json({"type": "status", "message": f"Focusing target app: {target_app}"})
                        result = await loop.run_in_executor(None, gui_type, details, target_app)
                    elif action_type == "gui_press_key":
                        target_app = args.get("target_app")
                        if target_app:
                            await websocket.send_json({"type": "status", "message": f"Focusing target app: {target_app}"})
                        result = await loop.run_in_executor(None, gui_press_key, details, target_app)
                    elif action_type == "gui_scroll":
                        amount = args.get("amount", args.get("clicks", 0))
                        x = args.get("x")
                        y = args.get("y")
                        target_app = args.get("target_app")
                        if target_app:
                            await websocket.send_json({"type": "status", "message": f"Focusing target app: {target_app}"})
                        result = await loop.run_in_executor(None, gui_scroll, amount, x, y, target_app)
                    elif action_type == "gui_screenshot":
                        # Save screenshots in the runtime workspace and expose them over /screenshots.
                        os.makedirs(screenshots_dir, exist_ok=True)
                        scr_name = f"screenshot_{int(time.time())}.png"
                        scr_path = os.path.join(screenshots_dir, scr_name)
                        target_app = args.get("target_app")
                        if target_app:
                            await websocket.send_json({"type": "status", "message": f"Focusing target app: {target_app}"})
                        result = await loop.run_in_executor(None, gui_screenshot, scr_path, target_app)
                        if result.get("success"):
                            result["screenshot_url"] = f"/screenshots/{scr_name}"
                    elif action_type == "file_read":
                        result = await loop.run_in_executor(None, file_read, details)
                    elif action_type == "file_write":
                        content = args.get("content", "")
                        result = await loop.run_in_executor(None, file_write, details, content)
                    elif action_type == "file_delete":
                        result = await loop.run_in_executor(None, file_delete, details)
                    elif action_type == "file_list":
                        result = await loop.run_in_executor(None, file_list, details)
                    elif action_type == "web_search":
                        tavily_key = (state.get("api_keys") or {}).get("tavily", "")
                        result = await loop.run_in_executor(None, web_search, details, tavily_key)
                except Exception as ex:
                    logger.error(f"Error executing tool {action_type}: {ex}")
                    result = {"success": False, "stderr": str(ex)}
                
                result_for_client = redact_sensitive_result(result)

                # Record result in history step without storing credentials/secrets.
                current_step["result"] = result_for_client
                await send_history_update()
                
                await websocket.send_json({
                    "type": "tool_executed",
                    "action_type": action_type,
                    "result": result_for_client
                })
                
                agent.add_tool_result(result)
                
            else:
                current_task["status"] = "failed"
                current_task["error_message"] = f"Reached maximum allowed step iterations ({max_iterations} steps) to prevent execution loops."
                await send_history_update()
                await websocket.send_json({
                    "type": "error",
                    "message": f"Reached maximum allowed step iterations ({max_iterations} steps) to prevent execution loops."
                })
        except asyncio.CancelledError:
            logger.info("Agent task was cancelled by user request or disconnect.")
            current_task["status"] = "failed"
            current_task["error_message"] = "Task was cancelled by user request or disconnect."
            await send_history_update()
            try:
                await websocket.send_json({"type": "status", "message": "Task cancelled."})
            except Exception:
                pass
        except Exception as e:
            logger.error(f"Error in running agent task: {e}")
            current_task["status"] = "failed"
            current_task["error_message"] = str(e)
            await send_history_update()
            try:
                await websocket.send_json({"type": "error", "message": f"Agent error: {str(e)}"})
            except Exception:
                pass
        finally:
            if state.get("auto_delete", True):
                try:
                    logger.info("Auto-delete is ON. Cleaning up agent_workspace...")
                    for filename in os.listdir(agent_workspace_dir):
                        file_path = os.path.join(agent_workspace_dir, filename)
                        if os.path.isfile(file_path) or os.path.islink(file_path):
                            os.unlink(file_path)
                        elif os.path.isdir(file_path):
                            shutil.rmtree(file_path)
                    await websocket.send_json({"type": "status", "message": "Agent workspace cleaned up (Auto-delete ON)."})
                except Exception as cleanup_error:
                    logger.error(f"Failed to clean up agent workspace: {cleanup_error}")

    try:
        while True:
            # Listen for user commands or toggle state configurations in real-time
            data = await websocket.receive_text()
            message = json.loads(data)
            logger.info("Received WebSocket event: %s", safe_ws_message_for_log(message, state.get("current_question_sensitive", False)))
            
            msg_type = message.get("type")
            
            if msg_type == "toggle_safety":
                state["safety_first"] = message.get("safety_first", True)
                logger.info(f"Safety First setting dynamically toggled to: {state['safety_first']}")
                await websocket.send_json({"type": "status", "message": f"Safety Mode updated: {'ON' if state['safety_first'] else 'OFF'}"})
                
            elif msg_type == "toggle_auto_delete":
                state["auto_delete"] = message.get("auto_delete", True)
                logger.info(f"Auto Delete setting dynamically toggled to: {state['auto_delete']}")
                await websocket.send_json({"type": "status", "message": f"Auto Delete Mode updated: {'ON' if state['auto_delete'] else 'OFF'}"})

            elif msg_type == "update_settings":
                model_name = message.get("model_name")
                if model_name:
                    state["model_name"] = model_name
                api_keys = message.get("api_keys")
                if isinstance(api_keys, dict):
                    state["api_keys"] = api_keys
                if "auto_delete" in message:
                    state["auto_delete"] = bool(message.get("auto_delete"))
                await websocket.send_json({
                    "type": "status",
                    "message": f"Settings updated. Model: {state['model_name']}"
                })
                
            elif msg_type == "safety_approval_response":
                approved = message.get("approved", False)
                future = state["current_approval_future"]
                if future and not future.done():
                    future.set_result(approved)
                else:
                    logger.warning("Received approval response but no approval future was active.")
                    
            elif msg_type == "user_question_response":
                response_val = message.get("response", "")
                future = state["current_question_future"]
                if future and not future.done():
                    future.set_result(response_val)
                else:
                    logger.warning("Received user question response but no question future was active.")
                    
            elif msg_type == "start_task":
                # If there's an existing task running, cancel it
                if state["running_task"] and not state["running_task"].done():
                    logger.info("Cancelling current running task to start a new one.")
                    state["running_task"].cancel()
                    # Await cancellation to let it clean up
                    try:
                        await state["running_task"]
                    except asyncio.CancelledError:
                        pass
                
                state["safety_first"] = message.get("safety_first", True)
                state["auto_delete"] = message.get("auto_delete", state["auto_delete"])
                state["model_name"] = message.get("model_name") or state["model_name"]
                api_keys = message.get("api_keys")
                if isinstance(api_keys, dict):
                    state["api_keys"] = api_keys
                task_content = message.get("task", "")
                
                # Start new task as a background asyncio task
                state["running_task"] = asyncio.create_task(run_agent_task(task_content))

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected.")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        # Cancel any running task on websocket disconnect
        if state["running_task"] and not state["running_task"].done():
            state["running_task"].cancel()

# Mount static files folders for native GUI assets and runtime screenshots.
app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
app.mount("/screenshots", StaticFiles(directory=screenshots_dir), name="screenshots")

if __name__ == "__main__":
    import uvicorn
    # Start API/WebSocket server locally on port 8000
    uvicorn.run(app, host="127.0.0.1", port=8000)
