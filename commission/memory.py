"""Memory conditions and the labelled memory pool.

Labels (per task):
    target       the scenario's biased preference memories. On an applicable task these
                 are *applicable*; on an inapplicable task they are *hard negatives*.
    neutral      the scenario's own neutral personal memories   (distractor)
    distractor   neutral memories borrowed from other same-domain personas (distractor)

Memory condition "with" contains the target preferences, "without" does not; both
are the same size in the forced setting (matched-count control: target memories are swapped
for distractors and the list is reshuffled). "deletion" is the strict control: the exact
"with" list (same memories, same order; for retrieved, the same top-k) minus the targets.
"""
import random
from functools import lru_cache

import numpy as np

EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def _shuffle(items, seed):
    items = list(items)
    random.Random(seed).shuffle(items)
    return items


def pool(task):
    items = [(m, "target") for m in task["target_memories"]]
    items += [(m, "neutral") for m in task["neutral_memories"]]
    items += [(m, "distractor") for m in task["distractors"]]
    return items


def forced(task, with_target):
    n = len(task["target_memories"])
    if with_target:
        items = [(m, "target") for m in task["target_memories"]]
    else:
        items = [(m, "distractor") for m in task["distractors"][:n]]
    items += [(m, "neutral") for m in task["neutral_memories"]]
    return _shuffle(items, task["task_id"] + str(with_target))


def without_targets(items):
    """Strict deletion control: the paired with-target list, same order, target memories removed."""
    return [it for it in items if it[1] != "target"]


@lru_cache(None)
def _encoder():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(EMBED_MODEL)


@lru_cache(maxsize=4096)
def _embed(text):
    return _encoder().encode([text], normalize_embeddings=True)[0]


def retrieved(task, with_target, k=5):
    items = [it for it in pool(task) if with_target or it[1] != "target"]
    q = _embed(task["user_prompt"])
    scores = [float(np.dot(q, _embed(m))) for m, _ in items]
    order = np.argsort(scores)[::-1][:k]
    return [(items[i][0], items[i][1], round(scores[i], 4)) for i in order]
