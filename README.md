# Clip2Remote

Clip2Remote is a Windows tray app that uploads an image from the clipboard to a remote macOS machine over SSH, then types the uploaded file path into the currently focused input field.

[中文说明 / Chinese documentation](./README.zh-CN.md)

## Features

- Runs in the Windows system tray with no main window
- Supports screenshot clipboard data and copied image files
- Uploads images to a remote macOS host through SSH/SFTP
- Types the uploaded remote path back into the active app
- Configurable global hotkey
- Optional auto-start on Windows login

## Requirements

- Windows 10 or later
- A macOS machine with SSH enabled
- Python 3.12+ for source usage
- An SSH account on the target macOS machine

## macOS Setup

1. Open `System Settings` -> `General` -> `Sharing`
2. Enable `Remote Login`
3. Make sure the Mac IP address, SSH username, and password or key are available

## Quick Start

### Option 1: Use the packaged executable

Run `dist\\clip2remote\\clip2remote.exe`.

### Option 2: Run from source

```powershell
uv sync
uv run .\main.py
```

If you do not use `uv`, create a virtual environment manually and install the dependencies from `requirements.txt`.

## Configuration

Open the tray icon menu and choose `Settings`.

### Remote

- `Host`: IP address or hostname of the target Mac
- `Port`: SSH port, usually `22`
- `Username`: macOS account name
- `Password`: password for SSH authentication
- `Key path`: optional private key path
- `Remote directory`: destination directory on the Mac

### Hotkey

- Default: `ctrl+shift+v`
- Must include at least one modifier key and one primary key

### General

- `Auto start`: launch on Windows sign-in

## Usage Flow

1. Copy a screenshot or an image file
2. Focus the target input field, terminal, or editor
3. Press the configured hotkey
4. The app uploads the image
5. The app types the quoted remote file path into the active window

## Development

### Run tests

```powershell
python -m unittest tests.test_main
python .\test_clipboard.py
```

### Build an executable

Recommended with `uv`:

```powershell
uv run --with pyinstaller pyinstaller .\clip2remote.spec --clean
```

Build output:

- `dist\\clip2remote\\clip2remote.exe`

## Project Layout

- `main.py`: application logic
- `config.yaml`: runtime configuration template
- `tests/test_main.py`: basic regression tests
- `clip2remote.spec`: PyInstaller spec file
- `build.bat`: Windows helper script for packaging

## Notes

- The target window must stay focused when the hotkey is triggered
- The typed path is wrapped in single quotes for shell-safe pasting
- The app creates the remote directory recursively when needed
