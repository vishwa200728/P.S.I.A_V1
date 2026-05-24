"""
P.S.I.A. - Personal Super Intelligent Agent
Native desktop command center built with CustomTkinter.

The desktop UI talks to the local P.S.I.A. API/WebSocket backend:
task dispatch, live telemetry, screen capture, task history, safety approval,
and interactive agent questions.
"""
import asyncio
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import customtkinter as ctk
except ImportError:
    print("Error: 'customtkinter' is required. Install: pip install customtkinter")
    sys.exit(1)

try:
    import websockets
except ImportError:
    print("Error: 'websockets' is required. Install: pip install websockets")
    sys.exit(1)

try:
    from PIL import Image, ImageTk
except ImportError:
    print("Warning: 'Pillow' is required for logo/icons and screenshots.")
    Image = None
    ImageTk = None


logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("psia_gui")

BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"
WORKSPACE_DIR = BASE_DIR / "agent_workspace"
SETTINGS_PATH = BASE_DIR / "psia_settings.json"
WS_URL = "ws://127.0.0.1:8000/ws"

# User swatch theme.
C_BLACK = "#050505"
C_UMBRA = "#1F1F1F"
C_JET = "#343537"
C_SQUANT = "#656567"
C_BLUE = "#0D51FB"
C_NIGHT = "#103693"

C_BG = "#17191D"
C_SURFACE = "#26282D"
C_SURFACE_2 = "#2E3036"
C_SURFACE_3 = "#3A3D45"
C_CODE = "#202329"
C_BORDER = "#4A4D55"
C_BORDER_LIFT = "#777A84"
C_TEXT = "#F4F8FF"
C_TEXT_DIM = "#A8B0C0"
C_TEXT_MUTED = "#828B9A"
C_SUCCESS = "#34D399"
C_DANGER = "#FB7185"
C_WARNING = "#FBBF24"
C_SHADOW = "transparent"

THEME_OPTIONS = ["Dark Theme", "White Theme", "Auto Detect"]
THEME_PALETTES = {
    "dark": {
        "C_BG": "#202328",
        "C_SURFACE": "#2B2E34",
        "C_SURFACE_2": "#32353D",
        "C_SURFACE_3": "#414652",
        "C_CODE": "#282C33",
        "C_BORDER": "#5A6070",
        "C_BORDER_LIFT": "#858B9A",
        "C_TEXT": "#F4F8FF",
        "C_TEXT_DIM": "#C5CCDA",
        "C_TEXT_MUTED": "#9AA4B6",
        "C_SHADOW": "transparent",
    },
    "light": {
        "C_BG": "#E7EAF0",
        "C_SURFACE": "#F5F7FA",
        "C_SURFACE_2": "#FFFFFF",
        "C_SURFACE_3": "#DFE5EE",
        "C_CODE": "#EEF2F7",
        "C_BORDER": "#B8C1CF",
        "C_BORDER_LIFT": "#7C8797",
        "C_TEXT": "#17191D",
        "C_TEXT_DIM": "#343537",
        "C_TEXT_MUTED": "#656567",
        "C_SHADOW": "transparent",
    },
}

FONT_UI = "Inter"
FONT_MONO = "Consolas"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def system_prefers_light_theme():
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return bool(value)
    except Exception:
        return False


def apply_theme_palette(theme_mode):
    global C_BG, C_SURFACE, C_SURFACE_2, C_SURFACE_3, C_CODE
    global C_BORDER, C_BORDER_LIFT, C_TEXT, C_TEXT_DIM, C_TEXT_MUTED, C_SHADOW

    mode = theme_mode if theme_mode in THEME_OPTIONS else DEFAULT_SETTINGS["theme_mode"]
    resolved = "light" if mode == "White Theme" else "dark"
    if mode == "Auto Detect":
        resolved = "light" if system_prefers_light_theme() else "dark"

    for name, value in THEME_PALETTES[resolved].items():
        globals()[name] = value
    ctk.set_appearance_mode("Light" if resolved == "light" else "Dark")
    return resolved


def load_icon(name, size=(24, 24)):
    """Load a transparent PNG asset as a CTkImage."""
    if Image is None:
        return None
    path = ASSETS_DIR / name
    if not path.exists():
        return None
    try:
        img = Image.open(path).convert("RGBA")
        return ctk.CTkImage(light_image=img, dark_image=img, size=size)
    except Exception as exc:
        logger.warning("Could not load icon %s: %s", name, exc)
        return None


def truncate(value, limit=70):
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def safe_status_color(status):
    return {
        "completed": C_SUCCESS,
        "failed": C_DANGER,
        "in_progress": C_BLUE,
    }.get(status, C_TEXT_DIM)


DEFAULT_SETTINGS = {
    "model_name": "glm-4.7:cloud",
    "theme_mode": "Dark Theme",
    "safety_first": True,
    "auto_delete": True,
    "api_keys": {
        "tavily": "",
        "openai": "",
        "custom_bearer": "",
    },
    "custom_api_url": "https://api.openai.com/v1/models",
    "api_test_target": "Backend Health",
}


def merge_settings(data):
    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    if isinstance(data, dict):
        for key, value in data.items():
            if key == "api_keys" and isinstance(value, dict):
                merged["api_keys"].update(value)
            else:
                merged[key] = value
    return merged


class PSIADesktopGUI(ctk.CTk):
    _PLACEHOLDER = "Type a task instruction..."

    def __init__(self):
        super().__init__()

        self.title("P.S.I.A. - Personal Super Intelligent Agent | Made by Vishwa")
        self.geometry("1240x720")
        self.minsize(980, 620)
        self.settings = self._load_settings()
        apply_theme_palette(self.settings.get("theme_mode", DEFAULT_SETTINGS["theme_mode"]))
        self.configure(fg_color=C_BG)

        try:
            self.attributes("-alpha", 0.985)
        except Exception:
            pass

        self.ws = None
        self.loop = None
        self.ws_connected = False
        self.ui_queue = queue.Queue()
        self._closing = False
        self.theme_mode_var = ctk.StringVar(value=self.settings.get("theme_mode", DEFAULT_SETTINGS["theme_mode"]))
        self.safety_var = ctk.BooleanVar(value=bool(self.settings.get("safety_first", True)))
        self.auto_delete_var = ctk.BooleanVar(value=bool(self.settings.get("auto_delete", True)))
        self.model_var = ctk.StringVar(value=self.settings.get("model_name", DEFAULT_SETTINGS["model_name"]))
        self.api_test_target_var = ctk.StringVar(value=self.settings.get("api_test_target", "Backend Health"))
        self.custom_api_url_var = ctk.StringVar(value=self.settings.get("custom_api_url", DEFAULT_SETTINGS["custom_api_url"]))
        self.ollama_models = []
        self.settings_window = None
        self.settings_api_output = None
        self.tasks_history = []
        self.selected_task_id = None
        self.active_agent_card = None
        self.active_console_card = None
        self.chat_row = 0
        self.console_row = 0
        self.history_modal = None
        self.history_modal_body = None

        self.icons = {
            "logo": load_icon("logo.png", (58, 58)),
            "chat": load_icon("icon_chat.png", (26, 26)),
            "telemetry": load_icon("icon_telemetry.png", (26, 26)),
            "terminal": load_icon("icon_terminal.png", (24, 24)),
            "vision": load_icon("icon_vision.png", (24, 24)),
            "history": load_icon("icon_history.png", (24, 24)),
            "send": load_icon("icon_send.png", (22, 22)),
            "shield": load_icon("icon_shield.png", (24, 24)),
            "cleanup": load_icon("icon_cleanup.png", (24, 24)),
            "theme": load_icon("icon_theme.png", (24, 24)),
            "settings": load_icon("icon_settings.png", (28, 28)),
            "status": load_icon("icon_status.png", (22, 22)),
            "question": load_icon("icon_question.png", (38, 38)),
            "warning": load_icon("icon_warning.png", (38, 38)),
            "approve": load_icon("icon_approve.png", (22, 22)),
            "deny": load_icon("icon_deny.png", (22, 22)),
            "agent": load_icon("icon_agent.png", (24, 24)),
        }

        self._set_window_icon()
        self._build_ui()
        self._append_system_welcome()
        self.after(50, self._drain_ui_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.start_ws_thread()

    # ---------------------------------------------------------------------
    # UI construction
    # ---------------------------------------------------------------------
    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_main()

    def _build_header(self):
        shell = self._elevated_shell(self, row=0, column=0, sticky="ew", padx=18, pady=(16, 0), radius=26)
        header = ctk.CTkFrame(shell, fg_color=C_SURFACE_2, corner_radius=24, border_width=1, border_color=C_BORDER_LIFT)
        header.pack(fill="x", expand=True)
        header.grid_columnconfigure(1, weight=1)

        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="w", padx=22, pady=14)
        brand.grid_columnconfigure(1, weight=1)

        if self.icons["logo"]:
            ctk.CTkLabel(brand, image=self.icons["logo"], text="").grid(row=0, column=0, rowspan=3, padx=(0, 14))

        ctk.CTkLabel(
            brand,
            text="P.S.I.A.",
            font=(FONT_UI, 30, "bold"),
            text_color=C_TEXT,
        ).grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            brand,
            text="Personal Super Intelligent Agent",
            font=(FONT_UI, 13, "bold"),
            text_color=C_BLUE,
        ).grid(row=1, column=1, sticky="w", pady=(0, 1))
        ctk.CTkLabel(
            brand,
            text="Made by Vishwa",
            font=(FONT_UI, 11, "bold"),
            text_color=C_TEXT_MUTED,
        ).grid(row=2, column=1, sticky="w")

        controls = ctk.CTkFrame(header, fg_color="transparent")
        controls.grid(row=0, column=1, sticky="e", padx=20, pady=14)

        self.status_pill = self._header_pill(controls, "Disconnected", self.icons["status"], C_DANGER)
        self.status_pill.pack(side="left", padx=(0, 14))

        self._toggle_pill(
            controls,
            "Safety First Mode",
            self.safety_var,
            self._on_safety_toggle,
            self.icons["shield"],
            C_SUCCESS,
        ).pack(side="left", padx=(0, 10))

        self.settings_btn = ctk.CTkButton(
            controls,
            text="",
            image=self.icons["settings"],
            width=52,
            height=46,
            fg_color=C_SURFACE_3,
            hover_color=C_SURFACE_3,
            border_width=1,
            border_color=C_BORDER_LIFT,
            corner_radius=18,
            command=self._open_settings_window,
        )
        self.settings_btn.pack(side="left", padx=(8, 0))

    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=1, column=0, sticky="nsew", padx=18, pady=18)
        main.grid_columnconfigure(0, weight=3)
        main.grid_columnconfigure(1, weight=4)
        main.grid_rowconfigure(0, weight=1)

        self._build_chat_panel(main)
        self._build_telemetry_panel(main)

    def _build_chat_panel(self, parent):
        shell = self._elevated_shell(parent, row=0, column=0, sticky="nsew", padx=(0, 10), pady=0, radius=28)
        panel = ctk.CTkFrame(shell, fg_color=C_SURFACE_2, corner_radius=26, border_width=1, border_color=C_BORDER_LIFT)
        panel.pack(fill="both", expand=True)
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(1, weight=1)

        self._panel_header(
            panel,
            title="Chat Control",
            subtitle="Instruct the agent",
            icon=self.icons["chat"],
            row=0,
        )

        self.chat_scroll = ctk.CTkScrollableFrame(panel, fg_color=C_CODE, corner_radius=18, border_width=1, border_color=C_BORDER)
        self.chat_scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=(10, 10))
        self.chat_scroll.grid_columnconfigure(0, weight=1)

        input_shell = ctk.CTkFrame(panel, fg_color=C_SURFACE, corner_radius=20, border_width=1, border_color=C_BORDER)
        input_shell.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))
        input_shell.grid_columnconfigure(0, weight=1)

        self.task_entry = ctk.CTkTextbox(
            input_shell,
            height=58,
            fg_color=C_SURFACE_3,
            text_color=C_TEXT_DIM,
            border_color=C_BORDER_LIFT,
            border_width=1,
            corner_radius=16,
            font=(FONT_UI, 14),
            wrap="word",
        )
        self.task_entry.grid(row=1, column=0, sticky="ew", padx=(16, 10), pady=15)
        self.task_entry.insert("0.0", self._PLACEHOLDER)
        self.task_entry.bind("<FocusIn>", self._on_input_focus_in)
        self.task_entry.bind("<FocusOut>", self._on_input_focus_out)
        self.task_entry.bind("<KeyRelease>", self._on_input_change)
        self.task_entry.bind("<Return>", self._on_enter_pressed)

        self.send_btn = ctk.CTkButton(
            input_shell,
            text="Execute Task",
            image=self.icons["send"],
            compound="left",
            height=50,
            width=150,
            fg_color=C_BLUE,
            hover_color=C_NIGHT,
            text_color="#FFFFFF",
            corner_radius=16,
            font=(FONT_UI, 14, "bold"),
            command=self._send_task,
            state="disabled",
        )
        self.send_btn.grid(row=1, column=1, padx=(0, 16), pady=15)

    def _build_telemetry_panel(self, parent):
        shell = self._elevated_shell(parent, row=0, column=1, sticky="nsew", padx=(10, 0), pady=0, radius=28)
        panel = ctk.CTkFrame(shell, fg_color=C_SURFACE_2, corner_radius=26, border_width=1, border_color=C_BORDER_LIFT)
        panel.pack(fill="both", expand=True)
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(2, weight=1)

        self._panel_header(
            panel,
            title="Agent Telemetry",
            subtitle="Live automation logs",
            icon=self.icons["telemetry"],
            row=0,
        )

        tabs = ctk.CTkFrame(panel, fg_color=C_SURFACE, corner_radius=18, border_width=1, border_color=C_BORDER)
        tabs.grid(row=1, column=0, sticky="ew", padx=12, pady=(10, 10))
        tabs.grid_columnconfigure((0, 1, 2), weight=1)

        self.tab_buttons = []
        self.tab_frames = []

        tab_defs = [
            ("Terminal Logs", self.icons["terminal"]),
            ("Screen Capture", self.icons["vision"]),
            ("Task History", self.icons["history"]),
        ]
        for index, (label, icon) in enumerate(tab_defs):
            btn = ctk.CTkButton(
                tabs,
                text=label,
                image=icon,
                compound="left",
                height=48,
                fg_color="transparent",
                hover_color=C_SURFACE_3,
                text_color=C_TEXT_DIM,
                corner_radius=14,
                font=(FONT_UI, 13, "bold"),
                command=lambda idx=index: self._switch_tab(idx),
            )
            btn.grid(row=0, column=index, sticky="nsew")
            self.tab_buttons.append(btn)

        content = ctk.CTkFrame(panel, fg_color="transparent", corner_radius=0)
        content.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        content.grid_columnconfigure(0, weight=1)
        content.grid_rowconfigure(0, weight=1)

        self._build_logs_tab(content)
        self._build_vision_tab(content)
        self._build_history_tab(content)
        self._switch_tab(0)

    def _build_logs_tab(self, parent):
        tab = ctk.CTkFrame(parent, fg_color=C_CODE, corner_radius=18, border_width=1, border_color=C_BORDER)
        tab.grid(row=0, column=0, sticky="nsew")
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)

        self.console_scroll = ctk.CTkScrollableFrame(tab, fg_color=C_CODE, corner_radius=18)
        self.console_scroll.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.console_scroll.grid_columnconfigure(0, weight=1)
        self.tab_frames.append(tab)

    def _build_vision_tab(self, parent):
        tab = ctk.CTkFrame(parent, fg_color=C_CODE, corner_radius=18, border_width=1, border_color=C_BORDER)
        tab.grid(row=0, column=0, sticky="nsew")
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)

        self.vision_stage = ctk.CTkFrame(tab, fg_color=C_SURFACE, corner_radius=20, border_width=1, border_color=C_BORDER)
        self.vision_stage.grid(row=0, column=0, sticky="nsew", padx=18, pady=18)
        self.vision_stage.grid_columnconfigure(0, weight=1)
        self.vision_stage.grid_rowconfigure(0, weight=1)

        placeholder = ctk.CTkFrame(self.vision_stage, fg_color="transparent")
        placeholder.grid(row=0, column=0)
        ctk.CTkLabel(placeholder, image=self.icons["vision"], text="").pack(pady=(0, 8))
        self.vision_label = ctk.CTkLabel(
            placeholder,
            text="No screenshot taken yet",
            text_color=C_TEXT_DIM,
            font=(FONT_UI, 14, "bold"),
        )
        self.vision_label.pack()
        self.tab_frames.append(tab)

    def _build_history_tab(self, parent):
        tab = ctk.CTkFrame(parent, fg_color=C_CODE, corner_radius=18, border_width=1, border_color=C_BORDER)
        tab.grid(row=0, column=0, sticky="nsew")
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)

        self.history_scroll = ctk.CTkScrollableFrame(tab, fg_color=C_CODE, corner_radius=18)
        self.history_scroll.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.history_scroll.grid_columnconfigure(0, weight=1)
        self.tab_frames.append(tab)

    def _build_api_tab(self, parent):
        tab = ctk.CTkFrame(parent, fg_color=C_CODE, corner_radius=0)
        tab.grid(row=0, column=0, sticky="nsew")
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        toolbar = ctk.CTkFrame(tab, fg_color=C_SURFACE, corner_radius=14, border_width=1, border_color=C_BORDER)
        toolbar.grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 10))
        toolbar.grid_columnconfigure(0, weight=1)

        title = ctk.CTkFrame(toolbar, fg_color="transparent")
        title.grid(row=0, column=0, sticky="w", padx=14, pady=12)
        ctk.CTkLabel(title, image=self.icons["status"], text="").pack(side="left", padx=(0, 8))
        ctk.CTkLabel(title, text="Local API Self-Test", text_color=C_TEXT, font=(FONT_UI, 14, "bold")).pack(side="left")

        self.api_test_btn = ctk.CTkButton(
            toolbar,
            text="Run API Test",
            image=self.icons["theme"],
            compound="left",
            fg_color=C_BLUE,
            hover_color=C_NIGHT,
            text_color="#FFFFFF",
            width=136,
            height=38,
            corner_radius=10,
            font=(FONT_UI, 12, "bold"),
            command=self._run_api_self_test,
        )
        self.api_test_btn.grid(row=0, column=1, sticky="e", padx=14, pady=12)

        self.api_status_box = ctk.CTkTextbox(
            tab,
            fg_color=C_SURFACE,
            text_color=C_TEXT,
            border_width=1,
            border_color=C_BORDER,
            corner_radius=12,
            font=(FONT_MONO, 12),
            wrap="word",
        )
        self.api_status_box.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 18))
        self._set_api_status_text(
            "P.S.I.A. API endpoints:\n"
            "  GET /health\n"
            "  GET /\n"
            "  GET /assets/logo.png\n"
            "  WS  /ws\n\n"
            "Click Run API Test to verify the local backend."
        )
        self.tab_frames.append(tab)

    # ------------------------------------------------------------------
    # Small UI factories
    # ------------------------------------------------------------------
    def _elevated_shell(self, parent, row, column, sticky, padx, pady, radius=18):
        shell = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=radius)
        shell.grid(row=row, column=column, sticky=sticky, padx=padx, pady=pady)
        return shell

    def _panel_header(self, parent, title, subtitle, icon, row):
        header = ctk.CTkFrame(parent, fg_color=C_SURFACE, corner_radius=20, height=68, border_width=1, border_color=C_BORDER)
        header.grid(row=row, column=0, sticky="ew", padx=12, pady=(12, 0))
        header.grid_propagate(False)
        header.grid_columnconfigure(1, weight=1)

        if icon:
            ctk.CTkLabel(header, image=icon, text="").grid(row=0, column=0, rowspan=2, padx=(18, 10), pady=14)
        ctk.CTkLabel(header, text=title, font=(FONT_UI, 17, "bold"), text_color=C_TEXT).grid(row=0, column=1, sticky="w", pady=(12, 0))
        ctk.CTkLabel(header, text=subtitle.upper(), font=(FONT_UI, 10, "bold"), text_color=C_TEXT_MUTED).grid(row=1, column=1, sticky="w", pady=(0, 12))

    def _header_pill(self, parent, label, icon, color):
        pill = ctk.CTkFrame(parent, fg_color=C_SURFACE_3, corner_radius=18, border_width=1, border_color=C_BORDER)
        if icon:
            ctk.CTkLabel(pill, image=icon, text="").pack(side="left", padx=(10, 4), pady=7)
        self.status_dot = ctk.CTkFrame(pill, fg_color=color, width=10, height=10, corner_radius=5)
        self.status_dot.pack(side="left", padx=(5, 6))
        self.status_dot.pack_propagate(False)
        self.status_label = ctk.CTkLabel(pill, text=label, text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold"))
        self.status_label.pack(side="left", padx=(0, 12))
        return pill

    def _info_pill(self, parent, label, icon, color):
        pill = ctk.CTkFrame(parent, fg_color=C_SURFACE_3, corner_radius=18, border_width=1, border_color=C_BORDER)
        if icon:
            ctk.CTkLabel(pill, image=icon, text="").pack(side="left", padx=(10, 4), pady=7)
        ctk.CTkLabel(pill, text=label, text_color=color, font=(FONT_UI, 12, "bold")).pack(side="left", padx=(4, 12), pady=7)
        return pill

    def _toggle_pill(self, parent, label, variable, command, icon, color):
        pill = ctk.CTkFrame(parent, fg_color=C_SURFACE_3, corner_radius=18, border_width=1, border_color=C_BORDER)
        if icon:
            ctk.CTkLabel(pill, image=icon, text="").pack(side="left", padx=(10, 4), pady=7)
        ctk.CTkLabel(pill, text=label, text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).pack(side="left", padx=(4, 8))
        switch = ctk.CTkSwitch(
            pill,
            text="",
            variable=variable,
            command=command,
            progress_color=color,
            button_color=C_TEXT,
            button_hover_color=C_TEXT,
            width=42,
        )
        switch.pack(side="left", padx=(0, 8), pady=7)
        return pill

    def _set_window_icon(self):
        if Image is None:
            return
        try:
            logo = Image.open(ASSETS_DIR / "logo.png").convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            self._tk_logo = ImageTk.PhotoImage(logo)
            self.iconphoto(True, self._tk_logo)
        except Exception as exc:
            logger.debug("Window icon was not set: %s", exc)

    # ------------------------------------------------------------------
    # Input and top controls
    # ------------------------------------------------------------------
    def _on_safety_toggle(self):
        self._ws_send({"type": "toggle_safety", "safety_first": self.safety_var.get()})
        self.settings["safety_first"] = bool(self.safety_var.get())
        self._save_settings()
        state = "ENABLED" if self.safety_var.get() else "DISABLED"
        self._log_console_line(f"[SYSTEM] Safety First Mode toggled to: {state}", "system")

    def _on_auto_delete_toggle(self):
        self._ws_send({"type": "toggle_auto_delete", "auto_delete": self.auto_delete_var.get()})
        self.settings["auto_delete"] = bool(self.auto_delete_var.get())
        self._save_settings()
        state = "ENABLED" if self.auto_delete_var.get() else "DISABLED"
        self._log_console_line(f"[SYSTEM] Auto Delete Files toggled to: {state}", "system")

    def _on_input_focus_in(self, _event=None):
        if self.task_entry.get("0.0", "end-1c") == self._PLACEHOLDER:
            self.task_entry.delete("0.0", "end")
            self.task_entry.configure(text_color=C_TEXT)

    def _on_input_focus_out(self, _event=None):
        if not self.task_entry.get("0.0", "end-1c").strip():
            self.task_entry.delete("0.0", "end")
            self.task_entry.insert("0.0", self._PLACEHOLDER)
            self.task_entry.configure(text_color=C_TEXT_DIM, height=58)

    def _on_input_change(self, _event=None):
        try:
            display_lines = self.task_entry._textbox.count("1.0", "end", "displaylines")
            lines = display_lines[0] if display_lines else 1
        except Exception:
            lines = self.task_entry.get("0.0", "end-1c").count("\n") + 1
        self.task_entry.configure(height=min(156, max(58, lines * 24 + 22)))

    def _on_enter_pressed(self, event):
        if event.state & 0x0001:
            return None
        self._send_task()
        return "break"

    def _send_task(self):
        task = self.task_entry.get("0.0", "end-1c").strip()
        if not task or task == self._PLACEHOLDER:
            return
        if not self.ws_connected:
            self._log_console_line("[ERROR] WebSocket is not connected yet. Start the backend with python main.py.", "error")
            return

        self.task_entry.delete("0.0", "end")
        self.task_entry.configure(height=58)
        self._clear_chat()
        self._clear_console()
        self._append_chat_message(task, "user")
        self.active_agent_card = None
        self.active_console_card = None

        self._push_runtime_settings()
        self._ws_send({
            "type": "start_task",
            "task": task,
            "safety_first": self.safety_var.get(),
            "auto_delete": self.auto_delete_var.get(),
            "model_name": self.model_var.get().strip() or DEFAULT_SETTINGS["model_name"],
            "api_keys": self._api_keys_payload(),
        })
        self._log_console_line(f'[SYSTEM] Dispatched task instruction: "{task}"', "system")

    # ------------------------------------------------------------------
    # Chat rendering
    # ------------------------------------------------------------------
    def _append_system_welcome(self):
        self._append_chat_message(
            "Welcome to P.S.I.A. Control Center, made by Vishwa. Enter a task below to start OS automation.",
            "system",
        )
        self._log_console_line("[SYSTEM] Waiting for WebSocket connection...", "system")
        self._render_history()

    def _clear_chat(self):
        for widget in self.chat_scroll.winfo_children():
            widget.destroy()
        self.chat_row = 0

    def _append_chat_message(self, text, kind="system"):
        row = ctk.CTkFrame(self.chat_scroll, fg_color="transparent")
        row.grid(row=self.chat_row, column=0, sticky="ew", padx=16, pady=(10, 0))
        row.grid_columnconfigure(0, weight=1)
        row.grid_columnconfigure(1, weight=1)
        self.chat_row += 1

        if kind == "user":
            bubble_color, border_color, text_color, column, sticky = C_NIGHT, C_BLUE, "#FFFFFF", 1, "e"
            title = "You"
        elif kind == "error":
            bubble_color, border_color, text_color, column, sticky = C_SURFACE, C_DANGER, C_DANGER, 0, "w"
            title = "Error"
        elif kind == "success":
            bubble_color, border_color, text_color, column, sticky = C_SURFACE, C_SUCCESS, C_SUCCESS, 0, "w"
            title = "System"
        else:
            bubble_color, border_color, text_color, column, sticky = C_SURFACE, C_BORDER, C_TEXT_DIM, 0, "w"
            title = "System"

        bubble = ctk.CTkFrame(row, fg_color=bubble_color, border_width=1, border_color=border_color, corner_radius=12)
        bubble.grid(row=0, column=column, sticky=sticky, padx=(0, 0), pady=0)
        ctk.CTkLabel(bubble, text=title.upper(), text_color=C_TEXT_MUTED, font=(FONT_UI, 10, "bold")).pack(anchor="w", padx=14, pady=(10, 0))
        ctk.CTkLabel(
            bubble,
            text=text,
            text_color=text_color,
            font=(FONT_UI, 13),
            wraplength=520,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(3, 12))
        self._scroll_frame_to_bottom(self.chat_scroll)

    def _append_agent_thought(self, thought):
        row = ctk.CTkFrame(self.chat_scroll, fg_color="transparent")
        row.grid(row=self.chat_row, column=0, sticky="ew", padx=16, pady=(10, 0))
        row.grid_columnconfigure(0, weight=1)
        row.grid_columnconfigure(1, weight=1)
        self.chat_row += 1

        bubble = ctk.CTkFrame(row, fg_color=C_SURFACE, border_width=1, border_color=C_BLUE, corner_radius=16)
        bubble.grid(row=0, column=0, sticky="w")
        header = ctk.CTkFrame(bubble, fg_color="transparent")
        header.pack(fill="x", padx=14, pady=(10, 3))
        if self.icons["agent"]:
            ctk.CTkLabel(header, image=self.icons["agent"], text="").pack(side="left", padx=(0, 6))
        ctk.CTkLabel(header, text="AGENT THOUGHT", text_color=C_BLUE, font=(FONT_UI, 10, "bold")).pack(side="left")
        ctk.CTkLabel(
            bubble,
            text=thought,
            text_color=C_TEXT,
            font=(FONT_UI, 13),
            wraplength=560,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 12))

        self.active_agent_card = bubble
        self._scroll_frame_to_bottom(self.chat_scroll)

    def _append_agent_action(self, action_type, details):
        if self.active_agent_card is None:
            self._append_agent_thought("Preparing the next automation step.")
        block = ctk.CTkFrame(self.active_agent_card, fg_color=C_CODE, border_width=1, border_color=C_BORDER, corner_radius=12)
        block.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkLabel(
            block,
            text=f"PROPOSED ACTION: {action_type}",
            text_color=C_BLUE,
            font=(FONT_MONO, 11, "bold"),
        ).pack(anchor="w", padx=10, pady=(8, 2))
        ctk.CTkLabel(
            block,
            text=details or "",
            text_color=C_TEXT_DIM,
            font=(FONT_MONO, 11),
            wraplength=530,
            justify="left",
        ).pack(anchor="w", padx=10, pady=(0, 10))
        self._scroll_frame_to_bottom(self.chat_scroll)

    # ------------------------------------------------------------------
    # Console rendering
    # ------------------------------------------------------------------
    def _clear_console(self):
        for widget in self.console_scroll.winfo_children():
            widget.destroy()
        self.console_row = 0

    def _log_console_line(self, text, kind="system"):
        color = {
            "system": C_TEXT_DIM,
            "cmd": C_BLUE,
            "success": C_SUCCESS,
            "error": C_DANGER,
            "risk": C_WARNING,
        }.get(kind, C_TEXT_DIM)

        frame = ctk.CTkFrame(self.console_scroll, fg_color=C_SURFACE, border_width=1, border_color=C_BORDER, corner_radius=14)
        frame.grid(row=self.console_row, column=0, sticky="ew", padx=14, pady=(10, 0))
        self.console_row += 1
        ctk.CTkLabel(
            frame,
            text=text,
            text_color=color,
            font=(FONT_MONO, 12),
            wraplength=700,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=12, pady=10)
        self._scroll_frame_to_bottom(self.console_scroll)

    def _create_console_action_card(self, action_type, details):
        short = truncate(details, 58)
        card = ctk.CTkFrame(self.console_scroll, fg_color=C_SURFACE, border_width=1, border_color=C_BORDER, corner_radius=14)
        card.grid(row=self.console_row, column=0, sticky="ew", padx=14, pady=(10, 0))
        card.grid_columnconfigure(0, weight=1)
        self.console_row += 1

        info = {"open": False, "status": "planned"}

        def toggle():
            info["open"] = not info["open"]
            if info["open"]:
                details_frame.grid()
                summary.configure(text=f"[-] [PLAN] Proposed: {action_type} - {short}")
            else:
                details_frame.grid_remove()
                summary.configure(text=f"[+] [PLAN] Proposed: {action_type} - {short}")

        summary = ctk.CTkButton(
            card,
            text=f"[+] [PLAN] Proposed: {action_type} - {short}",
            image=self.icons["terminal"],
            compound="left",
            fg_color="transparent",
            hover_color=C_SURFACE_3,
            text_color=C_TEXT,
            anchor="w",
            corner_radius=8,
            height=42,
            font=(FONT_MONO, 12, "bold"),
            command=toggle,
        )
        summary.grid(row=0, column=0, sticky="ew", padx=4, pady=4)

        details_frame = ctk.CTkFrame(card, fg_color=C_CODE, corner_radius=12, border_width=1, border_color=C_BORDER)
        details_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
        details_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(details_frame, text="Action Type", text_color=C_TEXT_MUTED, font=(FONT_UI, 10, "bold")).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 2))
        ctk.CTkLabel(details_frame, text=action_type, text_color=C_BLUE, font=(FONT_MONO, 12, "bold")).grid(row=1, column=0, sticky="w", padx=12)
        ctk.CTkLabel(details_frame, text="Command Details", text_color=C_TEXT_MUTED, font=(FONT_UI, 10, "bold")).grid(row=2, column=0, sticky="w", padx=12, pady=(10, 2))
        self._readonly_textbox(details_frame, details or json.dumps({}), row=3, height=84, color=C_BLUE)
        details_frame.grid_remove()

        self.active_console_card = {
            "card": card,
            "summary": summary,
            "details": details_frame,
            "info": info,
            "action": action_type,
            "short": short,
            "next_row": 4,
        }
        self._scroll_frame_to_bottom(self.console_scroll)

    def _finish_console_action_card(self, action_type, result):
        success = bool(result.get("success"))
        output = self._format_result(result)
        card = self.active_console_card
        if card is None:
            status = "Success" if success else "Failed"
            self._log_console_line(f"[RESULT] {action_type} - {status}\n{output}", "success" if success else "error")
            return

        border = C_SUCCESS if success else C_DANGER
        status = "Success" if success else "Failed"
        card["card"].configure(border_color=border)
        card["summary"].configure(
            text=f"[+] [RESULT] {action_type} - {status}: {card['short']}",
            text_color=border,
        )
        row = card["next_row"]
        ctk.CTkLabel(
            card["details"],
            text=f"Execution Result: {status}",
            text_color=border,
            font=(FONT_UI, 10, "bold"),
        ).grid(row=row, column=0, sticky="w", padx=12, pady=(12, 2))
        self._readonly_textbox(card["details"], output or "No terminal output returned.", row=row + 1, height=110, color=C_TEXT)
        self.active_console_card = None

    def _readonly_textbox(self, parent, text, row, height=80, color=C_TEXT):
        box = ctk.CTkTextbox(
            parent,
            fg_color=C_CODE,
            text_color=color,
            border_width=1,
            border_color=C_BORDER,
            corner_radius=7,
            font=(FONT_MONO, 11),
            height=height,
            wrap="word",
        )
        box.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 10))
        box.insert("0.0", str(text))
        box.configure(state="disabled")
        return box

    # ------------------------------------------------------------------
    # Tabs, history, screenshots
    # ------------------------------------------------------------------
    def _switch_tab(self, idx):
        for index, (button, frame) in enumerate(zip(self.tab_buttons, self.tab_frames)):
            if index == idx:
                button.configure(fg_color=C_BLUE, text_color="#FFFFFF")
                frame.tkraise()
            else:
                button.configure(fg_color="transparent", text_color=C_TEXT_DIM)

    def _update_screenshot(self, url):
        if Image is None:
            return
        try:
            rel = url.lstrip("/").replace("/", os.sep)
            candidates = [WORKSPACE_DIR / rel, BASE_DIR / rel]
            local_path = next((path for path in candidates if path.exists()), None)
            if local_path is None:
                self._log_console_line(f"[ERROR] Screenshot file not found for URL: {url}", "error")
                return

            img = Image.open(local_path).convert("RGBA")
            max_w = max(420, self.vision_stage.winfo_width() - 44)
            max_h = max(320, self.vision_stage.winfo_height() - 44)
            img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
            ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=(img.width, img.height))

            for child in self.vision_stage.winfo_children():
                child.destroy()
            holder = ctk.CTkFrame(self.vision_stage, fg_color="transparent")
            holder.grid(row=0, column=0)
            preview = ctk.CTkLabel(holder, image=ctk_img, text="")
            preview.image = ctk_img
            preview.pack(padx=14, pady=14)
            ctk.CTkLabel(
                holder,
                text=f"Latest capture: {local_path.name}",
                text_color=C_TEXT_DIM,
                font=(FONT_UI, 12, "bold"),
            ).pack(pady=(0, 12))
            self._switch_tab(1)
        except Exception as exc:
            logger.error("Failed to load screenshot: %s", exc)
            self._log_console_line(f"[ERROR] Failed to load screenshot: {exc}", "error")

    def _render_history(self):
        for widget in self.history_scroll.winfo_children():
            widget.destroy()

        if not self.tasks_history:
            empty = ctk.CTkFrame(self.history_scroll, fg_color="transparent")
            empty.grid(row=0, column=0, sticky="ew", padx=14, pady=42)
            ctk.CTkLabel(empty, image=self.icons["history"], text="").pack(pady=(0, 8))
            ctk.CTkLabel(empty, text="No tasks executed yet", text_color=C_TEXT_DIM, font=(FONT_UI, 14, "bold")).pack()
            return

        for row, task in enumerate(reversed(self.tasks_history)):
            status = task.get("status", "unknown")
            color = safe_status_color(status)

            card = ctk.CTkFrame(self.history_scroll, fg_color=C_SURFACE, border_width=1, border_color=color, corner_radius=14)
            card.grid(row=row, column=0, sticky="ew", padx=14, pady=(10, 0))
            card.grid_columnconfigure(0, weight=1)

            task_text = truncate(task.get("task", "Unknown task"), 90)
            ctk.CTkLabel(card, text=task_text, text_color=C_TEXT, font=(FONT_UI, 13, "bold"), anchor="w").grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 2))

            meta = ctk.CTkFrame(card, fg_color="transparent")
            meta.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))
            meta.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(meta, text=self._task_time(task), text_color=C_TEXT_MUTED, font=(FONT_UI, 11)).grid(row=0, column=0, sticky="w")
            ctk.CTkLabel(meta, text=status.replace("_", " ").upper(), text_color=color, font=(FONT_UI, 11, "bold")).grid(row=0, column=1, sticky="e")

            self._bind_click_recursive(card, lambda _event, task_id=task.get("id"): self._show_history_modal(task_id))

    def _show_history_modal(self, task_id):
        self.selected_task_id = task_id
        if self.history_modal is None or not self.history_modal.winfo_exists():
            self.history_modal = self._modal_base("Task Details", 760, 610)
            self.history_modal.protocol("WM_DELETE_WINDOW", self._close_history_modal)
            self._history_modal_shell(self.history_modal)
        self._render_history_modal_content()
        self.history_modal.lift()

    def _history_modal_shell(self, dialog):
        wrapper = ctk.CTkFrame(dialog, fg_color=C_SURFACE_2, corner_radius=18, border_width=1, border_color=C_BORDER)
        wrapper.pack(fill="both", expand=True, padx=18, pady=18)
        wrapper.grid_columnconfigure(0, weight=1)
        wrapper.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(wrapper, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 12))
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(header, image=self.icons["history"], text="").grid(row=0, column=0, padx=(0, 10))
        self.history_modal_title = ctk.CTkLabel(header, text="Task Details", text_color=C_TEXT, font=(FONT_UI, 18, "bold"), anchor="w")
        self.history_modal_title.grid(row=0, column=1, sticky="ew")
        ctk.CTkButton(
            header,
            text="Close",
            width=82,
            fg_color=C_BORDER,
            hover_color=C_SURFACE_3,
            text_color=C_TEXT,
            corner_radius=9,
            command=self._close_history_modal,
        ).grid(row=0, column=2, sticky="e")

        self.history_modal_body = ctk.CTkScrollableFrame(wrapper, fg_color=C_CODE, corner_radius=12, border_width=1, border_color=C_BORDER)
        self.history_modal_body.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 18))
        self.history_modal_body.grid_columnconfigure(0, weight=1)

    def _render_history_modal_content(self):
        if self.history_modal_body is None:
            return
        for widget in self.history_modal_body.winfo_children():
            widget.destroy()

        task = next((item for item in self.tasks_history if item.get("id") == self.selected_task_id), None)
        if task is None:
            self._close_history_modal()
            return

        self.history_modal_title.configure(text=truncate(task.get("task", "Task Details"), 78))
        status = task.get("status", "unknown")
        color = safe_status_color(status)

        summary = ctk.CTkFrame(self.history_modal_body, fg_color=C_SURFACE, border_width=1, border_color=color, corner_radius=14)
        summary.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        summary.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(summary, text=task.get("task", ""), text_color=C_TEXT, font=(FONT_UI, 14, "bold"), wraplength=660, justify="left").grid(row=0, column=0, sticky="w", padx=14, pady=(12, 3))
        ctk.CTkLabel(summary, text=status.replace("_", " ").upper(), text_color=color, font=(FONT_UI, 11, "bold")).grid(row=1, column=0, sticky="w", padx=14, pady=(0, 12))

        row = 1
        if status == "completed" and task.get("summary"):
            self._modal_notice(row, "Final Summary", task["summary"], C_SUCCESS)
            row += 1
        elif status == "failed" and task.get("error_message"):
            self._modal_notice(row, "Failure Error", task["error_message"], C_DANGER)
            row += 1

        steps = task.get("steps", [])
        ctk.CTkLabel(
            self.history_modal_body,
            text=f"Execution Steps ({len(steps)})",
            text_color=C_TEXT_DIM,
            font=(FONT_UI, 12, "bold"),
        ).grid(row=row, column=0, sticky="w", padx=14, pady=(12, 4))
        row += 1

        if not steps:
            ctk.CTkLabel(self.history_modal_body, text="No steps processed yet.", text_color=C_TEXT_DIM, font=(FONT_UI, 13)).grid(row=row, column=0, padx=14, pady=18)
            return

        for step in steps:
            self._render_step_card(row, step)
            row += 1

    def _modal_notice(self, row, title, text, color):
        frame = ctk.CTkFrame(self.history_modal_body, fg_color=C_SURFACE, border_width=1, border_color=color, corner_radius=14)
        frame.grid(row=row, column=0, sticky="ew", padx=12, pady=(4, 8))
        ctk.CTkLabel(frame, text=title.upper(), text_color=color, font=(FONT_UI, 10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        ctk.CTkLabel(frame, text=text, text_color=color, font=(FONT_UI, 12), wraplength=660, justify="left").pack(anchor="w", padx=12, pady=(0, 10))

    def _render_step_card(self, row, step):
        action = step.get("action_type", "unknown")
        frame = ctk.CTkFrame(self.history_modal_body, fg_color=C_SURFACE, border_width=1, border_color=C_BORDER, corner_radius=14)
        frame.grid(row=row, column=0, sticky="ew", padx=12, pady=(4, 8))
        frame.grid_columnconfigure(0, weight=1)
        title = f"STEP {step.get('step_number', row)} - {action.upper()}"
        ctk.CTkLabel(frame, text=title, text_color=C_BLUE, font=(FONT_MONO, 11, "bold")).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 2))
        ctk.CTkLabel(frame, text=step.get("thought", ""), text_color=C_TEXT, font=(FONT_UI, 12), wraplength=660, justify="left").grid(row=1, column=0, sticky="w", padx=12, pady=(0, 8))

        next_row = 2
        if step.get("details"):
            self._readonly_textbox(frame, step["details"], row=next_row, height=58, color=C_BLUE)
            next_row += 1

        result = step.get("result")
        if result:
            success = bool(result.get("success"))
            color = C_SUCCESS if success else C_DANGER
            label = "Result: Success" if success else "Result: Failed"
            ctk.CTkLabel(frame, text=label, text_color=color, font=(FONT_UI, 10, "bold")).grid(row=next_row, column=0, sticky="w", padx=12, pady=(2, 2))
            self._readonly_textbox(frame, self._format_result(result) or "No console output.", row=next_row + 1, height=72, color=C_TEXT)

    def _close_history_modal(self):
        self.selected_task_id = None
        if self.history_modal is not None and self.history_modal.winfo_exists():
            self.history_modal.destroy()
        self.history_modal = None
        self.history_modal_body = None

    # ------------------------------------------------------------------
    # Modals
    # ------------------------------------------------------------------
    def _modal_base(self, title, width=580, height=430):
        dialog = ctk.CTkToplevel(self)
        dialog.title(title)
        dialog.geometry(f"{width}x{height}")
        dialog.configure(fg_color=C_BG)
        dialog.transient(self)
        try:
            dialog.attributes("-alpha", 0.99)
            dialog.attributes("-topmost", True)
        except Exception:
            pass
        self._center_dialog(dialog, width, height)
        return dialog

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def _open_settings_window(self):
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.lift()
            self.settings_window.focus_force()
            return

        dialog = self._modal_base("P.S.I.A. Settings", 820, 640)
        self.settings_window = dialog
        dialog.protocol("WM_DELETE_WINDOW", self._close_settings_window)

        wrapper = ctk.CTkFrame(dialog, fg_color=C_SURFACE_2, corner_radius=22, border_width=2, border_color=C_BORDER_LIFT)
        wrapper.pack(fill="both", expand=True, padx=18, pady=18)
        wrapper.grid_columnconfigure(0, weight=1)
        wrapper.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(wrapper, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 10))
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(header, image=self.icons["settings"], text="").grid(row=0, column=0, rowspan=2, padx=(0, 12))
        ctk.CTkLabel(header, text="Settings", text_color=C_TEXT, font=(FONT_UI, 22, "bold")).grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(header, text="Models, API keys, API tests, and runtime controls", text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).grid(row=1, column=1, sticky="w")
        ctk.CTkButton(
            header,
            text="Close",
            width=82,
            height=36,
            fg_color=C_BORDER,
            hover_color=C_SURFACE_3,
            corner_radius=12,
            command=self._close_settings_window,
        ).grid(row=0, column=2, rowspan=2, sticky="e")

        tabs = ctk.CTkTabview(wrapper, fg_color=C_CODE, segmented_button_fg_color=C_SURFACE, segmented_button_selected_color=C_BLUE, segmented_button_selected_hover_color=C_NIGHT, corner_radius=16)
        tabs.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 20))
        tabs.add("General")
        tabs.add("Models")
        tabs.add("API Keys")
        tabs.add("API Test")

        self._build_settings_general_tab(tabs.tab("General"))
        self._build_settings_models_tab(tabs.tab("Models"))
        self._build_settings_keys_tab(tabs.tab("API Keys"))
        self._build_settings_api_test_tab(tabs.tab("API Test"))
        self._refresh_ollama_models_async()

    def _close_settings_window(self):
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.destroy()
        self.settings_window = None

    def _on_theme_mode_change(self, mode):
        if mode not in THEME_OPTIONS:
            return
        self.theme_mode_var.set(mode)
        self.settings["theme_mode"] = mode
        self._save_settings()
        apply_theme_palette(mode)
        self._rebuild_ui_for_theme()

    def _rebuild_ui_for_theme(self):
        was_connected = self.ws_connected
        connection_label = "Connected" if was_connected else "Disconnected"
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.destroy()
        self.settings_window = None
        if self.history_modal is not None and self.history_modal.winfo_exists():
            self.history_modal.destroy()
        self.history_modal = None
        self.history_modal_body = None

        for widget in self.winfo_children():
            widget.destroy()

        self.configure(fg_color=C_BG)
        self.chat_row = 0
        self.console_row = 0
        self.active_agent_card = None
        self.active_console_card = None
        self.selected_task_id = None
        self._build_ui()
        self._append_system_welcome()
        self._set_connection(was_connected, connection_label)
        self._log_console_line(f"[SYSTEM] Theme applied: {self.theme_mode_var.get()}", "success")

    def _build_settings_general_tab(self, parent):
        parent.grid_columnconfigure(0, weight=1)
        card = self._settings_card(parent, row=0, title="Runtime Controls", icon=self.icons["theme"])
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(card, text="Theme mode", text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).grid(row=1, column=0, sticky="w", padx=16, pady=(14, 6))
        self.theme_menu = ctk.CTkOptionMenu(
            card,
            values=THEME_OPTIONS,
            variable=self.theme_mode_var,
            fg_color=C_SURFACE_3,
            button_color=C_BLUE,
            button_hover_color=C_NIGHT,
            dropdown_fg_color=C_SURFACE_2,
            dropdown_hover_color=C_SURFACE_3,
            text_color=C_TEXT,
            width=260,
            height=38,
            corner_radius=14,
            command=self._on_theme_mode_change,
        )
        self.theme_menu.grid(row=1, column=1, sticky="ew", padx=16, pady=(14, 6))

        safety = ctk.CTkSwitch(
            card,
            text="Safety First Mode",
            variable=self.safety_var,
            command=self._on_safety_toggle,
            progress_color=C_SUCCESS,
            text_color=C_TEXT,
            font=(FONT_UI, 13, "bold"),
        )
        safety.grid(row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 8))

        auto_delete = ctk.CTkSwitch(
            card,
            text="Auto Delete Runtime Files",
            variable=self.auto_delete_var,
            command=self._on_auto_delete_toggle,
            progress_color=C_DANGER,
            text_color=C_TEXT,
            font=(FONT_UI, 13, "bold"),
        )
        auto_delete.grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=8)

        ctk.CTkLabel(
            card,
            text="Model and API key settings are stored locally in psia_settings.json.",
            text_color=C_TEXT_DIM,
            font=(FONT_UI, 12),
            wraplength=680,
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=16, pady=(8, 16))

    def _build_settings_models_tab(self, parent):
        parent.grid_columnconfigure(0, weight=1)
        card = self._settings_card(parent, row=0, title="AI Model", icon=self.icons["agent"])
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(card, text="Current model", text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).grid(row=1, column=0, sticky="w", padx=16, pady=(14, 6))
        self.model_menu = ctk.CTkOptionMenu(
            card,
            values=[self.model_var.get()],
            variable=self.model_var,
            fg_color=C_SURFACE_3,
            button_color=C_BLUE,
            button_hover_color=C_NIGHT,
            dropdown_fg_color=C_SURFACE_2,
            dropdown_hover_color=C_SURFACE_3,
            text_color=C_TEXT,
            width=320,
            height=38,
            corner_radius=12,
        )
        self.model_menu.grid(row=1, column=1, sticky="ew", padx=16, pady=(14, 6))

        ctk.CTkButton(
            card,
            text="Refresh Pulled Models",
            image=self.icons["status"],
            compound="left",
            fg_color=C_BLUE,
            hover_color=C_NIGHT,
            corner_radius=12,
            height=38,
            command=self._refresh_ollama_models_async,
        ).grid(row=2, column=0, padx=16, pady=12, sticky="w")
        ctk.CTkButton(
            card,
            text="Use Selected Model",
            image=self.icons["approve"],
            compound="left",
            fg_color=C_SUCCESS,
            hover_color="#1FA779",
            text_color=C_BLACK,
            corner_radius=12,
            height=38,
            command=self._save_model_setting,
        ).grid(row=2, column=1, padx=16, pady=12, sticky="e")

        self.model_status_label = ctk.CTkLabel(card, text="Loading Ollama models...", text_color=C_TEXT_DIM, font=(FONT_UI, 12), wraplength=680)
        self.model_status_label.grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 16))

    def _build_settings_keys_tab(self, parent):
        parent.grid_columnconfigure(0, weight=1)
        card = self._settings_card(parent, row=0, title="API Keys", icon=self.icons["shield"])
        card.grid_columnconfigure(1, weight=1)
        keys = self.settings.get("api_keys", {})

        self.tavily_key_entry = self._settings_secret_entry(card, "Tavily API Key", keys.get("tavily", ""), row=1)
        self.openai_key_entry = self._settings_secret_entry(card, "OpenAI API Key", keys.get("openai", ""), row=2)
        self.custom_bearer_entry = self._settings_secret_entry(card, "Custom Bearer Token", keys.get("custom_bearer", ""), row=3)

        ctk.CTkLabel(card, text="Custom API URL", text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).grid(row=4, column=0, sticky="w", padx=16, pady=(10, 6))
        self.custom_api_url_entry = ctk.CTkEntry(
            card,
            textvariable=self.custom_api_url_var,
            fg_color=C_SURFACE_3,
            border_color=C_BORDER_LIFT,
            border_width=1,
            text_color=C_TEXT,
            corner_radius=12,
            height=38,
        )
        self.custom_api_url_entry.grid(row=4, column=1, sticky="ew", padx=16, pady=(10, 6))

        ctk.CTkButton(
            card,
            text="Save API Keys",
            image=self.icons["approve"],
            compound="left",
            fg_color=C_BLUE,
            hover_color=C_NIGHT,
            corner_radius=12,
            height=40,
            command=self._save_api_settings,
        ).grid(row=5, column=1, sticky="e", padx=16, pady=16)

    def _build_settings_api_test_tab(self, parent):
        parent.grid_columnconfigure(0, weight=1)
        card = self._settings_card(parent, row=0, title="API State Tester", icon=self.icons["status"])
        card.grid_columnconfigure(1, weight=1)

        targets = ["Backend Health", "Ollama Models", "Tavily Search", "OpenAI Models", "Custom API URL"]
        ctk.CTkLabel(card, text="Select API to test", text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).grid(row=1, column=0, sticky="w", padx=16, pady=(14, 6))
        self.settings_api_target_menu = ctk.CTkOptionMenu(
            card,
            values=targets,
            variable=self.api_test_target_var,
            fg_color=C_SURFACE_3,
            button_color=C_BLUE,
            button_hover_color=C_NIGHT,
            dropdown_fg_color=C_SURFACE_2,
            dropdown_hover_color=C_SURFACE_3,
            text_color=C_TEXT,
            width=260,
            height=38,
            corner_radius=12,
        )
        self.settings_api_target_menu.grid(row=1, column=1, sticky="ew", padx=16, pady=(14, 6))

        ctk.CTkLabel(card, text="Test query / URL override", text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).grid(row=2, column=0, sticky="w", padx=16, pady=6)
        self.settings_api_query_entry = ctk.CTkEntry(
            card,
            placeholder_text="Example: latest AI news, or a full https:// API URL",
            fg_color=C_SURFACE_3,
            border_color=C_BORDER_LIFT,
            border_width=1,
            text_color=C_TEXT,
            corner_radius=12,
            height=38,
        )
        self.settings_api_query_entry.grid(row=2, column=1, sticky="ew", padx=16, pady=6)

        ctk.CTkButton(
            card,
            text="Test Selected API",
            image=self.icons["theme"],
            compound="left",
            fg_color=C_BLUE,
            hover_color=C_NIGHT,
            corner_radius=12,
            height=40,
            command=self._run_settings_api_test,
        ).grid(row=3, column=1, sticky="e", padx=16, pady=12)

        self.settings_api_output = ctk.CTkTextbox(
            card,
            fg_color=C_CODE,
            text_color=C_TEXT,
            border_width=1,
            border_color=C_BORDER,
            corner_radius=12,
            font=(FONT_MONO, 12),
            height=180,
            wrap="word",
        )
        self.settings_api_output.grid(row=4, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 16))
        self._set_settings_api_output("Choose an API and click Test Selected API.")

    def _settings_card(self, parent, row, title, icon):
        shell = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=20)
        shell.grid(row=row, column=0, sticky="nsew", padx=12, pady=12)
        card = ctk.CTkFrame(shell, fg_color=C_SURFACE_2, corner_radius=18, border_width=2, border_color=C_BORDER)
        card.pack(fill="both", expand=True)
        card.grid_columnconfigure(0, weight=0)
        card.grid_columnconfigure(1, weight=1)
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=2, sticky="ew", padx=16, pady=(16, 4))
        if icon:
            ctk.CTkLabel(head, image=icon, text="").pack(side="left", padx=(0, 8))
        ctk.CTkLabel(head, text=title, text_color=C_TEXT, font=(FONT_UI, 16, "bold")).pack(side="left")
        return card

    def _settings_secret_entry(self, parent, label, value, row):
        ctk.CTkLabel(parent, text=label, text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).grid(row=row, column=0, sticky="w", padx=16, pady=6)
        entry = ctk.CTkEntry(
            parent,
            show="*",
            fg_color=C_SURFACE_3,
            border_color=C_BORDER_LIFT,
            border_width=1,
            text_color=C_TEXT,
            corner_radius=12,
            height=38,
        )
        entry.insert(0, value or "")
        entry.grid(row=row, column=1, sticky="ew", padx=16, pady=6)
        return entry

    def _load_settings(self):
        try:
            if SETTINGS_PATH.exists():
                return merge_settings(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.warning("Failed to load settings: %s", exc)
        return merge_settings({})

    def _save_settings(self):
        try:
            SETTINGS_PATH.write_text(json.dumps(merge_settings(self.settings), indent=2), encoding="utf-8")
        except Exception as exc:
            logger.error("Failed to save settings: %s", exc)

    def _api_keys_payload(self):
        keys = self.settings.get("api_keys", {})
        return {
            "tavily": keys.get("tavily", "").strip(),
            "openai": keys.get("openai", "").strip(),
            "custom_bearer": keys.get("custom_bearer", "").strip(),
        }

    def _push_runtime_settings(self):
        self._ws_send({
            "type": "update_settings",
            "model_name": self.model_var.get().strip() or DEFAULT_SETTINGS["model_name"],
            "auto_delete": self.auto_delete_var.get(),
            "api_keys": self._api_keys_payload(),
        })

    def _save_model_setting(self):
        model_name = self.model_var.get().strip()
        if not model_name:
            return
        self.settings["model_name"] = model_name
        self._save_settings()
        self._push_runtime_settings()
        self._log_console_line(f"[SYSTEM] AI model set to: {model_name}", "system")
        if hasattr(self, "model_status_label"):
            self.model_status_label.configure(text=f"Using model: {model_name}", text_color=C_SUCCESS)

    def _save_api_settings(self):
        self.settings["api_keys"] = {
            "tavily": self.tavily_key_entry.get().strip(),
            "openai": self.openai_key_entry.get().strip(),
            "custom_bearer": self.custom_bearer_entry.get().strip(),
        }
        self.settings["custom_api_url"] = self.custom_api_url_var.get().strip()
        self.settings["api_test_target"] = self.api_test_target_var.get()
        self._save_settings()
        self._push_runtime_settings()
        self._log_console_line("[SYSTEM] API key settings saved locally.", "success")
        self._set_settings_api_output("API key settings saved. Select an API and run a test.")

    def _refresh_ollama_models_async(self):
        if hasattr(self, "model_status_label"):
            self.model_status_label.configure(text="Loading pulled Ollama models...", text_color=C_TEXT_DIM)

        def worker():
            models, error = self._fetch_ollama_models()
            self._post_ui(self._finish_model_refresh, models, error)

        threading.Thread(target=worker, daemon=True).start()

    def _fetch_ollama_models(self):
        try:
            with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
            names = [item.get("name") for item in payload.get("models", []) if item.get("name")]
            if names:
                return sorted(names), None
        except Exception as exc:
            api_error = str(exc)
        else:
            api_error = "Ollama API returned no models."

        try:
            result = subprocess.run(["ollama", "list"], capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
                names = []
                for line in lines[1:]:
                    parts = line.split()
                    if parts:
                        names.append(parts[0])
                if names:
                    return sorted(names), None
            return [], result.stderr.strip() or api_error
        except Exception as exc:
            return [], f"{api_error}; ollama list failed: {exc}"

    def _finish_model_refresh(self, models, error):
        current = self.model_var.get().strip() or DEFAULT_SETTINGS["model_name"]
        values = list(models or [current])
        if current not in values:
            values.insert(0, current)
        self.ollama_models = values
        if hasattr(self, "model_menu"):
            self.model_menu.configure(values=values)
            self.model_var.set(current)
        if hasattr(self, "model_status_label"):
            if models:
                self.model_status_label.configure(text=f"Found {len(models)} pulled model(s) on this PC.", text_color=C_SUCCESS)
            else:
                self.model_status_label.configure(text=f"No pulled models found. {error or ''}", text_color=C_WARNING)

    def _run_settings_api_test(self):
        self._save_api_settings()
        target = self.api_test_target_var.get()
        query = self.settings_api_query_entry.get().strip()
        self._set_settings_api_output(f"Testing {target}...")

        def worker():
            report = self._execute_api_test(target, query)
            self._post_ui(self._set_settings_api_output, report)

        threading.Thread(target=worker, daemon=True).start()

    def _execute_api_test(self, target, query=""):
        started = time.perf_counter()
        try:
            if target == "Backend Health":
                return self._http_get_report("http://127.0.0.1:8000/health", started)
            if target == "Ollama Models":
                models, error = self._fetch_ollama_models()
                if models:
                    return "PASS: Ollama models found:\n" + "\n".join(f"  - {model}" for model in models)
                return f"FAIL: {error or 'No models found.'}"
            if target == "Tavily Search":
                key = self._api_keys_payload().get("tavily", "")
                if not key:
                    return "FAIL: Tavily API key is empty. Add it in API Keys."
                payload = json.dumps({
                    "api_key": key,
                    "query": query or "P.S.I.A API test",
                    "search_depth": "basic",
                    "include_answer": False,
                }).encode("utf-8")
                request = urllib.request.Request(
                    "https://api.tavily.com/search",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return self._urlopen_report(request, started)
            if target == "OpenAI Models":
                key = self._api_keys_payload().get("openai", "")
                if not key:
                    return "FAIL: OpenAI API key is empty. Add it in API Keys."
                request = urllib.request.Request(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                    method="GET",
                )
                return self._urlopen_report(request, started)
            if target == "Custom API URL":
                url = query or self.custom_api_url_var.get().strip()
                if not url:
                    return "FAIL: Custom API URL is empty."
                headers = {}
                bearer = self._api_keys_payload().get("custom_bearer", "")
                if bearer:
                    headers["Authorization"] = f"Bearer {bearer}"
                request = urllib.request.Request(url, headers=headers, method="GET")
                return self._urlopen_report(request, started)
            return f"FAIL: Unknown API target: {target}"
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(400).decode("utf-8", errors="replace")
            except Exception:
                body = ""
            return f"FAIL: HTTP {exc.code}\n{body}"
        except Exception as exc:
            return f"FAIL: {exc}"

    def _http_get_report(self, url, started):
        request = urllib.request.Request(url, method="GET")
        return self._urlopen_report(request, started)

    def _urlopen_report(self, request, started):
        with urllib.request.urlopen(request, timeout=8) as response:
            data = response.read(600)
            elapsed = int((time.perf_counter() - started) * 1000)
            sample = data.decode("utf-8", errors="replace")
            return f"PASS: HTTP {response.status} in {elapsed} ms\n\n{sample}"

    def _set_settings_api_output(self, text):
        if not self.settings_api_output:
            return
        self.settings_api_output.configure(state="normal")
        self.settings_api_output.delete("0.0", "end")
        self.settings_api_output.insert("0.0", text)
        self.settings_api_output.configure(state="disabled")


    def _show_safety_modal(self, data):
        dialog = self._modal_base("Safety Authorization", 620, 460)
        wrapper = ctk.CTkFrame(dialog, fg_color=C_SURFACE_2, corner_radius=18, border_width=1, border_color=C_WARNING)
        wrapper.pack(fill="both", expand=True, padx=18, pady=18)
        wrapper.grid_columnconfigure(0, weight=1)
        wrapper.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(wrapper, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(20, 10))
        if self.icons["warning"]:
            ctk.CTkLabel(header, image=self.icons["warning"], text="").pack(side="left", padx=(0, 12))
        title_frame = ctk.CTkFrame(header, fg_color="transparent")
        title_frame.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(title_frame, text="Safety Authorization Required", text_color=C_WARNING, font=(FONT_UI, 19, "bold")).pack(anchor="w")
        ctk.CTkLabel(title_frame, text="Agent is requesting system execution", text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).pack(anchor="w")

        content = (
            f"ACTION TYPE:\n{data.get('action_type')}\n\n"
            f"DETAILS / ARGS:\n{data.get('details')}\n\n"
            f"WARNING:\n{data.get('warning')}"
        )
        box = ctk.CTkTextbox(wrapper, fg_color=C_CODE, text_color=C_TEXT, border_width=1, border_color=C_BORDER, corner_radius=12, font=(FONT_MONO, 12), wrap="word")
        box.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 14))
        box.insert("0.0", content)
        box.configure(state="disabled")

        footer = ctk.CTkFrame(wrapper, fg_color="transparent")
        footer.grid(row=2, column=0, sticky="e", padx=20, pady=(0, 20))

        def deny():
            self._ws_send({"type": "safety_approval_response", "approved": False})
            self._log_console_line("[SYSTEM] Sent approval decision: DENIED", "error")
            dialog.destroy()

        def approve():
            self._ws_send({"type": "safety_approval_response", "approved": True})
            self._log_console_line("[SYSTEM] Sent approval decision: APPROVED", "success")
            dialog.destroy()

        ctk.CTkButton(
            footer,
            text="Deny Step",
            image=self.icons["deny"],
            compound="left",
            fg_color="transparent",
            hover_color="#361219",
            border_width=1,
            border_color=C_DANGER,
            text_color=C_DANGER,
            width=120,
            height=42,
            corner_radius=10,
            command=deny,
        ).pack(side="left", padx=(0, 10))
        ctk.CTkButton(
            footer,
            text="Approve Step",
            image=self.icons["approve"],
            compound="left",
            fg_color=C_SUCCESS,
            hover_color="#1FA779",
            text_color=C_BLACK,
            width=136,
            height=42,
            corner_radius=10,
            command=approve,
        ).pack(side="left")

    def _show_question_modal(self, data):
        sensitive = bool(data.get("sensitive") or data.get("auth"))
        auth = bool(data.get("auth"))
        title = "Secure Agent Authentication" if auth else "Agent Request for Input"
        dialog = self._modal_base(title, 620, 450)
        wrapper = ctk.CTkFrame(dialog, fg_color=C_SURFACE_2, corner_radius=18, border_width=1, border_color=C_BLUE)
        wrapper.pack(fill="both", expand=True, padx=18, pady=18)
        wrapper.grid_columnconfigure(0, weight=1)
        wrapper.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(wrapper, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(20, 10))
        if self.icons["question"]:
            ctk.CTkLabel(header, image=self.icons["question"], text="").pack(side="left", padx=(0, 12))
        title_frame = ctk.CTkFrame(header, fg_color="transparent")
        title_frame.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(title_frame, text=title, text_color=C_BLUE, font=(FONT_UI, 19, "bold")).pack(anchor="w")
        subtitle = "Sensitive input is used only for this session" if sensitive else "P.S.I.A. needs clarification to proceed"
        ctk.CTkLabel(title_frame, text=subtitle, text_color=C_TEXT_DIM, font=(FONT_UI, 12, "bold")).pack(anchor="w")

        ctk.CTkLabel(
            wrapper,
            text=data.get("question", ""),
            text_color=C_TEXT,
            fg_color=C_SURFACE,
            corner_radius=10,
            font=(FONT_UI, 14, "bold"),
            wraplength=540,
            justify="left",
            padx=14,
            pady=12,
        ).grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 12))

        body = ctk.CTkFrame(wrapper, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 12))
        body.grid_columnconfigure(0, weight=1)

        if sensitive:
            ctk.CTkLabel(
                body,
                text=data.get("input_label") or "Sensitive value",
                text_color=C_TEXT_DIM,
                font=(FONT_UI, 11, "bold"),
            ).grid(row=0, column=0, sticky="w", pady=(0, 6))
            answer = ctk.CTkEntry(
                body,
                show="*",
                fg_color=C_CODE,
                text_color=C_TEXT,
                border_width=1,
                border_color=C_BORDER,
                corner_radius=10,
                font=(FONT_UI, 13),
                height=42,
            )
            answer.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        else:
            answer = ctk.CTkTextbox(body, fg_color=C_CODE, text_color=C_TEXT, border_width=1, border_color=C_BORDER, corner_radius=10, font=(FONT_UI, 13), height=92, wrap="word")
            answer.grid(row=1, column=0, sticky="ew", pady=(10, 0))

        def get_answer():
            if sensitive:
                return answer.get().strip()
            return answer.get("0.0", "end-1c").strip()

        def set_answer(value):
            if sensitive:
                answer.delete(0, "end")
                answer.insert(0, value)
            else:
                answer.delete("0.0", "end")
                answer.insert("0.0", value)

        options = data.get("options", []) or []
        if options:
            options_frame = ctk.CTkFrame(body, fg_color="transparent")
            options_frame.grid(row=2 if sensitive else 0, column=0, sticky="w")
            option_buttons = []

            def select_option(option, button):
                set_answer(option)
                for item in option_buttons:
                    item.configure(fg_color="transparent", text_color=C_TEXT_DIM)
                button.configure(fg_color=C_BLUE, text_color="#FFFFFF")

            for option in options:
                button = ctk.CTkButton(
                    options_frame,
                    text=option,
                    fg_color="transparent",
                    hover_color=C_SURFACE_3,
                    border_width=1,
                    border_color=C_BLUE,
                    text_color=C_TEXT_DIM,
                    corner_radius=16,
                    height=34,
                    font=(FONT_UI, 12, "bold"),
                )
                button.configure(command=lambda opt=option, btn=button: select_option(opt, btn))
                button.pack(side="left", padx=(0, 8), pady=(0, 4))
                option_buttons.append(button)

        footer = ctk.CTkFrame(wrapper, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="e", padx=20, pady=(0, 20))

        def submit():
            value = get_answer()
            if not value:
                return
            self._ws_send({
                "type": "user_question_response",
                "response": value,
                "sensitive": sensitive,
                "auth": auth,
            })
            if sensitive:
                self._log_console_line("[SYSTEM] Sent sensitive user response: [REDACTED]", "system")
            else:
                self._log_console_line(f'[SYSTEM] Sent user response: "{value}"', "system")
            dialog.destroy()

        if sensitive:
            answer.bind("<Return>", lambda _event: submit())
        else:
            answer.bind("<Control-Return>", lambda _event: submit())
        ctk.CTkButton(
            footer,
            text="Submit Answer",
            image=self.icons["send"],
            compound="left",
            fg_color=C_BLUE,
            hover_color=C_NIGHT,
            text_color="#FFFFFF",
            width=146,
            height=42,
            corner_radius=10,
            command=submit,
        ).pack(side="left")

    # ------------------------------------------------------------------
    # WebSocket handling
    # ------------------------------------------------------------------
    def start_ws_thread(self):
        if self.loop and self.loop.is_running():
            return
        self.loop = asyncio.new_event_loop()
        thread = threading.Thread(target=self._run_ws_loop, daemon=True)
        thread.start()

    def _run_ws_loop(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._ws_forever())
        except RuntimeError as exc:
            if not self._closing:
                logger.error("WebSocket loop stopped unexpectedly: %s", exc)
        finally:
            try:
                pending = asyncio.all_tasks(self.loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self.loop.close()
            except Exception:
                pass

    async def _ws_forever(self):
        while not self._closing:
            try:
                self._post_ui(self._set_connection, False, "Connecting")
                async with websockets.connect(WS_URL) as ws:
                    self.ws = ws
                    self._post_ui(self._set_connection, True, "Connected")
                    self._post_ui(self._log_console_line, "[SYSTEM] WebSocket connected. P.S.I.A. is ready.", "success")
                    async for message in ws:
                        if self._closing:
                            break
                        self._post_ui(self._handle_message, json.loads(message))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if self._closing:
                    break
                logger.error("WebSocket connection failed: %s", exc)
                self.ws = None
                self._post_ui(self._set_connection, False, "Disconnected")
                self._post_ui(self._log_console_line, "[ERROR] Connection lost. Attempting to reconnect in 5 seconds...", "error")
                await asyncio.sleep(5)
            finally:
                self.ws = None

    def _ws_send(self, data):
        if not self.ws or not self.loop:
            return
        try:
            asyncio.run_coroutine_threadsafe(self.ws.send(json.dumps(data)), self.loop)
        except Exception as exc:
            logger.error("Failed to send websocket message: %s", exc)

    def _handle_message(self, data):
        msg_type = data.get("type")

        if msg_type == "status":
            self._log_console_line(f"[STATUS] {data.get('message')}", "system")

        elif msg_type == "step_thought":
            self._append_agent_thought(data.get("thought", ""))

        elif msg_type == "step_proposed":
            action = data.get("action_type", "")
            details = data.get("details", "")
            self._append_agent_action(action, details)
            self._create_console_action_card(action, details)

        elif msg_type == "tool_executed":
            action = data.get("action_type", "")
            result = data.get("result", {})
            self._finish_console_action_card(action, result)
            if action == "gui_screenshot" and result.get("success") and result.get("screenshot_url"):
                self._update_screenshot(result["screenshot_url"])

        elif msg_type == "task_finished":
            self._append_chat_message(f"Task Finished: {data.get('message')}", "success")
            self._log_console_line(f"[FINISHED] {data.get('message')}", "success")

        elif msg_type == "error":
            self._append_chat_message(f"Error occurred: {data.get('message')}", "error")
            self._log_console_line(f"[ERROR] {data.get('message')}", "error")

        elif msg_type == "safety_approval_required":
            self._log_console_line(f"[WARNING] Safety Intercept: {data.get('action_type')}", "risk")
            self._show_safety_modal(data)

        elif msg_type == "user_question_required":
            if data.get("sensitive") or data.get("auth"):
                self._log_console_line(f"[AUTH] Secure input required: {data.get('question')}", "system")
            else:
                self._log_console_line(f"[USER QUESTION] Input required: {data.get('question')}", "system")
            self._show_question_modal(data)

        elif msg_type == "history_update":
            self.tasks_history = data.get("history", [])
            self._render_history()
            if self.selected_task_id and self.history_modal is not None and self.history_modal.winfo_exists():
                self._render_history_modal_content()

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------
    def _set_connection(self, connected, label):
        self.ws_connected = connected
        self.status_dot.configure(fg_color=C_SUCCESS if connected else C_DANGER)
        self.status_label.configure(text=label, text_color=C_SUCCESS if connected else C_TEXT_DIM)
        self.send_btn.configure(state="normal" if connected else "disabled")

    def _run_api_self_test(self):
        self.api_test_btn.configure(state="disabled", text="Testing...")
        self._set_api_status_text("Running local API self-test...")

        def worker():
            checks = [
                ("GET /health", "http://127.0.0.1:8000/health"),
                ("GET /", "http://127.0.0.1:8000/"),
                ("GET /assets/logo.png", "http://127.0.0.1:8000/assets/logo.png"),
            ]
            lines = ["P.S.I.A. API self-test", ""]

            for label, url in checks:
                started = time.perf_counter()
                try:
                    with urllib.request.urlopen(url, timeout=2) as response:
                        data = response.read(128)
                        elapsed = int((time.perf_counter() - started) * 1000)
                        lines.append(f"[PASS] {label} -> HTTP {response.status} ({elapsed} ms, sample {len(data)} bytes)")
                except urllib.error.HTTPError as exc:
                    lines.append(f"[FAIL] {label} -> HTTP {exc.code}")
                except Exception as exc:
                    lines.append(f"[FAIL] {label} -> {exc}")

            lines.append("")
            lines.append(f"[{'PASS' if self.ws_connected else 'WARN'}] WS /ws session -> {'connected' if self.ws_connected else 'not connected in GUI yet'}")
            report = "\n".join(lines)
            self._post_ui(self._finish_api_self_test, report)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_api_self_test(self, report):
        self._set_api_status_text(report)
        self.api_test_btn.configure(state="normal", text="Run API Test")

    def _set_api_status_text(self, text):
        self.api_status_box.configure(state="normal")
        self.api_status_box.delete("0.0", "end")
        self.api_status_box.insert("0.0", text)
        self.api_status_box.configure(state="disabled")

    def _format_result(self, result):
        if not result:
            return ""
        output = []
        if result.get("sensitive") or result.get("auth"):
            output.append("Sensitive response: [REDACTED]")
        elif result.get("user_response"):
            output.append(f"User response: {result['user_response']}")
        if result.get("message"):
            output.append(result["message"])
        if result.get("found") is not None:
            output.append(
                "App detection:\n"
                + json.dumps(
                    {
                        "app_name": result.get("app_name"),
                        "found": result.get("found"),
                        "installed": result.get("installed"),
                        "running": result.get("running"),
                        "windows": result.get("windows", []),
                    },
                    indent=2,
                )
            )
        if result.get("focus"):
            focus = result.get("focus") or {}
            output.append(f"Focused window: {focus.get('focused_window') or focus.get('message')}")
        if result.get("focused_window"):
            output.append(f"Focused window: {result.get('focused_window')}")
        if result.get("stdout"):
            output.append(result["stdout"])
        if result.get("stderr"):
            output.append(result["stderr"])
        if result.get("content"):
            output.append("Content read:\n" + result["content"])
        if result.get("items"):
            output.append(f"Items listed: {len(result['items'])}\n" + json.dumps(result["items"], indent=2))
        if result.get("results"):
            output.append("Search results:\n" + json.dumps(result["results"], indent=2))
        if not output and result.get("success") is False:
            output.append("Error: Unknown error")
        return "\n".join(str(item).strip() for item in output if str(item).strip())

    def _task_time(self, task):
        raw = ""
        task_id = task.get("id", "")
        if "_" in task_id:
            raw = task_id.split("_", 1)[1]
        try:
            value = int(raw)
            seconds = value / 1000 if value > 10_000_000_000 else value
            return "Executed at " + time.strftime("%H:%M:%S", time.localtime(seconds))
        except Exception:
            return "Executed recently"

    def _bind_click_recursive(self, widget, callback):
        widget.configure(cursor="hand2")
        widget.bind("<Button-1>", callback)
        for child in widget.winfo_children():
            try:
                self._bind_click_recursive(child, callback)
            except Exception:
                child.bind("<Button-1>", callback)

    def _scroll_frame_to_bottom(self, frame):
        def run():
            try:
                frame._parent_canvas.yview_moveto(1.0)
            except Exception:
                pass
        self.after(60, run)

    def _post_ui(self, callback, *args, **kwargs):
        if not self._closing:
            self.ui_queue.put((callback, args, kwargs))

    def _drain_ui_queue(self):
        try:
            while True:
                callback, args, kwargs = self.ui_queue.get_nowait()
                callback(*args, **kwargs)
        except queue.Empty:
            pass
        if not self._closing and self.winfo_exists():
            self.after(50, self._drain_ui_queue)

    def _center_dialog(self, dialog, width, height):
        try:
            self.update_idletasks()
            x = self.winfo_x() + (self.winfo_width() // 2) - (width // 2)
            y = self.winfo_y() + (self.winfo_height() // 2) - (height // 2)
            dialog.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        except Exception:
            pass

    def _on_close(self):
        self._closing = True
        try:
            if self.ws and self.loop and self.loop.is_running():
                asyncio.run_coroutine_threadsafe(self.ws.close(), self.loop)
        except Exception:
            pass
        self.destroy()


if __name__ == "__main__":
    app = PSIADesktopGUI()
    app.mainloop()
