"""One vector for one text, in a process of its own: the memory of the model returns to the system at once.

With --serve it answers line by line until its input is closed. Requests of the search come this way."""

import hashlib
import json
import math
import os
import sys
from pathlib import Path

from nextstack.paper_similarity import DIMENSIONS

# Xenova/all-MiniLM-L6-v2, revision 751bff3
ARTIFACTS = {
    "model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
}
MAX_TOKENS = 512


def load(directory):
    """A function that turns a text into {"embedding": [...]} or {"error": ...}."""
    for filename, digest in ARTIFACTS.items():
        with (directory / filename).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                return lambda text: {"error": "model_artifact_mismatch"}
    # The official builds report their use to Microsoft unless this is set before they are loaded.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import numpy
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    tokenizer.no_padding()
    tokenizer.enable_truncation(MAX_TOKENS)
    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    session = ort.InferenceSession(
        str(directory / "model_quantized.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
    )

    def vector(text):
        ids = tokenizer.encode(text).ids
        inputs = {"input_ids": ids, "attention_mask": [1] * len(ids), "token_type_ids": [0] * len(ids)}
        output, *_ = session.run(
            None, {item.name: numpy.array([inputs[item.name]], dtype=numpy.int64) for item in session.get_inputs()}
        )
        # There is one text without padding, so the plain mean is the mean over its tokens.
        mean = output[0].mean(axis=0)
        size = float(numpy.linalg.norm(mean))
        if mean.shape != (DIMENSIONS,) or not math.isfinite(size) or size == 0:
            return {"error": "invalid_embedding"}
        return {"embedding": (mean / size).tolist()}

    return vector


def main():
    try:
        vector = load(Path(os.environ["BLACKLODGE_INDEX_MODEL_DIR"]))
    except (KeyError, OSError, ImportError):

        def vector(text):
            return {"error": "model_unavailable"}

    if sys.argv[1:] == ["--serve"]:
        for line in sys.stdin:
            print(json.dumps(vector(json.loads(line))), flush=True)
    else:
        print(json.dumps(vector(sys.stdin.read())))


if __name__ == "__main__":
    main()
