"""Arabic-first presentation helpers for the transitional Streamlit UI."""
from __future__ import annotations

import streamlit as st


def configure_arabic_ui() -> None:
    st.markdown(
        """
        <style>
        :root { direction: rtl; }
        [data-testid="stAppViewContainer"], [data-testid="stSidebar"] { direction: rtl; }
        [data-testid="stMarkdownContainer"], .stTextInput, .stTextArea, .stSelectbox,
        .stButton, .stAlert, [data-testid="stMetric"] { text-align: right; }
        [data-testid="stChatMessage"] { direction: rtl; text-align: right; }
        code, pre, .stDataFrame { direction: ltr; text-align: left; }
        </style>
        """,
        unsafe_allow_html=True,
    )
