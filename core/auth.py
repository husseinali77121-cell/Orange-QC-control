"""
core/auth.py
------------
Lightweight password gate + operator identification.

Kept intentionally simple (single shared QC access password, like the branch
passwords in HVMS/Send-Out) because the people entering QC are lab
technologists on shift, not per-branch accounts. What matters for ISO 15189
traceability is capturing WHO ran the QC and WHICH branch — not a heavy
login system — so we ask for an operator name + branch once per session.

Secrets used (see .streamlit/secrets.toml.example):
  qc_access_password : str
  branches           : list[str]   (defaults to Orange Lab's two branches)
"""

import streamlit as st

DEFAULT_BRANCHES = ["La Cité", "Diamond"]


def get_branches():
    try:
        branches = st.secrets.get("branches")
        if branches:
            return list(branches)
    except Exception:
        pass
    return DEFAULT_BRANCHES


def require_login() -> bool:
    """Renders a login form if needed. Returns True once the session is
    authenticated with an operator name + branch selected."""

    if st.session_state.get("qc_authed"):
        return True

    st.title("🧪 Orange Lab — BK-280 QC / Westgard")
    st.caption("Quality Control decision support for the BIOBASE BK-280")

    configured_password = None
    try:
        configured_password = st.secrets.get("qc_access_password")
    except Exception:
        pass

    if not configured_password:
        # Kept open so the lab isn't locked out, but say so plainly.
        st.error("⚠️ No QC password is set — anyone with the link can enter. Set `qc_access_password` "
                 "(and `qc_admin_password`) in the app's secrets (Streamlit Cloud → Settings → Secrets, "
                 "or `.streamlit/secrets.toml`).")

    with st.form("login_form"):
        operator = st.text_input("Operator name / اسم الفني المسؤول")
        branch = st.selectbox("Branch / الفرع", get_branches())
        pwd = None
        if configured_password:
            pwd = st.text_input("QC access password", type="password")
        submitted = st.form_submit_button("Enter / دخول")

    if submitted:
        if not operator.strip():
            st.error("Please enter your name / من فضلك اكتب الاسم")
            return False
        if configured_password and pwd != configured_password:
            st.error("Incorrect password / كلمة السر غير صحيحة")
            return False
        st.session_state["qc_authed"] = True
        st.session_state["qc_operator"] = operator.strip()
        st.session_state["qc_branch"] = branch
        st.rerun()

    return False


def require_admin() -> bool:
    """Extra gate for configuration-changing pages (Test Setup: adding
    tests, changing mean/SD, registering new lots). Separate from the
    general QC-entry password so day-to-day QC entry doesn't need to carry
    the same weight as "who's allowed to change the reference values every
    other page's verdicts depend on".

    If `qc_admin_password` isn't configured in secrets, admin pages stay
    CLOSED (Dec 2026 — before, the gate was skipped, so anyone could change
    mean/SD or lots) and a clear "set the password in secrets" message is
    shown instead.
    """
    if st.session_state.get("qc_admin_authed"):
        return True

    configured = None
    try:
        configured = st.secrets.get("qc_admin_password")
    except Exception:
        pass

    if not configured:
        st.error("🔒 Admin pages are closed: no admin password is set. Add `qc_admin_password = \"...\"` "
                 "to the app's secrets (Streamlit Cloud → Settings → Secrets, or `.streamlit/secrets.toml`), "
                 "then reload.")
        return False

    st.warning("🔒 This page changes reference values that every QC verdict depends on. "
               "Supervisor/admin password required.")
    with st.form("admin_gate_form"):
        pwd = st.text_input("Admin password", type="password")
        ok = st.form_submit_button("Unlock")
    if ok:
        if pwd == configured:
            st.session_state["qc_admin_authed"] = True
            st.rerun()
        else:
            st.error("Incorrect admin password.")
    return False


def current_operator() -> str:
    return st.session_state.get("qc_operator", "Unknown")


def current_branch() -> str:
    return st.session_state.get("qc_branch", get_branches()[0])


def branch_index() -> int:
    """Index of the signed-in branch inside get_branches(), for selectboxes.

    Pages 3/5/6 used to default their Branch selector to the FIRST configured
    branch, so a technologist signed in at Diamond opened the chart/report
    page on La Cité's data unless they noticed and switched.
    """
    branches = get_branches()
    current = current_branch()
    return branches.index(current) if current in branches else 0


def logout_button():
    if st.sidebar.button("🚪 Logout / خروج"):
        for k in ("qc_authed", "qc_operator", "qc_branch", "qc_admin_authed"):
            st.session_state.pop(k, None)
        st.rerun()
