"""OpenAI embedder + LLM reranker, tested offline with fake OpenAI clients."""
import json
import math
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.embeddings import HashEmbedder, OpenAIEmbedder, build_embedder
from app.exceptions import LLMError
from app.reranker import LLMReranker, PassthroughReranker, build_reranker
from app.vector_store import RetrievedChunk


# ------------------------------------------------------------------ fakes
class FakeEmbeddingsAPI:
    def __init__(self):
        self.calls = []

    def create(self, model, input):
        self.calls.append(list(input))
        # Return items in REVERSE order with their index, like a shuffled API reply.
        data = [SimpleNamespace(index=i, embedding=[float(len(t)), 1.0, 0.0]) for i, t in enumerate(input)]
        return SimpleNamespace(data=list(reversed(data)))


class FakeChatAPI:
    def __init__(self, content=None, error=None):
        self.content, self.error, self.prompts = content, error, []

    def create(self, **kwargs):
        self.prompts.append(kwargs["messages"][1]["content"])
        if self.error:
            raise self.error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))])


def fake_chat_client(content=None, error=None):
    return SimpleNamespace(chat=SimpleNamespace(completions=FakeChatAPI(content, error)))


def chunks(n):
    return [RetrievedChunk(id=f"c{i}", text=f"text {i}", doc_id="d", filename=f"file{i}.pdf", page=i) for i in range(1, n + 1)]


# ------------------------------------------------------------- embeddings
def test_openai_embedder_batches_and_keeps_order():
    api = FakeEmbeddingsAPI()
    emb = OpenAIEmbedder("key", "text-embedding-3-small", batch_size=2, client=SimpleNamespace(embeddings=api))
    vectors = emb.embed(["a", "bb", "ccc", "dddd", ""])
    assert [len(c) for c in api.calls] == [2, 2, 1]          # 5 texts, batches of 2
    assert api.calls[-1] == [" "]                             # empty text replaced
    assert all(math.isclose(sum(x * x for x in v), 1.0) for v in vectors)  # unit length
    # order preserved despite the reversed API reply: longer text -> bigger first component
    assert vectors[0][0] < vectors[1][0] < vectors[2][0] < vectors[3][0]


def test_hash_embedder_is_deterministic_and_normalised():
    a, b = HashEmbedder().embed(["Rohan works at Ajackus", "Rohan works at Ajackus"])
    assert a == b and math.isclose(sum(x * x for x in a), 1.0)


# --------------------------------------------------------------- reranker
def test_llm_reranker_orders_by_scores_and_records_them():
    reply = json.dumps({"scores": [{"id": 1, "score": 2}, {"id": 2, "score": 9}, {"id": 3, "score": 5}]})
    client = fake_chat_client(reply)
    out = LLMReranker("key", "gpt-4o-mini", client=client).rerank("q", chunks(3), top_n=2)
    assert [c.id for c in out] == ["c2", "c3"]
    assert out[0].scores["rerank"] == 9.0
    assert "file: file2.pdf" in client.chat.completions.prompts[0]   # file name sent as context


def test_llm_reranker_caps_candidates_and_scores_missing_as_zero():
    client = fake_chat_client(json.dumps({"scores": [{"id": 3, "score": 8}]}))
    out = LLMReranker("key", "m", max_candidates=4, client=client).rerank("q", chunks(10), top_n=10)
    assert len(out) == 4 and out[0].id == "c3"
    assert [c.scores["rerank"] for c in out[1:]] == [0.0, 0.0, 0.0]
    assert "[5]" not in client.chat.completions.prompts[0]           # only 4 passages sent


@pytest.mark.parametrize("client", [
    fake_chat_client(error=RuntimeError("network down")),
    fake_chat_client(content="not json at all"),
])
def test_llm_reranker_falls_back_to_retrieval_order(client):
    out = LLMReranker("key", "m", client=client).rerank("q", chunks(5), top_n=3)
    assert [c.id for c in out] == ["c1", "c2", "c3"]


# ---------------------------------------------------------- configuration
def test_builders_pick_offline_components_in_mock_mode():
    s = Settings(_env_file=None, llm_provider="mock")
    assert isinstance(build_embedder(s), HashEmbedder)
    assert isinstance(build_reranker(s), PassthroughReranker)


def test_builders_with_openai():
    with pytest.raises(LLMError):
        build_embedder(Settings(_env_file=None, llm_provider="openai", openai_api_key=""))
    s = Settings(_env_file=None, llm_provider="openai", openai_api_key="sk-test")
    assert isinstance(build_embedder(s), OpenAIEmbedder)
    assert isinstance(build_reranker(s), LLMReranker)
    assert isinstance(build_reranker(s.model_copy(update={"reranker_enabled": False})), PassthroughReranker)


def test_collection_name_is_separate_per_embedding_model():
    small = Settings(_env_file=None, embedding_model="text-embedding-3-small").collection_name
    large = Settings(_env_file=None, embedding_model="text-embedding-3-large").collection_name
    mock = Settings(_env_file=None, llm_provider="mock").collection_name
    assert len({small, large, mock}) == 3
    assert small == "pdf_chunks__text_embedding_3_small"
