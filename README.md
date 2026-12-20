# FlowDesk | Agentic RAG with LangGraph

FlowDesk is a fictional helpdesk product. This assignment builds a research assistant for product, sales and support teams. It searches five supplied PDFs, compares targets with actual results, and cites the document and page behind each answer. Reviewers can approve, edit or reject sensitive drafts.

[Assignment guide](Assignment_2_Agentic_RAG_LangGraph.pdf) · [Questions](Questions.pdf) · [Verification and answers](product_rag/answers.md)

## How it works

![FlowDesk indexing, research, evidence grading and review workflow](FlowDesk-workflow.png)

Indexing splits each PDF page into 800-character passages with 150 characters of overlap. Stable passage IDs let Chroma update existing records on re-indexing. The agent selects up to four searches per round. Each search returns up to eight matches. A local cross-encoder ranks unique passages against the original question and retains up to six.

The grader can request one more round. The assistant cites the selected evidence or acknowledges gaps. The output check masks email addresses and phone numbers. Discount, refund and roadmap commitments or numerical grounding below 90% pause for review. Both interfaces stream node updates (Extension A).

See the [compiled Mermaid graph](product_rag/workflow.mmd) or the rendered graph at the end of [answers.md](product_rag/answers.md#compiled-workflow).

## Technology

| Role | Tools |
|---|---|
| Workflow and review | Python, LangGraph, in-memory checkpoints |
| Research, grading and drafting | LangChain, OpenAI `gpt-4o-mini` |
| PDF indexing and search | PyMuPDF, OpenAI `text-embedding-3-small`, persistent ChromaDB |
| Reranking | Sentence Transformers, `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| Interfaces and configuration | Python CLI, Streamlit, python-dotenv |

## Run locally

Tested with Python 3.12.10 on Windows. In PowerShell, start at the repository root. The first installation and model download require internet access.

```powershell
Set-Location product_rag
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

### 1. Verify the documents offline

```powershell
.\.venv\Scripts\python.exe ingest.py
```

Expect **5 documents, 10 pages and 27 chunks**. This check does not create the index.

### 2. Configure OpenAI and build the index

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Open `product_rag/.env` locally and set `OPENAI_API_KEY` to your own key. Keep it out of Git. Indexing sends document text to OpenAI. Questions and selected evidence also go to OpenAI during research. API usage may incur charges. Use the supplied fictional material only.

```powershell
.\.venv\Scripts\python.exe ingest.py --index
```

This creates `chroma_db/` with the `flowdesk_docs` collection. Run once before asking questions. Re-indexing can incur embedding charges. The first research run downloads the reranker from Hugging Face.

### 3. Choose an interface

**CLI**

```powershell
.\.venv\Scripts\python.exe main.py "How much does the Growth plan cost per agent?"
```

**Streamlit**

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

Open [localhost:8501](http://localhost:8501). Stop with Ctrl+C. To test review, ask “Can I promise a customer that voice will be live by January 2027?” Check the draft against Releases page 2 before deciding.

## Assignment verification

The [assessment record](product_rag/answers.md) covers **30 PASS, 1 PARTIAL and 0 FAIL** after targeted retests. It includes 26 integrated runs for A–F (both modes for D1 and D2), written checks G1–G6 and the isolated G7 retry experiment. Earlier failures are documented. These results span prompt revisions and are not a single regression run.

## Known limitations

- **B4 — partial.** Growth’s 1.6% monthly churn is the overall rate. Missing voice support was the leading reason. The draft attributed a specific share to voice without evidence and required a reviewer edit.
- Numerical grounding checks whether numbers appear in the evidence. It can flag correct calculations and miss incorrect interpretations. Verify page citations and business commitments manually.
- Searches and rankings can vary. Some questions trigger an unnecessary second round. In-memory reviews require the same running process and session.
- The supplied customer interviews contain fictional contact details for privacy tests. Output masking does not sanitize the source PDFs.
