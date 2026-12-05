import json
import statistics as st
import sys
from collections import Counter

for path in sys.argv[1:]:
    d = json.load(open(path))
    invalid = [r for r in d["results"] if r["status"] == "invalid"]  # did not build: not part of N
    rs = [r for r in d["results"] if r["status"] != "invalid"]
    print(f"\n=== {path}  baseline collect {d['baseline_collect_s']}s, elapsed {d['elapsed_s']}s")
    m = d["baseline_metrics"]
    print(f"tests {m['tests']} blocks {m['blocks']} groups {m['groups']} ambiguous {m['ambiguous_groups']} "
          f"in-ambiguous {m['blocks_in_ambiguous_groups']} largest {m['largest_group']} DDU {m['DDU']}")
    print("status", dict(Counter(r["status"] for r in rs)), "of", len(rs))
    if invalid:
        print(f"invalid (did not build, excluded): {len(invalid)}")
    k = [r for r in rs if r["status"] == "killed" and r.get("rank")]
    print("killed with faulty block covered:", len(k), " killed but fault line not covered:",
          sum(1 for r in rs if r["status"] == "killed" and not r.get("rank")))
    if not k:
        continue
    exp = [r["rank"]["expected"] for r in k]
    worst = [r["rank"]["worst"] for r in k]
    exam = [r["rank"]["exam"] for r in k]
    gs = [r["group_size"] for r in k]
    print(f"expected rank: median {st.median(exp)} mean {st.mean(exp):.1f} max {max(exp)}")
    print(f"top-1 (best==1 and worst==1): {sum(1 for r in k if r['rank']['worst'] == 1)}/{len(k)}; "
          f"worst<=5: {sum(1 for w in worst if w <= 5)}/{len(k)}; worst<=10: {sum(1 for w in worst if w <= 10)}/{len(k)}")
    pr = [r["full_post_rank"] for r in k if r.get("full_post_rank") is not None]
    if pr:
        print(f"posterior rank (full run): median {st.median(pr)} mean {st.mean(pr):.1f} max {max(pr)}  (n={len(pr)})")
    print(f"EXAM mean {st.mean(exam):.4f} median {st.median(exam):.4f}")
    print(f"group size of faulty block: median {st.median(gs)} mean {st.mean(gs):.1f}; alone(1): "
          f"{sum(1 for g in gs if g == 1)}/{len(k)}; >=5: {sum(1 for g in gs if g >= 5)}/{len(k)}")
    print(f"tied_with (blocks with same score): median {st.median([r['rank']['tied_with'] for r in k])}")
    print(f"failing tests per mutant: median {st.median([r['failing'] for r in k])}")
    # next simulation
    sims = [r for r in k if "next_sim" in r]
    if not sims:
        continue
    print(f"next-sim on {len(sims)} mutants; start tests median {st.median([r['start_tests'] for r in sims])}")
    for metric in ("expected_rank", "post_rank", "p_fault"):
        print(f"  {metric} after k extra tests (mean over mutants)")
        for strat in ("infogain", "in_order", "random"):
            row = []
            for step in range(6):
                vals = []
                for r in sims:
                    if strat == "random":
                        cs = [c[min(step, len(c) - 1)].get(metric) for c in r["next_sim"]["random"]]
                        cs = [v for v in cs if v is not None]
                        if cs:
                            vals.append(st.mean(cs))
                    else:
                        c = r["next_sim"][strat]
                        v = c[min(step, len(c) - 1)].get(metric)
                        if v is not None:
                            vals.append(v)
                row.append(f"{st.mean(vals):.3f}" if vals else "-")
            print(f"    {strat:9s} " + " ".join(row))
    # how often infogain beats in-order at k=3 on expected rank
    better = worse = tie = 0
    for r in sims:
        a = r["next_sim"]["infogain"][min(3, len(r["next_sim"]["infogain"]) - 1)]["expected_rank"]
        b = r["next_sim"]["in_order"][min(3, len(r["next_sim"]["in_order"]) - 1)]["expected_rank"]
        if a is None or b is None:
            continue
        better += a < b
        worse += a > b
        tie += a == b
    print(f"  k=3 infogain vs in_order (expected rank): better {better} worse {worse} tie {tie}")
    collect_s = [r["collect_s"] for r in rs]
    print(f"collect per mutant: median {st.median(collect_s)}s")
