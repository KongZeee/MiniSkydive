"""Turn safe task metadata into the same explanation in the popup and history."""

_ERRORS = {
    "output_limit": ("模型拒绝输出长度参数，请核对接口和模型", "Check the endpoint and model. Output limit rejected."),
    "sampling": ("模型拒绝采样参数，请检查温度设置", "Sampling parameters rejected. Check temperature."),
    "reasoning": ("模型不支持所选思考强度，请切换为自动或其他档位", "Unsupported reasoning setting. Choose Auto or another level."),
    "stream": ("模型响应中断", "Model stream interrupted"),
    "http": ("模型接口返回错误", "Model request failed"),
    "auth": ("模型接口拒绝访问，请检查密钥和权限", "Check your model key and permissions"),
    "model": ("模型不可用，请检查模型名称", "Check the model ID"),
    "rate_limit": ("模型接口限流，请稍后再试", "Model rate limit reached"),
    "quota": ("模型额度不足", "Insufficient model quota"),
    "server": ("模型服务暂时不可用", "Model service unavailable"),
    "context": ("模型上下文过长", "Model context limit reached"),
    "network": ("模型连接中断", "Model connection interrupted"),
    "empty": ("模型未返回可执行内容", "Model returned no action"),
    "timeout": ("模型响应超时", "Model response timed out"),
    "endpoint": ("请检查模型名称和接口地址", "Check the model ID and endpoint"),
    "unknown": ("任务中断", "Task interrupted"),
}


def stopped(reason, zh):
    messages = {
        "input": ("检测到新的鼠标或键盘操作，已停止。", "Mouse or keyboard input detected. Stopped."),
        "window": ("当前窗口与预期不符，为避免误操作已停止。", "Unexpected foreground window. Stopped to avoid acting in the wrong app."),
        "launch": ("已点击图标，但未能确认目标应用的主窗口，已停止后续操作。", "Clicked the icon but could not verify the app's main window. Stopped."),
        "focus": ("无法确认原窗口，请切回目标窗口再试。", "Could not restore focus. Return to the target window."),
        "target": ("无法确认操作目标，已停止。", "Could not verify the target. Stopped."),
    }
    return messages.get(reason, messages["target"])[0 if zh else 1]


def failure(data, zh, allow_retry):
    def t(cn, en):
        return cn if zh else en

    timed = data.get("failure") == "timeout"
    code = data.get("provider_status")
    cause = data.get("failure_cause", "timeout" if timed else "unknown")
    if code and cause in {"stream", "http"}:
        cause = {401: "auth", 403: "auth", 404: "endpoint", 429: "rate_limit"}.get(
            code, "server" if code >= 500 else cause
        )
    title = t(*_ERRORS.get(cause, _ERRORS["unknown"]))
    if code:
        title += f" ({code})"
    step = data.get("failure_step")
    if step:
        title += t(f" · 第 {step} 步", f" · Step {step}")
    total = round(data.get("total_s", -1))
    wait = round(data.get("wait_s", -1))
    times = []
    if total >= 0:
        times.append(t(f"总耗时 {total} 秒", f"{total} s total"))
    if wait >= 0 and (step != 1 or wait != total):
        times.append(t(f"本步等待 {wait} 秒", f"{wait} s waiting this step"))
    count = data.get("inputs_completed", 0)
    progress = bool(count or data.get("tools_ran"))
    retryable = data.get("retryable") is True and not progress and allow_retry
    if count:
        detail = t(
            f"已执行 {count} 个桌面操作，结果待确认。", f"{count} desktop action(s) ran. Check the result."
        )
    elif progress:
        detail = t("已运行系统命令，结果待确认。", "System commands ran. Check the result.")
    elif retryable:
        detail = t("尚未执行桌面操作。", "No desktop actions were run.")
    else:
        detail = t("未能确认执行结果，已停止后续操作。", "Stopped without confirming the result.")
    return {
        "state": "interrupted" if progress else "timeout" if timed else "failed",
        "retryable": retryable,
        "failureText": "\n".join(filter(None, (title, " · ".join(times), detail))),
    }
