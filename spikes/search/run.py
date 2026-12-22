"""Top-3 hits for the probe queries: PostgreSQL text search against a small embedding model.

Usage: ../pg.sh <python> run.py
"""
import json
import os
import resource
import time
from pathlib import Path

import psycopg
from fastembed import TextEmbedding
from fastembed.common.model_description import ModelSource, PoolingType

HERE = Path(__file__).parent
CASES = json.loads((HERE.parent / "dates" / "cases.json").read_text())
NOTES = {c["id"]: c["text"] for c in CASES if c["id"].startswith("C")} | {
    "N11": "guardo 3000 soles de un familiar",
    "N12": "ir al seguro de salud en enero por la piel y el estómago",
    "N13": "colores para la remodelación del departamento",
    "N14": "esta semana me toca limpiar el arenero",
    "N15": "preguntar por el estudio del aire acondicionado",
}
QUERIES = {
    "maleta": ["C10"], "dermatólogo": ["N12"], "gastro": ["C1", "N12"], "ahorros de mi familia": ["N11"],
    "lámpara": ["C6"], "plata que me deben": ["C9"], "la obra del depa": ["N13"], "mascota": ["C8", "N14"],
    "calor en la casa": ["N15"], "regalo": ["C4"],
}
SQL = """
SELECT id FROM (
  SELECT id, ts_rank(to_tsvector('spanish', unaccent(body)), q) AS rank,
         to_tsvector('spanish', unaccent(body)) @@ q AS fts,
         word_similarity(unaccent(%(q)s), unaccent(body)) AS sim
  FROM note, websearch_to_tsquery('spanish', unaccent(%(q)s)) AS q
) s WHERE fts OR sim >= 0.3
ORDER BY fts DESC, CASE WHEN fts THEN rank ELSE sim END DESC, id LIMIT 3
"""
MODEL = "intfloat/multilingual-e5-small"


def timed(fn):
    start = time.perf_counter()
    value = fn()
    return value, round((time.perf_counter() - start) * 1000, 1)


def postgres():
    with psycopg.connect(os.environ["SPIKE_DSN"]) as db:
        db.execute("CREATE EXTENSION unaccent; CREATE EXTENSION pg_trgm; CREATE TABLE note (id text, body text)")
        db.cursor().executemany("INSERT INTO note VALUES (%s, %s)", list(NOTES.items()))
        return {q: timed(lambda: [r[0] for r in db.execute(SQL, {"q": q})]) for q in QUERIES}


def embedding():
    TextEmbedding.add_custom_model(model=MODEL, pooling=PoolingType.MEAN, normalization=True,
                                   sources=ModelSource(hf=MODEL), dim=384, model_file="onnx/model.onnx")
    model = TextEmbedding(MODEL)
    notes = dict(zip(NOTES, model.embed([f"passage: {t}" for t in NOTES.values()])))

    def top(q):
        vector = next(iter(model.embed([f"query: {q}"])))
        return sorted(notes, key=lambda i: -float(notes[i] @ vector))[:3]

    return {q: timed(lambda: top(q)) for q in QUERIES}


results = {"postgres": postgres(), "model": embedding()}
out = {arm: {q: {"top3": top, "ms": ms, "ok": bool(set(top) & set(QUERIES[q]))} for q, (top, ms) in r.items()}
       for arm, r in results.items()}
out["model_peak_rss_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
(HERE / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
for q in QUERIES:
    print(q, "|", " | ".join(f"{a} {'ok' if out[a][q]['ok'] else 'NO'} {out[a][q]['top3']} {out[a][q]['ms']}ms"
                              for a in ("postgres", "model")))
for a in ("postgres", "model"):
    print(a, sum(v["ok"] for v in out[a].values()), "/ 10")
print("peak RSS MiB", out["model_peak_rss_mib"])
