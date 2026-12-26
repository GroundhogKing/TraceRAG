from functools import lru_cache
import os
from pathlib import Path

import numpy as np
from langchain_core.embeddings import Embeddings


EMBEDDING_MODEL = "bge-m3"
EMBEDDING_DIM = 1024
RERANKER_MODEL = "bge-reranker-base"


class Encoder:
    def __init__(self, name):
        from tokenizers import Tokenizer
        import onnxruntime as ort

        folder = Path(os.getenv("TRACERAG_MODEL_DIR") or Path(__file__).resolve().parents[1] / "data/models") / name
        self.tokens = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokens.enable_truncation(max_length=512)
        self.tokens.enable_padding(pad_id=self.tokens.token_to_id("<pad>") or 0)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        self.session = ort.InferenceSession(str(folder / "model_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])

    def run(self, texts):
        for start in range(0, len(texts), 8):
            batch = self.tokens.encode_batch(texts[start:start + 8])
            inputs = {"input_ids": np.asarray([s.ids for s in batch], dtype=np.int64),
                      "attention_mask": np.asarray([s.attention_mask for s in batch], dtype=np.int64)}
            if len(self.session.get_inputs()) == 3:
                inputs["token_type_ids"] = np.zeros_like(inputs["input_ids"])
            yield self.session.run(None, inputs)[0]


@lru_cache(maxsize=2)
def encoder(name):
    try:
        return Encoder(name)
    except Exception as exc:
        from .engine import WorkspaceError
        raise WorkspaceError(f"无法加载 {name}，请在项目环境运行 python setup_models.py 后重试。") from exc


class SemanticEmbeddings(Embeddings):
    def embed_documents(self, texts):
        vectors = []
        for hidden in encoder(EMBEDDING_MODEL).run(texts):
            cls = hidden[:, 0, :]
            if cls.shape[1] != EMBEDDING_DIM:
                raise ValueError("向量维度与 BGE-M3 不一致")
            vectors.extend((cls / np.linalg.norm(cls, axis=1, keepdims=True)).tolist())
        return vectors

    def embed_query(self, text):
        return self.embed_documents([text])[0]


def rerank(question, texts):
    # Single pairs avoid padding and keep dynamic quantization independent of
    # the other candidates, so a score is reusable across cutoffs and strategies.
    model = encoder(RERANKER_MODEL)
    return [float(next(model.run([(question[:300], text)]))[0, 0]) for text in texts]

