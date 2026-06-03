import os
import sys
import traceback
from flask import Flask, jsonify, request
from flask_cors import CORS
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.getcwd()
sys.path.append(os.path.join(BASE_DIR, "module1"))
sys.path.append(os.path.join(BASE_DIR, "module2"))
sys.path.append(os.path.join(BASE_DIR, "module3"))

AI_HOST = os.getenv("AI_HOST", "0.0.0.0")
AI_PORT = int(os.getenv("AI_PORT", "8000"))
AI_DEBUG = os.getenv("AI_DEBUG", "true").lower() == "true"
AI_ENABLE_FALLBACK = os.getenv("AI_ENABLE_FALLBACK", "true").lower() == "true"

app = Flask(__name__)
CORS(app)

MODULE_STATUS = {
    "autocomplete": "DOWN",
    "ner_linking": "DOWN",
    "cds": "DOWN"
}

autocomplete_icd = None
autocomplete_atc = None
rank_candidates = None
build_form_level_suggestions = None

extract_entities = None
link_icd_entity = None
build_fhir_condition_bundle = None


def safe_error(module_name, error):
    print(f"⚠️ [{module_name}] failed to load: {error}")
    traceback.print_exc()


# =========================
# Module 1: Autocomplete
# =========================
try:
    from module1.core.Medisync_Autocomplete import autocomplete_icd, autocomplete_atc
    from module1.core.ranker_engine import rank_candidates
    from module1.core.atc_form_ranker import build_form_level_suggestions

    MODULE_STATUS["autocomplete"] = "UP"
    print("✅ [Module 1] Autocomplete loaded")
except Exception as e:
    MODULE_STATUS["autocomplete"] = "FALLBACK" if AI_ENABLE_FALLBACK else "DOWN"
    safe_error("Module 1", e)


# =========================
# Module 2: NER + Linking
# =========================
try:
    from module2.ner.ner_module import extract_entities
    from module2.entity_linking.linking_module import link_icd_entity
    from module2.FHIR.condition_builder import build_fhir_condition_bundle

    MODULE_STATUS["ner_linking"] = "UP"
    print("✅ [Module 2] NER + Linking loaded")
except Exception as e:
    MODULE_STATUS["ner_linking"] = "FALLBACK" if AI_ENABLE_FALLBACK else "DOWN"
    safe_error("Module 2", e)


# =========================
# Module 3: CDS
# =========================
try:
    from module3.api_flask import cds_bp
    app.register_blueprint(cds_bp, url_prefix="/api/v1/cds")

    MODULE_STATUS["cds"] = "UP"
    print("✅ [Module 3] CDS loaded")
except Exception as e:
    MODULE_STATUS["cds"] = "FALLBACK" if AI_ENABLE_FALLBACK else "DOWN"
    safe_error("Module 3", e)


# =========================
# Fallback data
# =========================
FALLBACK_ATC = [
    {
        "display_text": "Paracetamol 500mg (viên)",
        "medication_name": "Paracetamol 500mg",
        "unit": "viên",
        "atc_code": "N02BE01",
        "score": 0.75
    },
    {
        "display_text": "Amoxicillin 500mg (viên)",
        "medication_name": "Amoxicillin 500mg",
        "unit": "viên",
        "atc_code": "J01CA04",
        "score": 0.70
    }
]

FALLBACK_ICD = [
    {
        "code": "J02",
        "label": "Viêm họng cấp",
        "score": 0.75
    },
    {
        "code": "J18",
        "label": "Viêm phổi, không xác định tác nhân",
        "score": 0.70
    }
]


def format_output(item):
    raw_label = (item.get("label") or item.get("name") or "").strip()
    form = (item.get("form") or item.get("unit") or "").strip()
    raw_label = raw_label.replace("—", "-").replace("–", "-")

    med_name = raw_label
    unit = form

    if "-" in raw_label:
        parts = [p.strip() for p in raw_label.split("-", 1)]
        med_name = parts[0]
        unit = parts[1] if len(parts) > 1 else form

    display = med_name
    if unit:
        display = f"{med_name} ({unit})"

    return {
        "display_text": display,
        "medication_name": med_name,
        "unit": unit,
        "atc_code": item.get("code") or item.get("atc_code"),
        "score": float(item.get("score", item.get("ranker_score", 0.0))),
    }


def fallback_entities(text):
    results = []
    lowered = text.lower()

    if "viêm họng" in lowered:
        results.append({
            "text": "viêm họng",
            "label": "DISEASE",
            "confidence": 0.70,
            "linking": [{"code": "J02", "display": "Viêm họng cấp"}]
        })

    if "sốt" in lowered:
        results.append({
            "text": "sốt",
            "label": "SYMPTOM",
            "confidence": 0.60,
            "linking": []
        })

    if "tăng huyết áp" in lowered:
        results.append({
            "text": "tăng huyết áp",
            "label": "DISEASE",
            "confidence": 0.70,
            "linking": [{"code": "I10", "display": "Tăng huyết áp vô căn"}]
        })

    return results


# =========================
# Routes
# =========================
@app.route("/", methods=["GET"])
def root():
    return jsonify({
        "service": "medverse-ai",
        "status": "RUNNING",
        "health": "/api/v1/health"
    })


@app.route("/api/v1/health", methods=["GET"])
def health():
    overall = "UP"
    if any(v == "DOWN" for v in MODULE_STATUS.values()):
        overall = "DEGRADED"
    if any(v == "FALLBACK" for v in MODULE_STATUS.values()):
        overall = "DEGRADED"

    return jsonify({
        "service": "medverse-ai",
        "status": overall,
        "modules": MODULE_STATUS,
        "fallbackEnabled": AI_ENABLE_FALLBACK
    })


@app.route("/api/v1/autocomplete/icd", methods=["GET"])
def api_icd():
    q = request.args.get("q", "").strip()
    top_k = int(request.args.get("top_k", 10))

    if not q:
        return jsonify({"results": []})

    if autocomplete_icd:
        try:
            results, _, _ = autocomplete_icd(q)
            return jsonify({"results": results[:top_k]})
        except Exception as e:
            print(f"ICD autocomplete fallback because: {e}")

    if not AI_ENABLE_FALLBACK:
        return jsonify({"error": "ICD autocomplete unavailable"}), 503

    matched = [x for x in FALLBACK_ICD if q.lower() in x["label"].lower()]
    return jsonify({"results": matched[:top_k] or FALLBACK_ICD[:top_k]})


@app.route("/api/v1/autocomplete/atc", methods=["GET"])
def api_atc():
    q = request.args.get("q", "").strip()
    top_k = int(request.args.get("top_k", 10))

    if not q:
        return jsonify({"suggestions": []})

    if autocomplete_atc:
        try:
            results, _, _ = autocomplete_atc(q)
            atc_results = [r for r in results if r.get("type") == "ATC"]
            out = [format_output(r) for r in atc_results[:top_k]]
            return jsonify({"suggestions": out})
        except Exception as e:
            print(f"ATC autocomplete fallback because: {e}")

    if not AI_ENABLE_FALLBACK:
        return jsonify({"error": "ATC autocomplete unavailable"}), 503

    matched = [
        x for x in FALLBACK_ATC
        if q.lower() in x["medication_name"].lower()
        or q.lower() in x["atc_code"].lower()
    ]

    return jsonify({"suggestions": matched[:top_k] or FALLBACK_ATC[:top_k]})


@app.route("/api/v1/analyze-text", methods=["POST"])
def api_ner():
    data = request.get_json(silent=True) or {}

    diagnosis_text = data.get("diagnosis_text_input", "")
    past_medical_history = data.get("medical_history", {}).get("past_medical_history", "")

    if not diagnosis_text and not past_medical_history:
        return jsonify({
            "error": "Missing diagnosis_text_input or medical_history.past_medical_history"
        }), 400

    combined_text = f"{past_medical_history} {diagnosis_text}".strip()

    if extract_entities and link_icd_entity and build_fhir_condition_bundle:
        try:
            all_entities = extract_entities(combined_text)

            for entity in all_entities:
                entity_text = entity.get("text")
                if entity_text:
                    entity["linking"] = link_icd_entity(entity_text, top_k=1)
                else:
                    entity["linking"] = []

            return jsonify(build_fhir_condition_bundle(data, all_entities))
        except Exception as e:
            print(f"NER fallback because: {e}")

    if not AI_ENABLE_FALLBACK:
        return jsonify({"error": "NER service unavailable"}), 503

    entities = fallback_entities(combined_text)

    return jsonify({
        "status": "SUCCESS",
        "mode": "FALLBACK",
        "entities": entities,
        "fhir_bundle": {
            "resourceType": "Bundle",
            "type": "collection",
            "entry": []
        }
    })


# fallback CDS route only if module3 failed to register blueprint
@app.route("/api/v1/cds/check-prescription", methods=["POST"])
def fallback_cds_check():
    if MODULE_STATUS["cds"] == "UP":
        return jsonify({
            "error": "CDS blueprint should handle this route. Check route registration order."
        }), 500

    data = request.get_json(silent=True) or {}
    target_meds = data.get("target_medications", [])
    allergies = data.get("patient_context", {}).get("allergies", [])

    alerts = []

    for med in target_meds:
        atc_code = med.get("atc_code")
        for allergy in allergies:
            allergy_code = allergy.get("code")
            allergy_text = (allergy.get("text") or "").lower()

            if allergy_code and allergy_code == atc_code:
                alerts.append({
                    "type": "ALLERGY",
                    "severity": "HIGH",
                    "title": "Cảnh báo dị ứng thuốc",
                    "message": f"Bệnh nhân có dị ứng liên quan đến thuốc {atc_code}.",
                    "recommendation": "Bác sĩ cần kiểm tra lại trước khi kê đơn."
                })

            if "penicillin" in allergy_text and atc_code and atc_code.startswith("J01C"):
                alerts.append({
                    "type": "ALLERGY",
                    "severity": "HIGH",
                    "title": "Cảnh báo dị ứng Penicillin",
                    "message": "Bệnh nhân có tiền sử dị ứng Penicillin.",
                    "recommendation": "Cân nhắc thay thế kháng sinh khác."
                })

    return jsonify({
        "status": "SUCCESS",
        "mode": "FALLBACK",
        "alerts": alerts
    })


if __name__ == "__main__":
    app.run(host=AI_HOST, port=AI_PORT, debug=AI_DEBUG)