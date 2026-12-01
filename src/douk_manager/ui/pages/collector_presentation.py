"""Pure collector-page presentation; no files, network, widgets or business calls."""
from __future__ import annotations

from datetime import datetime


def clock_text(value: object) -> str:
    if not isinstance(value, str) or not value:
        return "未提供"
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%m-%d %H:%M:%S")
    except ValueError:
        return "未提供"


def project_service(snapshot: dict, startup: str, *, busy_resources=frozenset(), busy_types=(), check=None) -> dict:
    ready = startup == "READY"
    diagnostic = startup in ("READY", "DEGRADED_READ_ONLY")
    owned = snapshot.get("owned") is True
    check = check if isinstance(check, dict) else {}
    responding = check.get("responding") is True
    start_state = snapshot.get("start_state", "not_started")
    process_busy = "collector_process" in busy_resources
    write_busy = bool({"collector_process", "collector_data", "settings", "screenshots"}.intersection(busy_resources))
    result = dict(title="本地服务尚未运行", description="启动服务后，再使用浏览器脚本提交采集。",
                  badge="未运行", tone="neutral", health="尚无本会话的服务检查结果。",
                  start=ready and not owned and not responding and not write_busy,
                  stop=ready and owned and not process_busy,
                  migrate=ready and not owned and not responding and not write_busy,
                  check=diagnostic and not process_busy,
                  migration_hint="服务未运行；执行仍须通过原迁移检查。", notice="")
    if owned:
        result.update(title="本地服务正在运行", description="浏览器脚本可向本地服务提交采集请求。",
                      badge="运行中", tone="success", migration_hint="迁移会写入正式资料，请先停止采集服务。")
    elif responding:
        result.update(title="本地端口有响应，当前无受管进程", description="不能在这里停止其它进程；请先核对端口占用。",
                      badge="待核对", tone="warning", migration_hint="本地端口有响应，请先核对服务占用。")
    elif start_state in ("starting", "failed") and "collector_start" not in busy_types:
        result.update(title="采集服务未能启动", description="先查看完整服务输出，核对原因后再处理。",
                      badge="启动失败", tone="danger")
    elif start_state == "stopped":
        result["health"] = "服务已停止；下方保留本会话收到的回执。"
    elif start_state == "cancelled":
        result.update(title="采集服务启动已取消", description="本次未确认采集服务可用。")
    elif start_state == "running":
        result.update(title="受管采集服务已退出", badge="已退出", tone="warning")
    if "collector_start" in busy_types:
        result.update(title="正在启动采集服务", badge="启动中", tone="neutral", description="请等待原启动流程和健康验证结束。")
    elif "collector_stop" in busy_types:
        result.update(title="正在停止采集服务", badge="停止中", tone="neutral", description="请等待原停止流程完成。")
    checked_at = check.get("checked_at") or snapshot.get("checked_at")
    if checked_at:
        if check:
            health = "本地端点有响应" if responding else "未得到本地服务的有效响应"
        else:
            health = "启动时健康验证通过"
        result["health"] = f"最近检查 {clock_text(checked_at)} · {health}"
    if not ready:
        result["migration_hint"] = "正式数据尚不可写，暂不能迁移。"
        if startup == "CLOSING":
            result.update(title="管理器正在关闭", badge="关闭中", tone="neutral", notice="")
        else:
            result.update(title="当前管理器尚未就绪", badge="不可启动", tone="warning",
                          description="正式数据当前不可写，启动和迁移入口暂不可用。",
                          notice="正式数据尚不可写。先在设置中完成原有检查，再启动采集或迁移旧资料。")
    return result


def _tile(label, tone, title, description):
    return dict(label=label, tone=tone, title=title, description=description)


def project_receipt(snapshot: dict) -> dict:
    latest = snapshot.get("latest")
    problem = snapshot.get("problem", "")
    result = dict(empty=not latest and not problem, number="本次请求", title="本会话暂无回执", tone="neutral",
                  caption="采集后，在这里核对 JSON、Excel 的写入及复读结果，以及截图是否保存。",
                  received="", tiles=[], notice="", position="尚未取得写入位置", excel="尚未取得写入位置",
                  recovery="以本次真实返回结果为准。", evidence="")
    if result["empty"]:
        return result
    if problem:
        result.update(title="采集结果待核对", tone="danger", caption=problem,
                      tiles=[_tile(name, "neutral", "结果尚未确认", "请查看采集日志，不能据此显示完成。")
                             for name in ("JSON 正式主档", "Excel 正式名单", "账号截图")],
                      notice="回执缺失或不完整，不会自动重试、补截或归档。", evidence=problem)
        return result
    value = latest["result"]
    number = latest.get("number")
    if type(number) is int:
        result["number"] = f"A{number}"
    result["received"] = "回执接收时间 " + clock_text(latest.get("received_at")) if latest.get("received_at") else "尚未收到最终回执"
    if latest["phase"] == "started":
        result.update(title="已收到采集请求，等待最终结果", caption="当前尚不能确认双文件写入或复读完成。",
                      tiles=[_tile(name, "neutral", "等待结果", "收到对应最终回执后才更新状态。") for name in ("JSON 正式主档", "Excel 正式名单", "账号截图")])
        return result
    if value["write"] == "verified":
        index, row = value["json_index"], value["excel_row"]
        result.update(title="双文件写入及复读通过", tone="success",
                      caption="正式账号已写入；截图结果单独核对，保存收件箱与归档是两个步骤。",
                      position=f"{value['json_position']} · A{number}", excel=f"第 {row} 行 · B{row} / D{row}",
                      tiles=[_tile("JSON 正式主档", "success", "写入及复读通过", f"新增 A{number}；替换后重新读取并核对该记录。"),
                             _tile("Excel 正式名单", "success", "写入及复读通过", f"尾部第 {row} 行；B / D 单元格内容核对通过。")])
        if value["screenshot"] == "saved":
            result["tiles"].append(_tile("账号截图", "success", "已保存到收件箱", f"A{number}.jpg；归档仍由原“截图与索引”流程处理。"))
        elif value["screenshot"] == "failed":
            code = latest.get("screenshot_code", "UNKNOWN_ERROR")
            result["tiles"].append(_tile("账号截图", "warning", "本次截图未保存", f"账号写入已成功；截图结果：{code}。"))
            result["notice"] = "请在浏览器查看截图错误。需要补截时使用原浏览器补截入口，管理器不会自动重试或重复添加账号。"
        else:
            result["tiles"].append(_tile("账号截图", "neutral", "尚无截图回执", "尚未收到可关联的截图结果，不标为成功或失败。"))
        result["recovery"] = "本次双文件备份已更新；具体位置见原采集日志。" if value["backup_updated"] else "回执未提供完整备份信息，请查看原采集日志。"
    else:
        restored = value["restore_json"] is True and value["restore_excel"] is True
        not_started = value["write"] == "not_started"
        result.update(title="写入已被阻止" if not_started else "写入失败 · 已确认恢复原文件" if restored else "写入失败 · 恢复结果待核对",
                      tone="warning" if not_started or restored else "danger",
                      caption="本次未进入双文件写入。" if not_started else "本次正式采集未完成，不显示成功，也不自动重试。")
        for key, name in (("json", "JSON 正式主档"), ("excel", "Excel 正式名单")):
            restored_file = value["restore_" + key] is True
            result["tiles"].append(_tile(name, "neutral" if not_started else "warning" if restored_file else "danger",
                "本次未写入" if not_started else "原文件已恢复" if restored_file else "恢复状态未确认",
                "预检未通过，未执行追加。" if not_started else "本次返回明确报告该文件恢复完成。" if restored_file else "尚无足够证据确认该文件恢复完成。"))
        result["tiles"].append(_tile("账号截图", "neutral", "未执行", "本次未完成正式采集，没有对应的截图保存结果。"))
        result["recovery"] = "未进入替换，无需恢复。" if not_started else "两项恢复结果均明确成功；本次采集仍为失败。" if restored else "恢复结果不足，需按原错误与备份核对。"
        result["notice"] = f"错误代码：{value['code']}。请先查看浏览器反馈和完整采集日志，核对后再决定下一步。"
    result["evidence"] = f"操作：正式采集\n结果代码：{value['code']}\n{result['recovery']}\n截图结果：{latest.get('screenshot_code', '尚无可关联的截图结果')}\n只显示本会话的可核验字段，不显示完整主页 URL 或访问令牌。"
    return result
