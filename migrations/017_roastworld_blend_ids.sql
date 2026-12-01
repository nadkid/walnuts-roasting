ALTER TABLE blend_profiles ADD COLUMN source_blend_id TEXT;
CREATE UNIQUE INDEX blend_source_id ON blend_profiles(source_blend_id);

-- Recover a binding only if multiple manual completions agree, no posted
-- batch assigns that external ID to another coffee, and the coffee has
-- exactly one such candidate. This changes routing for future imports only.
WITH posted AS (
    SELECT id, coffee_id, trim(json_extract(source_json, '$.blendId')) AS blend_id
    FROM batches
    WHERE external_id IS NOT NULL AND json_type(source_json, '$.blendId')='text'
), agreed AS (
    SELECT blend_id, min(coffee_id) AS coffee_id
    FROM posted
    WHERE length(blend_id) BETWEEN 1 AND 120
    GROUP BY blend_id
    HAVING count(DISTINCT coffee_id)=1
        AND count(DISTINCT CASE WHEN EXISTS (
            SELECT 1 FROM audit
            WHERE action='roast_import_completed' AND json_extract(detail, '$.batch_id')=posted.id
        ) THEN id END)>=2
), unique_candidates AS (
    SELECT coffee_id, min(blend_id) AS blend_id
    FROM agreed
    GROUP BY coffee_id
    HAVING count(*)=1
)
UPDATE blend_profiles
SET source_blend_id=(SELECT blend_id FROM unique_candidates WHERE coffee_id=blend_profiles.coffee_id)
WHERE coffee_id IN (SELECT coffee_id FROM unique_candidates);
