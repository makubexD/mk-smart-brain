# Second pass: raw results

Method and thresholds: `research/12-second-pass-method.md`. All data invented. Run 2026-12-22.

## Spanish dates (run; `spikes/dates/`)

| Arm | C1-C10 | Held-out H1-H10 |
|---|---|---|
| `dateparser` 1.5.1 alone | 3 | 1 |
| `dateparser` with our rules | 9 | 10 |
| Duckling (`rasa/duckling`, locale `es_ES`) | 3 | 4 |

Duckling idles at about 30 MiB (244 MB image).

**Verdict: keep `dateparser` with our own rules.** Duckling solves 6 fewer of C1-C10; it needed 3 more.

- Duckling returned no repeat for any line: at best a duration ("15 días"). It also missed "a fin de mes" and "antes de
  fin de año".
- Our one miss is C1: "fines de enero" became 21-31, expected 25-31.
- Most of the work is our rules, not the library. The rules were written knowing C1-C10 and by the author of the
  held-out lines, so 10 of 10 is optimistic. Real input will find gaps.

## Private search (run; `spikes/search/`)

| Query | PostgreSQL | `multilingual-e5-small` |
|---|---|---|
| maleta | hit | hit |
| dermatólogo | miss | miss |
| gastro | miss | hit |
| ahorros de mi familia | hit | hit |
| lámpara | miss | miss |
| plata que me deben | hit | hit |
| la obra del depa | hit | hit |
| mascota | miss | hit |
| calor en la casa | miss | hit |
| regalo | miss | miss |
| **Total** | **4** | **7** |

The model arm peaked at 949 MiB resident (limit 1024) and answered in about 5 ms per query after loading.

**Verdict by the fixed rule: take the local model.** It finds 3 more, inside the memory and time limits. The margins are
thin:

- 3 more is exactly the threshold, and 949 MiB is 93% of the limit.
- The model arm has no cut-off, so it always returns three of 15 notes. Some hits can be luck, and it cannot say
  "nothing found". The PostgreSQL arm returned nothing for three queries.
- Not tried: a quantized model (less memory), a cut-off, or both arms combined.
- This changes ADR-09 ("vectors only if recall on real data proves insufficient"), so it goes to the owner before the
  roadmap changes.
