"""ClarifySpec 的 Streamlit 交互界面。"""

import difflib
import json
from pathlib import Path
from typing import Optional

import streamlit as st

from core import clarify_requirement, generate_and_refine_spec, get_last_llm_debug


ROOT = Path(__file__).resolve().parent
SAMPLES_PATH = ROOT / "samples" / "sample_requests.json"


def load_samples() -> list:
    try:
        with SAMPLES_PATH.open("r", encoding="utf-8") as file:
            samples = json.load(file)
        return samples if isinstance(samples, list) else []
    except (OSError, json.JSONDecodeError) as exc:
        st.sidebar.warning(f"示例需求加载失败：{exc}")
        return []


def reset_spec_state() -> None:
    st.session_state.spec_markdown = ""
    st.session_state.lint_report = None
    st.session_state.initial_spec = ""
    st.session_state.initial_lint = None
    st.session_state.refined_spec = ""
    st.session_state.final_lint = None
    st.session_state.did_refine = False
    st.session_state.debug = {}


def show_debug(title: str = "调试信息 / 原始返回", payload: Optional[dict] = None) -> None:
    with st.expander(title, expanded=False):
        st.write("模型配置（密钥已脱敏）：")
        st.json({
            "base_url": st.session_state.get("base_url", ""),
            "model_name": st.session_state.get("model_name", ""),
        })
        st.write("调用结果：")
        if payload:
            st.json(payload)
        else:
            st.caption("暂无原始返回内容。")


def fill_sample(raw_requirement: str) -> None:
    st.session_state.raw_requirement = raw_requirement
    st.session_state.step = 1
    st.session_state.clarify_result = None
    reset_spec_state()


def reset_after_requirement_change() -> None:
    st.session_state.step = 1
    st.session_state.clarify_result = None
    reset_spec_state()


def init_state() -> None:
    defaults = {
        "raw_requirement": "",
        "step": 1,
        "clarify_result": None,
        "spec_markdown": "",
        "lint_report": None,
        "initial_spec": "",
        "initial_lint": None,
        "refined_spec": "",
        "final_lint": None,
        "did_refine": False,
        "debug": {},
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


st.set_page_config(page_title="ClarifySpec", page_icon="🧩", layout="wide")
st.title("🧩 ClarifySpec")
st.caption("把模糊需求变成可开发、可验收的 SDD 规格书")
init_state()

samples = load_samples()

with st.sidebar:
    st.header("模型配置")
    demo_mode = st.toggle("使用演示模式（无需 API Key）", value=True)

    api_key = "" if demo_mode else st.text_input(
        "API Key",
        type="password",
        placeholder="输入你的 API Key",
        key="api_key",
    )
    base_url = st.text_input(
        "Base URL",
        value=st.session_state.get("base_url", "https://api.openai.com/v1"),
        key="base_url",
        help="兼容 OpenAI 格式，可填根地址或完整接口，例如 https://open.bigmodel.cn/api/paas/v4 或 https://api.openai.com/v1",
    )
    model_name = st.text_input(
        "Model Name",
        value=st.session_state.get("model_name", "gpt-4o-mini"),
        key="model_name",
    )

    st.divider()
    st.subheader("一键填入示例")
    if not samples:
        st.caption("当前没有可用示例")
    for index, sample in enumerate(samples[:3], start=1):
        title = sample.get("title", f"示例 {index}")
        raw_requirement = sample.get("raw_requirement", "")
        st.button(
            f"示例 {index}：{title}",
            key=f"sample_{index}",
            use_container_width=True,
            on_click=fill_sample,
            args=(raw_requirement,),
            disabled=not bool(raw_requirement),
        )

st.subheader("Step 1 · 需求输入与澄清")
raw_requirement = st.text_area(
    "原始需求",
    key="raw_requirement",
    height=150,
    placeholder="请描述你想做的产品或功能，可以先写得模糊一些……",
    on_change=reset_after_requirement_change,
)

clarify_clicked = st.button("开始需求澄清", type="primary")

if clarify_clicked:
    if len(raw_requirement.strip()) < 5:
        st.warning("请至少输入一句完整的想法（5个字以上）")
        show_debug(payload={"stage": "clarify", "ok": False, "error": "原始需求少于 5 个字符"})
    else:
        with st.status("Step 1/2 · 正在澄清需求", expanded=True) as step_status:
            st.write("正在调用需求澄清模型并校验字段……")
            try:
                result = clarify_requirement(
                    raw_requirement,
                    api_key=api_key,
                    base_url=base_url,
                    model_name=model_name,
                )
            except Exception as exc:
                result = {
                    "ok": False,
                    "error": f"澄清过程发生异常：{exc}",
                    "exception_type": type(exc).__name__,
                }

        if result.get("ok") is False:
            step_status.update(label="Step 1/2 · 澄清失败", state="error", expanded=True)
            st.error(result.get("error", "需求澄清失败，请检查配置或稍后重试。"))
            st.session_state.debug = {"stage": "clarify", **get_last_llm_debug(), **result}
            show_debug(payload=st.session_state.debug)
        else:
            step_status.update(label="Step 1/2 · 澄清完成", state="complete", expanded=False)
            st.session_state.clarify_result = result
            st.session_state.step = 2
            reset_spec_state()
            st.success("需求澄清完成，请确认下面的关键选择。")
            st.session_state.debug = {"stage": "clarify", **get_last_llm_debug(), "result": result}

clarify_result = st.session_state.clarify_result
qa_answers = {}

if clarify_result:
    st.markdown(f"**识别到的意图：** {clarify_result.get('detected_intent', '')}")

    already_clear = clarify_result.get("already_clear", [])
    if already_clear:
        st.markdown("**已经明确的信息**")
        for item in already_clear:
            st.markdown(f"- {item}")

    questions = clarify_result.get("questions", [])
    for question in questions:
        question_id = question["id"]
        options = question["options"]
        default_option = question["default_option"]
        default_index = options.index(default_option) if default_option in options else 0

        with st.container(border=True):
            st.markdown(f"**{question['dimension']}**")
            st.write(question["question"])
            st.caption(question["why_it_matters"])
            selected = st.radio(
                "请选择",
                options,
                index=default_index,
                horizontal=True,
                key=f"answer_{question_id}",
                label_visibility="collapsed",
            )
            custom = st.text_input(
                "补充说明（可选）",
                key=f"custom_{question_id}",
                placeholder="如有更具体的要求，请在这里补充",
            )
            qa_answers[question_id] = {
                "dimension": question["dimension"],
                "selected": selected,
                "custom": custom.strip(),
            }

st.divider()
st.subheader("Step 2 · 生成与体检 Spec")

generate_disabled = not bool(clarify_result)
generate_clicked = st.button("生成 SDD 规格书", type="primary", disabled=generate_disabled)

if generate_clicked:
    with st.status("Step 2/2 · 正在生成与体检 SDD Spec", expanded=True) as step_status:
        st.write("阶段 A：生成初版规格")
        st.write("阶段 B：执行模糊词与遗漏质检")
        st.write("阶段 C：必要时自动修订并复检")
        try:
            result = generate_and_refine_spec(
                raw_requirement,
                qa_answers,
                api_key=api_key,
                base_url=base_url,
                model_name=model_name,
            )
            st.session_state.initial_spec = result["initial_spec"]
            st.session_state.initial_lint = result["initial_lint"]
            st.session_state.refined_spec = result["refined_spec"]
            st.session_state.final_lint = result["final_lint"]
            st.session_state.did_refine = result["did_refine"]

            final_spec = result["refined_spec"] if result["did_refine"] else result["initial_spec"]
            final_lint = result["final_lint"]
            st.session_state.debug = {"stage": "generate_and_refine", **get_last_llm_debug(), **result}

            if not isinstance(final_spec, str) or not final_spec.strip():
                step_status.update(label="Step 2/2 · 模型返回为空", state="error", expanded=True)
                st.error("规格生成步骤返回了空内容。请展开调试信息查看原始结果。")
                st.session_state.spec_markdown = ""
                st.session_state.lint_report = None
            elif final_spec.startswith("# 生成失败"):
                step_status.update(label="Step 2/2 · 规格生成失败", state="error", expanded=True)
                st.error(final_spec.replace("# 生成失败", "规格生成失败").strip())
                st.session_state.spec_markdown = ""
                st.session_state.lint_report = None
            elif final_spec.startswith("# 修订失败"):
                step_status.update(label="Step 2/2 · 规格修订失败", state="error", expanded=True)
                st.error(final_spec.replace("# 修订失败", "规格修订失败").strip())
                st.session_state.spec_markdown = ""
                st.session_state.lint_report = None
            elif isinstance(final_lint, dict) and final_lint.get("ok") is False:
                step_status.update(label="Step 2/2 · 质检失败", state="error", expanded=True)
                st.error(final_lint.get("error", "规格质检失败，请检查模型返回。"))
                st.session_state.spec_markdown = ""
                st.session_state.lint_report = final_lint
            else:
                step_status.update(label="Step 2/2 · Spec 生成与质检完成", state="complete", expanded=False)
                st.session_state.spec_markdown = final_spec
                st.session_state.lint_report = final_lint
                st.success("SDD 规格书已生成并完成质检。")
        except Exception as exc:
            step_status.update(label="Step 2/2 · 流程发生异常", state="error", expanded=True)
            st.session_state.spec_markdown = ""
            st.session_state.lint_report = None
            st.session_state.debug = {
                "stage": "generate_and_refine",
                **get_last_llm_debug(),
                "ok": False,
                "exception_type": type(exc).__name__,
                "exception": str(exc),
            }
            st.error(f"生成、质检或自我修正过程发生异常：{exc}")

    show_debug(payload=st.session_state.debug)

spec_markdown = st.session_state.spec_markdown
lint_report = st.session_state.lint_report

if spec_markdown:
    if st.session_state.did_refine:
        initial_score = st.session_state.initial_lint.get("score", 0) if st.session_state.initial_lint else 0
        final_score = st.session_state.final_lint.get("score", 0) if st.session_state.final_lint else 0
        st.error(
            f"🤖 Agent 检测到初版存在模糊词/遗漏项（初版评分 {initial_score} 分），"
            f"已自动执行自我反思修正（最终评分 {final_score} 分）"
        )
        with st.expander("查看初版与最终版差异", expanded=False):
            initial_text = st.session_state.initial_spec
            final_text = st.session_state.refined_spec
            diff = "".join(difflib.unified_diff(
                initial_text.splitlines(keepends=True),
                final_text.splitlines(keepends=True),
                fromfile="初版 Spec",
                tofile="修订版 Spec",
            ))
            st.code(diff or "两版内容没有文本差异", language="diff")

    spec_tab, lint_tab = st.tabs(["生成的 SDD 规格书", "Spec 质检报告"])

    with spec_tab:
        st.download_button(
            "下载 .md 文件",
            data=spec_markdown.encode("utf-8"),
            file_name="clarifyspec.md",
            mime="text/markdown",
        )
        st.markdown(spec_markdown)

    with lint_tab:
        if lint_report and lint_report.get("ok") is not False:
            score = lint_report.get("score", 0)
            st.metric("完整度评分", f"{score}/100")

            st.markdown("### 模糊词检查")
            ambiguous_terms = lint_report.get("ambiguous_terms", [])
            if ambiguous_terms:
                for item in ambiguous_terms:
                    st.warning(str(item))
            else:
                st.success("未发现模糊词问题。")

            st.markdown("### 遗漏检查项")
            missing_checks = lint_report.get("missing_checks", [])
            if missing_checks:
                for item in missing_checks:
                    st.info(str(item))
            else:
                st.success("未发现明显遗漏的检查项。")
        elif lint_report:
            st.error(lint_report.get("error", "质检报告解析失败，请重试。"))
