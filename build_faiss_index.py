"""Optional prebuild step, as in Scout: python -m build_faiss_index."""

import os

from dotenv import load_dotenv

from rag import INDEX_FOLDER, build_knowledge_index


def main():
    load_dotenv()
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise SystemExit("Set OPENAI_API_KEY in .env before building the index.")
    index = build_knowledge_index(api_key,
                                  os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"),
                                  rebuild=True)
    print(f"Indexed {index.index.ntotal} policy chunks in {INDEX_FOLDER}")


if __name__ == "__main__":
    main()
