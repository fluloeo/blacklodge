-- Synthetic records for a dedicated local/test database.
INSERT INTO workspaces VALUES
  ('11111111-1111-4111-8111-111111111111', 'Visual Lab'),
  ('22222222-2222-4222-8222-222222222222', 'Audio Lab')
ON CONFLICT DO NOTHING;
INSERT INTO memberships VALUES
  ('11111111-1111-4111-8111-111111111111', 'demo', 'owner', true),
  ('22222222-2222-4222-8222-222222222222', 'demo', 'member', true),
  ('11111111-1111-4111-8111-111111111111', 'visual-only', 'member', true)
ON CONFLICT DO NOTHING;
INSERT INTO tasks (workspace_id, id, title) VALUES
  ('11111111-1111-4111-8111-111111111111', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Compare token pruning methods'),
  ('22222222-2222-4222-8222-222222222222', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Prepare paired audio samples')
ON CONFLICT DO NOTHING;
