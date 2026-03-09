-- Dataset ignore rules for false positive control (v7)
-- Column holds JSON: {"ignore_fields":[],"ignore_regex":[],"significance_threshold":0.0}
ALTER TABLE datasets ADD COLUMN ignore_rules TEXT DEFAULT NULL;
