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
| 重试 | 超时提示或「任务记录」里的「重试」按钮 |

### 本机快速打开应用

在「设置 → 桌面控制」开启「在本机打开或切换常用应用」（默认开启）。操作设备为 Windows、语音暂停且当前没有任务时，输入「打开微信」「启动计算器」或「切换到 Chrome」可以直接执行。这个入口不启动模型服务、不截图，也不向模型提交指令。任务记录显示本机处理耗时。

支持微信、飞书、QQ、钉钉、Chrome、Edge、Firefox、计算器、记事本、画图、系统设置和文件资源管理器。第三方应用依赖可识别的开始菜单快捷方式。优先切换已有窗口，「切换到」只查找已打开的窗口。程序会检查目标是否到达前台，无法确认时会提示检查，不会自动重复启动。

### 本机识别和多步指令

在「设置 → 桌面控制」可单独关闭「在本机识别窗口文字并执行多步指令」。它默认随本机打开应用功能一起启用。适用于语音暂停、没有其他任务时输入的完整中文指令，最多连续处理三个应用，每个应用最多执行四步。

| 可以输入 | 本机操作 |
| --- | --- |
| 打开计算器，放到右半屏，再计算12×7 | 调整窗口，用标准计算器的按钮运算并读回结果。支持两个最多八位的非负整数做一次四则运算 |
| 把微信窗口放到左半屏，再把记事本放到右半屏 | 对已经打开的窗口执行分屏，并核对位置 |
| 打开记事本，读取窗口文字 | 只截取目标窗口，用 Windows OCR 识别。无可用文字时尝试读取可见控件名称 |
| 切换到计算器，查找文字「标准」 | 在窗口中查找文字。也可用「等待出现」短暂等待文字出现 |
| 打开微信，搜索「小张」 | 只填写唯一、可编辑且为空的搜索框，读回核对，不按回车。依赖微信、飞书、QQ 或钉钉提供可访问的控件 |

完整匹配后才会开始本机操作，不调用模型。窗口失焦、用户停止或控件无法确认时，后续步骤停止，不把剩余操作自动交给模型重试。窗口文字只显示在本机回复中。窗口截图需要支持 `ImageGrab.grab(window=...)` 的 Pillow 版本（已用 Pillow 13 验证），文字识别需要相应语言的 Windows OCR。

未匹配的指令和语音任务沿用原流程，可能向配置的模型发送屏幕和指令。对模型给出的单独等待步骤，Quick 会在部分桌面操作后检查画面变化。若画面明显改变并趋于稳定，可以提前结束等待，复用最后一帧。用户明确指定时长、画面不变或持续变化时，保留原有等待。

### 等待和重试

悬浮条显示当前阶段和已用时间。等待模型 10 秒后，计时会变色。每一步等待首个正文片段的上限取自 `config.toml` 的 `[llm].timeout_s`，默认 60 秒。保活消息不会重置计时。开始收到正文后解除首字时限。每次规划请求也有独立的等待上限，多步任务可以持续更久。

如果最近一次文字任务在第一步收到正文前失败，可以点「重试」重新发送原指令。程序不会自动重试。点击后会读取当前屏幕，保留输入框中的草稿。手动停止、已收到部分输出或已开始操作的任务不提供直接重试。请先核对桌面，再决定是否重新提交。

动作成功且执行模型已报告完成时，悬浮条会显示「操作已执行，正在复核」。如果这时复核服务超时或返回 HTTP 错误，保留原回复，任务记录标为「已执行 · 未复核」。若执行模型尚未报告完成，记录为「结果待确认」。两种情况都不会自动重做。

需要在更新后保持隐藏时，可用 `app.py --start-hidden` 启动到托盘。单击托盘图标即可恢复。

## Running from source

Use the PowerShell commands above from the checkout root. The first command prepares the original Windows environment. The second installs PySide6 and the Windows OCR and UI Automation bindings in an isolated directory. The last opens the Qt Quick bar. Use `--start-hidden` to launch in the tray.

The microphone starts paused. Select a vision model and endpoint in Settings before submitting requests. A cloud provider can receive screen images and instructions. Both clients use the same settings file.

Click **−** to stop the current task, pause voice input and hide to the tray. Click the tray icon to restore. **Ctrl+Alt+M** toggles visibility, with **Ctrl+Alt+F9** as a fallback. Click **×** on the bar to quit. The tray menu also offers Quit.

### Local app commands

With Windows selected, voice paused and no active task, try **Open Calculator** or **Switch to WeChat**. Direct commands reuse an existing window first. Switch-only commands never launch a missing app. History shows the local duration. Foreground verification can fail if Windows blocks focus changes. Quick reports the result without launching twice.

Opening an app directly skips screen capture and model requests. Disable it under **Desktop → Open or switch supported apps locally**. The separate local workflow switch enables the Chinese examples above, including window placement, standard Calculator, reading or finding text and filling an empty search field without pressing Enter. Quick parses the entire command before acting. It measures the target window, uses Windows OCR on that window only and can read accessible labels when needed. Focus loss or ambiguous input controls stop local execution. No model receives the local result.

Unmatched instructions and speech retain the standard model workflow. With passive capture paused, Quick can shorten a standalone model wait after a visible transition settles. Explicitly timed requests keep their original wait. The public DeepSeek API skips the initial proxy and vLLM metadata probes. Custom endpoints retain discovery.

### Waiting and retrying

The bar shows elapsed time for the current phase. The model wait indicator changes color after 10 seconds. Quick opts into the `action_wait` session capability. Each action request has until `[llm].timeout_s` (60 seconds by default) to return its first content, regardless of keep-alives. Each planning request gets a separate deadline. Other clients retain their existing timeouts.

**Retry** appears on the failure notice and in History for the latest typed request if it failed before the first step produced any output. It sends the original instruction once against the current screen and preserves drafts. Nothing is replayed automatically. Check the desktop before resubmitting a stopped or partially executed task.

An unavailable verifier after successful actions and a final `done` preserves the reply and shows **Executed · not verified** in History. A partial run without a completion signal shows **Check result**. Neither offers immediate retry.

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
