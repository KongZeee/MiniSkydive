# MiniSkydive Quick for Windows

可选的 Windows 前端，沿用原有 Python 后端、WebSocket 协议、模型和本机设置。Qt Quick 使用 Direct3D 11 渲染声波、点击波纹和 AI 光标。Windows 11 开启透明效果后，悬浮条可使用原有的 Windows Composition 玻璃折射层。

## 从源码运行

在本分支的仓库根目录执行以下 PowerShell 命令。已有原版虚拟环境时可跳过第一行。安装需要 64 位 Windows 和 Python 3.11 或 3.12。

```powershell
.\windows\install_windows.bat
.\.venv\Scripts\python.exe -m pip install --target .\windows\quick-packages -r .\windows\quick\requirements.txt
.\.venv\Scripts\pythonw.exe .\windows\quick\app.py
```

启动时语音暂停。首次使用时，在设置中填写支持视觉输入的模型名称和服务地址。使用云端模型时，屏幕画面和指令会发往对应服务。新旧客户端共用本地设置文件，建议一次只运行一个。原版仍可通过 `windows\start_windows.bat` 启动。

| 操作 | 入口 |
| --- | --- |
| 显示或隐藏 | Ctrl+Alt+M，若已占用则尝试 Ctrl+Alt+F9 |
| 隐藏并暂停 | 悬浮条的 − 会请求停止任务、暂停监听并隐藏窗口 |
| 恢复窗口 | 单击托盘图标或再次启动。语音保持暂停 |
| 退出 | 悬浮条的 ×、托盘菜单的「退出」或悬浮条聚焦时按 Ctrl+Q |
| 打开设置 | 调节滑杆图标或 Ctrl+, |
| 停止任务 | Esc 或红色停止按钮 |

## Running from source

Use the PowerShell commands above from the checkout root. The first command prepares the original Windows environment. The second installs PySide6 in an isolated directory. The last opens the Qt Quick bar. The classic launcher and backend remain unchanged.

The microphone starts paused. Select a vision model and endpoint in Settings before submitting requests. A cloud provider can receive screen images and instructions. Both clients use the same settings file.

Click **−** to stop the current task, pause voice input and hide to the tray. Click the tray icon to restore. **Ctrl+Alt+M** toggles visibility, with **Ctrl+Alt+F9** as a fallback. Click **×** on the bar to quit. The tray menu also offers Quit.

## 液态玻璃 / Liquid glass

在设置的「外观」中选择「液态玻璃」。启用 Windows 11 的透明效果后，悬浮条使用原版的 560 × 52 布局、5.5% 黑色底层、五点磨砂采样和双轴折射。文字和图标使用局部阴影。右侧额外保留了隐藏和退出按钮。若系统不支持对应的合成效果，界面会自动切换到可读的深色背景。

Choose **Glass** in Appearance. On Windows 11 with transparency enabled, the Qt foreground sits over the original composition surface. A cached rim and local glyph shadows keep the center clear. Two highlights follow the cursor using the original damped spring. Windows reduced-motion settings disable pointer-driven tilt.

## 动画与界面检查 / Rendering checks

Run these from the repository root. Each check exits automatically, without starting a backend session or requesting microphone access. For native liquid glass, verify that `lens`, `frost` and `clearMaterial` are all true in the report.

```powershell
New-Item -ItemType Directory -Force .\runs\quick-check | Out-Null
Push-Location .\runs\quick-check
try {
    & ..\..\.venv\Scripts\python.exe ..\..\windows\quick\app.py --layout
    & ..\..\.venv\Scripts\python.exe ..\..\windows\quick\app.py --bench
} finally {
    Pop-Location
}
```

`--layout` saves Qt-only previews under `runs/quick-check`. Windows composites the glass background separately. `--bench` drives synthetic waveform, highlight and pointer motion. It writes `perf.json` with the renderer, refresh rate, lens status, frame counts and interval percentiles. Qt's [frameSwapped](https://doc.qt.io/qt-6/qquickwindow.html#frameSwapped) measures frames queued for presentation. Actual display cadence depends on the compositor and GPU load.
