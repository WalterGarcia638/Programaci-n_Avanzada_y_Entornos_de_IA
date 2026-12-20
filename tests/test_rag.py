from railcontrol.rag.index import chunk_markdown, tokenize


def test_tokenize_normalizes_accents_and_stopwords():
    assert tokenize("¿Qué hago con la circulación interrumpida?") == ["hago", "circul", "interrumpida"]


def test_chunking_keeps_doc_and_section():
    md = "# PRO-99 · Prueba\n\n> aviso\n\n## 1. Uno\ntexto uno\n\n## 2. Dos\ntexto dos\n"
    chunks = chunk_markdown(md, "x.md")
    assert [c.section for c in chunks] == ["1. Uno", "2. Dos"]
    assert chunks[0].citation == "[PRO-99 · 1. Uno]"


def test_retrieves_stopped_train_protocol(kb):
    results = kb.search("tren parado en plena vía más de una hora", top_k=3)
    assert results and results[0].chunk.doc_id == "PRO-03"


def test_retrieves_propagation_section(kb):
    top = kb.search("cuándo se considera que un retraso se propaga", top_k=1)[0]
    assert top.chunk.doc_id == "PRO-01" and "propaga" in top.chunk.section


def test_off_topic_returns_nothing(kb):
    assert kb.search("receta de paella valenciana") == []


def test_readme_not_indexed(kb):
    assert all(c.path.lower() != "readme.md" for c in kb.chunks)
