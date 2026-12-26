import os

# Tests use search without the 2 GB cross-encoder (fast, and the old cut-off rules stay tested);
# reranker rules are tested with a fake, and its real effect is measured on the eval set.
os.environ.setdefault("RERANK", "0")
