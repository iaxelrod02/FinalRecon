# app.py
# Streamlit interface only. Agent, data, matching, and exports live in other files.
# Run from a terminal: python -m streamlit run app.py

import os
from pathlib import Path

import pandas as pd
import streamlit as st

from agent import ask_recon, create_chat_history, friendly_error
from data_io import guess_mapping, results_with_reviews, workbook_sheets, read_dataset
from demo_data import make_demo_data
from rag import build_knowledge_index
from rag import load_knowledge_index
from reconciliation import CLEARED_STATUSES, DEFAULT_RULES, REQUIRED_COLUMNS, summarize_exceptions
from workflow import create_context, execute_tool, run_reconciliation, save_review, source_evidence


ROOT = Path(__file__).resolve().parent
st.set_page_config(page_title="Recon | Brexel Services", page_icon="🔎", layout="wide")
st.markdown("""<style>
.stApp {background: #F5F7FB;}
[data-testid="stSidebar"] {background: #E9EFF6;}
[data-testid="stMetric"] {background: white; border: 1px solid #DCE4ED;
  border-radius: 12px; padding: 18px 20px; border-top: 4px solid #14857D;}
[data-testid="stMetricLabel"] {color: #40556E;}
.recon-label {color: #14857D; font-size: 0.78rem; letter-spacing: 0.14em; font-weight: 700;}
.recon-subtitle {color: #52677F; font-size: 1.05rem; margin-bottom: 1.2rem;}
.block-container {padding-top: 4.5rem; max-width: 1500px;}
[data-testid="stChatMessage"] {background: #FFFFFF; border: 1px solid #DCE4ED; border-radius: 12px;}
</style>
""", unsafe_allow_html=True)


def get_setting(name, default=""):
    try:
        return str(st.secrets.get(name, os.getenv(name, default)))
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        return os.getenv(name, default)


def initialize_session():
    defaults = {"chat_history": create_chat_history(), "chat_details": [], "context": None,
                "knowledge_index": None, "ai_turns": 0}
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def mapping_controls(frame, label):
    guessed = guess_mapping(frame.columns)
    st.markdown(f"**{label} column mapping**")
    mapping = {}
    for field in REQUIRED_COLUMNS:
        options = ["Select a column", *frame.columns]
        index = options.index(guessed[field]) if guessed[field] in options else 0
        choice = st.selectbox(field.title(), options, index=index, key=f"map_{label}_{field}")
        mapping[field] = choice
    return mapping


def upload_panel():
    st.subheader("Choose your two datasets")
    mode = st.radio("Data source", ["Synthetic demo", "Upload Excel files"], horizontal=True)
    source = reporting = None
    source_name, reporting_name = "source_ledger.xlsx", "reporting_extract.xlsx"
    if mode == "Synthetic demo":
        source, reporting, _ = make_demo_data()
        st.info("The demo has 1,025 rows in each file, including planted matches, duplicates, date shifts, and missing records.")
        cols = st.columns(2)
        for col, name in zip(cols, [source_name, reporting_name]):
            path = ROOT / "sample_data" / name
            if path.exists():
                col.download_button(f"Download {name}", path.read_bytes(), name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    else:
        columns = st.columns(2)
        loaded = []
        for col, label in zip(columns, ["Source ledger", "Reporting extract"]):
            with col:
                uploaded = st.file_uploader(label, type=["xlsx"], key=f"upload_{label}")
                frame = None
                if uploaded:
                    try:
                        raw_bytes = uploaded.getvalue()
                        sheet = st.selectbox("Worksheet", workbook_sheets(raw_bytes), key=f"sheet_{label}")
                        frame = read_dataset(raw_bytes, sheet)
                    except ValueError as exc:
                        st.error(str(exc))
                loaded.append((frame, uploaded.name if uploaded else ""))
        (source, source_name), (reporting, reporting_name) = loaded
    if source is None or reporting is None:
        st.caption("Upload both .xlsx files to configure a reconciliation. First row must contain column headings.")
        return
    with st.expander("Preview original records"):
        left, right = st.columns(2)
        left.write(f"Source: {len(source):,} rows")
        left.dataframe(source.head(8).astype(str), hide_index=True, width="stretch")
        right.write(f"Reporting: {len(reporting):,} rows")
        right.dataframe(reporting.head(8).astype(str), hide_index=True, width="stretch")
    with st.form("rules_form"):
        left, right, settings = st.columns([1, 1, 1.3])
        with left:
            source_mapping = mapping_controls(source, "Source")
        with right:
            reporting_mapping = mapping_controls(reporting, "Reporting")
        with settings:
            st.markdown("**Matching rules**")
            keys = st.selectbox("Match on", ["ID", "ID + account"])
            dollars = st.number_input("Amount tolerance (USD)", min_value=0.0, max_value=1_000_000.0, value=5.0, step=1.0)
            percentage = st.number_input("Percentage tolerance (%)", min_value=0.0, max_value=100.0, value=1.0, step=0.1)
            combination = st.selectbox("Amount rule", ["OR", "AND"], help="OR accepts either threshold. AND requires both. Percentage uses the absolute source amount.")
            days = st.number_input("Date tolerance (calendar days)", min_value=0, max_value=365, value=2)
            text_dates = st.selectbox("Text date format", ["YYYY-MM-DD", "MM/DD/YYYY", "DD/MM/YYYY"])
        st.caption("USD only. Duplicate keys and invalid rows always need review. A new run resets reviews and conversation; export your work first.")
        run_now = st.form_submit_button("Run reconciliation", type="primary")
        stage = st.form_submit_button("Load files for agent")
    if run_now or stage:
        rules = {**DEFAULT_RULES, "key_fields": ["id"] if keys == "ID" else ["id", "account"],
                 "amount_tolerance": dollars, "percent_tolerance": percentage,
                 "tolerance_mode": combination, "date_tolerance_days": days,
                 "date_format": {"YYYY-MM-DD": "%Y-%m-%d", "MM/DD/YYYY": "%m/%d/%Y", "DD/MM/YYYY": "%d/%m/%Y"}[text_dates]}
        try:
            context = create_context(source, reporting, rules, source_mapping, reporting_mapping,
                                     source_name, reporting_name)
            if run_now:
                with st.spinner("Validating and matching records..."):
                    run_reconciliation(context)
            else:
                # Validate structural mapping before activating the context.
                execute_tool("validate_and_clean", {}, context)
            st.session_state.context = context
            st.session_state.chat_history = create_chat_history()
            st.session_state.chat_details = []
            st.session_state.ai_turns = 0
            st.success("Run ready. Open Overview or Exception review." if run_now else "Files loaded. Ask the agent to reconcile them in Agent chat.")
        except ValueError as exc:
            st.error(str(exc))


def overview_panel(context):
    if not context or context["results"] is None:
        st.info("Run reconciliation in Upload & rules, or ask the agent to run it.")
        return
    summary = summarize_exceptions(context["results"])
    results = results_with_reviews(context["results"], context["reviews"])
    unresolved = results[(~results.status.isin(CLEARED_STATUSES)) & (results.review_status != "Resolved")]
    columns = st.columns(4)
    columns[0].metric("Review items", f"{summary['review_items']:,}")
    columns[1].metric("Cleared by rules", f"{summary['cleared_items']:,}")
    columns[2].metric("Exceptions", f"{summary['exception_items']:,}")
    columns[3].metric("Awaiting resolution", f"{len(unresolved):,}")
    st.caption(f"{summary['source_rows']:,} source rows · {summary['reporting_rows']:,} reporting rows. Items are key groups; duplicates can contain multiple rows.")
    left, right = st.columns([1, 1.6])
    with left:
        st.subheader("Classification")
        categories = pd.DataFrame(summary["categories"])
        labels = {"exact_match": "Exact match", "within_tolerance": "Within tolerance",
                  "partial_match": "Partial match", "mismatched": "Amount mismatch",
                  "duplicate_key": "Duplicate key", "unmatched_source": "Source only",
                  "unmatched_reporting": "Reporting only", "invalid_data": "Invalid data"}
        chart_data = categories.assign(Outcome=categories.status.map(labels), Items=categories.review_items)
        st.bar_chart(chart_data, x="Outcome", y="Items", color="#14857D", horizontal=True)
    with right:
        st.subheader("Largest known differences")
        largest = pd.DataFrame(summary["largest_differences"])
        if not largest.empty:
            largest = largest[["match_key", "status", "difference"]].rename(
                columns={"match_key": "Transaction", "status": "Outcome", "difference": "Difference (USD)"})
            largest["Outcome"] = largest.Outcome.map(labels)
        st.dataframe(largest, hide_index=True, width="stretch",
                     column_config={"Difference (USD)": st.column_config.NumberColumn(format="$%.2f")})
        st.caption(f"Known absolute exception differences: ${summary['known_absolute_exception_difference_usd']:,.2f}. {summary['exceptions_without_difference']} exceptions have no comparable difference. Unmatched balances are separate.")
    with st.expander("Totals by category"):
        st.dataframe(pd.DataFrame(summary["categories"]), hide_index=True, width="stretch")
    with st.expander("Active rules and run identity"):
        st.json({"run_id": context["run_id"], "created_at_utc": context["created_at"], **context["rules"]})


def review_panel(context):
    if not context or context["results"] is None:
        st.info("Run reconciliation to review exceptions.")
        return
    frame = results_with_reviews(context["results"], context["reviews"])
    exceptions = frame[~frame.status.isin(CLEARED_STATUSES)]
    if exceptions.empty:
        st.success("All items cleared under the active rules.")
        return
    filters = st.columns([1.2, 1, 1.5])
    chosen = filters[0].multiselect("Exception types", sorted(exceptions.status.unique()))
    review_status = filters[1].selectbox("Review status", ["All", "Open", "In review", "Resolved"])
    search = filters[2].text_input("Find an ID or account")
    visible = exceptions
    if chosen:
        visible = visible[visible.status.isin(chosen)]
    if review_status != "All":
        visible = visible[visible.review_status == review_status]
    if search:
        visible = visible[visible[["match_key", "source_account", "reporting_account"]].apply(
            lambda col: col.str.contains(search, case=False, regex=False)).any(axis=1)]
    display = ["result_id", "match_key", "status", "source_amount", "reporting_amount", "difference", "likely_reason", "review_status"]
    st.dataframe(visible[display], hide_index=True, width="stretch")
    st.caption(f"{len(visible):,} of {len(exceptions):,} exceptions shown.")
    if visible.empty:
        return
    selected = st.selectbox("Open an exception", visible.result_id.tolist(),
                            format_func=lambda rid: f"{visible.loc[visible.result_id == rid, 'match_key'].iloc[0]} · {rid}")
    context["selected_result_id"] = selected
    item = visible.loc[visible.result_id == selected].iloc[0]
    st.markdown(f"**{item['likely_reason']}**")
    st.write(item["supporting_detail"])
    st.caption(f"Policy references: {item['policy_reference']}. Likely reasons are hypotheses for investigation.")
    left, right = st.columns(2)
    with left:
        st.markdown("**Original source records**")
        st.dataframe(source_evidence(context, selected, "source").astype(str), hide_index=True, width="stretch")
    with right:
        st.markdown("**Original reporting records**")
        st.dataframe(source_evidence(context, selected, "reporting").astype(str), hide_index=True, width="stretch")
    existing = context["reviews"].get(selected, {})
    with st.form(f"review_{context['run_id']}_{selected}"):
        cols = st.columns(2)
        statuses = ["Open", "In review", "Resolved"]
        status = cols[0].selectbox("Set review status", statuses, index=statuses.index(existing.get("review_status", "Open")))
        reviewer = cols[1].text_input("Reviewer", value=existing.get("reviewer", ""), max_chars=100)
        note = st.text_area("Investigation or resolution note", value=existing.get("note", ""), max_chars=2000)
        if st.form_submit_button("Save review", type="primary"):
            try:
                save_review(context, selected, status, reviewer, note)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    st.caption("Review notes are kept for this browser session and included in Excel exports. Resolution does not alter the original classification.")


def cleared_panel(context):
    if not context or context["results"] is None:
        st.info("Run reconciliation to see cleared items.")
        return
    frame = results_with_reviews(context["results"], context["reviews"])
    st.dataframe(frame[frame.status.isin(CLEARED_STATUSES)], hide_index=True, width="stretch")


def chat_panel(context, api_key, model, embedding_model):
    st.subheader("Ask Recon")
    st.caption("Try: Reconcile the loaded files and summarize exceptions. Then: Explain the selected exception using policy and prior-month notes.")
    if not api_key:
        st.info("AI chat needs an OpenAI API key. Add OPENAI_API_KEY to .env locally or to your Streamlit app secrets. Matching, review, and export are already available.")
    else:
        st.caption("Chat sends your message, retrieved fictional policy, summary tool results, and selected exception details to OpenAI. Full uploaded workbooks are not sent or embedded.")
    if st.button("New conversation"):
        st.session_state.chat_history = create_chat_history()
        st.session_state.chat_details = []
        st.session_state.ai_turns = 0
        st.rerun()
    turn = 0
    for message in st.session_state.chat_history:
        with st.chat_message(message["role"], avatar="🔎" if message["role"] == "assistant" else "👤"):
            st.markdown(message["content"])
            if message["role"] == "assistant" and turn < len(st.session_state.chat_details):
                details = st.session_state.chat_details[turn]
                with st.expander("Retrieved sources and tool activity"):
                    for source in details["sources"]:
                        st.markdown(f"**[{source['citation']}] {source['source']}, page {source['page']}**")
                        st.text(source["text"])
                    st.json(details["tool_trace"])
                turn += 1
    prompt = st.chat_input("Ask about this reconciliation...", disabled=not api_key)
    if prompt:
        if st.session_state.ai_turns >= 40:
            st.error("This session reached its 40-turn AI limit. The reconciliation tools remain available.")
            return
        try:
            with st.spinner("Recon is retrieving policy and checking tools..."):
                if st.session_state.knowledge_index is None:
                    st.session_state.knowledge_index = build_knowledge_index(api_key, embedding_model)
                result = ask_recon(st.session_state.chat_history, prompt, context, api_key,
                                   st.session_state.knowledge_index, model)
                st.session_state.chat_details.append(result)
                st.session_state.ai_turns += 1
            st.rerun()
        except Exception as exc:
            st.error(friendly_error(exc))


def export_panel(context):
    if not context or context["results"] is None:
        st.info("Run reconciliation to create an Excel report.")
        return
    st.subheader("Export the review package")
    st.write("Includes summary metrics, every exception, cleared items, original and standardized evidence, matching rules, and review history.")
    if st.button("Prepare Excel report", type="primary"):
        with st.spinner("Creating the workbook..."):
            execute_tool("export_exceptions", {}, context)
    if context.get("export_bytes"):
        st.download_button("Download reconciliation workbook", context["export_bytes"],
                           f"reconciliation_{context['run_id']}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.caption("Exports are snapshots. Download again after changing reviewer notes. Source workbooks are never modified.")


def main():
    initialize_session()
    api_key = get_setting("OPENAI_API_KEY")
    model = get_setting("OPENAI_MODEL", "gpt-4o-mini")
    embedding_model = get_setting("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    with st.sidebar:
        st.image(str(ROOT / "images" / "brexel_logo.svg"), width=195)
        st.caption("BREXEL SERVICES  ·  RECON")
        st.markdown("Source to report reconciliation")
        st.divider()
        st.markdown("**1** Upload or use demo data  \n**2** Set matching rules  \n**3** Ask Recon and review  \n**4** Export your work")
        st.divider()
        st.caption("Fictional company and synthetic demo data. Built for the Excel Reconciliation & Exception Finder project.")
        st.caption("AI key configured" if api_key else "Local reconciliation available · AI key not configured")
        st.caption("Session storage only. Download reviews before leaving.")
    st.markdown('<div class="recon-label">FINANCE OPERATIONS / RECONCILIATION</div>', unsafe_allow_html=True)
    st.title("Reconciliation workspace")
    st.markdown('<div class="recon-subtitle">Compare ledger and reporting data, review exceptions, and export the evidence.</div>', unsafe_allow_html=True)
    tabs = st.tabs(["Upload & rules", "Overview", "Exception review", "Cleared items", "Agent chat", "Export"])
    with tabs[0]:
        upload_panel()
    context = st.session_state.context
    if context:
        st.caption(f"Active run: {context['run_id']} · {context['source_name']} → {context['reporting_name']}. Displayed results use the last submitted rules.")
    with tabs[1]:
        overview_panel(context)
    with tabs[2]:
        review_panel(context)
    with tabs[3]:
        cleared_panel(context)
    with tabs[4]:
        chat_panel(context, api_key, model, embedding_model)
    with tabs[5]:
        export_panel(context)


if __name__ == "__main__":
    main()
