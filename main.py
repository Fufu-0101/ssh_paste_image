#!/usr/bin/env python3
"""
Clipboard Image to Remote via SSH
Windows -> Mac 图片传输工具 (系统托盘版)
"""

import ctypes
import logging
import os
import posixpath
import socket
import sys
import time
import threading
import queue
import uuid
import winreg
from copy import deepcopy
from ctypes import wintypes
from datetime import datetime
from io import BytesIO
from typing import Any

import tkinter as tk
from tkinter import ttk, messagebox

try:
    import yaml
except ImportError:
    yaml = None

try:
    import paramiko
except ImportError:
    paramiko = None

try:
    import win32clipboard
except ImportError:
    win32clipboard = None

try:
    from PIL import Image, ImageDraw, ImageGrab
except ImportError:
    Image = None
    ImageDraw = None
    ImageGrab = None

try:
    import pystray
    from pystray import MenuItem as Item, Menu
except ImportError:
    pystray = None
    Item = None
    Menu = None

logging.getLogger("paramiko").setLevel(logging.CRITICAL)


# ============ 配置管理 ============

APP_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
CONFIG_FILE = os.path.join(APP_DIR, "config.yaml")

DEFAULT_CONFIG = {
    "remote": {
        "host": "",
        "port": 22,
        "username": "",
        "password": "",
        "key_path": "",
    },
    "image": {
        "remote_dir": "~/clipboard_images/",
        "filename_prefix": "clip",
    },
    "hotkey": {
        "trigger": "ctrl+shift+v",
    },
    "general": {
        "auto_start": False,
    }
}

HOTKEY_MODIFIERS = {"ctrl", "shift", "alt"}
HOTKEY_MODIFIER_ORDER = ["ctrl", "shift", "alt"]
HOTKEY_SPECIAL_KEYS = {"space", "enter", "tab", "esc"}
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_RETURN = 0x0D
VK_TAB = 0x09

RECORDABLE_PRIMARY_KEYS = {
    **{code: chr(code).lower() for code in range(0x30, 0x3A)},
    **{code: chr(code).lower() for code in range(0x41, 0x5B)},
    VK_SPACE: "space",
    VK_RETURN: "enter",
    VK_TAB: "tab",
}
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
ULONG_PTR = wintypes.WPARAM
USER32 = ctypes.WinDLL("user32", use_last_error=True)


def _require_dependency(module: Any, package_name: str):
    if module is None:
        raise RuntimeError(f"缺少依赖: {package_name}。请先安装 requirements.txt 中的依赖。")
    return module


def _merge_dict(defaults: dict, overrides: dict | None) -> dict:
    merged = deepcopy(defaults)
    if not overrides:
        return merged

    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_dict(merged[key], value)
        else:
            merged[key] = value
    return merged


def parse_hotkey(hotkey_str: str) -> tuple[list[str], str]:
    tokens = [token.strip().lower() for token in hotkey_str.split("+") if token.strip()]
    if len(tokens) < 2:
        raise ValueError("快捷键至少需要一个修饰键和一个按键")

    modifiers: list[str] = []
    primary_keys: list[str] = []

    for token in tokens:
        if token in HOTKEY_MODIFIERS:
            if token not in modifiers:
                modifiers.append(token)
        else:
            primary_keys.append(token)

    if not modifiers:
        raise ValueError("快捷键至少需要一个修饰键")
    if len(primary_keys) != 1:
        raise ValueError("快捷键必须且只能包含一个主按键")

    primary_key = primary_keys[0]
    if len(primary_key) != 1 and primary_key not in HOTKEY_SPECIAL_KEYS:
        raise ValueError("主按键只支持单个字符或 space/enter/tab/esc")

    return modifiers, primary_key


def normalize_hotkey(hotkey_str: str) -> str:
    modifiers, primary_key = parse_hotkey(hotkey_str)
    return "+".join([*modifiers, primary_key])


def to_pynput_hotkey(hotkey_str: str) -> str:
    modifiers, primary_key = parse_hotkey(hotkey_str)
    key_tokens = [f"<{modifier}>" for modifier in modifiers]
    if primary_key in HOTKEY_SPECIAL_KEYS:
        key_tokens.append(f"<{primary_key}>")
    else:
        key_tokens.append(primary_key)
    return "+".join(key_tokens)


def resolve_remote_dir(remote_dir: str, remote_home: str) -> str:
    cleaned = (remote_dir or "").strip().replace("\\", "/")
    if not cleaned:
        cleaned = DEFAULT_CONFIG["image"]["remote_dir"]

    if cleaned == "~":
        return remote_home
    if cleaned.startswith("~/"):
        return posixpath.normpath(posixpath.join(remote_home, cleaned[2:]))
    if cleaned.startswith("/"):
        return posixpath.normpath(cleaned)
    return posixpath.normpath(posixpath.join(remote_home, cleaned))


def is_placeholder_remote_config(remote_config: dict) -> bool:
    placeholder_values = {"192.168.1.100", "your_username", "your_password"}
    return any(
        (remote_config.get(key, "") or "").strip() in placeholder_values
        for key in ("host", "username", "password")
    )


def quote_remote_path(path: str) -> str:
    return "'" + path.replace("'", "'\"'\"'") + "'"


def load_config() -> dict:
    _require_dependency(yaml, "PyYAML")
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return _merge_dict(DEFAULT_CONFIG, yaml.safe_load(f) or {})
    return deepcopy(DEFAULT_CONFIG)


def save_config(config: dict):
    _require_dependency(yaml, "PyYAML")
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        yaml.dump(_merge_dict(DEFAULT_CONFIG, config), f, allow_unicode=True, sort_keys=False)
        f.flush()
        os.fsync(f.fileno())


# ============ 图像处理 ============

def get_clipboard_image_data() -> tuple[bytes | None, str | None]:
    """从剪贴板获取图片数据"""
    clipboard_payload = None
    try:
        if ImageGrab is not None:
            clipboard_payload = ImageGrab.grabclipboard()
    except Exception as e:
        print(f"读取剪贴板图片失败: {e}")

    try:
        if Image is not None and isinstance(clipboard_payload, Image.Image):
            output = BytesIO()
            clipboard_payload.save(output, format="PNG")
            return output.getvalue(), None

        if isinstance(clipboard_payload, list):
            for file_path in clipboard_payload:
                if os.path.isfile(file_path):
                    ext = os.path.splitext(file_path)[1].lower()
                    if ext in [".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"]:
                        with open(file_path, "rb") as f:
                            return f.read(), file_path

        if win32clipboard is None:
            return None, None

        win32clipboard.OpenClipboard()
        if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_HDROP):
            files = win32clipboard.GetClipboardData(win32clipboard.CF_HDROP)
            file_paths = files if isinstance(files, (list, tuple)) else [files]
            for file_path in file_paths:
                if os.path.isfile(file_path):
                    ext = os.path.splitext(file_path)[1].lower()
                    if ext in [".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"]:
                        with open(file_path, "rb") as f:
                            return f.read(), file_path
        return None, None

    except Exception as e:
        print(f"读取剪贴板失败: {e}")
        return None, None
    finally:
        if win32clipboard is not None:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass


def convert_to_png(image_data: bytes, original_path: str = None) -> bytes:
    """将图片数据转换为PNG格式"""
    _require_dependency(Image, "Pillow")
    if original_path:
        ext = os.path.splitext(original_path)[1].lower()
        if ext == ".png":
            return image_data

    try:
        img = Image.open(BytesIO(image_data))
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        output = BytesIO()
        img.save(output, format="PNG")
        return output.getvalue()
    except Exception:
        return image_data


# ============ SSH上传 ============

class ImageUploader:
    def __init__(self, config: dict):
        self.remote_home = None
        self.update_config(config)

    def update_config(self, config: dict):
        self.config = _merge_dict(DEFAULT_CONFIG, config)
        self.remote_home = None

    def _validate_remote_config(self) -> str | None:
        remote_config = self.config["remote"]
        host = remote_config["host"].strip()
        username = remote_config["username"].strip()
        password = remote_config.get("password", "")
        key_path = remote_config.get("key_path", "").strip()

        if not host or not username:
            return "SSH 主机地址和用户名不能为空"
        if is_placeholder_remote_config(remote_config):
            return "当前仍是示例配置，请先在设置里填写真实的 Mac SSH 地址、用户名和密码/密钥"
        if not password and not key_path:
            return "请填写 SSH 密码，或提供有效的密钥路径"
        return None

    def _format_upload_error(self, error: Exception, host: str, port: int) -> str:
        ssh_exception = getattr(paramiko, "ssh_exception", None)
        if ssh_exception:
            if isinstance(error, ssh_exception.AuthenticationException):
                return f"SSH 认证失败: {host}:{port}，请检查用户名、密码或密钥"
            if isinstance(error, ssh_exception.NoValidConnectionsError):
                return f"无法连接到 {host}:{port}，请检查 IP/端口，以及 Mac 是否开启“远程登录”"
            if isinstance(error, ssh_exception.SSHException):
                message = str(error)
                if "Error reading SSH protocol banner" in message:
                    return f"{host}:{port} 没有返回有效的 SSH 响应，请确认这是 SSH 端口，并在 Mac 上开启“远程登录”"
                return f"SSH 握手失败: {message}"
        if isinstance(error, socket.gaierror):
            return f"无法解析主机名 {host}，请检查地址是否填写正确"
        if isinstance(error, TimeoutError):
            return f"连接 {host}:{port} 超时，请检查网络、端口和防火墙"
        if isinstance(error, OSError):
            return f"无法连接到 {host}:{port}: {error}"
        return str(error)

    def _get_remote_home(self, ssh) -> str:
        if self.remote_home:
            return self.remote_home

        stdin, stdout, stderr = ssh.exec_command('printf %s "$HOME"')
        del stdin
        home = stdout.read().decode("utf-8").strip()
        if not home:
            raise RuntimeError("无法获取远程 HOME 目录")
        self.remote_home = home
        return home

    def _ensure_remote_dir(self, sftp, remote_dir: str):
        current = "/" if remote_dir.startswith("/") else ""
        for part in [part for part in remote_dir.split("/") if part]:
            current = posixpath.join(current, part) if current else part
            try:
                sftp.stat(current)
            except OSError:
                sftp.mkdir(current)

    def upload(self, image_data: bytes) -> str | None:
        _require_dependency(paramiko, "paramiko")
        remote_config = self.config["remote"]
        image_config = self.config["image"]

        host = remote_config["host"].strip()
        port = int(remote_config["port"])
        username = remote_config["username"].strip()
        password = remote_config.get("password", "")
        key_path = remote_config.get("key_path", "").strip()

        validation_error = self._validate_remote_config()
        if validation_error:
            print(f"上传失败: {validation_error}")
            return None

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{image_config['filename_prefix']}_{timestamp}_{uuid.uuid4().hex[:8]}.png"

        ssh = None
        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            connect_args = {
                "hostname": host,
                "port": port,
                "username": username,
                "timeout": 10,
                "banner_timeout": 10,
                "auth_timeout": 10,
            }

            if key_path:
                expanded_key_path = os.path.expanduser(key_path)
                if not os.path.exists(expanded_key_path):
                    print(f"上传失败: SSH 密钥不存在: {expanded_key_path}")
                    return None
                connect_args["key_filename"] = expanded_key_path
                if password:
                    connect_args["password"] = password
            else:
                connect_args["password"] = password

            ssh.connect(**connect_args)

            sftp = ssh.open_sftp()
            remote_dir = resolve_remote_dir(image_config["remote_dir"], self._get_remote_home(ssh))
            self._ensure_remote_dir(sftp, remote_dir)
            remote_path = posixpath.join(remote_dir, filename)

            with sftp.file(remote_path, 'wb') as f:
                f.write(image_data)

            sftp.close()
            return remote_path

        except Exception as e:
            print(f"上传失败: {self._format_upload_error(e, host, port)}")
            return None
        finally:
            if ssh:
                ssh.close()


# ============ 键盘模拟 ============

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", INPUT_UNION),
    ]


SendInput = USER32.SendInput
SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
SendInput.restype = wintypes.UINT


def _create_unicode_input(char: str, key_up: bool) -> INPUT:
    return INPUT(
        type=INPUT_KEYBOARD,
        union=INPUT_UNION(
            ki=KEYBDINPUT(
                wVk=0,
                wScan=ord(char),
                dwFlags=KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if key_up else 0),
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def _send_unicode_char(char: str):
    inputs = (INPUT * 2)(
        _create_unicode_input(char, key_up=False),
        _create_unicode_input(char, key_up=True),
    )
    sent = SendInput(len(inputs), inputs, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        last_error = ctypes.get_last_error()
        raise ctypes.WinError(last_error if last_error else 87)


def type_string(text: str):
    """使用原生 Unicode 输入，避免中文输入法干扰英文路径输入"""
    time.sleep(0.15)
    for char in text:
        _send_unicode_char(char)
        time.sleep(0.002)


# ============ 核心逻辑 ============

class Clip2Remote:
    def __init__(self):
        self.config = load_config()
        self.uploader = ImageUploader(self.config)
        self.hotkey = None
        self.listener = None
        self.refresh_hotkey()

    def refresh_hotkey(self):
        from pynput import keyboard

        hotkey_text = normalize_hotkey(self.config["hotkey"]["trigger"])
        self.config["hotkey"]["trigger"] = hotkey_text
        self.hotkey = keyboard.HotKey(
            keyboard.HotKey.parse(to_pynput_hotkey(hotkey_text)),
            self._on_hotkey_activate,
        )

    def _on_hotkey_activate(self):
        threading.Thread(target=self.process, daemon=True).start()

    def process(self):
        """执行完整流程"""
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] 开始处理...")

        image_data, original_path = get_clipboard_image_data()
        if not image_data:
            print("未检测到图片")
            return False

        print(f"已获取图片: {len(image_data)} bytes")

        png_data = convert_to_png(image_data, original_path)
        remote_path = self.uploader.upload(png_data)

        if not remote_path:
            print("上传失败")
            return False

        formatted_path = quote_remote_path(remote_path)
        print(f"已上传: {formatted_path}")
        type_string(formatted_path)
        print("路径已输入")
        return True

    def start_listener(self):
        from pynput import keyboard

        def on_press(key):
            if self.listener and self.hotkey:
                self.hotkey.press(self.listener.canonical(key))

        def on_release(key):
            if self.listener and self.hotkey:
                self.hotkey.release(self.listener.canonical(key))

        self.listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        self.listener.start()

    def stop_listener(self):
        if self.listener:
            self.listener.stop()
            self.listener = None


# ============ 设置窗口 ============

class SettingsWindow:
    def __init__(self, parent_app, config: dict):
        self.parent_app = parent_app
        self.config = _merge_dict(DEFAULT_CONFIG, config)
        self.window = tk.Toplevel()
        self.window.title("设置")
        self.window.geometry("560x520")
        self.window.minsize(560, 520)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self._on_close)
        self.window.bind("<Destroy>", self._on_destroy)
        self._create_widgets()
        self._load_values()
        self._show()

    def _on_close(self):
        self.parent_app.clear_settings_window()
        if self.recording:
            self._stop_recording()
        if self.window.winfo_exists():
            self.window.destroy()

    def _on_destroy(self, event):
        if event.widget == self.window:
            self.parent_app.clear_settings_window()

    def is_open(self) -> bool:
        return bool(self.window and self.window.winfo_exists())

    def _show(self):
        self.window.update_idletasks()
        self.window.deiconify()
        self.window.lift()
        try:
            self.window.attributes("-topmost", True)
            self.window.after(300, lambda: self.window.attributes("-topmost", False))
        except tk.TclError:
            pass
        width = self.window.winfo_width()
        height = self.window.winfo_height()
        x = max((self.window.winfo_screenwidth() - width) // 2, 50)
        y = max((self.window.winfo_screenheight() - height) // 3, 50)
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        self.window.focus_force()

    def _create_widgets(self):
        notebook = ttk.Notebook(self.window)
        notebook.pack(fill='both', expand=True, padx=10, pady=10)

        # 远程设置页
        remote_frame = ttk.Frame(notebook)
        notebook.add(remote_frame, text="远程连接")
        self._create_remote_page(remote_frame)

        # 快捷键页
        hotkey_frame = ttk.Frame(notebook)
        notebook.add(hotkey_frame, text="快捷键")
        self._create_hotkey_page(hotkey_frame)

        # 通用设置页
        general_frame = ttk.Frame(notebook)
        notebook.add(general_frame, text="通用")
        self._create_general_page(general_frame)

        # 按钮
        btn_frame = ttk.Frame(self.window)
        btn_frame.pack(fill='x', side='bottom', padx=14, pady=(0, 14))

        ttk.Separator(self.window, orient="horizontal").pack(fill="x", side="bottom", padx=10, pady=(0, 10))
        ttk.Button(btn_frame, text="保存", command=self._save).pack(side='right', padx=6, ipadx=12)
        ttk.Button(btn_frame, text="取消", command=self._on_close).pack(side='right')

    def _create_remote_page(self, parent):
        ttk.Label(parent, text="SSH 连接信息", font=('', 10, 'bold')).pack(anchor='w', pady=(10, 5))

        ttk.Label(parent, text="主机地址:").pack(anchor='w', pady=(10, 0))
        self.host_var = tk.StringVar()
        ttk.Entry(parent, textvariable=self.host_var, width=40).pack(fill='x', padx=20)

        ttk.Label(parent, text="端口:").pack(anchor='w', pady=(10, 0))
        self.port_var = tk.IntVar(value=22)
        ttk.Entry(parent, textvariable=self.port_var, width=40).pack(fill='x', padx=20)

        ttk.Label(parent, text="用户名:").pack(anchor='w', pady=(10, 0))
        self.username_var = tk.StringVar()
        ttk.Entry(parent, textvariable=self.username_var, width=40).pack(fill='x', padx=20)

        ttk.Label(parent, text="密码:").pack(anchor='w', pady=(10, 0))
        self.password_var = tk.StringVar()
        ttk.Entry(parent, textvariable=self.password_var, show='*', width=40).pack(fill='x', padx=20)

        ttk.Label(parent, text="密钥路径 (可选):").pack(anchor='w', pady=(10, 0))
        self.key_path_var = tk.StringVar()
        key_frame = ttk.Frame(parent)
        ttk.Entry(key_frame, textvariable=self.key_path_var, width=35).pack(side='left', fill='x', expand=True)
        ttk.Button(key_frame, text="浏览...", command=self._browse_key).pack(side='right', padx=(5, 0))
        key_frame.pack(fill='x', padx=20)

        ttk.Label(parent, text="远程目录:").pack(anchor='w', pady=(10, 0))
        self.remote_dir_var = tk.StringVar(value="~/clipboard_images/")
        ttk.Entry(parent, textvariable=self.remote_dir_var, width=40).pack(fill='x', padx=20)

    def _create_hotkey_page(self, parent):
        ttk.Label(parent, text="触发快捷键", font=('', 10, 'bold')).pack(anchor='w', pady=(10, 5))

        self.hotkey_var = tk.StringVar(value=self.config.get("hotkey", {}).get("trigger", "ctrl+shift+v"))
        self.recording = False
        self.recording_listener = None
        self.recording_keys = set()
        self.hotkey_listener_paused = False
        self.recording_after_id = None

        hotkey_frame = ttk.Frame(parent)

        self.hotkey_entry = ttk.Entry(hotkey_frame, textvariable=self.hotkey_var, width=25)
        self.hotkey_entry.pack(side='left', pady=20, padx=(0, 10))
        self._hotkey_entry_state = "normal"

        self.record_btn = ttk.Button(hotkey_frame, text="点击后按快捷键", command=self._start_recording)
        self.record_btn.pack(side='left', pady=20)

        hotkey_frame.pack()

        self.status_label = ttk.Label(parent, text="", foreground="blue")
        self.status_label.pack()

        ttk.Button(parent, text="测试快捷键", command=self._test_hotkey).pack(pady=10)

    def _start_recording(self):
        if self.recording:
            self._stop_recording()
            return

        if self.parent_app.clip.listener:
            self.parent_app.clip.stop_listener()
            self.hotkey_listener_paused = True

        self.recording = True
        self.recording_keys = set()
        self._hotkey_entry_state = str(self.hotkey_entry.cget("state"))
        self.hotkey_entry.configure(state="readonly")
        self.record_btn.config(text="录制中... 按ESC结束")
        self.status_label.config(text="请在当前窗口按下快捷键组合...")
        self.record_btn.focus_set()
        self.recording_after_id = self.window.after(30, self._poll_recording_hotkey)

    def _stop_recording(self):
        self.recording = False
        self.record_btn.config(text="点击后按快捷键")
        if self.recording_after_id is not None:
            self.window.after_cancel(self.recording_after_id)
            self.recording_after_id = None
        self.hotkey_entry.configure(state=self._hotkey_entry_state)
        if self.hotkey_listener_paused and not self.parent_app.clip.listener:
            self.parent_app.clip.start_listener()
        self.hotkey_listener_paused = False

    def _is_vk_pressed(self, vk_code: int) -> bool:
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk_code) & 0x8000)

    def _poll_recording_hotkey(self):
        if not self.recording:
            self.recording_after_id = None
            return

        if self._is_vk_pressed(VK_ESCAPE):
            self.status_label.config(text="已取消录制")
            self._stop_recording()
            return

        modifiers = []
        if self._is_vk_pressed(VK_CONTROL):
            modifiers.append("ctrl")
        if self._is_vk_pressed(VK_SHIFT):
            modifiers.append("shift")
        if self._is_vk_pressed(VK_MENU):
            modifiers.append("alt")

        primary_key = None
        for vk_code, key_name in RECORDABLE_PRIMARY_KEYS.items():
            if self._is_vk_pressed(vk_code):
                primary_key = key_name
                break

        if primary_key and modifiers:
            combo = "+".join([*modifiers, primary_key])
            self._apply_recorded_hotkey(combo)
            return

        if modifiers:
            self.status_label.config(text=f"已按下: {'+'.join(modifiers)}")
        else:
            self.status_label.config(text="请在当前窗口按下快捷键组合...")

        self.recording_after_id = self.window.after(30, self._poll_recording_hotkey)

    def _apply_recorded_hotkey(self, combo: str):
        normalized = normalize_hotkey(combo)
        self.hotkey_var.set(normalized)
        self.status_label.config(text=f"已录制: {normalized}")
        self._stop_recording()

    def _create_general_page(self, parent):
        ttk.Label(parent, text="启动选项", font=('', 10, 'bold')).pack(anchor='w', pady=(10, 5))

        self.auto_start_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(parent, text="开机自动启动", variable=self.auto_start_var).pack(anchor='w', padx=20, pady=5)

        ttk.Button(parent, text="测试上传", command=self._test_upload).pack(pady=20)

    def _browse_key(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(title="选择SSH密钥", filetypes=[("All Files", "*")])
        if path:
            self.key_path_var.set(path)

    def _test_hotkey(self):
        try:
            self.hotkey_var.set(normalize_hotkey(self.hotkey_var.get()))
            messagebox.showinfo("测试", "快捷键格式正确!")
        except ValueError as e:
            messagebox.showinfo("测试", f"格式错误: {e}")

    def _test_upload(self):
        image_data, _ = get_clipboard_image_data()
        if not image_data:
            messagebox.showwarning("测试", "请先复制一张图片到剪贴板")
            return

        test_config = self._collect_form_config(validate_hotkey=False)
        uploader = ImageUploader(test_config)
        path = uploader.upload(convert_to_png(image_data))
        if path:
            messagebox.showinfo("测试", f"上传成功!\n{path}")
        else:
            messagebox.showerror("测试", "上传失败，请检查配置")

    def _load_values(self):
        r = self.config.get("remote", {})
        self.host_var.set(r.get("host", ""))
        self.port_var.set(r.get("port", 22))
        self.username_var.set(r.get("username", ""))
        self.password_var.set(r.get("password", ""))
        self.key_path_var.set(r.get("key_path", ""))
        self.remote_dir_var.set(self.config.get("image", {}).get("remote_dir", "~/clipboard_images/"))
        self.hotkey_var.set(self.config.get("hotkey", {}).get("trigger", "ctrl+shift+v"))
        self.auto_start_var.set(self.config.get("general", {}).get("auto_start", False))

    def _collect_form_config(self, validate_hotkey: bool = True) -> dict:
        updated_config = _merge_dict(DEFAULT_CONFIG, self.config)
        updated_config["remote"] = {
            "host": self.host_var.get().strip(),
            "port": self.port_var.get(),
            "username": self.username_var.get().strip(),
            "password": self.password_var.get(),
            "key_path": self.key_path_var.get().strip(),
        }
        updated_config["image"] = {
            "remote_dir": self.remote_dir_var.get().strip(),
            "filename_prefix": updated_config.get("image", {}).get("filename_prefix", "clip"),
        }
        hotkey_value = self.hotkey_var.get().strip().lower()
        if validate_hotkey:
            hotkey_value = normalize_hotkey(hotkey_value)
        else:
            hotkey_value = self.config.get("hotkey", {}).get("trigger", DEFAULT_CONFIG["hotkey"]["trigger"])
        updated_config["hotkey"] = {
            "trigger": hotkey_value,
        }
        updated_config["general"] = {
            "auto_start": self.auto_start_var.get(),
        }
        return updated_config

    def _config_summary(self, config: dict) -> str:
        remote = config.get("remote", {})
        image = config.get("image", {})
        general = config.get("general", {})
        password_present = bool(remote.get("password"))
        key_present = bool(remote.get("key_path"))
        return (
            f"host={remote.get('host', '')!r}, "
            f"port={remote.get('port', 22)!r}, "
            f"username={remote.get('username', '')!r}, "
            f"password={'***' if password_present else ''!r}, "
            f"key_path={'***' if key_present else ''!r}, "
            f"remote_dir={image.get('remote_dir', '')!r}, "
            f"hotkey={config.get('hotkey', {}).get('trigger', '')!r}, "
            f"auto_start={general.get('auto_start', False)!r}"
        )

    def _save(self):
        try:
            self.config = self._collect_form_config()
            print(f"准备保存配置到: {CONFIG_FILE}", flush=True)
            print(f"保存配置: {self._config_summary(self.config)}", flush=True)
            save_config(self.config)
            reloaded_config = load_config()
            print(f"回读配置: {self._config_summary(reloaded_config)}", flush=True)
            self.parent_app.update_config(reloaded_config)
            self.config = reloaded_config
            self._on_close()
            messagebox.showinfo("保存", "设置已保存!")
        except Exception as e:
            print(f"保存设置失败: {e}", flush=True)
            messagebox.showerror("保存失败", str(e))


# ============ 开机启动 ============

def set_auto_start(enable: bool):
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)

    if enable:
        if getattr(sys, "frozen", False):
            launch_cmd = f'"{sys.executable}"'
        else:
            launch_cmd = f'"{sys.executable}" "{os.path.abspath(__file__)}"'
        winreg.SetValueEx(key, "Clip2Remote", 0, winreg.REG_SZ, launch_cmd)
    else:
        try:
            winreg.DeleteValue(key, "Clip2Remote")
        except FileNotFoundError:
            pass

    winreg.CloseKey(key)


# ============ 系统托盘 ============

def create_tray_icon() -> Any:
    _require_dependency(Image, "Pillow")
    _require_dependency(ImageDraw, "Pillow")
    img = Image.new('RGB', (64, 64), color='#4A90D9')
    draw = ImageDraw.Draw(img)
    draw.polygon([(32, 10), (50, 35), (40, 35), (40, 54), (24, 54), (24, 35), (14, 35)], fill='white')
    return img


class TrayApp:
    def __init__(self):
        _require_dependency(pystray, "pystray")
        self.config = load_config()
        self.clip = Clip2Remote()
        self.running = True
        self.shutting_down = False
        self.settings_window = None

        # 自动启动
        if self.config.get("general", {}).get("auto_start"):
            set_auto_start(True)

        # 消息队列用于线程通信
        self.action_queue = queue.Queue()

        # 创建托盘
        self.icon = pystray.Icon(
            "clip2remote",
            create_tray_icon(),
            "Clip2Remote",
            menu=Menu(
                Item("设置", self._on_settings),
                Item("退出", self._on_quit),
            )
        )

    def update_config(self, config: dict):
        self.config = _merge_dict(DEFAULT_CONFIG, config)
        self.clip.config = self.config
        self.clip.refresh_hotkey()
        self.clip.uploader.update_config(self.config)
        set_auto_start(self.config.get("general", {}).get("auto_start", False))

    def _on_settings(self, icon=None, item=None):
        """托盘菜单点击 - 通过队列发送到主线程"""
        print("托盘菜单: 打开设置", flush=True)
        self.action_queue.put("settings")

    def clear_settings_window(self):
        """窗口关闭时清除引用"""
        self.settings_window = None

    def _on_quit(self, icon=None, item=None):
        """托盘菜单点击退出"""
        print("托盘菜单: 退出程序", flush=True)
        self.action_queue.put("quit")

    def _shutdown(self):
        if self.shutting_down:
            return

        self.shutting_down = True
        self.running = False

        if self.settings_window and self.settings_window.is_open():
            try:
                self.settings_window._on_close()
            except Exception as e:
                print(f"关闭设置窗口失败: {e}", flush=True)
        self.settings_window = None

        try:
            self.clip.stop_listener()
        except Exception as e:
            print(f"停止快捷键监听失败: {e}", flush=True)

        try:
            self.icon.stop()
        except Exception as e:
            print(f"停止托盘图标失败: {e}", flush=True)

        if hasattr(self, "window") and self.window.winfo_exists():
            self.window.after_idle(self.window.quit)
            self.window.after_idle(self.window.destroy)

    def _process_queue(self):
        """处理消息队列 - 由 Tk 定时调用"""
        try:
            while True:
                action = self.action_queue.get_nowait()
                if action == "settings":
                    try:
                        print("主线程: 处理设置窗口", flush=True)
                        if self.settings_window is None or not self.settings_window.is_open():
                            self.settings_window = SettingsWindow(self, self.config)
                        else:
                            self.settings_window._show()
                    except Exception as e:
                        print(f"打开设置窗口失败: {e}")
                elif action == "quit":
                    self._shutdown()
                    return
        except queue.Empty:
            pass

        # 继续监听
        if self.running:
            self.window.after(100, self._process_queue)

    def run(self):
        print("Clip2Remote 已启动")
        print(f"快捷键: {self.config['hotkey']['trigger']}")
        print("右键托盘图标 → 设置 / 退出")

        self.clip.start_listener()

        # 创建隐藏的 Tk 窗口作为主消息循环
        self.window = tk.Tk()
        self.window.withdraw()  # 隐藏主窗口
        self.window.protocol("WM_DELETE_WINDOW", self._shutdown)

        # 定期检查队列
        self.window.after(100, self._process_queue)

        # 在单独线程运行 pystray
        def run_icon():
            self.icon.run()

        icon_thread = threading.Thread(target=run_icon, daemon=True)
        icon_thread.start()

        # 运行 Tk 消息循环
        self.window.mainloop()


# ============ 入口 ============

def main():
    missing = []
    if yaml is None:
        missing.append("PyYAML")
    if paramiko is None:
        missing.append("paramiko")
    if win32clipboard is None:
        missing.append("pywin32")
    if Image is None or ImageDraw is None or ImageGrab is None:
        missing.append("Pillow")
    if pystray is None:
        missing.append("pystray")

    if missing:
        msg = "缺少运行依赖: " + ", ".join(missing)
        try:
            messagebox.showerror("Clip2Remote", msg)
        except tk.TclError:
            print(msg)
        return

    app = TrayApp()
    app.run()


if __name__ == "__main__":
    main()
