-- Main bot Mini App auxiliary workflow schema. Keep the legacy bot_state.json as canonical Passport/XP source.
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
 telegram_id INTEGER PRIMARY KEY CHECK(telegram_id>0), username TEXT NOT NULL DEFAULT '',
 display_name TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)));
CREATE TABLE IF NOT EXISTS passports(
 passport_id TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL UNIQUE REFERENCES users(telegram_id),
 xp_balance INTEGER NOT NULL DEFAULT 0 CHECK(xp_balance>=0), citycode_status TEXT NOT NULL DEFAULT 'GUEST',
 citycode_plan TEXT NOT NULL DEFAULT '', member_until TEXT, public_profile INTEGER NOT NULL DEFAULT 0,
 share_avatar INTEGER NOT NULL DEFAULT 0, consent_geo_at TEXT, consent_public_content_at TEXT,
 consent_notifications_at TEXT, profile_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS roles(
 grant_id TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL REFERENCES users(telegram_id), role TEXT NOT NULL,
 scope_type TEXT NOT NULL DEFAULT 'global', scope_id TEXT NOT NULL DEFAULT '', permissions_json TEXT NOT NULL,
 granted_by INTEGER NOT NULL, reason TEXT NOT NULL, granted_at TEXT NOT NULL, expires_at TEXT,
 revoked_at TEXT, revoked_by INTEGER, revoke_reason TEXT);
CREATE INDEX IF NOT EXISTS roles_subject ON roles(telegram_id,role,scope_type,scope_id,expires_at);
CREATE TABLE IF NOT EXISTS audit_log(
 audit_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, action TEXT NOT NULL, entity_type TEXT NOT NULL,
 entity_id TEXT NOT NULL, before_json TEXT NOT NULL DEFAULT '{}', after_json TEXT NOT NULL DEFAULT '{}',
 reason TEXT NOT NULL DEFAULT '', request_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_entity ON audit_log(entity_type,entity_id,created_at);
CREATE TABLE IF NOT EXISTS xp_ledger(
 ledger_id TEXT PRIMARY KEY, source_event_id TEXT NOT NULL UNIQUE, idempotency_key TEXT NOT NULL UNIQUE,
 telegram_id INTEGER NOT NULL REFERENCES users(telegram_id), event_type TEXT NOT NULL,
 entity_type TEXT NOT NULL DEFAULT '', entity_id TEXT NOT NULL DEFAULT '', amount INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('issued','reversed')), occurred_at TEXT NOT NULL,
 metadata_json TEXT NOT NULL DEFAULT '{}', reverses_ledger_id TEXT REFERENCES xp_ledger(ledger_id));
CREATE INDEX IF NOT EXISTS xp_ledger_user_time ON xp_ledger(telegram_id,occurred_at);
CREATE TABLE IF NOT EXISTS catalog_entities(
 entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
 title TEXT NOT NULL DEFAULT '', payload_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL, PRIMARY KEY(entity_type,entity_id));
CREATE TABLE IF NOT EXISTS geo_entities(
 entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
 radius_m REAL NOT NULL CHECK(radius_m BETWEEN 1 AND 5000), active INTEGER NOT NULL DEFAULT 1,
 last_verified_at TEXT, accuracy_policy_m REAL NOT NULL DEFAULT 100, repeat_after_seconds INTEGER NOT NULL DEFAULT 0,
 xp_reward INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY(entity_type,entity_id));
CREATE TABLE IF NOT EXISTS qr_tokens(
 qr_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
 token_hash TEXT NOT NULL UNIQUE, created_by INTEGER NOT NULL, created_at TEXT NOT NULL,
 expires_at TEXT, installed_at TEXT, status TEXT NOT NULL CHECK(status IN ('active','revoked')));
CREATE TABLE IF NOT EXISTS checkins(
 checkin_id TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
 entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, method TEXT NOT NULL,
 latitude REAL, longitude REAL, distance_m REAL, accuracy_m REAL, actor_id INTEGER,
 status TEXT NOT NULL CHECK(status IN ('accepted','rejected')),
 reason TEXT NOT NULL DEFAULT '', occurred_at TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
 source_ref TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS checkins_user ON checkins(telegram_id,occurred_at);
CREATE INDEX IF NOT EXISTS checkins_entity ON checkins(entity_type,entity_id,occurred_at);
CREATE TABLE IF NOT EXISTS contributions(
 contribution_id TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
 entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, contribution_type TEXT NOT NULL,
 text_content TEXT NOT NULL DEFAULT '', telegram_file_id TEXT NOT NULL DEFAULT '', photo_url TEXT NOT NULL DEFAULT '',
 consent_public INTEGER NOT NULL CHECK(consent_public IN (0,1)), moderation_status TEXT NOT NULL DEFAULT 'pending'
 CHECK(moderation_status IN ('pending','approved','rejected','hidden')),
 created_at TEXT NOT NULL, moderator_id INTEGER, moderated_at TEXT, moderation_reason TEXT NOT NULL DEFAULT '',
 public INTEGER NOT NULL DEFAULT 0 CHECK(public IN (0,1)));
CREATE INDEX IF NOT EXISTS contributions_queue ON contributions(moderation_status,created_at);
CREATE TABLE IF NOT EXISTS campaigns(
 campaign_id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(telegram_id),
 kind TEXT NOT NULL, scope_type TEXT NOT NULL, scope_id TEXT NOT NULL DEFAULT '',
 code TEXT NOT NULL UNIQUE, starts_at TEXT NOT NULL, ends_at TEXT NOT NULL,
 max_uses INTEGER, uses INTEGER NOT NULL DEFAULT 0, qualification_event TEXT NOT NULL,
 inviter_xp INTEGER NOT NULL DEFAULT 0, invitee_xp INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'active', rules_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS referral_attributions(
 invitee_id INTEGER PRIMARY KEY REFERENCES users(telegram_id), inviter_id INTEGER NOT NULL REFERENCES users(telegram_id),
 campaign_id TEXT NOT NULL REFERENCES campaigns(campaign_id), first_touch_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('bot_started','registered','qualified','reward_pending','reward_issued','rejected')),
 qualified_event_id TEXT UNIQUE, qualified_at TEXT, rejection_reason TEXT NOT NULL DEFAULT '',
 inviter_reward_source TEXT UNIQUE, invitee_reward_source TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS events(
 event_id TEXT PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
 starts_at TEXT NOT NULL, ends_at TEXT NOT NULL, timezone TEXT NOT NULL DEFAULT 'Europe/Moscow',
 venue_entity_type TEXT NOT NULL DEFAULT '', venue_entity_id TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '',
 latitude REAL, longitude REAL, organizer_id INTEGER NOT NULL REFERENCES users(telegram_id),
 capacity INTEGER, registration_mode TEXT NOT NULL DEFAULT 'open', registration_deadline TEXT,
 checkin_mode TEXT NOT NULL DEFAULT 'none', xp_participant INTEGER NOT NULL DEFAULT 0,
 xp_referrer INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'draft', payload_json TEXT NOT NULL DEFAULT '{}',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS event_registrations(
 event_id TEXT NOT NULL REFERENCES events(event_id), telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
 status TEXT NOT NULL CHECK(status IN ('requested','registered','cancelled','attended','no_show')),
 registered_at TEXT NOT NULL, updated_at TEXT NOT NULL, checkin_id TEXT REFERENCES checkins(checkin_id),
 PRIMARY KEY(event_id,telegram_id));
CREATE TABLE IF NOT EXISTS creator_applications(
 application_id TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
 brand_name TEXT NOT NULL DEFAULT '', links_json TEXT NOT NULL DEFAULT '[]', topics_json TEXT NOT NULL DEFAULT '[]',
 city TEXT NOT NULL DEFAULT '', contact TEXT NOT NULL DEFAULT '', consent INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'applicant' CHECK(status IN ('applicant','verified_creator','campaign_partner','suspended','rejected')),
 created_at TEXT NOT NULL, reviewer_id INTEGER, reviewed_at TEXT, review_reason TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS venues(
 venue_id TEXT PRIMARY KEY, brand_id TEXT NOT NULL, owner_id INTEGER REFERENCES users(telegram_id),
 title TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'draft',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS venue_branches(
 branch_id TEXT PRIMARY KEY, venue_id TEXT NOT NULL REFERENCES venues(venue_id), title TEXT NOT NULL,
 address TEXT NOT NULL DEFAULT '', latitude REAL, longitude REAL, hours_json TEXT NOT NULL DEFAULT '{}',
 contacts_json TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS privileges(
 privilege_id TEXT PRIMARY KEY, partner_id TEXT NOT NULL REFERENCES venues(venue_id), title TEXT NOT NULL,
 benefit_type TEXT NOT NULL, benefit_value TEXT NOT NULL, starts_at TEXT NOT NULL, ends_at TEXT NOT NULL,
 weekdays_json TEXT NOT NULL DEFAULT '[]', exclusions_json TEXT NOT NULL DEFAULT '[]',
 branch_ids_json TEXT NOT NULL DEFAULT '[]', max_uses INTEGER, uses INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS privilege_redemptions(
 redemption_id TEXT PRIMARY KEY, privilege_id TEXT NOT NULL REFERENCES privileges(privilege_id),
 branch_id TEXT NOT NULL REFERENCES venue_branches(branch_id), telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
 method TEXT NOT NULL, actor_id INTEGER, redeemed_at TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS analytics_events(
 event_id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, actor_id TEXT NOT NULL,
 action TEXT NOT NULL, entity_type TEXT NOT NULL DEFAULT '', entity_id TEXT NOT NULL DEFAULT '',
 source TEXT NOT NULL DEFAULT '', campaign_id TEXT, result TEXT NOT NULL DEFAULT '', method TEXT NOT NULL DEFAULT '',
 metadata_json TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS analytics_funnel ON analytics_events(action,entity_type,entity_id,timestamp);
