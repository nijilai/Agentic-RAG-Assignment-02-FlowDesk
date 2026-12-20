"""Prepare FlowDesk passages offline. Use --index for live embedding and storage."""

import argparse
import os

import pymupdf

# config loads dotenv on import. Keep the offline command independent of secrets.
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", action="store_true", help="Embed and store passages")
    args = parser.parse_args()
    if not args.index:
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"

import config


def split(text: str, size: int, overlap: int) -> list[str]:
    """Overlap raw character windows, then trim and discard short fragments."""
    chunks = []
    for start in range(0, len(text), size - overlap):
        chunk = text[start:start + size].strip()
        if len(chunk) > 80:
            chunks.append(chunk)
    return chunks


def prepare_chunks():
    """Keep each passage on one page so its citation is unambiguous."""
    ids, documents, metadatas = [], [], []
    pages = 0
    for filename, meta in config.DOCUMENTS.items():
        with pymupdf.open(config.DATA_DIR / filename) as pdf:
            pages += len(pdf)
            for page_no, page in enumerate(pdf, start=1):
                chunks = split(page.get_text(), config.CHUNK_SIZE, config.CHUNK_OVERLAP)
                for i, chunk in enumerate(chunks):
                    ids.append(f"{meta['doc_type']}-p{page_no}-c{i}")
                    documents.append(chunk)
                    metadatas.append({**meta, "source": filename, "page": page_no})
    print(f"Prepared {len(config.DOCUMENTS)} documents, {pages} pages, {len(ids)} chunks")
    return ids, documents, metadatas


def get_collection():
    """Only the live path needs Chroma and the OpenAI embedding function."""
    import chromadb
    from chromadb.utils.embedding_functions import OpenAIEmbeddingFunction

    embed = OpenAIEmbeddingFunction(
        api_key_env_var="OPENAI_API_KEY", model_name=config.EMBED_MODEL
    )
    client = chromadb.PersistentClient(path=str(config.CHROMA_DIR))
    return client.get_or_create_collection(
        name=config.COLLECTION,
        embedding_function=embed,
        metadata={"hnsw:space": "cosine"},
    )


def main(index: bool = False):
    ids, documents, metadatas = prepare_chunks()
    if index:
        collection = get_collection()
        # Stable IDs update existing records instead of adding duplicate rows.
        collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
        print(f"Stored {collection.count()} chunks in {config.COLLECTION}")


if __name__ == "__main__":
    main(args.index)
