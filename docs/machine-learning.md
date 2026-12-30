# Machine learning

blacklodge uses one small model for two things: the map of similar papers and the search by meaning. It runs on your server, on the CPU. Papers and requests are not sent to anybody, and the usage reports of ONNX Runtime are switched off.

There is no generative model inside. Texts, summaries and presentations are written by people or by the AI agents they connect through [MCP](mcp.md).

## The model

| | |
|---|---|
| Model | [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2), a sentence encoder, used as it is, without further training |
| Format | ONNX with int8 weights, 23 MB, run by ONNX Runtime in one thread |
| Input | Up to 512 tokens |
| Output | The mean over the tokens, scaled to length 1: 384 numbers |
| Language | English |

The files are fixed by SHA-256. A file with another checksum is refused, because vectors of different models cannot be compared.

## From a PDF to a vector

```text
PDF  →  text  →  abstract  →  vector  →  comparison  →  map
```

1. The worker takes the text of the first pages of the PDF.
2. Rules find the abstract: from its heading to the introduction, the keywords or the first figure. Ligatures, hyphens at the ends of lines and the line numbers of review drafts are removed.
3. If there is no such heading, the first 1,500 characters are taken instead.
4. The model turns this text into one vector, which PostgreSQL keeps with pgvector.
5. The new paper is compared with the others of the same team. The results are stored, so opening the map computes nothing.

Every step is a job in a queue. A step that fails for a passing reason is tried again, and the map shows the papers that could not be read.

## The map

Two papers may be linked when the cosine similarity of their vectors is at least 0.53. To keep the map readable, a link is drawn only if

- each paper is among the five closest of the other, or
- one of them is among the two closest of the other.

A link says that the abstracts are about similar things. It does not mean that one paper cites or supports the other.

## The search

Each request is answered in two ways, and the answers are joined.

| | By words | By meaning |
|---|---|---|
| Method | BM25 (k1 = 1.2, b = 0.75) | Cosine similarity of the request and the abstracts |
| Looks at | Title, authors, note, section, abstract, Markdown document | Abstract |
| Details | A word in the title counts three times. The last word may be unfinished. Russian and English word forms | At most 8 papers, not below 0.25 and not below 70% of the best one |

The two lists are joined with reciprocal rank fusion (k = 60): a paper gets 1 / (60 + place) from each list. Only places are used, so the two scales need not be comparable.

A request that is mostly not in Latin letters is answered by words alone. The same happens when the model is not available, so the search keeps working without it.

## Memory

The model never lives inside the API.

- For a new paper it starts as a separate process, computes one vector and exits.
- For the search it starts with the first request and stops after three minutes without one. The last 500 requests are remembered.

## Limits

- Only the abstract is compared. A paper that uses your method but does not say so there will not be found by meaning.
- Abstracts in other languages get unreliable vectors.
- All vectors of a team are compared, without an approximate index. This is exact and quick enough for the library of a small team; for tens of thousands of papers add an HNSW index.
- The limits 0.53, 0.25 and 70% were chosen by hand on a small library. They have not been measured on a public benchmark.

## Make it yours

The pipeline is deliberately small: it has to live on a server with 1 GB of memory. Nothing in the rest of the site depends on this choice, so you may change the model as you like and build a richer pipeline if your server allows it.

| Server | What is worth trying |
|---|---|
| 1 GB, no GPU | What is here now |
| 4 GB, no GPU | A larger or multilingual encoder, such as `multilingual-e5-small` or `bge-small-en-v1.5`, or one trained on papers, such as SPECTER2 |
| 8 GB and more | The full text in parts instead of the abstract alone, and a cross-encoder that puts the best 20–50 results in order again |
| A GPU | Large encoders, such as `bge-m3`, and a language model of your own for summaries or answers with quotations |

These are directions, not settings: the code for them is not included. The models have their own licences and memory needs, so check both.

### Change the model

1. Put its files, checksums, input length and pooling into `nextstack/text_vector.py`, and change the download in the `Dockerfile`. Some models want a prefix, such as `query:` before a request and `passage:` before a text.
2. In `nextstack/paper_similarity.py` change `PIPELINE`, `MODEL` and `DIMENSIONS`. A new `PIPELINE` keeps old vectors out of the comparison.
3. For another number of dimensions add a migration of the column `paper_chunks.embedding`.
4. Choose `MIN_SIMILARITY` and the limits in `nextstack/library_search.py` again: every model has its own scale. For a multilingual model also remove the check for Latin letters in `QueryModel.vector`.
5. Raise `mem_limit` of `api` and `worker` in `compose.yaml` if the model needs more.
6. Read the library again: `POST /api/v2/workspaces/<team>/library/graph/index`.

### Extend the pipeline

| Step | Where |
|---|---|
| Several parts of one paper | `index_paper` in `nextstack/index_handlers.py` returns a list of parts. A paper may have many of them, and the search takes the best one |
| A new step in the background | A function in `HANDLERS` of the same file and a job in the queue |
| Another order of results | `fuse` in `nextstack/library_search.py`; a cross-encoder belongs right after it |
| Many thousands of papers | An HNSW index on `paper_chunks.embedding` |

Before you replace anything, write down 20–30 requests with the papers you expect and compare the old and the new pipeline on them. A larger model is not always a better one for a small library.
