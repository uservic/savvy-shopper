import os
import time

import requests
import streamlit as st

from savvy_shopper.ui.components import render_price_comparison

API_URL = os.getenv("API_URL", "http://backend:8000")

st.set_page_config(page_title="SavvyShopper", page_icon="🛍️", layout="wide")
st.title("🛍️ SavvyShopper")
st.caption("Независимый ИИ-консьерж: анализ форумов без рекламы и честный ценовой коридор")

if "session_id" not in st.session_state:
    st.session_state.session_id = None
if "messages" not in st.session_state:
    st.session_state.messages = []
if "awaiting_reply" not in st.session_state:
    st.session_state.awaiting_reply = False

col_chat, col_input = st.columns([1.4, 1], gap="large")


def poll_session(session_id: str, status_box) -> dict:
    data = requests.get(f"{API_URL}/api/v1/sessions/{session_id}").json()
    while data["status"] in ("PENDING", "PROCESSING"):
        status_box.info(f"⏳ {data['current_step']}")
        time.sleep(1.5)
        data = requests.get(f"{API_URL}/api/v1/sessions/{session_id}").json()
    status_box.empty()
    return data


with col_input:
    with st.container(border=True):
        if st.session_state.awaiting_reply:
            st.subheader("💬 Уточните детали")
            placeholder_text = "Например: Бюджет до 85 000 ₽, важна хорошая камера и 256 ГБ памяти..."
            btn_label = "Отправить уточнение"
        else:
            st.subheader("📝 Ваш запрос")
            placeholder_text = (
                "Опишите, что ищете в свободной форме...\n\n"
                "Например: Хочу купить топовый смартфон Samsung в подарок, бюджет до 90 тыс. ₽"
            )
            btn_label = "🔍 Начать исследование"

        with st.form("query_form", clear_on_submit=True):
            user_input = st.text_area(
                label="Параметры поиска",
                placeholder=placeholder_text,
                height=150,
                label_visibility="collapsed",
            )
            submitted = st.form_submit_button(btn_label, type="primary", use_container_width=True)

        if st.session_state.messages:
            if st.button("🔄 Начать новый поиск", use_container_width=True):
                st.session_state.session_id = None
                st.session_state.messages = []
                st.session_state.awaiting_reply = False
                st.rerun()

        if st.button("📂 Загрузить последний отчёт", use_container_width=True):
            resp = requests.get(f"{API_URL}/api/v1/sessions/latest", timeout=10.0)
            if resp.status_code == 200:
                data = resp.json()
                st.session_state.session_id = data["id"]
                st.session_state.messages = [
                    {"role": "user", "content": data["user_query"]},
                    {
                        "role": "assistant",
                        "content": data["result_markdown"],
                        "corridor": data.get("price_corridor"),
                        "report_md": data["result_markdown"],
                        "short_id": data["id"][:8],
                        "trace": data.get("execution_trace") or [],
                    },
                ]
                st.rerun()
            else:
                st.warning("Завершённых отчётов в базе пока нет.")


with col_chat:
    if not st.session_state.messages:
        st.info("👈 Опишите задачу в окне справа — ИИ изучит профильные форумы (4PDA, iXBT, Reddit) и соберёт честный ценовой коридор без рекламы.")

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

            render_price_comparison(msg.get("corridor"))

            if msg.get("report_md"):
                st.download_button(
                    label="📥 Скачать справку (.md)",
                    data=msg["report_md"],
                    file_name=f"savvy_report_{msg['short_id']}.md",
                    mime="text/markdown",
                    key=f"dl_{msg['short_id']}",
                )
            if msg.get("trace"):
                with st.expander("🛠️ Трассировка работы агентов (Trace)"):
                    for step_info in msg["trace"]:
                        st.markdown(f"**{step_info['step']}** — `{step_info['duration_ms']} мс`")
                        st.json(step_info["data"])

    status_placeholder = st.empty()

if submitted and user_input.strip():
    clean_text = user_input.strip()
    st.session_state.messages.append({"role": "user", "content": clean_text})

    if st.session_state.session_id is None:
        resp = requests.post(f"{API_URL}/api/v1/sessions", json={"query": clean_text, "domain": "smartphones"})
        if resp.status_code != 201:
            st.error("Ошибка связи с сервером FastAPI")
            st.stop()
        st.session_state.session_id = resp.json()["id"]
    else:
        resp = requests.post(
            f"{API_URL}/api/v1/sessions/{st.session_state.session_id}/reply",
            json={"answer": clean_text},
        )
        if resp.status_code != 200:
            st.error(f"Ошибка отправки ответа: {resp.text}")
            st.stop()

    result = poll_session(st.session_state.session_id, status_placeholder)

    if result["status"] == "WAITING_FOR_INFO":
        questions = result.get("clarification_questions") or []
        q_text = "**Чтобы подобрать точный вариант, уточните пару деталей:**\n" + "\n".join(
            f"- {q}" for q in questions
        )
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": q_text,
                "trace": result.get("execution_trace") or []
            }
        )
        st.session_state.awaiting_reply = True
        st.rerun()

    elif result["status"] == "COMPLETED":
        report = result["result_markdown"]
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": report,
                "corridor": result.get("price_corridor"),
                "report_md": report,
                "short_id": st.session_state.session_id[:8],
                "trace": result.get("execution_trace") or [],
            }
        )

        st.session_state.session_id = None
        st.session_state.awaiting_reply = False
        st.rerun()

    else:
        user_friendly_err = (
            "😔 Не удалось завершить исследование: возникла временная задержка при обращении "
            "к внешним источникам или локальной модели. Попробуйте отправить запрос ещё раз."
        )
        st.session_state.messages.append({"role": "assistant", "content": user_friendly_err})
        st.session_state.session_id = None
        st.session_state.awaiting_reply = False
        st.rerun()
