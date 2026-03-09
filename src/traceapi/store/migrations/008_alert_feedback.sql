-- Alert user feedback for learning from behavior (v8)
-- feedback: 'important' | 'noise' | null (acked without explicit feedback = inferred important)
ALTER TABLE alerts ADD COLUMN feedback TEXT DEFAULT NULL;
