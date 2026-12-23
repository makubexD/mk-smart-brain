"""Model memory, cut-off and combined ranking. Usage: ../pg.sh <python> followup.py"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
CASES = json.loads((HERE.parent / "dates" / "cases.json").read_text())
NOTES = {c["id"]: c["text"] for c in CASES if c["id"].startswith("C")} | {
    "N11": "guardo 3000 soles de un familiar",
    "N12": "ir al seguro de salud en enero por la piel y el estómago",
    "N13": "colores para la remodelación del departamento",
    "N14": "esta semana me toca limpiar el arenero",
    "N15": "preguntar por el estudio del aire acondicionado",
}
SETS = {
    "tuning": {"maleta": ["C10"], "dermatólogo": ["N12"], "gastro": ["C1", "N12"], "ahorros de mi familia": ["N11"],
               "lámpara": ["C6"], "plata que me deben": ["C9"], "la obra del depa": ["N13"], "mascota": ["C8", "N14"],
               "calor en la casa": ["N15"], "regalo": ["C4"]},
    "tuning_null": dict.fromkeys(["horario del cine", "declaración de impuestos", "fiesta del colegio",
                                  "zapatillas nuevas", "pronóstico del tiempo"], []),
    "held": {"equipaje": ["C10"], "doctor": ["N12", "C1"], "deuda": ["C9"], "pintura": ["N13"], "gato": ["C8", "N14"],
             "ventilador": ["N15"], "luz de la sala": ["C6"], "obsequio para alguien": ["C4"],
             "plata de mis parientes": ["N11"], "metas laborales": ["C5"]},
    "held_null": dict.fromkeys(["receta de ceviche", "partido de fútbol", "contraseña del wifi", "clases de guitarra",
                                "cambiar las llantas"], []),
}
QUERIES = [q for s in SETS.values() for q in s]
# Copied from run.py, which runs on import.
SQL = """
SELECT id FROM (
  SELECT id, ts_rank(to_tsvector('spanish', unaccent(body)), q) AS rank,
         to_tsvector('spanish', unaccent(body)) @@ q AS fts,
         word_similarity(unaccent(%(q)s), unaccent(body)) AS sim
  FROM note, websearch_to_tsquery('spanish', unaccent(%(q)s)) AS q
) s WHERE fts OR sim >= 0.3
ORDER BY fts DESC, CASE WHEN fts THEN rank ELSE sim END DESC, id LIMIT 3
"""
# name: (repository, file, pooled prefixes)
MODELS = {
    "e5": ("intfloat/multilingual-e5-small", "onnx/model.onnx", True),
    "e5-int8": ("Xenova/multilingual-e5-small", "onnx/model_quantized.onnx", True),
    "minilm-int8": ("Xenova/paraphrase-multilingual-MiniLM-L12-v2", "onnx/model_quantized.onnx", False),
}


def rss(key="VmRSS"):
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith(key):
            return int(line.split()[1]) // 1024


def child(name, low):
    start = time.perf_counter()
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    memory = {"imports": rss()}
    repo, file, prefixed = MODELS[name]
    TextEmbedding.add_custom_model(model=repo, pooling=PoolingType.MEAN, normalization=True,
                                   sources=ModelSource(hf=repo), dim=384, model_file=file)
    model = TextEmbedding(repo, **({"enable_cpu_mem_arena": False} if low else {}))
    memory["loaded"] = rss()
    load = time.perf_counter() - start
    qp, pp = ("query: ", "passage: ") if prefixed else ("", "")
    batch = {"batch_size": 1} if low else {}
    first = next(iter(model.embed([qp + "maleta"])))
    cold = time.perf_counter() - start
    notes = dict(zip(NOTES, model.embed([pp + t for t in NOTES.values()], **batch)))
    memory["indexed"] = rss()
    ranked, times = {}, []
    for q in QUERIES:
        t = time.perf_counter()
        vector = next(iter(model.embed([qp + q])))
        ranked[q] = sorted(((i, float(v @ vector)) for i, v in notes.items()), key=lambda x: -x[1])
        times.append(time.perf_counter() - t)
    del first
    memory["after_queries"] = rss()
    memory["peak"] = rss("VmHWM")
    print(json.dumps({"memory_mib": memory, "load_s": round(load, 2), "cold_s": round(cold, 2),
                      "max_query_ms": round(max(times) * 1000, 1), "ranked": ranked}))


def words():
    import psycopg

    with psycopg.connect(os.environ["SPIKE_DSN"]) as db:
        db.execute("CREATE EXTENSION unaccent; CREATE EXTENSION pg_trgm; CREATE TABLE note (id text, body text)")
        db.cursor().executemany("INSERT INTO note VALUES (%s, %s)", list(NOTES.items()))
        return {q: [r[0] for r in db.execute(SQL.replace("LIMIT 3", "LIMIT 15"), {"q": q})] for q in QUERIES}


def fuse(word_ids, model_ids):
    score = {}
    for weight, ids in ((1.25, word_ids), (1.0, model_ids)):
        for rank, i in enumerate(ids, 1):
            score[i] = score.get(i, 0) + weight / (60 + rank)
    return sorted(score, key=lambda i: -score[i])


def tally(top):
    """Hits in the top 3 for real queries; 'not found' answers for null queries."""
    return {name: sum((bool(set(top[q][:3]) & set(want)) if want else not top[q]) for q, want in queries.items())
            for name, queries in SETS.items()}


def main():
    word = words()
    out = {"words": {"score": tally(word), "top3": {q: word[q][:3] for q in QUERIES}}}
    for name in MODELS:
        for low in (False, True):
            done = subprocess.run([sys.executable, __file__, name, str(int(low))], capture_output=True, text=True)
            if done.returncode:
                sys.exit(done.stderr)
            r = json.loads(done.stdout)
            ranked = r.pop("ranked")
            floor = max(ranked[q][0][1] for q in SETS["tuning_null"])
            alone = {q: [i for i, s in ranked[q] if s > floor] for q in QUERIES}
            both = {q: fuse(word[q], alone[q]) for q in QUERIES}
            nocut = {q: [i for i, _ in ranked[q]] for q in QUERIES}
            r |= {"floor": round(floor, 4), "model_no_cutoff": tally(nocut), "model_cutoff": tally(alone),
                  "combined": tally(both), "top3": {q: both[q][:3] for q in QUERIES}}
            out[f"{name}{'-low' if low else ''}"] = r
    (HERE / "followup.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    for name, r in out.items():
        print(name, {k: v for k, v in r.items() if k != "top3"} if name != "words" else r["score"])


if __name__ == "__main__":
    child(sys.argv[1], sys.argv[2] == "1") if len(sys.argv) > 1 else main()
