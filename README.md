# Recon | Brexel Services

**Ian Axelrod · BSAN 400 · University of Kansas · Fall 2026**

<!-- After deployment, replace this comment with [Try Recon](your actual Streamlit URL) and [LinkedIn](your actual profile URL). -->
<!-- Add a screenshot from the synthetic demo to images/recon-overview.png, then replace this comment with ![Recon overview showing cleared records and exceptions](images/recon-overview.png). -->

Recon compares a source ledger with a downstream reporting extract for Brexel Services, a fictional company. A finance reviewer can see which records cleared, investigate discrepancies against the original rows, and export a review workbook. The chat assistant can explain a result using the current run and look up investigation guidance in the demo policy documents.

## Try the demo

1. Open **Upload & rules** and select **Synthetic demo**. The demo generates two workbooks with 1,025 rows each, including duplicate keys, date shifts, and missing records.
2. Keep the default matching rules and select **Run reconciliation**. Open **Overview** to see the results.
3. In **Exception review**, select a discrepancy, compare the source and reporting evidence, and save a review note.
4. In **Agent chat**, try one of the questions below. In **Export**, select **Prepare Excel report** and download the workbook before starting another run.

| Example question | Evidence to look for |
| --- | --- |
| How many exceptions are in this run? | Counts from the reconciliation summary |
| What does the policy say about investigating duplicate keys? | A policy excerpt with its document and page |
| How many items need review, and what does the policy say to check first? | A current-run count and cited guidance |

## How it works

```mermaid
flowchart TD
    A["Demo or uploaded Excel files"] --> B["Validate and match records"]
    B --> C["Review exceptions"]
    C --> D["Export Excel workbook"]
    Q["Reviewer question"] --> E["Recon agent"]
    E --> F["Current-run tools"]
    B --> F
    E --> G["Policy search"]
    P["Demo PDFs and FAISS index"] --> G
    F --> H["Answer with evidence"]
    G --> H
```

Python functions validate the column mappings, compare records using the selected ID, amount, and date rules, and classify the results. The LangChain agent calls tools for run-specific counts and amounts. For policy questions, it searches PDF passages indexed with OpenAI embeddings and FAISS. The Streamlit interface keeps the current run, conversation, and review notes in session state.

## Design decisions

- **Repeatable matching.** Dollar differences are calculated in integer cents. A reviewer can change the amount and date tolerances and run the same comparison again.
- **Separate evidence for counts and policy.** A question about today’s exceptions uses the active run. A question about review procedure uses the policy documents and returns page references.
- **Human review.** Duplicate keys and invalid rows go to the review queue. Reviewers can compare original rows and record a disposition before exporting.

<!-- Add one short personal example before submitting: What failed during testing? What did you change? How did you verify the fix? -->

## Scope and limitations

The upload workflow supports two .xlsx files and USD amounts. Reviews belong to the active session. Starting a new run resets the review state, so export any notes you want to keep. The synthetic demo, matching, review, and Excel export can be tried without an API key. Agent chat requires an OpenAI API key.

## Run locally

Use Python 3.12. Clone or download the repository, open a terminal in the folder containing app.py, and run these commands on macOS or Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run app.py
```

For chat, create a local file named `.streamlit/secrets.toml` containing the following entry, substitute your own key, and restart Streamlit:

```toml
OPENAI_API_KEY = "replace-with-your-key"
```

## Deploy on Streamlit Community Cloud

Choose the GitHub repository and branch containing this project. Set the main file path to `app.py` and select Python 3.12 in **Advanced settings**. Enter the same TOML entry with your actual key in the **Secrets** field. Deploy and test both the synthetic reconciliation and a policy question.

Keep the demo policy PDFs in `rag_files/`. Recon checks the PDFs before loading an index and builds `faiss_index/` on demand. The sidebar loads `images/brexel_logo.svg`. Keep the capitalization of both file and folder names exactly as referenced in the code.

**Stack** · Python, Streamlit, pandas, openpyxl, LangChain, OpenAI, FAISS, and pypdf.
