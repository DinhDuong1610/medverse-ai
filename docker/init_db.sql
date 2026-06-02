-- ===================================================
-- PHẦN 1: SCHEMA CỦA MODULE 1 (Autocomplete)
-- ===================================================

CREATE TABLE IF NOT EXISTS icd11_clean (
    icd11_code TEXT PRIMARY KEY,
    title_vn TEXT,
    title_vn_clean TEXT,
    title_vn_display TEXT,
    icd11_title_en_vn TEXT,
    icd11_title_en TEXT,
    icd10_code_source TEXT,
    title_en_icd10 TEXT,
    tokens TEXT[],
    aliases TEXT[],
    chapter TEXT,
    block TEXT,
    class_kind TEXT,
    is_leaf BOOLEAN,
    grouping1 TEXT,
    grouping2 TEXT,
    grouping3 TEXT,
    grouping4 TEXT,
    grouping5 TEXT,
    primary_specialties TEXT[],
    is_pediatric BOOLEAN,
    chronic BOOLEAN
);

CREATE TABLE IF NOT EXISTS atc_clean (
    inn TEXT,
    drug_class TEXT,
    brand_names TEXT[],
    forms TEXT[],
    inn_clean TEXT,
    atc_code TEXT,
    drug_class_clean TEXT,
    forms_clean TEXT[],
    brand_clean TEXT[],
    tokens TEXT[],
    aliases TEXT[],
    routes TEXT[],
    is_pediatric_form BOOLEAN,
    age_min INT,
    risk_tags TEXT[],
    contraindications TEXT,
    specialties TEXT[]
);

-- ===================================================
-- PHẦN 2: SCHEMA CỦA MODULE 3 (CDS Decision Support)
-- ===================================================

CREATE TABLE IF NOT EXISTS ddi_rules (
    id SERIAL PRIMARY KEY,
    drug_a_atc VARCHAR(10) NOT NULL,
    drug_b_atc VARCHAR(10) NOT NULL,
    severity VARCHAR(20) NOT NULL,
    mechanism TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ddxi_rules (
    id SERIAL PRIMARY KEY,
    drug_atc VARCHAR(10) NOT NULL,
    icd_code VARCHAR(10) NOT NULL,
    contraindication_level VARCHAR(20) NOT NULL,
    statement TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dose_rules (
    id SERIAL PRIMARY KEY,
    drug_atc VARCHAR(10) NOT NULL,
    population VARCHAR(50),
    route VARCHAR(50),
    dose_min NUMERIC,
    dose_max NUMERIC,
    dose_unit VARCHAR(50),
    note TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS event_logs (
    event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    list_atc TEXT[] NOT NULL,
    icd_list TEXT[] NOT NULL,
    alert_type VARCHAR(20) NOT NULL,
    severity VARCHAR(20) NOT NULL,
    rule_id VARCHAR(50),
    doctor_action VARCHAR(20) NOT NULL,
    final_rx_outcome VARCHAR(20) NOT NULL,
    patient_age INT,
    patient_gender VARCHAR(10),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Indexes cho Module 3
CREATE INDEX IF NOT EXISTS idx_ddi_rules_drug_a ON ddi_rules(drug_a_atc);
CREATE INDEX IF NOT EXISTS idx_ddi_rules_drug_b ON ddi_rules(drug_b_atc);
CREATE INDEX IF NOT EXISTS idx_ddxi_rules_drug ON ddxi_rules(drug_atc);
CREATE INDEX IF NOT EXISTS idx_dose_rules_drug ON dose_rules(drug_atc);
CREATE INDEX IF NOT EXISTS idx_event_logs_created_at ON event_logs(created_at);