from flask import Blueprint, request, jsonify
import sys
import os

# Hack để python tìm thấy các file trong module3
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from module3.core.cds_engine import CDSEngine

# Tạo Blueprint thay vì app Flask lẻ
cds_bp = Blueprint('cds_module', __name__)

# Config trỏ vào Database/Redis chung (Port 5433, 6379)
POSTGRES_CONFIG = {
    "dbname": "cds_knowledge_base",
    "user": "cds_user",
    "password": "cds_password",
    "host": "localhost",
    "port": "5434"
}
REDIS_CONFIG = {
    "host": "localhost",
    "port": 6380,
    "db": 0
}

# Lấy đường dẫn model tương đối chính xác
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_PATH = os.path.join(BASE_DIR, 'models')

# Khởi tạo Engine 1 lần duy nhất
try:
    cds_engine = CDSEngine(REDIS_CONFIG, POSTGRES_CONFIG, MODELS_PATH)
    print("✅ [Module 3] CDS Engine initialized successfully")
except Exception as e:
    print(f"❌ [Module 3] Failed to init CDS Engine: {e}")
    cds_engine = None


@cds_bp.route('/check-prescription', methods=['POST'])
def check_prescription():
    if not cds_engine:
        return jsonify({"error": "CDS Service Unavailable"}), 500

    # 1. Nhận toàn bộ JSON thô từ Client
    data = request.json
    if not data:
        return jsonify({"error": "Missing JSON body"}), 400

    # 2. Validate sơ bộ (kiểm tra key bắt buộc)
    if "target_medications" not in data or "patient_context" not in data:
        return jsonify({"error": "Invalid format. Required 'target_medications' and 'patient_context'"}), 400

    try:
        # 3. Đẩy thẳng vào Engine xử lý
        result = cds_engine.check_prescription(data)

        # 4. Trả về đúng format mà Engine đã chuẩn bị
        return jsonify(result)

    except Exception as e:
        print(f"Error checking prescription: {e}")
        return jsonify({"error": "Internal Server Error", "details": str(e)}), 500