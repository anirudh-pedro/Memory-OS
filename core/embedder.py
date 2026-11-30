
import os
from typing import Any


class Embedder:
    _models: dict[str, Any] = {}
    _model = None  # Kept for backward compatibility

    def __init__(self, model_name: str | None = None):
        if model_name:
            self.model_name = model_name
        else:
            self.model_name = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")

    @property
    def model(self):
        if self.model_name not in Embedder._models:
            from sentence_transformers import SentenceTransformer
            try:
                loaded = SentenceTransformer(self.model_name)
            except Exception as e:
                try:
                    loaded = SentenceTransformer(self.model_name, local_files_only=True)
                except Exception:
                    raise e
            Embedder._models[self.model_name] = loaded
            Embedder._model = loaded
        return Embedder._models[self.model_name]

    def fit(self, documents=None):
        # Pre-trained SentenceTransformer models require no fitting
        pass

    def embed_documents(self, texts: list) -> list:
        if not texts:
            return []
        embeddings = self.model.encode(texts, convert_to_numpy=True)
        return [e.tolist() for e in embeddings]

    def embed_query(self, text: str) -> list:
        embedding = self.model.encode(text, convert_to_numpy=True)
        return embedding.tolist()

    _KNOWN_DIMENSIONS = {
        "all-MiniLM-L6-v2": 384,
        "paraphrase-MiniLM-L3-v2": 384,
        "BAAI/bge-small-en-v1.5": 384,
        "all-mpnet-base-v2": 768,
        "BAAI/bge-base-en-v1.5": 768,
        "BAAI/bge-large-en-v1.5": 1024,
    }

    def dimension(self) -> int:
        model = Embedder._models.get(self.model_name)
        if model is not None:
            if hasattr(model, "get_embedding_dimension"):
                dim = model.get_embedding_dimension()
                if dim:
                    return int(dim)
            if hasattr(model, "get_sentence_embedding_dimension"):
                dim = model.get_sentence_embedding_dimension()
                if dim:
                    return int(dim)
        return self._KNOWN_DIMENSIONS.get(self.model_name, 384)

    def version(self) -> str:
        return f"{self.model_name}-{self.dimension()}"
