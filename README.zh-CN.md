# Clip2Remote

Clip2Remote 是一个 Windows 托盘应用：它会把剪贴板中的图片上传到远程 macOS 主机，然后把上传后的远程文件路径自动输入到当前聚焦的输入框中。

[English README](./README.md)

## 功能特性

- 常驻 Windows 系统托盘，无主窗口
- 支持截图剪贴板和复制的图片文件
- 通过 SSH / SFTP 上传图片到远程 Mac
- 将上传后的远程路径自动输入到当前活动窗口
- 可配置全局快捷键
- 支持开机自启动

## 环境要求

- Windows 10 或更新版本
- 已开启 SSH 的 macOS 主机
- 若运行源码，需 Python 3.12+
- 目标 Mac 上有可用的 SSH 账号

## Mac 端准备

1. 打开 `系统设置`
2. 进入 `通用` -> `共享`
3. 开启 `远程登录`
4. 记下 Mac 的 IP、SSH 用户名，以及密码或密钥

## 快速开始

### 方式一：直接使用打包好的程序

运行 `dist\\clip2remote\\clip2remote.exe`。

### 方式二：从源码运行

```powershell
uv sync
uv run .\main.py
```

如果你不使用 `uv`，也可以手动创建虚拟环境后安装 `requirements.txt` 中的依赖。

## 配置说明

右键托盘图标，选择 `设置`。

### 远程连接

- `Host`：目标 Mac 的 IP 或主机名
- `Port`：SSH 端口，通常是 `22`
- `Username`：macOS 用户名
- `Password`：SSH 登录密码
- `Key path`：可选的私钥路径
- `Remote directory`：远程保存目录

### 快捷键

- 默认值：`ctrl+shift+v`
- 必须包含至少一个修饰键和一个主按键

### 通用设置

- `Auto start`：Windows 登录后自动启动

## 使用流程

1. 复制截图或图片文件
2. 聚焦目标输入框、终端或编辑器
3. 按下配置好的快捷键
4. 程序上传图片到远程 Mac
5. 程序将带引号的远程路径输入到当前窗口

## 开发说明

### 运行测试

```powershell
python -m unittest tests.test_main
python .\test_clipboard.py
```

### 打包 EXE

推荐使用 `uv`：

```powershell
uv run --with pyinstaller pyinstaller .\clip2remote.spec --clean
```

输出文件：

- `dist\\clip2remote\\clip2remote.exe`

## 项目结构

- `main.py`：主程序逻辑
- `config.yaml`：运行时配置模板
- `tests/test_main.py`：基础回归测试
- `clip2remote.spec`：PyInstaller 打包配置
- `build.bat`：Windows 打包辅助脚本

## 说明

- 触发快捷键时，目标窗口必须保持焦点
- 自动输入的路径会带单引号，方便在 shell 中安全粘贴
- 程序会自动递归创建远程目录
