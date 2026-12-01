"""ClarifySpec 的核心提示词调用与结果解析能力。"""

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional, Union

from prompts.clarify_prompt import SYSTEM_PROMPT as CLARIFY_SYSTEM_PROMPT
from prompts.generate_prompt import SYSTEM_PROMPT as GENERATE_SYSTEM_PROMPT
from prompts.lint_prompt import SYSTEM_PROMPT as LINT_SYSTEM_PROMPT
from prompts.refine_prompt import SYSTEM_PROMPT as REFINE_SYSTEM_PROMPT


def parse_json_response(text: str) -> dict:
    """从模型文本中稳健提取并解析 JSON；失败时返回错误字典，不抛出异常。"""
    if not isinstance(text, str) or not text.strip():
        return {"ok": False, "error": "大模型返回为空，无法解析 JSON。", "raw_result": text}

    candidates = [text.strip()]

    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    candidates.extend(part.strip() for part in fenced if part.strip())

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, list):
                return {"ok": False, "error": "JSON 顶层应为对象，但模型返回了数组。", "value": parsed}
            return {"ok": False, "error": "JSON 顶层应为对象。", "value": parsed}
        except (json.JSONDecodeError, TypeError):
            pass

    # 提取第一个平衡的 JSON 对象，容忍代码块外的说明文字。
    start = text.find("{")
    if start >= 0:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    fragment = text[start:index + 1]
                    try:
                        parsed = json.loads(fragment)
                        return parsed if isinstance(parsed, dict) else {
                            "ok": False,
                            "error": "JSON 顶层应为对象。",
                            "value": parsed,
                        }
                    except json.JSONDecodeError:
                        break

    preview = text.strip().replace("\n", " ")[:200]
    return {
        "ok": False,
        "error": "大模型返回的内容不是合法 JSON，解析失败。请重试或检查模型配置。",
        "raw_preview": preview,
        "raw_result": text,
    }


def _demo_clarify() -> str:
    return json.dumps({
        "detected_intent": "为简历与岗位 JD 提供匹配度诊断及修改建议",
        "already_clear": ["目标是检查简历与岗位 JD 的匹配度", "需要提供修改建议"],
        "questions": [
            {
                "id": "target_users",
                "dimension": "目标用户",
                "question": "这个工具主要面向哪类求职者？",
                "why_it_matters": "目标用户决定匹配规则、文案难度和交互流程。",
                "options": ["应届毕业生", "社招职场人", "跨行业转岗者", "不限人群"],
                "default_option": "社招职场人",
            },
            {
                "id": "input_format",
                "dimension": "输入方式",
                "question": "简历和岗位 JD 采用什么输入方式？",
                "why_it_matters": "输入格式决定文件解析、校验和错误处理需求。",
                "options": ["粘贴纯文本", "上传 PDF", "粘贴文本或上传 PDF"],
                "default_option": "粘贴文本或上传 PDF",
            },
            {
                "id": "match_output",
                "dimension": "匹配结果",
                "question": "匹配诊断主要以什么形式呈现？",
                "why_it_matters": "输出结构直接影响验收标准和产品体验。",
                "options": ["总分与优先级建议", "逐项能力匹配表", "总分、逐项分析和示例改写"],
                "default_option": "总分、逐项分析和示例改写",
            },
        ],
    }, ensure_ascii=False)


def _demo_generate(raw_requirement: str, qa_answers: Union[list, dict]) -> str:
    return f"""# ClarifySpec 规格说明书

## 1. 核心目标与价值

为用户提供可执行的需求规格，帮助在开发前锁定目标、边界、输入输出和验收标准。

原始需求：{raw_requirement}

## 2. 范围边界（Scope/Non-Goals）

**范围（In Scope）**
- 接收用户需求并完成澄清、规格生成和质检。
- 输出六模块 Markdown 规格说明书。

**不做（Non-Goals）**
- 不直接生成业务代码。
- 不保存用户历史记录或账号数据。

## 3. 澄清记录

已确认回答：
```json
{json.dumps(qa_answers, ensure_ascii=False, indent=2)}
```

未回答的补充信息应在正式开发前由产品负责人确认。

## 4. 输入与输出契约

**输入**
- 原始需求：至少 5 个字的非空文本。
- 澄清回答：问题 ID 到选项值的对象，或选项对象数组。

**输出**
- Markdown 规格说明书；包含本节列出的六个模块。

## 5. 异常与边缘情况

- 输入为空或少于 5 个字时，拒绝请求并提示最少字符要求。
- API Key 缺失时使用演示模式返回完整示例。
- 模型调用超时、无响应或返回格式错误时，返回友好错误信息，不中断流程。
- 生成内容中不得出现无法核验的实现承诺。

## 6. 验收标准

- **Given** 用户输入有效需求，**When** 完成澄清并确认回答，**Then** 系统生成包含六个标准模块的 Markdown。
- **Given** 用户未配置 API Key，**When** 进入演示流程，**Then** 系统可完整展示澄清、生成和质检结果。
- **Given** 模型返回非法 JSON，**When** 解析失败，**Then** 系统返回清晰错误提示且保留用户输入。
"""


def _demo_lint() -> str:
    return json.dumps({
        "score": 82,
        "ambiguous_terms": [
            "“友好”未定义具体交互标准，建议改为明确的提示文案、操作步骤和成功反馈。",
        ],
        "missing_checks": [
            "补充外部服务超时及重试失败后的界面行为。",
            "补充并发提交或重复提交时的幂等性要求。",
        ],
    }, ensure_ascii=False)


def _demo_refine(initial_spec: str, lint_report: dict) -> str:
    refined = initial_spec
    refined = refined.replace(
        "模型调用超时、无响应或返回格式错误时，返回友好错误信息，不中断流程。",
        "模型调用超时（超过 15 秒）、无响应或返回格式错误时，在界面展示中文错误提示、保留原始需求，并提供一次手动重试入口；重试仍失败则保持当前状态且不生成新 Spec。",
    )
    refined = refined.replace(
        "- 生成内容中不得出现无法核验的实现承诺。",
        "- 生成内容中不得出现无法核验的实现承诺。\n- 并发提交或重复提交同一需求时，使用需求、澄清回答和配置的稳定组合去重；重复请求不得覆盖已有结果，并返回原结果。",
    )
    refined = refined.replace(
        "- **Given** 模型返回非法 JSON，**When** 解析失败，**Then** 系统返回清晰错误提示且保留用户输入。",
        "- **Given** 模型调用超过 15 秒，**When** 首次请求超时，**Then** 系统展示具体超时提示并允许手动重试一次，重试成功后生成 Spec。\n- **Given** 用户重复提交相同需求和澄清回答，**When** 已存在成功结果，**Then** 系统返回原 Spec，不重复生成或覆盖。\n- **Given** 模型返回非法 JSON，**When** 解析失败，**Then** 系统返回清晰错误提示且保留用户输入。",
    )
    return "<!-- 已自动修订：消除模糊词并补全异常护栏 -->\n" + refined


_last_llm_debug: dict = {}


def get_last_llm_debug() -> dict:
    """返回最近一次真实模型 HTTP 请求的脱敏诊断信息。"""
    return dict(_last_llm_debug)


def _build_chat_completions_url(base_url: str) -> str:
    """规范化兼容 OpenAI 的 Base URL，并避免末尾斜杠造成双斜杠。"""
    raw = (base_url or "https://api.openai.com/v1").strip()
    if not raw:
        raw = "https://api.openai.com/v1"
    if "://" not in raw:
        raw = "https://" + raw

    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Base URL 格式无效：{raw}")

    path = parsed.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"

    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _llm_error_payload(
    error: str,
    *,
    url: str,
    timeout_seconds: float,
    detail: str = "",
    exception_type: str = "",
    status_code: Optional[int] = None,
) -> str:
    payload = {
        "ok": False,
        "error": error,
        "request_url": url,
        "timeout_seconds": timeout_seconds,
    }
    if status_code is not None:
        payload["status_code"] = status_code
    if exception_type:
        payload["exception_type"] = exception_type
    if detail:
        payload["detail"] = detail

    global _last_llm_debug
    _last_llm_debug = dict(payload)
    return "__LLM_ERROR__" + json.dumps(payload, ensure_ascii=False)


def call_llm(
    api_key: str,
    base_url: str,
    model_name: str,
    system_prompt: str,
    user_prompt: str,
) -> str:
    """统一调用兼容 OpenAI 格式的大模型；未配置密钥时自动使用演示数据。"""
    if not isinstance(api_key, str) or not api_key.strip():
        if "需求澄清" in system_prompt:
            return _demo_clarify()
        if "规格质检" in system_prompt:
            try:
                lint_data = json.loads(user_prompt)
                spec_markdown = lint_data.get("spec_markdown", "")
            except json.JSONDecodeError:
                spec_markdown = ""
            if "已自动修订" in spec_markdown:
                return json.dumps({
                    "score": 94,
                    "ambiguous_terms": [],
                    "missing_checks": [],
                }, ensure_ascii=False)
            return _demo_lint()
        if "规格修订" in system_prompt:
            try:
                refine_data = json.loads(user_prompt)
            except json.JSONDecodeError:
                refine_data = {}
            return _demo_refine(
                refine_data.get("initial_spec", ""),
                refine_data.get("lint_report", {}),
            )
        if "规格生成" in system_prompt:
            try:
                user_data = json.loads(user_prompt)
            except json.JSONDecodeError:
                user_data = {}
            return _demo_generate(
                user_data.get("raw_requirement", "示例需求"),
                user_data.get("qa_answers", {}),
            )
        return "演示模式下暂无与该提示词匹配的示例数据。"

    timeout_seconds = 60.0
    try:
        url = _build_chat_completions_url(base_url)
    except (ValueError, urllib.parse.ValueError) as exc:
        return _llm_error_payload(
            "Base URL 格式无效，请检查完整模型接口地址。",
            url=str(base_url or ""),
            timeout_seconds=timeout_seconds,
            detail=str(exc),
            exception_type=type(exc).__name__,
        )

    model = model_name.strip() if isinstance(model_name, str) and model_name.strip() else "gpt-4o-mini"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": "Bearer " + api_key.strip(),
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ClarifySpec/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            status_code = getattr(response, "status", None) or response.getcode()
            response_text = response.read().decode("utf-8")

        response_data = json.loads(response_text)
        content = response_data.get("choices", [{}])[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        if not isinstance(content, str) or not content.strip():
            detail = json.dumps(response_data, ensure_ascii=False)[:1000]
            return _llm_error_payload(
                "大模型响应中没有可用文本内容。",
                url=url,
                timeout_seconds=timeout_seconds,
                detail=detail,
                exception_type="MissingResponseContent",
                status_code=status_code,
            )

        global _last_llm_debug
        _last_llm_debug = {
            "ok": True,
            "request_url": url,
            "status_code": status_code,
            "timeout_seconds": timeout_seconds,
            "model": model,
        }
        return content

    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:1000]
        except Exception:
            detail = ""
        return _llm_error_payload(
            f"大模型调用失败（HTTP {exc.code}）。",
            url=url,
            timeout_seconds=timeout_seconds,
            detail=detail if detail else str(exc.reason),
            exception_type=type(exc).__name__,
            status_code=exc.code,
        )

    except urllib.error.URLError as exc:
        reason = exc.reason
        is_timeout = isinstance(reason, (TimeoutError, socket.timeout))
        return _llm_error_payload(
            "模型响应读取超时，请稍后重试或增大服务端超时时间。" if is_timeout
            else "无法连接大模型服务，请检查网络、Base URL 和 API 配置。",
            url=url,
            timeout_seconds=timeout_seconds,
            detail=f"URLError: {reason}" if reason is not None else str(exc),
            exception_type="TimeoutError" if is_timeout else type(exc).__name__,
        )

    except (TimeoutError, socket.timeout) as exc:
        return _llm_error_payload(
            "模型响应读取超时，请稍后重试或检查长提示词与服务端响应速度。",
            url=url,
            timeout_seconds=timeout_seconds,
            detail=str(exc) or repr(exc),
            exception_type=type(exc).__name__,
        )

    except json.JSONDecodeError as exc:
        return _llm_error_payload(
            "大模型返回了非 JSON 响应，响应解析失败。",
            url=url,
            timeout_seconds=timeout_seconds,
            detail=f"line={exc.lineno}, column={exc.colno}, msg={exc.msg}",
            exception_type=type(exc).__name__,
        )

    except Exception as exc:
        return _llm_error_payload(
            "大模型调用发生未预期错误，未中断本地流程。",
            url=url,
            timeout_seconds=timeout_seconds,
            detail=str(exc),
            exception_type=type(exc).__name__,
        )


def _llm_error(text: str) -> dict:
    try:
        payload = json.loads(text[len("__LLM_ERROR__"):])
        if isinstance(payload, dict):
            payload.setdefault("ok", False)
            return payload
    except (json.JSONDecodeError, TypeError):
        pass
    return {"ok": False, "error": "大模型调用失败，请重试。", "detail": text}


def clarify_requirement(
    raw_requirement: str,
    api_key: str = "",
    base_url: str = "",
    model_name: str = "",
) -> dict:
    if not isinstance(raw_requirement, str) or len(raw_requirement.strip()) < 5:
        return {"ok": False, "error": "请至少输入一句完整的想法（5个字以上）"}

    user_prompt = json.dumps({"raw_requirement": raw_requirement.strip()}, ensure_ascii=False)
    result = call_llm(api_key, base_url, model_name, CLARIFY_SYSTEM_PROMPT, user_prompt)
    if result.startswith("__LLM_ERROR__"):
        return _llm_error(result)
    parsed = parse_json_response(result)
    if parsed.get("ok") is False and "error" in parsed:
        return parsed

    # 结构校验可让前端收到清晰提示，而不是静默渲染缺字段。
    if not isinstance(parsed.get("detected_intent"), str) or not isinstance(parsed.get("already_clear"), list) or not isinstance(parsed.get("questions"), list):
        return {"ok": False, "error": "澄清结果缺少 detected_intent、already_clear 或 questions 字段。", "raw_result": parsed}
    if not 2 <= len(parsed["questions"]) <= 4:
        return {"ok": False, "error": "澄清结果的问题数量应为 2~4 个。", "raw_result": parsed}
    for question in parsed["questions"]:
        if not isinstance(question, dict) or not {"id", "dimension", "question", "why_it_matters", "options", "default_option"}.issubset(question):
            return {"ok": False, "error": "澄清问题缺少必要字段。", "raw_result": parsed}
    return parsed


def generate_spec(
    raw_requirement: str,
    qa_answers: Union[list, dict],
    api_key: str = "",
    base_url: str = "",
    model_name: str = "",
) -> str:
    if not isinstance(raw_requirement, str) or len(raw_requirement.strip()) < 5:
        return "# 生成失败\n\n请至少输入一句完整的想法（5个字以上）"

    user_prompt = json.dumps({
        "raw_requirement": raw_requirement.strip(),
        "qa_answers": qa_answers,
    }, ensure_ascii=False)
    result = call_llm(api_key, base_url, model_name, GENERATE_SYSTEM_PROMPT, user_prompt)
    if result.startswith("__LLM_ERROR__"):
        error = _llm_error(result)
        detail = str(error.get("detail", "") or "")
        message = str(error.get("error", "大模型调用失败，请重试。"))
        if detail:
            message += f"\n\n原始错误：{detail}"
        return "# 生成失败\n\n" + message

    # 若模型意外包裹 Markdown 代码块，则去掉外层代码围栏。
    stripped = result.strip()
    fence_match = re.fullmatch(r"```(?:markdown)?\s*([\s\S]*?)\s*```", stripped, flags=re.IGNORECASE)
    if fence_match:
        stripped = fence_match.group(1).strip()
    if not stripped:
        return "# 生成失败\n\n大模型返回为空，未生成任何 Spec 内容。\n\n原始返回：<空字符串>"
    return stripped


def lint_spec(
    spec_markdown: str,
    api_key: str = "",
    base_url: str = "",
    model_name: str = "",
) -> dict:
    if not isinstance(spec_markdown, str) or not spec_markdown.strip():
        return {"ok": False, "error": "待质检的 Spec 内容不能为空。"}

    user_prompt = json.dumps({"spec_markdown": spec_markdown}, ensure_ascii=False)
    result = call_llm(api_key, base_url, model_name, LINT_SYSTEM_PROMPT, user_prompt)
    if result.startswith("__LLM_ERROR__"):
        return _llm_error(result)
    parsed = parse_json_response(result)
    if parsed.get("ok") is False and "error" in parsed:
        return parsed

    score = parsed.get("score")
    ambiguous_terms = parsed.get("ambiguous_terms")
    missing_checks = parsed.get("missing_checks")
    if not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 100:
        return {"ok": False, "error": "质检结果的 score 应为 0~100 的整数。", "raw_result": parsed}
    if not isinstance(ambiguous_terms, list) or not isinstance(missing_checks, list):
        return {"ok": False, "error": "质检结果缺少 ambiguous_terms 或 missing_checks 列表。", "raw_result": parsed}
    return parsed


def refine_spec(
    initial_spec: str,
    lint_report: dict,
    api_key: str = "",
    base_url: str = "",
    model_name: str = "",
) -> str:
    """依据 lint 报告逐项修订初版 Spec，并返回完整 Markdown。"""
    if not isinstance(initial_spec, str) or not initial_spec.strip():
        return "# 修订失败\n\n待修订的 Spec 内容不能为空。"
    if not isinstance(lint_report, dict):
        return "# 修订失败\n\n质检报告格式无效。"

    user_prompt = json.dumps({
        "initial_spec": initial_spec,
        "lint_report": lint_report,
    }, ensure_ascii=False)
    result = call_llm(api_key, base_url, model_name, REFINE_SYSTEM_PROMPT, user_prompt)
    if result.startswith("__LLM_ERROR__"):
        error = _llm_error(result)
        detail = str(error.get("detail", "") or "")
        message = str(error.get("error", "大模型调用失败，请重试。"))
        if detail:
            message += f"\n\n原始错误：{detail}"
        return "# 修订失败\n\n" + message

    stripped = result.strip()
    fence_match = re.fullmatch(r"```(?:markdown)?\s*([\s\S]*?)\s*```", stripped, flags=re.IGNORECASE)
    if fence_match:
        stripped = fence_match.group(1).strip()
    if not stripped:
        return "# 修订失败\n\n大模型返回为空，未生成任何修订后 Spec。\n\n原始返回：<空字符串>"
    return stripped


def generate_and_refine_spec(
    raw_requirement: str,
    qa_answers: Union[list, dict],
    api_key: str = "",
    base_url: str = "",
    model_name: str = "",
) -> dict:
    """生成初版、按质检结果自主决策是否修订，并再次质检。"""
    initial_spec = generate_spec(
        raw_requirement,
        qa_answers,
        api_key=api_key,
        base_url=base_url,
        model_name=model_name,
    )

    if not isinstance(initial_spec, str) or not initial_spec.strip() or initial_spec.startswith("# 生成失败"):
        return {
            "initial_spec": initial_spec if isinstance(initial_spec, str) else "",
            "initial_lint": {"ok": False, "error": "初版 Spec 生成失败，未执行质检。"},
            "refined_spec": initial_spec,
            "final_lint": {"ok": False, "error": "初版 Spec 生成失败，未执行修订和复检。"},
            "did_refine": False,
            "raw_initial_spec": initial_spec if isinstance(initial_spec, str) else "",
            "raw_initial_lint": None,
            "raw_refined_spec": "",
            "raw_final_lint": None,
        }

    initial_lint = lint_spec(
        initial_spec,
        api_key=api_key,
        base_url=base_url,
        model_name=model_name,
    )

    should_refine = (
        initial_lint.get("ok") is not False
        and (
            initial_lint.get("ambiguous_terms")
            or initial_lint.get("missing_checks")
            or not isinstance(initial_lint.get("score"), int)
            or initial_lint.get("score", 100) < 85
        )
    )

    if not should_refine:
        return {
            "initial_spec": initial_spec,
            "initial_lint": initial_lint,
            "refined_spec": initial_spec,
            "final_lint": initial_lint,
            "did_refine": False,
            "raw_initial_spec": initial_spec,
            "raw_initial_lint": initial_lint,
            "raw_refined_spec": initial_spec,
            "raw_final_lint": initial_lint,
        }

    refined_spec = refine_spec(
        initial_spec,
        initial_lint,
        api_key=api_key,
        base_url=base_url,
        model_name=model_name,
    )

    if refined_spec.startswith("# 修订失败"):
        return {
            "initial_spec": initial_spec,
            "initial_lint": initial_lint,
            "refined_spec": refined_spec,
            "final_lint": {"ok": False, "error": "修订后的 Spec 无效，未执行复检。"},
            "did_refine": True,
            "raw_initial_spec": initial_spec,
            "raw_initial_lint": initial_lint,
            "raw_refined_spec": refined_spec,
            "raw_final_lint": None,
        }

    final_lint = lint_spec(
        refined_spec,
        api_key=api_key,
        base_url=base_url,
        model_name=model_name,
    )
    return {
        "initial_spec": initial_spec,
        "initial_lint": initial_lint,
        "refined_spec": refined_spec,
        "final_lint": final_lint,
        "did_refine": True,
        "raw_initial_spec": initial_spec,
        "raw_initial_lint": initial_lint,
        "raw_refined_spec": refined_spec,
        "raw_final_lint": final_lint,
    }