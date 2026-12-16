"""RLE retrieval & high-context indexing package."""

from research_engine.retrieval.chunk_manager import build_source_blocks
from research_engine.retrieval.lexical_index import BM25Index
from research_engine.retrieval.semantic_index import SemanticIndex
from research_engine.retrieval.context_retriever import HybridContextRetriever, indexable_chunks_from_editor

__all__ = [
    "BM25Index",
    "HybridContextRetriever",
    "SemanticIndex",
    "build_source_blocks",
    "indexable_chunks_from_editor",
]
