// The RAG pipeline, step by step. `id` matches the step ids the backend streams.
export const STEPS = [
  {
    id: "history", icon: "🗂️", stage: "Prepare", title: "Load chat history",
    explain: "Opens (or creates) the conversation in PostgreSQL and loads the last few messages, so follow-up questions have context.",
  },
  {
    id: "rewrite", icon: "✍️", stage: "Prepare", title: "Rewrite the question",
    explain: "If there is history, the LLM turns a follow-up like \"what are her skills?\" into a standalone question such as \"What are Swikruti's skills?\".",
  },
  {
    id: "embed", icon: "🧬", stage: "Prepare", title: "Embed the question",
    explain: "OpenAI text-embedding-3-small turns the question into 1,536 numbers. Texts with similar meaning get similar numbers.",
  },
  {
    id: "cache", icon: "⚡", stage: "Cache", title: "Check the answer cache",
    explain: "Exact match on the normalised text, then a semantic match (cosine ≥ threshold). A hit skips everything up to saving the answer.",
  },
  {
    id: "vector_search", icon: "🧭", stage: "Retrieve", title: "Vector search (ChromaDB)",
    explain: "Finds chunks whose embeddings are closest to the question's embedding. Good at meaning and paraphrases.",
  },
  {
    id: "keyword_search", icon: "🔤", stage: "Retrieve", title: "Keyword search (BM25)",
    explain: "Classic keyword scoring. Good at exact words: names, codes, numbers.",
  },
  {
    id: "fusion", icon: "🔀", stage: "Retrieve", title: "Merge with Reciprocal Rank Fusion",
    explain: "Combines both ranked lists. score = Σ 1/(60 + rank), so chunks ranked high by both searches rise to the top.",
  },
  {
    id: "rerank", icon: "🏆", stage: "Rank", title: "Rerank with an LLM judge",
    explain: "An OpenAI model reads the question with each candidate chunk and scores relevance 0-10 in one call. We keep the best few.",
  },
  {
    id: "guardrail", icon: "🛡️", stage: "Rank", title: "Relevance guardrail",
    explain: "Optional cutoff on rerank scores. If nothing passes, we answer \"not found\" without calling the LLM.",
  },
  {
    id: "prompt", icon: "🧾", stage: "Generate", title: "Build the prompt",
    explain: "The chosen chunks are labelled [S1], [S2]… with file and page, and placed into the prompt with rules for citing them.",
  },
  {
    id: "llm", icon: "🤖", stage: "Generate", title: "Generate the answer (LLM)",
    explain: "The LLM writes the answer using only the excerpts, citing them as [S#].",
  },
  {
    id: "save", icon: "💾", stage: "Save", title: "Save answer",
    explain: "Stores the answer in PostgreSQL (chat history) and in the cache, so the same question next time is instant.",
  },
];

export const STAGE_COLORS = {
  Prepare: "#7048e8",
  Cache: "#0c8599",
  Retrieve: "#1971c2",
  Rank: "#e8590c",
  Generate: "#2f9e44",
  Save: "#5c677d",
};

export const STAGES = ["Prepare", "Cache", "Retrieve", "Rank", "Generate", "Save"];

export const emptySteps = () => Object.fromEntries(STEPS.map((s) => [s.id, { status: "pending" }]));
