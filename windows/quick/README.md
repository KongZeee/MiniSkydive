# MiniSkydive Quick for Windows

可选的 Windows 前端，沿用原有 Python 后端、WebSocket 协议、模型和本机设置。Qt Quick 使用 Direct3D 11 渲染声波、点击波纹和 AI 光标。Windows 11 开启透明效果后，悬浮条可使用原有的 Windows Composition 玻璃折射层。

## LLaDA3.0-Live 全双工语音

在「设置 → 语音 → LLaDA Live」接入独立语音服务。开麦后，本地检测到说话就暂停后续输入。闲聊结束继续旧任务，改口或打字提交替代任务则切换目标。按 Esc 同时结束任务和语音。已经交给 Windows 的操作无法撤回。

默认沿用原语音模式，测试连接不会开启麦克风。可为本机 Agent-Venus 开启画面预处理。启用后，包括普通聊天在内，开口时可能向本机视觉服务发送屏幕。再开启「语音快速操作」可让本地 SenseVoice 判断句尾、Agent-Venus 提前读屏和比较表格。明确的中文选择和查看指令可先于 Live 回复生效，长停顿可能被判为句尾。部署、端口转发和测试方法见 [Windows 接入指南](LLADA_LIVE.md)。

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
| 执行中改口 | 输入新指令并按 Enter 或点蓝色箭头。已开启语音时也可直接开口 |
| 暂停和继续 | 在支持的任务中点暂停或播放按钮，也可说「暂停任务」「继续」 |
| 询问进度 | 「做到哪了」会显示最近核对的一步，不调用模型 |
| 并行问答 | 「什么是矢量图」或输入 `/ask 问题`。仅发送问题，不向问答线程提供屏幕或操作工具 |
| 追加任务 | 「做完再打开计算器」或输入 `/next 指令`。仅当前一项成功时继续，最多等待六项 |
| 停止任务 | 悬浮条聚焦时按 Esc、点红色按钮，或说「停止操作」 |
| 重试 | 超时提示或「任务记录」里的「重试」按钮 |

### 插话和改口

程序启动时不会打开麦克风。需要语音打断时，先点左侧声波开启监听。新版 Windows 连续操作期间，开始打字或使用中文输入法组词会暂缓下一步。清空草稿可继续，提交新指令会停止旧任务并清空队列。需要强制替换时可输入 `/now 新指令`。旧操作退出前连续改口，只保留最新一条。如果 4 秒内未确认退出，输入框有空时会恢复草稿。已经交给 Windows 的操作无法撤回。

先说「暂停任务」可暂缓后续操作，保留当前进度和队列。「继续」时会重新查找控件或依据新画面决策。窗口被接管、结果不确定或发生超时时，查看任务记录后再决定下一步。Esc、红色停止按钮、「停止」以及隐藏窗口都会终止任务。

在「设置 → 桌面控制」中可切换「接管时自动停止」，保存后从下一条任务生效。默认开启时，手动点击、按键或未预期的前台切换会停止通用任务。仅移动指针或松开提交时按住的回车通常不会中断操作。

关闭后，普通键鼠操作和跨应用切换不会暂停任务。切换窗口时，程序会按新画面继续，丢弃基于旧窗口的待执行动作。已经部分输入的文字或无法核实的操作仍会提示确认，以免重复执行。程序和你可能同时操作鼠标或键盘，新窗口画面也可能发给所选的模型服务。要立即中断，请按 Esc 或点停止。悬浮条内输入新指令和语音改口仍会让当前任务让路。

使用本地语音识别时，程序一检测到说话就暂停后续操作和语音播报。悬浮条显示临时识别结果，等整句话说完才决定下一步。「停一下」「取消当前任务」等整句会在本机处理，「停止播放音乐」仍按正常指令理解。想可靠地立即停止时请用红色按钮。识别失败会停下并提示重说，短语气词可能让原操作继续。切换到服务商自己的实时语音模式时，分句和打断由相应服务处理。

本地 Silero 和 SenseVoice 组合会在内存中保留起音前最多 96 毫秒，在安静句尾提前识别一次。继续说话时会丢弃这个候选结果。关闭监听时会清空本轮的音频缓冲区。此项预处理不会启动新的云端模型请求。

### Windows 连续操作

在「桌面控制」中启用「加速指令和连续导航」「在本机打开或切换常用应用」「在本机识别窗口文字并执行多步指令」。功能需要 Windows、Quick 自己启动的后端和实际控制模式。旧客户端、演示模式及 Android 不会获得这些工具。

| 可以尝试的目标 | 程序如何核对 |
|---|---|
| 启用自动换行，标题设为周报 | 明确的状态组合可跳过模型。只操作前台窗口里唯一匹配的控件，只写空输入框，不按回车。 |
| 读取这个网页的正文并整理成 Word 文档 | 打开网站直达开关。读取前台浏览器可见的文字和链接名称。页面文字按外部数据处理，云端任务可能发送文字和画面。 |
| 新建 Excel 表格和折线图，记录一月 13、二月 25、三月 19 的雨量 | 用结构化数据生成文件，重开检查单元格和图表。也支持新建 Word 文档和 PowerPoint 演示文稿。 |
| 连续点击这个移动的图标 4 次 | 目标要有独特的纹理，点击后消失或移动。每次先用两帧确认位置，再核对旧位置已变化。支持指定 2 至 12 次，无法确认会停下。 |

模型发回完整动作就可以开始执行。每组最多六个带条件的动作，前一步通过本机检查后才会执行下一步。不同任务不会同时控制键鼠。模型延迟、网络和目标程序响应仍会影响总耗时。没有可核对名称的界面可能需要逐步看图。已发送但不能核实的操作不会自动重试。

Quick 在当前连接的内存中临时保留最多 12 张、合计不超过 6 MB 的已发送截图，按帧号检查目标。切换显示器、结束对应任务或断开连接时会清空这份缓存。本机前瞻识别另保留一个最新画面，只有重新捕获的画面一致时才使用文字结果。不会为预读额外上传图片。后端原有历史记录设置仍然适用。

Office 文件保存在系统「文档」下的 MiniSkydive 文件夹。每次创建新文件，写入成功后才发布。任务记录中可打开所在文件夹。本工具不读取或覆盖旧文档，不执行公式、脚本或宏。文件检查能核对结构和写入内容，无法判断模型给出的事实是否正确。

### 选择思考强度

在「模型连接」中选档位，再点「保存并应用」。每个配置单独保存。旧配置和新建配置默认使用「自动」。改档位不会清空配置的历史，也不需要重新填写原地址的密钥。切换前请停止当前任务并暂停语音。

#### OpenAI 官方图片和文字模型

在「模型连接」选择「HTTP VLM」，点「OpenAI · Terra」。首次使用会新建独立配置，自动填写 `https://api.openai.com/v1` 和 `gpt-6.1-terra`。有同名模型的官方配置时会先选中该配置。确认后点「保存并应用」才会切换。用于桌面识图的 Terra 走 HTTP，实时语音另选「OpenAI Realtime」。

可以直接填写 API 密钥。留空时优先保留所选配置的已存密钥。官方 HTTP 地址还可以读取 `OPENAI_API_KEY`，优先使用进程变量，其次读取 Windows 当前用户环境变量。Quick 不会把环境变量里的密钥写入模型配置。

Terra 使用标准地址时走 Responses，关闭响应存储请求。自动档对动作和简短读屏使用 none，对复杂复核使用 low。Minimal 会映射到 Low。需要指定 Chat Completions 时也可以填写官方完整路径 `https://api.openai.com/v1/chat/completions`。参见 [Terra 模型说明](https://developers.openai.com/api/docs/models/gpt-6.1-terra) 和 [Chat Completions 参数](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/)。

#### 响应慢和指令未识别

拉取模型列表成功只说明模型目录可访问。模型推理、读图和流式回复仍可能等待或超时。部分兼容服务会在正式回复前发送一个零宽空格。Quick 会跳过回复开头的空白和零宽前缀，以第一个实际内容计算首字延迟，保留填写内容里的原字符。

#### 档位说明

| 选项 | 效果 |
|---|---|
| 自动 | 保留原有动作、读屏和复核策略 |
| 不思考 | 请求服务关闭推理。需要推理的模型可能拒绝或忽略请求 |
| Minimal、Low、Medium、High、XHigh、Max | 请求相应强度，覆盖动作、复核和并行问答。高强度可能增加耗时、输出上限和费用 |

HTTP 接口支持哪些档位由模型和服务决定。DeepSeek 的 Minimal、Low 映射为 low，Medium、High、XHigh 映射为 high，Max 映射为 max。百炼接口使用思考预算。Qwen HTTP 部署可能只支持开关。普通兼容接口使用 reasoning_effort。明确拒绝参数时请切换到「自动」或服务支持的档位。实时语音协议由服务端管理。纯本机指令不调用模型。

### 保存和切换模型配置

1. 在「模型连接」里，第一栏是配置名称，顶部「使用中」标出当前配置。首次打开时会自动识别原有设置，不会改写文件。
2. 点「新建」，填写名称、协议、接口地址和密钥。本地免密服务可把密钥留空。点「拉取模型列表」，搜索并点选模型，或用方向键和回车选择。也可以手填。列表只代表接口列出的模型，请确认所选模型支持图片输入。
3. 点「保存并应用」启用当前表单。以后用「选择配置」载入另一套，检查后再点「保存并应用」。切换前请结束任务并暂停语音。删除非当前配置需要再次点「确认删除」，本机任务历史会保留。

拉取列表只请求模型元数据，不发送截图、指令或聊天历史。兼容 OpenAI 风格的模型列表和标准 Gemini Live 地址。改动服务地址或协议时请重新填写密钥。每套配置使用自己的历史目录。切换连接会关闭原有后端会话，下次需要模型时重新连接。切回同一配置可以继续使用该配置的历史。

Quick 用 Windows 当前账户的 DPAPI 加密保存模型密钥，包括已切走的配置和在此版本中保存的当前配置。每个密钥都绑定到配置标识、协议和地址。只查看配置时不会改写旧设置。旧设置、语音服务或外部配置文件可能仍含明文凭据，请勿分享。切换模型不会更改语音和界面偏好。

### 使用自部署的 Qwen 视觉模型

在「模型连接」里选「Qwen HTTP」，填写兼容 Chat Completions 的服务地址（通常以 /v1 结尾），拉取并选择支持图片的模型。服务需要支持流式输出、JSON 响应和 Qwen 的思考开关。选择其他协议时，请重新核对地址和密钥。

Windows Quick 会在首条短指令执行时并行查询模型上下文长度。恢复了历史的会话仍会先检查长度。远程 Qwen HTTP 连接跳过自定义图片去重探测，本机回环地址仍支持配套的去重代理。完整读取流结束标记后会尝试复用连接。实际延迟也取决于网络、图片大小和推理负载。

对独立、目标明确的选择操作，Quick 会保留每一步的新画面，最多四步。复核请求只带画面和读图说明，模型读出实际选中项，由本机逐项核对名称和顺序。缺少证据、读图出错或内容不一致时，任务记录会提示「结果待确认」。请核对屏幕后再决定是否继续。涉及历史、条件或其他操作的任务仍可使用完整规划和复核。

对于适用的单个输入框、工具选择和数值结果，Quick 会另读新画面，核对模型报告的内容。画图请求需要明确指定画布或画图工具。检测到独立的空白画布时，Quick 可以连续发送绘图手势并检查画布上的实际变化。中断不会撤销已落下的笔画。图标、颜色和复杂图案仍可能被误认。

### 本机快速打开应用

在「设置 → 桌面控制」开启「在本机打开或切换常用应用」（默认开启）。操作设备为 Windows、语音暂停且当前没有任务时，输入「打开微信」「启动计算器」或「切换到 Chrome」可以直接执行。也可用「打开 wx」「打开 jsq」「打开 jishiben」。本机确认窗口后，两分钟内紧接着输入「另一个窗口的」可切换到同一应用的另一个窗口。快速打开时不启动模型服务、不截图。任务记录显示本机处理耗时。

支持微信、飞书、QQ、钉钉、Chrome、Edge、Firefox、计算器、记事本、画图、系统设置和文件资源管理器。第三方应用依赖可识别的开始菜单快捷方式。优先切换已有窗口，「切换到」只查找已打开的窗口。程序会检查目标是否到达前台，无法确认时会提示检查，不会自动重复启动。

指令开头点名了应用（例如「用鼠标打开微信，然后看看主窗口」）时，Quick 会在点击任务栏、托盘或桌面图标后等待目标窗口，最多等待 3 秒。确认进程和主窗口后，下一步使用新的屏幕画面。微信还要能识别出唯一的主窗口，登录框或独立聊天窗口不能替代它。切换到无关窗口、手动输入或无法核实目标时，程序会停止后续操作，不会重复点击启动图标。

「打开浏览器」按 Windows 的 HTTPS 默认程序选择 Edge、Chrome、Firefox、Brave、Vivaldi 或 Opera。「打开已经登录的微信」只尝试恢复唯一可辨认的微信主窗口，依据窗口类、托盘归属和还原尺寸识别。它不会新开微信、尝试登录或读取聊天内容，也不能验证账号的联网状态。若有多个主窗口或无法确认，会停止并提示。含有后续操作的指令会按完整目标处理。

#### 接着上一句操作

先输入「打开微信」，再问「刚才打开了什么」，桌面模型可以根据本机记录回答。语音追问时，Quick 会提示 LLaDA Live 将「在里面找」「刚才打开了什么」这样的原话交给桌面助手核对。语音服务不接收本机执行摘要。仅凭打开应用的记录，助手不能推断「他」指哪位联系人，也不能重复执行之前的操作。

Quick 只在内存中暂存最近两分钟内最多四条摘要，随下一次需要模型的桌面任务交给同一配置的执行模型。切换模型或操作设备会清空待发送的摘要。摘要不写入磁盘，发送后模型仍可在正常会话中记住这些操作。

摘要可以包含标准应用名、网站名、你明确点名的简短点击标签，以及「已确认窗口在前台」「已发出操作」「结果未确认」等状态。摘要不包含进程名、窗口标题、OCR 文字、搜索词、消息内容或本机回复原文。后续任务需要读屏时，模型仍可能看到当前画面中的内容。

### 本机识别和多步指令

在「设置 → 桌面控制」可单独关闭「在本机识别窗口文字并执行多步指令」。它默认随本机打开应用功能一起启用。适用于语音暂停、没有其他任务时输入的完整中文指令，最多连续处理三个应用，每个应用最多执行四步。

| 可以输入 | 本机操作 |
| --- | --- |
| 打开计算器，放到右半屏，再计算12×7 | 调整窗口，用标准计算器的按钮运算并读回结果。支持两个最多八位的非负整数做一次四则运算 |
| 把微信窗口放到左半屏，再把记事本放到右半屏 | 对已经打开的窗口执行分屏，并核对位置 |
| 打开记事本，读取窗口文字 | 只截取目标窗口，用 Windows OCR 识别。无可用文字时尝试读取可见控件名称 |
| 切换到计算器，查找文字「标准」 | 在窗口中查找文字。也可用「等待出现」短暂等待文字出现 |
| 打开微信，搜索「小张」 | 只填写唯一、可编辑且为空的搜索框，读回核对，不按回车。依赖微信、飞书、QQ 或钉钉提供可访问的控件 |
| 在看板里选入口，再切到步道，最后选偏好 | 在标题包含「看板」的窗口里，依次选择「线路入口」「北线步道」「设置」等可见项目。实际名称取决于应用 |

完整匹配后才会开始本机操作，不调用模型。窗口失焦、用户停止或控件无法确认时，后续步骤停止，不把剩余操作自动交给模型重试。窗口文字只显示在本机回复中。窗口截图需要支持 `ImageGrab.grab(window=...)` 的 Pillow 版本（已用 Pillow 13 验证），文字识别需要相应语言的 Windows OCR。

### 简称、拼音和同名项目

输入「在看板里选步道，再切到地图」即可。应用需要有一个可见、未最小化的窗口，且通过 Windows UI Automation 提供可选的标签、树节点或列表项。这个功能适用于未预先登记的应用，一次最多选三项。按钮、输入框和密码框不参与连续选择。

Quick 优先按原名匹配，也能识别窗口标题的一部分、所在进程名、拼音全拼和首字母，以及一组常用中英文别名。例如「项目看板 - 研发部」可用「看板」或「xmkb」，「偏好」可对应「设置」。这种匹配只在本机进行。两个到四个不同名称同时匹配时，悬浮条让你点选。选项 30 秒后失效。点选会重新核对窗口和控件，并从未完成的一步继续。同名到无法区分时请补充名称或先关闭重复窗口。

### 网页和模型任务

「直接打开常用网站和搜索结果」支持 B 站、百度、必应、谷歌、GitHub 和知乎。搜索词可用中文直角引号，例如 `在 B 站搜索「C++」`。搜索词交给指定网站。输入「打开 B 站，找个好看的视频」时，Quick 读取公开排行榜中可见的视频链接，打开首个能验证的链接，核对页面地址。它不做个性化推荐，也不验证播放器是否开始播放。未能确认页面时，记录显示「已交给浏览器」或「部分完成」。

未匹配的指令和语音任务可能向配置的模型发送屏幕和指令。「加速指令和连续导航」默认开启。监听时，对适合独立处理的语音或文字指令，第一步只附最新一轮画面，保留文字历史。改口、指代、比较前后画面等任务会保留上下文。语音暂停时，适用的 Windows 文字请求使用较短的执行提示。第一条点击指令完整到达后即可执行，后面最多三项按用户点名的顺序重新查找并确认。焦点、进程或用户输入发生变化时停止连续选择。查找不到目标时重新观察屏幕，已执行但未能确认的动作不会自动重放。关闭开关可恢复原执行提示。复核仍使用原规划器。

#### 哪些步骤能先在本机执行

| 输入示例 | 执行方式 |
| --- | --- |
| 搜索 B 站、查找 GitHub | 只写了支持的站名时，直接将官网交给默认浏览器。任务记录中的毫秒数不含网页加载。 |
| 打开记事本，然后切到「笔记」标签，再选中「档案」标签 | 打开应用后用 Windows UI Automation 核对前台窗口和每一项选择。已经选中的标签会跳过。 |
| 切到「研发看板」，然后选择「地图」标签 | 从现有窗口中查找，支持简称。最多连续选择三项。 |
| 打开浏览器，然后看看有哪些标签页 | 本机打开目标的同时启动后端。确认第一步后，将完整要求、第一步已执行的提示和屏幕交给模型处理。 |

提前打开要求启用本机应用、本机多步指令和文字任务提速。网页还需要启用网站直达。只处理有明确先后顺序的指令。若窗口或输入状态改变、无法核对网址或用户按停止，后续步骤不会自动执行。首步已执行时，即使第一次模型请求失败，也不会提供重放整条指令的按钮。

#### 模型响应和画面检查

符合条件的独立文字指令每次动作只发送一张当前画面、当前目标和本次操作记录。依赖前文的追问、历史对比、多帧动态画面和复核仍走原有上下文路径。本机保留会话记录。兼容的 DeepSeek V4 中转接口在动作阶段还会收到关闭推理的参数。若接口在输出前明确拒绝该参数，Quick 去掉它再试并记住这次拒绝，复核设置不变。

程序可在输出流结束前准备操作后的画面。遇到新的纯白或近黑加载画面，会在本机额外观察最多约 0.95 秒。若上次点击位置和附近都没有变化，执行模型又要求点击同一点，Quick 会先重新观察并复核。明确要求的连点和定时等待仍保留。像素变化本身不能证明任务成功。

### 等待和重试

悬浮条显示当前阶段和任务总耗时。单步等待模型 10 秒后，计时会变色。每一步等待首个正文片段的上限取自 `config.toml` 的 `[llm].timeout_s`，默认 60 秒。保活消息不会重置计时。开始收到正文后解除首字时限。每次规划请求也有独立的等待上限，多步任务可以持续更久。

如果模型响应中断，弹窗和任务记录会区分任务总耗时、本步等待和已执行的桌面操作。前面已有操作时，状态为「已中断 · 结果待确认」，不会自动重放。

如果最近一次文字任务在第一步收到正文前失败，可以点「重试」重新发送原指令。程序不会自动重试。点击后会读取当前屏幕，保留输入框中的草稿。手动停止、已收到部分输出或已开始操作的任务不提供直接重试。请先核对桌面，再决定是否重新提交。

动作成功且执行模型已报告完成时，悬浮条会显示「操作已执行，正在复核」。如果这时复核服务超时或返回 HTTP 错误，保留原回复，任务记录标为「已执行 · 未复核」。若执行模型尚未报告完成，记录为「结果待确认」。两种情况都不会自动重做。

需要在更新后保持隐藏时，可用 `app.py --start-hidden` 启动到托盘。单击托盘图标即可恢复。

## Running from source

Use the PowerShell commands above from the checkout root. The first command prepares the original Windows environment. The second installs PySide6 and the Windows OCR and UI Automation bindings in an isolated directory. The last opens the Qt Quick bar. Use `--start-hidden` to launch in the tray.

The microphone starts paused. Select a vision model and endpoint in Settings before submitting requests. A cloud provider can receive screen images and instructions. Both clients use the same settings file.

Click **−** to stop the current task, pause voice input and hide to the tray. Click the tray icon to restore. **Ctrl+Alt+M** toggles visibility, with **Ctrl+Alt+F9** as a fallback. Click **×** on the bar to quit. The tray menu also offers Quit.

### Interruptible Windows tasks

Keep local app commands, multi-step workflows and acceleration enabled. On the Quick-owned Windows backend, supported directives can start after the first complete model record. Up to six named operations run serially with live readback. An explicit set of control states can run locally without inference. Use **Pause** and **Resume** to hold the next operation. Typing and speaking also hold dispatch until the draft clears, a question is routed or a new request replaces the task.

Use `/ask question` for an independent text-only answer, `/next task` for the success-only queue, and `/now task` to replace. Stop clears the queue. Already delivered input cannot be undone. The browser reader can send visible page text to the selected model. Document tools create unique, verified .xlsx, .docx or .pptx files under **Documents / MiniSkydive**. Use History to open the folder.

Quick checks the foreground window and process before continuing a desktop task. It can recognize release of the Enter key used for submission and pointer motion reported by Windows. Other input, an unexpected window or an unverified target can stop a task. The bar and History show the reason. Use Esc or Stop for an immediate stop.

### Reasoning effort

Choose **Auto**, **Off**, **Minimal**, **Low**, **Medium**, **High**, **XHigh** or **Max** in Connection, then save. Each profile retains its selection. Auto preserves the existing split between actions and verification. Explicit levels apply to HTTP actions, observations, reflection and parallel answers. Support varies by provider. Higher efforts can increase latency and cost. Local-only operations bypass inference.

### Model profiles

In **Connection**, edit the current profile name or use **New** for another provider. **Fetch models** requests model names without sending a screenshot or a prompt. Search and select a model that supports images or enter its ID manually. The provider may list text-only models as well. **Profiles** loads a saved connection into the form. **Save & apply** activates it. Finish the current task and pause voice before switching. Only inactive profiles can be removed. Their local history stays on disk.

The original settings become the first profile. Quick protects model keys saved or archived here with the current Windows user's DPAPI. Viewing profiles leaves existing settings untouched. Legacy settings, external files and voice service credentials may still contain plaintext. Each profile has a separate history directory. Changing connections closes the old session and starts the new backend on demand.

### Self-hosted Qwen

Select **Qwen HTTP** for a vision model with Chat Completions, streaming, JSON output and the Qwen thinking switch. On supported Windows text tasks, a separate read of fresh screenshots checks up to four named selections, one literal field, the active tool or a stated numeric result. If the evidence is inconclusive, check the screen before retrying. For explicit in-app drawing on an isolated blank canvas, Quick can stream pen gestures and check for new marks. Interrupting leaves existing marks in place. Small icons, colors and complex drawings can still be misread.

### Local app commands

With Windows selected, voice paused and no active task, try **Open Calculator** or **Switch to WeChat**. Direct commands reuse an existing window first. Switch-only commands never launch a missing app. History shows the local duration. Foreground verification can fail if Windows blocks focus changes. Quick reports the result without launching twice.

**Open the browser** resolves the default Windows HTTPS handler. **打开已经登录的微信** only restores a uniquely identified WeChat main window. It cannot verify account connectivity and never starts another instance or interacts with sign-in.

Opening an app directly skips screen capture and model requests. Disable it under **Desktop → Open or switch supported apps locally**. The separate local workflow switch enables the Chinese examples above, including window placement, standard Calculator, reading or finding text and filling an empty search field without pressing Enter. Quick parses the entire command before acting. It measures the target window, uses Windows OCR on that window only and can read accessible labels when needed. Focus loss or ambiguous input controls stop local execution. No model receives the local result.

### Short names and streamed navigation

With local workflows enabled, try **在看板里选步道，再切到地图**. A visible window can match by title, process name, pinyin, initials or a common synonym. A typed request can select up to three visible tabs, tree nodes or list items exposed by Windows UI Automation. Buttons and password fields never qualify. Two to four distinct matches produce choices for 30 seconds. Choosing resumes at the unresolved item after rechecking the target. Indistinguishable duplicates stop the sequence. The app does not upload the candidate list.

Website commands can open a supported site or pass a search term to that site. A generic Bilibili video request uses the first verifiable video link from the public chart. Quick reports whether it could verify the destination page. Playback and personalization are outside this check.

Unmatched instructions and speech can send screen images and instructions to the configured model. **Speed up typed tasks and navigation** enables a shorter fast prompt on supported paused Windows sessions. A streamed click may be followed by up to three requested navigation labels. Quick resolves and verifies each item locally. Focus changes, new input or an uncertain selection stop the sequence. The original planner still verifies completion.

Standalone lookups such as **搜索 B 站** or **find GitHub** hand the homepage to the default browser. The local time excludes browser startup and page loading. With local workflows and typed acceleration enabled, an explicit opening step can run while the backend connects. Named tab or list selections can stay entirely local. For a longer goal, Quick verifies the foreground target before forwarding the full request and the initial action status. A changed target or missing confirmation stops the handoff. A failed request after a local opening cannot replay the whole task with one click.

Eligible standalone action requests use the current screenshot, goal and action receipts from this task. Follow-ups, comparisons, live motion and verification retain their normal context. DeepSeek V4 relays receive a separate hint to disable reasoning for fast actions. Explicit pre-stream rejection of the hint enables a compatibility fallback. Verification keeps its original settings.

Quick can prepare a post-action frame while the stream finishes. It checks a newly blank page locally for up to about 0.95 seconds and rechecks an unchanged click target before repeating an input. Explicit repeats and timed waits are preserved. The public DeepSeek API skips the initial proxy and vLLM metadata probes. Remote Qwen HTTP endpoints skip the custom image deduplication probe. Loopback Qwen servers retain proxy detection.

### Waiting and retrying

The bar shows total task time. The model wait indicator changes color after 10 seconds in the current request. On interruption, the popup and history distinguish total time from the last wait and report earlier actions. Quick opts into the `action_wait` session capability. Each action request has until `[llm].timeout_s` (60 seconds by default) to return its first content, regardless of keep-alives. Each planning request gets a separate deadline. Other clients retain their existing timeouts.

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
