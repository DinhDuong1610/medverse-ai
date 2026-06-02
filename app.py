from flask import Flask, request, jsonify
from flask_cors import CORS

# Tier-1
from module1.core.Medisync_Autocomplete import (
    icd_engine,
    atc_engine,
    autocomplete_icd,
    autocomplete_atc,
)

# Tier-2 (LightGBM Ranker)
from module1.core.ranker_engine import rank_candidates

# Tầng form-level cho ATC
from module1.core.atc_form_ranker import build_form_level_suggestions

app = Flask(__name__)
CORS(app)

print("🔰 Loading LightGBM Ranker...")
RANKER = rank_candidates
print("✅ Tier-2 Ready!")


# =========================================================
# Helper: Chuẩn format output cho UI – **DÙNG CHO MỌI CASE**
# =========================================================
def format_output(item):
    raw_label = (item.get("label") or "").strip()
    form = (item.get("form") or "").strip()

    # Normalize separators
    raw_label = raw_label.replace("—", "-").replace("–", "-")

    med_name = ""
    unit = ""

    # CASE A — Có dấu gạch
    if "-" in raw_label:
        parts = [p.strip() for p in raw_label.split("-", 1)]
        med_name = parts[0]
        unit = parts[1] if len(parts) > 1 else form

    # CASE B — Kiểu "Paracetamol 500 mg"
    elif raw_label.lower().endswith("mg"):
        tokens = raw_label.split()
        for i in range(len(tokens)):
            if tokens[i].lower().endswith("mg"):
                med_name = " ".join(tokens[:i])
                unit = " ".join(tokens[i:])
                break
        if not med_name:
            med_name = raw_label
            unit = form

    # CASE C — fallback
    else:
        med_name = raw_label
        unit = form

    display = med_name
    if unit:
        display = f"{med_name} ({unit})"

    return {
        "display_text": display,
        "medication_name": med_name,
        "unit": unit,
        "atc_code": item.get("code"),
        "score": float(item.get("score", item.get("ranker_score", 0.0))),
    }


# =========================================================
# Helper: ATC + Tier-2 Re-ranking
# =========================================================
def autocomplete_atc_with_ranker(query: str,
                                 top_k_t1: int = 30,
                                 top_k_t2: int = 10):

    t1_results, t1_source, t1_ms = autocomplete_atc(query)

    atc_results = [r for r in t1_results if r.get("type") == "ATC"]

    if not atc_results:
        return {
            "tier1_candidates": [],
            "tier2_results": [],
        }

    atc_results = atc_results[:top_k_t1]
    codes = [r["code"] for r in atc_results]

    ranked = RANKER(
        query=query,
        codes=codes,
        matched_syn=atc_results[0].get("matched_syn"),
        top_k=top_k_t2,
    )

    if not ranked:
        return {
            "tier1_candidates": atc_results,
            "tier2_results": [],
        }

    score_map = {code: float(score) for code, score in ranked}

    reranked = []
    for r in atc_results:
        if r["code"] in score_map:
            r["ranker_score"] = score_map[r["code"]]
            reranked.append(r)

    reranked.sort(key=lambda x: x["ranker_score"], reverse=True)

    return {
        "tier1_candidates": atc_results,
        "tier2_results": reranked[:top_k_t2],
    }


# =========================================
# ICD autocomplete (Tier-1)
# =========================================
@app.get("/autocomplete/icd")
def api_autocomplete_icd():
    q = request.args.get("q", "").strip()
    top_k = int(request.args.get("top_k", 10))

    if not q:
        return jsonify({"results": []})

    tier1_results, source, latency = autocomplete_icd(q)

    return jsonify({
        "results": tier1_results[:top_k],
        "tier1_source": source,
        "tier1_latency_ms": latency,
    })


# =========================================
# ATC autocomplete (Tier-1 + Tier-2 + Form-level)
# =========================================
@app.get("/autocomplete/atc")
def api_autocomplete_atc():
    q = request.args.get("q", "").strip()
    top_k = int(request.args.get("top_k", 10))

    if not q:
        return jsonify({"suggestions": []})

    res = autocomplete_atc_with_ranker(query=q, top_k_t1=max(top_k, 30), top_k_t2=top_k)

    # CASE 1 – Không có Tier-2 → fallback Tier-1
    if not res["tier2_results"]:
        out = [format_output(r) for r in res["tier1_candidates"][:top_k]]
        return jsonify({"suggestions": out})

    # CASE 2 – Có Tier-2 → build form suggestions
    form_suggestions = build_form_level_suggestions(
        query=q,
        tier2_results=res["tier2_results"],
        top_k=top_k,
    )

    # CASE 3 – Không có form → dùng Tier-2 raw
    if not form_suggestions:
        out = [format_output(r) for r in res["tier2_results"]]
        return jsonify({"suggestions": out})

    # CASE 4 – Có form → output chuẩn
    out = [format_output(v) for v in form_suggestions]
    return jsonify({"suggestions": out})


# =========================================
# Clear Cache
# =========================================
@app.post("/clear_cache")
def clear_cache():
    return jsonify({
        "cleared_icd": icd_engine.clear_cache(),
        "cleared_atc": atc_engine.clear_cache(),
    })


# =========================================
# Run server
# =========================================
if __name__ == "__main__":
    print("🚀 SmartEMR Autocomplete API running on http://127.0.0.1:5000")
    app.run(host="0.0.0.0", port=5000, debug=True)
