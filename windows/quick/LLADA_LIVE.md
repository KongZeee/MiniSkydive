# 在 Windows 上使用 MiniSkydive Quick 和 LLaDA3.0-Live

MiniSkydive 在 Windows 上负责麦克风、扬声器、字幕和桌面操作。另一台机器可以只运行 Live 语音服务。已有的视觉模型继续看屏幕和决策，也可以使用 Agent-Venus 的视觉接口。安装包自带客户端，语音服务和模型权重需单独准备。默认关闭 Live，程序启动时不开麦。

## 先选部署方式

| 使用方式 | 语音设置里的地址 | 能力 |
| --- | --- | --- |
| 官方 Web 服务，推荐 | `ws://127.0.0.1:18884/api/conversation` | 边听边说、打断播报、文字回复、委派桌面任务 |
| 原生 Thinker | `ws://127.0.0.1:18777` | 持续听、文字回复和任务委派，服务不合成语音 |
| 暂时没有服务 | 保留「本地识别」或原来的「远程识别」 | 照常使用原有输入方式 |

语音服务需要独立 WebSocket 地址。视觉模型的 `/v1` 地址和密钥留在「模型连接」。只接入自己信任的服务，语音服务可以发起桌面操作。客户端拒绝带账号、密码、查询参数或片段的地址。跨主机推荐通过 SSH 隧道连接，原生示例没有多用户鉴权。

**硬件选择。** [官方单卡实测](https://github.com/inclusionAI/LLaDA3.0-Live/blob/978590d5b116777609ca4b1b1730cf05d6a43c74/hf/docs/cookbook/llada_live_hf.md#web-demo-on-one-gpu)使用 Linux x86-64、Python 3.12 和支持 BF16 的 NVIDIA H20-3e。Thinker 和 Talker 同驻时，一次短中文回复的 PyTorch 峰值约 26.8 GiB。长对话、驱动和分配器还要留余量，这个数字只代表该次测试。单独的 Talker 支持 CPU。Radeon RX 590 8 GB 不在 [AMD 的 Windows PyTorch 支持清单](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/docs/compatibility/compatibilityrad/windows/windows_compatibility.html)中，建议这类电脑只运行 Windows 客户端。

## 1. 在有合适 GPU 的 Linux 主机启动服务

以下命令按[官方代码版本](https://github.com/inclusionAI/LLaDA3.0-Live/tree/978590d5b116777609ca4b1b1730cf05d6a43c74)和[权重版本](https://huggingface.co/inclusionAI/LLaDA3.0-Live/tree/b7a2ee167b7ef057a8708a5daf357c5baaa76d3f)编写。先确认 `nvidia-smi` 能看到所选显卡，驱动兼容官方 PyTorch 的 CUDA 版本。下列安装在独立虚拟环境进行。

```bash
git clone https://github.com/inclusionAI/LLaDA3.0-Live.git
cd LLaDA3.0-Live
git checkout --detach 978590d5b116777609ca4b1b1730cf05d6a43c74
cd hf
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-hf.txt
python -m pip install -r requirements-tts.txt
python -m pip check
export CUDA_VISIBLE_DEVICES=0
python -c 'import torch; assert torch.cuda.is_available() and torch.cuda.is_bf16_supported(); print(torch.cuda.get_device_name(0))'
export MODEL_ROOT="$PWD/weights/LLaDA3.0-Live"
HF_HUB_OFFLINE=0 hf download inclusionAI/LLaDA3.0-Live \
  --revision b7a2ee167b7ef057a8708a5daf357c5baaa76d3f --local-dir "$MODEL_ROOT"
export HF_HUB_OFFLINE=1
python serve_web.py --model-root "$MODEL_ROOT" --port 18884
```

已有完整权重时可将 `MODEL_ROOT` 指向对应目录并跳过下载。保留仓库中 `web/` 与 `hf/` 的相对位置。等终端显示服务地址，保持进程运行。官方 Web 示例只允许一位通话者，连接 MiniSkydive 前请先结束网页上的通话。

如只要文字和任务委派，可以在同一环境改用下面的命令。先停止上一个服务，避免两个进程争用显存。`gui` 提示词负责生成桌面委派。

```bash
python hf_duplex.py --model "$MODEL_ROOT/thinker" --prompt-preset gui --port 18777
```

## 2. 从 Windows 安全连接

如果服务就在运行 MiniSkydive 的系统且回环地址可达，可跳过隧道。服务在另一台机器时，在 Windows PowerShell 中把 `user@gpu-host` 换成自己的 SSH 登录名和主机。首次连接要核对主机指纹。隧道窗口在使用期间保持开启。

```powershell
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:18884:127.0.0.1:18884 user@gpu-host
```

另开 PowerShell 检查 Web 服务。`ready` 为真时可以连接。官方服务会校验 Host 和 Origin，因此隧道两端保持相同的端口。使用 Thinker 时把隧道中的两个 `18884` 都换为 `18777`，跳过 HTTP 检查，直接用应用内「测试连接」。

```powershell
(Invoke-RestMethod 'http://127.0.0.1:18884/api/status').ready
```

## 3. 在 MiniSkydive 中使用

1. 在「设置 → 桌面控制」选择 Windows。在「模型连接」保留可用的视觉模型，用于需要看屏幕的任务。可以先打字测试桌面操作。
2. 打开「设置 → 语音 → LLaDA Live」，填写表格中的地址，点击「测试连接」。此操作只检查服务握手，不开麦、不截图、不执行任务。测试通过只能说明协议兼容。
3. 使用 Web 服务时可选择「播放 Live 语音回复」。建议戴耳机，避免扬声器声音被麦克风重新收进来。按下文选择是否预处理画面，然后点击「保存并应用」。
4. 点击悬浮条麦克风，看到「正在听」后讲话。客户端同时连接语音和桌面服务。开麦后，音频会持续发给 Live，包括停顿。Live 通道不接收截屏或视觉模型密钥。桌面任务按现有设置执行，需要视觉模型时任务内容和截屏可能发给已选择的模型服务。
5. 可以先说「讲一个小故事」，在播报中改口问别的问题。再试「打开记事本，写一行今天的天气，不要保存」。执行中可说「改成写明天的安排」或直接打字提交替代任务。识别到声音时悬浮条提示暂停。普通对话结束会放行旧任务，收到完整的新指令会切换任务。
6. 再点麦克风会断开语音。正常执行中的任务可继续，正在等待改口的任务会停止。按 **Esc** 或点击停止同时结束语音和当前任务。隐藏或退出也会断开语音。要恢复原配置，先关麦，在「语音」选回原识别方式，在「模型连接」切回原来保存的配置并保存。

### 可选的本机画面预处理

在「模型连接」选择已部署的 `Agent-Venus-35BA3B`，地址使用本机回环地址和服务的实际端口。在「语音 → LLaDA Live」启用「开口时预处理画面」。新安装默认关闭该选项。

启用后，桌面执行器空闲时一开口就可能把一帧屏幕发给本机 Agent-Venus，**普通聊天也会触发**。如果本机接口是转发器，画面可能继续转到上游。需要避免这类传输时请关闭该选项。关闭它不影响开口暂停。

只开启画面预处理时，客户端预热图像处理后丢弃返回内容。已有任务运行时跳过这次额外推理。执行任务前会重新获取画面。

### 语音快速操作

在「语音 → LLaDA Live」下先启用「开口时预处理画面」，再启用「语音快速操作」。保存后，点击悬浮条麦克风。关闭快速操作即可恢复每次等待 Live 完整委派的行为。关闭预处理也会停用快速操作。

1. 开麦时加载安装包内的 SenseVoice。它和 LLaDA 共用同一份麦克风输入，不需要重新录音。音频仍持续交给 Live。
2. 说话时，Agent-Venus 可以预先读取可见控件的位置和名称。听到比较条件后，还可能读取同一屏幕上的表格，由本机查找匹配条件的唯一最大值或最小值。每次开口可能产生多次本地视觉请求。未完成的话只用于观察。
3. 说话结束后，本机识别出的明确中文选择、查看等指令可以先于 Live 的回复生效。通常需要约 640 毫秒安静时间来判断句尾，送出操作前还留约 180 毫秒接收紧随其后的改口。长停顿可能被判为句尾。窗口捕获、机器负载和模型响应时间还会影响实际耗时。
4. 新截图需要和预读画面一致才能复用第一次点击的位置。同一面板上连续选择时，每一步都要有上一步的成功记录，并检查变化只发生在刚才选中的控件附近。切页、画面改变或目标不明确时，需要重新判断或停止。调整计数时，程序会读取当前数值，再决定是否还需要点一次。
5. 普通聊天、无法独立理解的改口、敏感操作以及本地不支持的说法，继续等待 Live。说出完整、明确的目标更容易使用快速模式。可以试试「选择月报，然后切换到明细」或「选中面积最大的图形」。快速模式不会自动打开麦克风。

**注意** 语音识别、视觉读数和句尾判断都可能出错。处理支付、账号或其他敏感界面时，建议先关闭麦克风。急停使用 **Esc**，已完成的动作无法撤回。第一步开始操作后，程序仍会核对任务结果。

## 打断和反馈的边界

- 按[官方桌面示例](https://github.com/inclusionAI/LLaDA3.0-Live/tree/978590d5b116777609ca4b1b1730cf05d6a43c74/examples/agent_venus)，每帧上传 400 毫秒、16 kHz 单声道 float32 音频。采集、收包、24 kHz 播放和桌面执行独立进行。分帧时间不等于端到端响应时间。
- 服务发出 `cancel_audio` 时停止旧播报。来自 Live 的委派只接收按序、已闭合的 `delegations`。同一帧的多个目标合并派发，重复序号、普通文字和重复的 `task` 通知不会触发点击。本地已经确认的指令会丢弃同轮迟到的服务端回复。Web 模式要求服务端只预览委派，Windows 客户端负责实际执行。
- 麦克风每 20 毫秒检查一次音量，连续两段超过自适应阈值即暂停后续输入和旧播报，无需等 400 毫秒上传帧或服务端答复。环境噪声可能导致误暂停，声音过小可能漏检。设备缓冲和调度也会影响实际延迟。已经交给 Windows 的点击、输入和发送无法撤销。
- 若旧动作正在退出，只保留最新替代任务。打字提交替代任务会丢弃前一轮待处理语音，保持 Live 连接。未能识别改口时会停止等待中的任务。明确的口头停止确认也会取消旧任务。语音委派可能漏掉或改写长指令，精确文字建议打字，急停请按 **Esc**。
- 以 MiniSkydive 的任务记录和实际窗口结果为准。Live 的口头回应不代表桌面动作成功，客户端不会把任务结果或截屏回传给 Live。

## 常见问题

| 现象 | 检查方法 |
| --- | --- |
| 连接失败或一直连接中 | 等待预热完成，检查端口、隧道和路径，结束其他 Web 通话。不要在语音页使用 HTTP 模型地址。 |
| 握手不兼容 | 核对服务版本、16 kHz、400 毫秒，以及 Web 的 `preview` 模式。 |
| 能说话却没有桌面动作 | 确认选择 Windows、已配置视觉模型，服务使用 `gui` 提示词并输出完整委派。普通聊天内容不会转成点击。 |
| 没有声音 | Thinker 只返回文字。Web 模式检查播放开关、系统默认输出设备和 Talker 是否加载。 |
| 无法打开麦克风 | 检查 Windows 麦克风隐私权限和默认录音设备，再关闭并重开语音。 |
| 语音处理跟不上或连接中断 | 先核对桌面已完成的操作。客户端会丢弃积压音频，连接异常时停止由当前语音会话发起的活动任务。恢复服务后手动重新开麦。 |
