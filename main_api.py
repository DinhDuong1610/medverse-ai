import sys
import os
from flask import Flask, jsonify, request
from flask_cors import CORS
from module1.core.ranker_engine import rank_candidates


# --- CẤU HÌNH ĐƯỜNG DẪN IMPORT ---
# Giúp Python nhìn thấy code trong các thư mục con
sys.path.append(os.path.join(os.getcwd(), 'module1'))
sys.path.append(os.path.join(os.getcwd(), 'module2'))
sys.path.append(os.path.join(os.getcwd(), 'module3'))

app = Flask(__name__)
CORS(app)

print("🚀 INITIALIZING UNIFIED MEDISYNC AI PLATFORM...")

RANKER = rank_candidates

# =======================================================
# MODULE 1: AUTOCOMPLETE (Import từ code cũ)
# =======================================================
try:
    # Import trực tiếp các hàm logic từ Module 1
    from module1.core.Medisync_Autocomplete import autocomplete_icd, autocomplete_atc
    from module1.core.ranker_engine import rank_candidates
    from module1.core.atc_form_ranker import build_form_level_suggestions

    # Helper format của module 1 (bạn nên copy hàm format_output từ app.py cũ sang 1 file utils hoặc để đây)
    # Để gọn, tôi giả lập logic endpoint ở đây
    print("✅ [Module 1] Loaded Autocomplete Engine")
except ImportError as e:
    print(f"⚠️ [Module 1] Failed to load: {e}")

# =======================================================
# MODULE 2: NER & LINKING (Import từ code cũ)
# =======================================================
try:
    from module2.ner.ner_module import extract_entities
    from module2.entity_linking.linking_module import link_icd_entity
    from module2.FHIR.condition_builder import build_fhir_condition_bundle

    print("✅ [Module 2] Loaded NER & Linking Engine")
except ImportError as e:
    print(f"⚠️ [Module 2] Failed to load: {e}")

# =======================================================
# MODULE 3: CDS (Import từ Blueprint mới tạo ở Bước 4)
# =======================================================
try:
    from module3.api_flask import cds_bp

    # Đăng ký Blueprint của Module 3 vào App tổng
    app.register_blueprint(cds_bp, url_prefix='/api/v1/cds')
    print("✅ [Module 3] Loaded CDS Engine (Blueprint)")
except ImportError as e:
    print(f"⚠️ [Module 3] Failed to load: {e}")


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



# =======================================================
# ĐỊNH NGHĨA ROUTE (API ENDPOINTS)
# =======================================================

@app.route('/', methods=['GET'])
def health_check():
    return jsonify({
        "status": "Medisync Unified Platform Running",
        "modules": ["Autocomplete", "NER-Linking", "CDS"]
    })


# --- ROUTE CHO MODULE 1 ---
@app.route('/api/v1/autocomplete/icd', methods=['GET'])
def api_icd():
    q = request.args.get("q", "").strip()
    if not q: return jsonify({"results": []})
    results, _, _ = autocomplete_icd(q)
    return jsonify({"results": results[:10]})


@app.route('/api/v1/autocomplete/atc', methods=['GET'])
def api_atc():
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


# --- ROUTE CHO MODULE 2 ---
@app.route('/api/v1/analyze-text', methods=['POST'])
def api_ner():
    data = request.json

    if not data:
        return jsonify({"error": "Vui lòng gửi JSON trong request body."}), 400

    diagnosis_text = data.get("diagnosis_text_input", "")
    past_medical_history = data.get("medical_history", {}).get("past_medical_history", "")

    if not diagnosis_text and not past_medical_history:
        return jsonify({"error": "Không có dữ liệu cho 'diagnosis_text_input' hoặc 'past_medical_history'."}), 400

    texts_to_process = []
    if past_medical_history:
        texts_to_process.append(past_medical_history)
    if diagnosis_text:
        texts_to_process.append(diagnosis_text)

    all_entities = []

    for text in texts_to_process:
        try:
            entities = extract_entities(text)
        except Exception as e:
            return jsonify({"error": f"Lỗi NER với text '{text}': {str(e)}"}), 500

        # Linking ICD
        for entity in entities:
            entity_text = entity.get("text")
            if entity_text:
                try:
                    linked_data = link_icd_entity(entity_text, top_k=1)
                    entity["linking"] = linked_data
                except Exception as e:
                    entity["linking"] = [{"error": f"Lỗi linking: {str(e)}"}]
            else:
                entity["linking"] = []

        all_entities.extend(entities)

    # Build FHIR bundle từ tất cả thực thể
    fhir_bundle = build_fhir_condition_bundle(data, all_entities)
    return jsonify(fhir_bundle)


# =======================================================
# MAIN RUN
# =======================================================
if __name__ == "__main__":
    # Chạy server chung tại port 8000
    app.run(host="0.0.0.0", port=8000, debug=True)