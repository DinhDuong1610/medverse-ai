import redis
import json
import psycopg2
import threading
from itertools import combinations, product
import joblib
import os
import pandas as pd
import re

# --- CÁC HẰNG SỐ ---
ALERT_TYPE_DDI = "DDI"
ALERT_TYPE_DDXI = "DDxI"
ALERT_TYPE_ALLERGY = "ALLERGY"
ALERT_TYPE_DOSE = "DOSE"

SEVERITY_MAJOR = "Major"
SEVERITY_ABSOLUTE = "Absolute"
SEVERITY_RELATIVE = "Relative"
SEVERITY_MODERATE = "Moderate"
SEVERITY_UNKNOWN = "Unknown"


class CDSEngine:
    def __init__(self, redis_config, postgres_config, models_path):
        # 1. Kết nối Redis
        try:
            self.redis_conn = redis.Redis(**redis_config, decode_responses=True)
            self.redis_conn.ping()
            print("CDSEngine: Kết nối Redis thành công!")
        except redis.exceptions.ConnectionError as e:
            print(f"CDSEngine: Lỗi kết nối Redis: {e}")
            raise

        self.postgres_config = postgres_config

        # 2. Load Model ML (nếu có)
        self.ml_enabled = self._load_ml_models(models_path)
        if self.ml_enabled:
            print("CDSEngine: Tải mô hình ML thành công! Bộ lọc thông minh đã được kích hoạt.")
        else:
            print("CDSEngine: Không thể tải mô hình ML. Hệ thống sẽ hoạt động ở chế độ chỉ dựa trên luật.")

    def _load_ml_models(self, models_path):
        try:
            self.mlb_atc = joblib.load(os.path.join(models_path, 'mlb_atc.joblib'))
            self.mlb_icd = joblib.load(os.path.join(models_path, 'mlb_icd.joblib'))
            self.column_transformer = joblib.load(os.path.join(models_path, 'column_transformer.joblib'))
            self.model = joblib.load(os.path.join(models_path, 'xgb_model_tuned.joblib'))
            self.feature_names = joblib.load(os.path.join(models_path, 'feature_names.joblib'))
            return True
        except FileNotFoundError:
            # Không in lỗi quá chi tiết nếu chưa train, để tránh spam log
            print("CDSEngine: Chưa tìm thấy model đã train. Chạy ở chế độ Rule-based.")
            return False
        except Exception as e:
            print(f"CDSEngine: Lỗi tải model: {e}")
            return False

    # =========================================================================
    # CORE LOGIC: CHECK PRESCRIPTION (Cập nhật xử lý JSON phức tạp)
    # =========================================================================
    def check_prescription(self, payload):
        """
        Nhận vào payload JSON đầy đủ từ API, bóc tách và kiểm tra.
        """
        # 1. Bóc tách dữ liệu từ Request
        target_meds = payload.get("target_medications", [])
        patient_ctx = payload.get("patient_context", {})
        demographics = patient_ctx.get("demographics", {})

        # - Lấy list ATC thuốc muốn kê
        new_atcs = [m.get("atc_code") for m in target_meds if m.get("atc_code")]

        # - Lấy list ATC thuốc đang dùng
        active_meds = patient_ctx.get("active_medications", [])
        existing_atcs = [m.get("code") for m in active_meds if m.get("code")]

        # - Lấy list ICD bệnh nền
        conditions = patient_ctx.get("conditions", [])
        icd_codes = [c.get("code") for c in conditions if c.get("code")]

        # - Lấy thông tin dị ứng (gom cả code và text để check cho chắc)
        allergies = patient_ctx.get("allergies", [])
        allergy_keys = [a.get("code") for a in allergies if a.get("code")] + \
                       [a.get("text") for a in allergies if a.get("text")]

        # 2. Chạy các luật kiểm tra (Rules)
        raw_alerts = []

        # Check Dị ứng
        raw_alerts.extend(self._check_allergies(set(new_atcs), allergy_keys))

        # Check Tương tác Thuốc - Bệnh (DDxI)
        raw_alerts.extend(self._check_ddxi(set(new_atcs), icd_codes))

        # Check Tương tác Thuốc - Thuốc (DDI)
        # Check nội bộ thuốc mới + Check chéo thuốc mới với thuốc cũ
        raw_alerts.extend(self._check_ddi(set(new_atcs), set(existing_atcs)))

        # Check Liều lượng (Dose)
        # Cần parse chuỗi "5mg" thành số trước khi check
        parsed_meds = self._parse_meds_for_dose_check(target_meds)
        raw_alerts.extend(self._check_dose(parsed_meds, demographics))

        # 3. Lọc qua AI (ML Filter) - Nếu enable
        final_alerts = raw_alerts
        if self.ml_enabled and raw_alerts:
            # Chuẩn bị dữ liệu context để ML dự đoán
            flat_profile = {
                "age": demographics.get("age"),
                "gender": demographics.get("gender"),
                "chronic_diseases": icd_codes,
                "existing_medications": existing_atcs
            }
            final_alerts = self._filter_alerts_with_ml(raw_alerts, flat_profile, new_atcs)

        # 4. Log sự kiện (Async)
        # Chỉ log nếu có alert để tiết kiệm db, hoặc log tất cả tùy nhu cầu
        if final_alerts:
            self.log_event_async({
                'list_atc': new_atcs,
                'icd_list': icd_codes,
                'alerts': final_alerts,  # Log list alerts
                'patient_age': demographics.get("age"),
                'patient_gender': demographics.get("gender"),
                'doctor_action': 'VIEW',  # Mặc định là View, sau này FE gửi lại action sau
                'final_rx_outcome': 'PENDING'
            })

        # 5. Format Output chuẩn API Response
        response_formatted = {
            "alerts": [self._format_alert_output(a) for a in final_alerts]
        }

        return response_formatted

    def _format_alert_output(self, alert):
        """Chuyển đổi format nội bộ sang format response đẹp"""
        return {
            "type": alert.get("type"),
            "severity": alert.get("severity", "UNKNOWN").upper(),
            "title": alert.get("message_short"),  # Title ngắn gọn
            "message": alert.get("message")  # Chi tiết
        }

    def _parse_meds_for_dose_check(self, target_meds):
        """Helper: Tách '5mg' thành dose=5.0, unit='mg'"""
        parsed = []
        for drug in target_meds:
            atc = drug.get("atc_code")
            dose_str = str(drug.get("dose", ""))

            val, unit = None, None
            # Regex tìm số và chữ (VD: 500mg, 5 ml, 0.5g)
            match = re.search(r'(\d+(?:\.\d+)?)\s*([a-zA-Z%]+)', dose_str)
            if match:
                val = float(match.group(1))
                unit = match.group(2).lower()

            parsed.append({
                "atc_code": atc,
                "dose": val,
                "unit": unit
            })
        return parsed

    # =========================================================================
    # RULE CHECKING FUNCTIONS (Cập nhật thêm message_short)
    # =========================================================================

    def _check_allergies(self, prescription_atcs, patient_allergies):
        alerts = []
        if not patient_allergies: return []

        # Set patient_allergies có thể chứa tên thuốc hoặc code, nên check rộng
        # Ở đây giả định đơn giản là check ATC trùng code hoặc text
        # Thực tế cần mapping phức tạp hơn.
        pass  # Logic dị ứng rất phức tạp, ở đây giữ logic đơn giản cũ:

        # Logic mẫu: Nếu bệnh nhân dị ứng chính mã ATC đó
        # (Trong thực tế cần map từ SNOMED/Text sang ATC)
        allergic_drugs = prescription_atcs.intersection(set(patient_allergies))
        for drug_atc in allergic_drugs:
            alerts.append({
                "type": ALERT_TYPE_ALLERGY,
                "severity": SEVERITY_MAJOR,
                "message_short": f"Dị ứng: {drug_atc}",
                "message": f"Bệnh nhân có tiền sử dị ứng với thuốc/nhóm thuốc {drug_atc}."
            })
        return alerts

    def _check_ddxi(self, prescription_atcs, patient_icds):
        alerts = []
        patient_icds_set = set(patient_icds)
        if not prescription_atcs or not patient_icds_set:
            return []

        pipe = self.redis_conn.pipeline()
        for drug_atc in prescription_atcs:
            pipe.hgetall(f"ddxi:{drug_atc}")
        results = pipe.execute()

        for drug_atc, contraindications in zip(prescription_atcs, results):
            if not contraindications: continue

            for icd_code, details_json in contraindications.items():
                if icd_code in patient_icds_set:
                    try:
                        details = json.loads(details_json)
                        stmt = details.get('statement', '')
                        alerts.append({
                            "type": ALERT_TYPE_DDXI,
                            "severity": details.get('level', SEVERITY_UNKNOWN),
                            "message_short": f"Chống chỉ định: {drug_atc} + {icd_code}",
                            "message": f"Thuốc {drug_atc} có cảnh báo với bệnh {icd_code}. Chi tiết: {stmt}"
                        })
                    except:
                        pass
        return alerts

    def _check_ddi(self, new_atcs, existing_atcs):
        alerts = []

        # 1. Check nội bộ đơn mới (New vs New)
        if len(new_atcs) >= 2:
            for drug_a, drug_b in combinations(new_atcs, 2):
                interaction = self._get_ddi_interaction(drug_a, drug_b)
                if interaction:
                    alerts.append({
                        "type": ALERT_TYPE_DDI,
                        "severity": interaction.get('severity', SEVERITY_UNKNOWN),
                        "message_short": f"Tương tác: {drug_a} + {drug_b}",
                        "message": f"[Trong đơn] Cơ chế: {interaction.get('mechanism', '')}"
                    })

        # 2. Check với thuốc cũ (New vs Existing)
        if existing_atcs:
            for new_drug, existing_drug in product(new_atcs, existing_atcs):
                if new_drug == existing_drug: continue
                interaction = self._get_ddi_interaction(new_drug, existing_drug)
                if interaction:
                    alerts.append({
                        "type": ALERT_TYPE_DDI,
                        "severity": interaction.get('severity', SEVERITY_UNKNOWN),
                        "message_short": f"Tương tác: {new_drug} + {existing_drug}",
                        "message": f"[Thuốc cũ] Cơ chế: {interaction.get('mechanism', '')}"
                    })
        return alerts

    def _get_ddi_interaction(self, drug_a, drug_b):
        """Helper lấy DDI từ Redis"""
        data = self.redis_conn.hget(f"ddi:{drug_a}", drug_b)
        if data:
            try:
                return json.loads(data)
            except:
                return None
        return None

    def _check_dose(self, parsed_meds, demographics):
        alerts = []
        patient_age = demographics.get('age')

        for drug in parsed_meds:
            atc_code = drug.get('atc_code')
            dose = drug.get('dose')
            unit = drug.get('unit')

            if not atc_code or dose is None: continue

            # Lấy luật từ Redis
            rules_json = self.redis_conn.get(f"dose:{atc_code}")
            if not rules_json: continue

            try:
                dose_rules = json.loads(rules_json)
            except:
                continue

            # Chọn luật phù hợp độ tuổi
            relevant_rule = None
            if patient_age and patient_age >= 18:
                relevant_rule = next((r for r in dose_rules if r.get('population') == 'adult'), None)
            else:
                # Logic đơn giản: nếu ko có tuổi hoặc <18 mà ko có luật pediatric thì fallback
                relevant_rule = next((r for r in dose_rules if r.get('population') == 'pediatric'), dose_rules[0])

            if not relevant_rule: continue

            # So sánh unit (phải khớp unit mới so sánh số được)
            rule_unit = relevant_rule.get('dose_unit', '').lower()
            if unit == rule_unit:
                dose_max = relevant_rule.get('dose_max')
                if dose_max is not None and dose > dose_max:
                    alerts.append({
                        "type": ALERT_TYPE_DOSE,
                        "severity": SEVERITY_MAJOR,
                        "message_short": f"Quá liều: {atc_code}",
                        "message": f"Liều {dose}{unit} vượt quá mức khuyến cáo ({dose_max}{rule_unit}) cho {atc_code}."
                    })
        return alerts

    # =========================================================================
    # ML FILTERING & LOGGING
    # =========================================================================

    def _filter_alerts_with_ml(self, raw_alerts, flat_profile, atc_list):
        final_alerts = []

        # Tạo dataframe context 1 lần
        context_data = {
            'list_atc': [atc_list],
            'icd_list': [flat_profile.get('chronic_diseases', [])],
            'patient_age': flat_profile.get('age'),
            'patient_gender': flat_profile.get('gender')
        }
        context_df = pd.DataFrame(context_data)

        for alert in raw_alerts:
            # 1. Giữ lại cảnh báo nghiêm trọng (An toàn là trên hết)
            if alert['severity'] in [SEVERITY_MAJOR, SEVERITY_ABSOLUTE]:
                alert['ml_score'] = 1.0
                final_alerts.append(alert)
                continue

            # 2. Dự đoán độ hữu ích cho các cảnh báo nhẹ hơn
            try:
                inference_df = context_df.copy()
                inference_df['alert_type'] = alert['type']
                inference_df['severity'] = alert['severity']

                feature_vector = self._transform_single_case(inference_df)
                probability_useful = self.model.predict_proba(feature_vector)[0][1]

                # Ngưỡng (Threshold)
                threshold = 0.5
                if alert['severity'] in [SEVERITY_MODERATE, SEVERITY_RELATIVE]:
                    threshold = 0.35  # Hạ ngưỡng cho mức trung bình

                if probability_useful >= threshold:
                    alert['ml_score'] = round(probability_useful, 2)
                    final_alerts.append(alert)
            except Exception as e:
                # Nếu lỗi ML, default là hiện cảnh báo để an toàn
                print(f"ML Error: {e}")
                final_alerts.append(alert)

        return final_alerts

    def _transform_single_case(self, df):
        # Hàm này dùng các transformer đã load để biến đổi data y hệt lúc train
        atc_features = self.mlb_atc.transform(df['list_atc'])
        atc_df = pd.DataFrame(atc_features, columns=[f"atc_{c}" for c in self.mlb_atc.classes_])

        icd_features = self.mlb_icd.transform(df['icd_list'])
        icd_df = pd.DataFrame(icd_features, columns=[f"icd_{c}" for c in self.mlb_icd.classes_])

        processed_features = self.column_transformer.transform(df)
        processed_df = pd.DataFrame(processed_features, columns=self.column_transformer.get_feature_names_out())

        combined_df = pd.concat([processed_df, atc_df, icd_df], axis=1)
        # Reindex để đảm bảo đúng thứ tự cột như lúc train
        return combined_df.reindex(columns=self.feature_names, fill_value=0)

    def log_event_async(self, log_data):
        # Lưu log chạy ngầm để không block API
        thread = threading.Thread(target=self._write_log_to_db_batch, args=(log_data,))
        thread.start()

    def _write_log_to_db_batch(self, log_data):
        # Log từng alert ra DB
        sql = """
            INSERT INTO event_logs (
                list_atc, icd_list, alert_type, severity, rule_id, 
                doctor_action, final_rx_outcome, patient_age, patient_gender
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s);
        """
        try:
            with psycopg2.connect(**self.postgres_config) as conn:
                with conn.cursor() as cur:
                    for alert in log_data['alerts']:
                        cur.execute(sql, (
                            log_data['list_atc'],
                            log_data['icd_list'],
                            alert.get('type'),
                            alert.get('severity'),
                            f"RULE_{alert.get('type')}",  # Rule ID đơn giản hóa
                            log_data['doctor_action'],
                            log_data['final_rx_outcome'],
                            log_data['patient_age'],
                            log_data['patient_gender']
                        ))
        except Exception as e:
            print(f"Log Error: {e}")