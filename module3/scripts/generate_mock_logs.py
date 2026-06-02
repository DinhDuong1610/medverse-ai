import pandas as pd
from sqlalchemy import create_engine
import logging
import os
import random
import uuid
from datetime import datetime
from faker import Faker

# --- CẤU HÌNH ---
# Lưu ý: Port 5433 khớp với docker-compose chung của chúng ta
DB_URL = "postgresql://cds_user:cds_password@localhost:5434/cds_knowledge_base"
NUM_RECORDS = 5000  # Sinh 5,000 dòng chất lượng
BATCH_SIZE = 1000

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
fake = Faker()

def get_db_engine():
    return create_engine(DB_URL)

def fetch_reference_data(engine):
    """Lấy dữ liệu thật từ các bảng Rules để giả lập cho khớp thực tế"""
    with engine.connect() as conn:
        # Lấy danh sách thuốc và bệnh
        drugs = pd.read_sql("SELECT distinct drug_atc FROM dose_rules LIMIT 1000", conn)['drug_atc'].tolist()
        diseases = pd.read_sql("SELECT distinct icd_code FROM ddxi_rules LIMIT 500", conn)['icd_code'].tolist()

        # Lấy cặp DDI thật
        ddi_pairs = pd.read_sql("SELECT drug_a_atc, drug_b_atc, severity FROM ddi_rules", conn).to_dict('records')

        # Lấy cặp DDxI thật
        ddxi_pairs = pd.read_sql("SELECT drug_atc, icd_code, contraindication_level FROM ddxi_rules", conn).to_dict('records')

    return drugs, diseases, ddi_pairs, ddxi_pairs

def format_pg_array(data_list):
    """Chuyển Python List thành Postgres Array String: {item1,item2}"""
    if not data_list:
        return "{}"
    clean_list = [str(x).replace(",", "").strip() for x in data_list]
    return f"{{{','.join(clean_list)}}}"

def generate_row_biased(drugs, diseases, ddi_pairs, ddxi_pairs):
    # --- THAY ĐỔI 1: Chỉ sinh ra các kịch bản CÓ cảnh báo ---
    # Bỏ 'NORMAL', chỉ tập trung vào DDI và DDxI
    scenario = random.choices(['DDI', 'DDxI'], weights=[60, 40], k=1)[0]

    # Dữ liệu cơ bản
    patient_age = random.randint(18, 90) # Tập trung người lớn cho nhiều bệnh
    patient_gender = random.choice(['Male', 'Female'])
    created_at = fake.date_time_between(start_date='-90d', end_date='now')

    list_atc = []
    icd_list = []
    alert_type = 'NONE'
    severity = 'None'
    rule_id = None
    doctor_action = 'NONE'
    final_rx_outcome = 'DISPENSED'

    # --- THAY ĐỔI 2: Logic ép dữ liệu thành "Cần cảnh báo" (CANCEL) ---
    # Tỷ lệ: 95% CANCEL (Hữu ích), 5% OVERRIDE (Nhiễu nhỏ để train model không bị lỗi)
    action_choice = random.choices(['CANCEL', 'OVERRIDE'], weights=[95, 5], k=1)[0]

    if scenario == 'DDI':
        if not ddi_pairs: return None
        pair = random.choice(ddi_pairs)

        list_atc = [pair['drug_a_atc'], pair['drug_b_atc']]
        icd_list = random.sample(diseases, k=1) if diseases else []

        alert_type = 'DDI'
        severity = pair['severity']
        rule_id = f"DDI_{pair['drug_a_atc']}_{pair['drug_b_atc']}"

        doctor_action = action_choice
        final_rx_outcome = 'ABORTED' if doctor_action == 'CANCEL' else 'DISPENSED'

    elif scenario == 'DDxI':
        if not ddxi_pairs: return None
        pair = random.choice(ddxi_pairs)

        list_atc = [pair['drug_atc']]
        if len(drugs) > 5: list_atc.append(random.choice(drugs)) # Thêm thuốc nền

        icd_list = [pair['icd_code']]

        alert_type = 'DDxI'
        severity = pair['contraindication_level']
        rule_id = f"DDxI_{pair['drug_atc']}_{pair['icd_code']}"

        doctor_action = action_choice
        final_rx_outcome = 'ABORTED' if doctor_action == 'CANCEL' else 'DISPENSED'

    return {
        "event_id": str(uuid.uuid4()),
        "list_atc": format_pg_array(list_atc),
        "icd_list": format_pg_array(icd_list),
        "alert_type": alert_type,
        "severity": severity,
        "rule_id": rule_id,
        "doctor_action": doctor_action,
        "final_rx_outcome": final_rx_outcome,
        "patient_age": patient_age,
        "patient_gender": patient_gender,
        "created_at": created_at
    }

def main():
    engine = get_db_engine()
    logging.info("🛠 Đang lấy dữ liệu tham chiếu (Drugs, ICD, Rules)...")

    try:
        drugs, diseases, ddi_pairs, ddxi_pairs = fetch_reference_data(engine)
        if not drugs: raise Exception("Data trống. Hãy chạy etl_pipeline.py trước!")
    except Exception as e:
        logging.error(f"❌ Lỗi: {e}")
        return

    logging.info(f"🚀 Bắt đầu sinh {NUM_RECORDS} dòng log (Chế độ: Ưu tiên Cần thiết)...")

    buffer = []
    total_inserted = 0

    for i in range(NUM_RECORDS):
        row = generate_row_biased(drugs, diseases, ddi_pairs, ddxi_pairs)
        if row:
            buffer.append(row)

        if len(buffer) >= BATCH_SIZE:
            df = pd.DataFrame(buffer)
            df.to_sql('event_logs', engine, if_exists='append', index=False)
            total_inserted += len(buffer)
            logging.info(f"   -> Đã ghi {total_inserted} dòng...")
            buffer = []

    if buffer:
        df = pd.DataFrame(buffer)
        df.to_sql('event_logs', engine, if_exists='append', index=False)
        logging.info(f"   -> Đã ghi phần còn lại.")

    logging.info("✅ HOÀN TẤT! Dữ liệu giả lập (Bias: Useful) đã sẵn sàng.")

if __name__ == "__main__":
    main()