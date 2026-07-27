# pip install langchain-openai streamlit langchain-core langchain
import sys
sys.stdout.reconfigure(encoding='utf-8')

import streamlit as st
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage

def init_session():
    if "messages" not in st.session_state:
        st.session_state["messages"] = []

def main():
    st.title("旅游对话助手")

    with st.sidebar:
        st.header("模型配置")
        model_name = st.text_input("模型名称", value="kimi-k2.7-code")
        system_prompt = st.text_area(
            "System Prompt",
            value="你是一个专业的旅游助手，擅长为用户提供旅游路线规划、景点推荐、美食推荐等服务。回答要友好、详细、有帮助。",
            height=100
        )
        temperature = st.slider("Temperature", min_value=0.0, max_value=1.0, value=0.7, step=0.01)
        max_tokens = st.number_input("Max Tokens", min_value=100, max_value=8000, value=2000, step=100)
        
        if st.button("清空对话"):
            st.session_state["messages"] = []
            st.rerun()

    init_session()

    for msg in st.session_state["messages"]:
        st.chat_message(msg["role"]).write(msg["content"])

    if prompt := st.chat_input("请输入你的问题..."):
        st.chat_message("user").write(prompt)
        st.session_state["messages"].append({"role": "user", "content": prompt})

        messages_for_api = []
        if system_prompt.strip():
            messages_for_api.append(SystemMessage(content=system_prompt.strip()))
        for msg in st.session_state["messages"]:
            if msg["role"] == "user":
                messages_for_api.append(HumanMessage(content=msg["content"]))

        llm = ChatOpenAI(
            model="kimi-k2.7-code",
            api_key="sk-riRZBSOBkpfsAUQFYBh0VsX2jYUr9WbV6WxuVFJbgIWKZClh",
            base_url="https://tokenhub.tencentmaas.com/v1",
            temperature=temperature,
            max_tokens=max_tokens,
            streaming=True,
        )
        
        with st.chat_message("assistant"):
            try:
                full_response = ""
                placeholder = st.empty()
                
                for chunk in llm.stream(messages_for_api):
                    if chunk.content:
                        full_response += chunk.content
                        placeholder.markdown(full_response)
                
                st.session_state["messages"].append({"role": "assistant", "content": full_response})
            except Exception as e:
                error_msg = f"调用大模型失败：{str(e)}"
                st.write(error_msg)
                st.session_state["messages"].append({"role": "assistant", "content": error_msg})

if __name__ == "__main__":
    main()