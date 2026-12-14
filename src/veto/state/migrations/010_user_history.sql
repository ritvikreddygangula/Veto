-- The dashboard's user history (D-057): one user's recent calls by the trusted context.user_id.
CREATE INDEX calls_user_idx ON calls ((context ->> 'user_id'), created_at);
