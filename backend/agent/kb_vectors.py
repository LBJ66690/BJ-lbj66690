"""Optional, local CPU embedding index for the pinned Guizhou corpus."""
from hashlib import file_digest, sha256
import logging
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

LOG = logging.getLogger(__name__)
MODEL = "bge-small-zh-v1.5"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}
INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
DIMENSION = 512


def load_vectors(rows, corpus_digest):
    configured = os.environ.get("GUIZHOU_KB_VECTOR_DIR")
    if configured == "off":
        return None
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    root = Path(configured) if configured else local / "GuizhouTravel" / MODEL
    if not configured and not root.is_dir():
        return None
    try:
        return DenseIndex(root, rows, corpus_digest)
    except Exception as exc:
        LOG.warning("Guizhou vector index unavailable (%s); using lexical retrieval", type(exc).__name__)
        return None


class DenseIndex:
    def __init__(self, root, rows, corpus_digest):
        for name, digest in FILES.items():
            with (root / name).open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError("unexpected vector model asset")
        dependency_dir = str(root / "python")
        sys.path.append(dependency_dir)
        try:
            import numpy
            import onnxruntime
            from tokenizers import Tokenizer
        finally:
            sys.path.remove(dependency_dir)
        self.np = numpy
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(
            str(root / "model_quantized.onnx"), sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.inputs = {item.name for item in self.session.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        self.positions = {row["chunk_id"]: index for index, row in enumerate(rows)}
        version = sha256(("v1" + corpus_digest + "".join(FILES.values())).encode()).hexdigest()[:24]
        self.version = version
        cache = root / f"corpus-{version}.npy"
        try:
            matrix = numpy.load(cache, allow_pickle=False)
            if (matrix.shape != (len(rows), DIMENSION) or matrix.dtype != numpy.float32
                    or not numpy.allclose(numpy.linalg.norm(matrix, axis=1), 1, atol=1e-4)):
                raise ValueError("invalid embedding cache")
        except (OSError, ValueError, EOFError):
            matrix = numpy.concatenate([
                self.encode([row["embedding_text"] for row in rows[start:start + 8]])
                for start in range(0, len(rows), 8)
            ])
            temporary = None
            try:
                with NamedTemporaryFile(dir=root, suffix=".npy", delete=False) as stream:
                    temporary = Path(stream.name)
                    numpy.save(stream, matrix, allow_pickle=False)
                temporary.replace(cache)
            except OSError:
                LOG.warning("Guizhou vector index cache could not be written")
            finally:
                if temporary:
                    temporary.unlink(missing_ok=True)
        self.matrix = matrix

    def encode(self, texts):
        encoded = self.tokenizer.encode_batch(texts)
        inputs = {
            "input_ids": [item.ids for item in encoded],
            "attention_mask": [item.attention_mask for item in encoded],
            "token_type_ids": [item.type_ids for item in encoded],
        }
        tensors = {k: self.np.asarray(v, dtype=self.np.int64) for k, v in inputs.items() if k in self.inputs}
        values = self.session.run(None, tensors)[0][:, 0, :]
        norms = self.np.linalg.norm(values, axis=1, keepdims=True)
        if values.shape != (len(texts), DIMENSION) or not self.np.isfinite(norms).all() or (norms == 0).any():
            raise ValueError("invalid embedding output")
        return values / norms

    def search(self, query, candidates):
        ids = [row["chunk_id"] for row, _ in candidates]
        positions = [self.positions[cid] for cid in ids]
        scores = self.matrix[positions] @ self.encode([INSTRUCTION + query])[0]
        return dict(zip(ids, scores.tolist(), strict=True))
