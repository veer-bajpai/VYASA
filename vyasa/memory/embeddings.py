"""Optional meaning-based search. With `fastembed` installed (~70 MB model, CPU, ~200 MB RAM),
memories are also matched by meaning ("which theme do I like?" finds "prefers dark mode").
Without it, keyword search alone is used. Setting: memory.embeddings = auto | off."""
from __future__ import annotations

import logging
import math

log = logging.getLogger("vyasa.memory")
MODEL = "BAAI/bge-small-en-v1.5"


class FastEmbedder:
    def __init__(self, model: str = MODEL) -> None:
        from fastembed import TextEmbedding
        self.model = TextEmbedding(model_name=model)
        self.name = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self.model.embed(texts)]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def select_embedder(cfg):
    setting = str(cfg.get("memory.embeddings", "auto")).lower()
    if setting in ("off", "false", "none"):
        return None
    try:
        return FastEmbedder(cfg.get("memory.embedding_model", MODEL))
    except ImportError:
        if setting not in ("auto",):
            log.warning("memory.embeddings is on but fastembed isn't installed; using keyword search")
        return None
    except Exception:
        log.exception("Couldn't load the embedding model; using keyword search")
        return None
