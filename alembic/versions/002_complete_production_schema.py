"""complete_production_schema

Revision ID: 002_complete_production_schema
Revises: 001_initial_schema
Create Date: 2026-10-08 12:20:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '002_complete_production_schema'
down_revision: Union[str, None] = '001_initial_schema'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def add_column_if_missing(table_name: str, column: sa.Column):
    conn = op.get_bind()
    insp = sa.inspect(conn)
    columns = [c['name'] for c in insp.get_columns(table_name)]
    if column.name not in columns:
        op.add_column(table_name, column)


def table_exists(table_name: str) -> bool:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    return table_name in insp.get_table_names()


def upgrade() -> None:
    # ---------------------------------------------------------
    # 1. Update Existing Tables with Production & Discovery Columns
    # ---------------------------------------------------------
    
    # users table enhancements
    add_column_if_missing('users', sa.Column('account_status', sa.String(), server_default='ACTIVE', nullable=True))
    add_column_if_missing('users', sa.Column('identity_verified', sa.Boolean(), server_default=sa.text('false'), nullable=True))
    add_column_if_missing('users', sa.Column('token_version', sa.Integer(), server_default='1', nullable=False))
    add_column_if_missing('users', sa.Column('password_changed_at', sa.DateTime(), nullable=True))
    add_column_if_missing('users', sa.Column('parent_pin_hash', sa.String(), nullable=True))

    # student_profiles table enhancements
    add_column_if_missing('student_profiles', sa.Column('onboarding_status', sa.String(), server_default='PENDING', nullable=True))
    add_column_if_missing('student_profiles', sa.Column('parental_consent_status', sa.String(), server_default='PENDING', nullable=True))
    add_column_if_missing('student_profiles', sa.Column('learning_access_status', sa.String(), server_default='ACTIVE', nullable=True))

    # content_items table enhancements
    add_column_if_missing('content_items', sa.Column('moderation_status', sa.String(), server_default='APPROVED', nullable=True))
    add_column_if_missing('content_items', sa.Column('transcript_text', sa.Text(), nullable=True))
    add_column_if_missing('content_items', sa.Column('content_hash', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('transcript_hash', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('policy_version', sa.String(), server_default='2026.2', nullable=True))
    add_column_if_missing('content_items', sa.Column('source_id', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('provenance_metadata', sa.JSON(), nullable=True))
    add_column_if_missing('content_items', sa.Column('age_min', sa.Integer(), server_default='0', nullable=True))
    add_column_if_missing('content_items', sa.Column('age_max', sa.Integer(), server_default='18', nullable=True))
    add_column_if_missing('content_items', sa.Column('content_category', sa.String(), server_default='STEM', nullable=True))
    add_column_if_missing('content_items', sa.Column('subcategory', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('language', sa.String(), server_default='en', nullable=True))
    add_column_if_missing('content_items', sa.Column('is_cartoon', sa.Boolean(), server_default=sa.text('false'), nullable=True))
    add_column_if_missing('content_items', sa.Column('mascot_character', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('ai_generated_status', sa.String(), server_default='HUMAN_CREATED', nullable=True))
    add_column_if_missing('content_items', sa.Column('human_reviewed', sa.Boolean(), server_default=sa.text('true'), nullable=True))
    add_column_if_missing('content_items', sa.Column('interactive_payload', sa.JSON(), nullable=True))
    add_column_if_missing('content_items', sa.Column('source_authority_tier', sa.String(), server_default='TIER_B', nullable=True))
    add_column_if_missing('content_items', sa.Column('creator_name', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('creator_id', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('creator_verified', sa.Boolean(), server_default=sa.text('false'), nullable=True))
    add_column_if_missing('content_items', sa.Column('organization_name', sa.String(), nullable=True))
    add_column_if_missing('content_items', sa.Column('organization_verified', sa.Boolean(), server_default=sa.text('false'), nullable=True))
    add_column_if_missing('content_items', sa.Column('curriculum_alignment_score', sa.Numeric(4, 2), server_default='0.90', nullable=True))
    add_column_if_missing('content_items', sa.Column('pedagogical_score', sa.Numeric(4, 2), server_default='0.85', nullable=True))
    add_column_if_missing('content_items', sa.Column('resource_quality_score', sa.Numeric(4, 2), server_default='0.88', nullable=True))
    add_column_if_missing('content_items', sa.Column('why_recommended', sa.JSON(), nullable=True))
    add_column_if_missing('content_items', sa.Column('scoring_breakdown', sa.JSON(), nullable=True))
    add_column_if_missing('content_items', sa.Column('checked_at', sa.DateTime(), server_default=sa.func.now(), nullable=True))

    # ---------------------------------------------------------
    # 2. Create Remaining 21 Production Tables
    # ---------------------------------------------------------

    # 1. learning_events
    if not table_exists('learning_events'):
        op.create_table(
            'learning_events',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('content_item_id', sa.String(), sa.ForeignKey('content_items.id', ondelete='CASCADE'), nullable=True),
            sa.Column('event_type', sa.String(), nullable=False),
            sa.Column('progress_percentage', sa.Integer(), server_default='0', nullable=True),
            sa.Column('verified_seconds', sa.Integer(), server_default='0', nullable=True),
            sa.Column('heartbeat_count', sa.Integer(), server_default='0', nullable=True),
            sa.Column('client_timestamp', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
        )
        op.create_index('ix_learning_events_student_content', 'learning_events', ['student_user_id', 'content_item_id'])

    # 2. reward_ledgers
    if not table_exists('reward_ledgers'):
        op.create_table(
            'reward_ledgers',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('event_id', sa.String(), nullable=True),
            sa.Column('reward_type', sa.String(), nullable=False),
            sa.Column('xp_amount', sa.Integer(), nullable=False),
            sa.Column('unique_reward_key', sa.String(), unique=True, index=True, nullable=False),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint('unique_reward_key', name='uq_reward_unique_key')
        )
        op.create_index('ix_reward_ledgers_student', 'reward_ledgers', ['student_user_id'])

    # 3. concept_nodes
    if not table_exists('concept_nodes'):
        op.create_table(
            'concept_nodes',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('code', sa.String(), unique=True, index=True, nullable=False),
            sa.Column('subject', sa.String(), index=True, nullable=False),
            sa.Column('topic', sa.String(), index=True, nullable=False),
            sa.Column('name', sa.String(), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('grade_level', sa.Integer(), nullable=False),
            sa.Column('board', sa.String(), server_default='CBSE', nullable=True),
            sa.Column('curriculum_version', sa.String(), server_default='2026.1', index=True, nullable=True),
            sa.Column('effective_from', sa.Date(), nullable=True),
            sa.Column('effective_until', sa.Date(), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
        )

    # 4. prerequisite_edges
    if not table_exists('prerequisite_edges'):
        op.create_table(
            'prerequisite_edges',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('concept_id', sa.String(), sa.ForeignKey('concept_nodes.id', ondelete='CASCADE'), nullable=False),
            sa.Column('prerequisite_concept_id', sa.String(), sa.ForeignKey('concept_nodes.id', ondelete='CASCADE'), nullable=False),
            sa.Column('weight', sa.Numeric(3, 2), server_default='1.0', nullable=True),
            sa.Column('source', sa.String(), server_default='CURRICULUM_OFFICIAL', nullable=True),
            sa.Column('confidence', sa.Numeric(3, 2), server_default='0.95', nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint('concept_id', 'prerequisite_concept_id', name='uq_prerequisite_edge')
        )

    # 5. misconception_logs
    if not table_exists('misconception_logs'):
        op.create_table(
            'misconception_logs',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('subject', sa.String(), nullable=False),
            sa.Column('topic', sa.String(), nullable=False),
            sa.Column('concept_code', sa.String(), nullable=True),
            sa.Column('pattern', sa.String(), nullable=False),
            sa.Column('confidence', sa.Numeric(3, 2), server_default='0.85', nullable=True),
            sa.Column('first_seen_at', sa.DateTime(), server_default=sa.func.now()),
            sa.Column('resolved_at', sa.DateTime(), nullable=True)
        )
        op.create_index('ix_misconceptions_student_concept', 'misconception_logs', ['student_user_id', 'concept_code'])

    # 6. audit_events
    if not table_exists('audit_events'):
        op.create_table(
            'audit_events',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('sequence_number', sa.BigInteger(), unique=True, index=True, nullable=False),
            sa.Column('previous_event_hash', sa.String(), nullable=True),
            sa.Column('event_hash', sa.String(), index=True, nullable=False),
            sa.Column('actor_id', sa.String(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('actor_role', sa.String(), nullable=True),
            sa.Column('school_id', sa.String(), sa.ForeignKey('schools.id', ondelete='SET NULL'), nullable=True),
            sa.Column('action', sa.String(), nullable=False),
            sa.Column('resource_type', sa.String(), nullable=False),
            sa.Column('resource_id', sa.String(), nullable=True),
            sa.Column('status', sa.String(), server_default='SUCCESS', nullable=False),
            sa.Column('reason', sa.Text(), nullable=True),
            sa.Column('ip_hash', sa.String(), nullable=True),
            sa.Column('timestamp', sa.DateTime(), server_default=sa.func.now(), index=True)
        )
        op.create_index('ix_audit_events_actor', 'audit_events', ['actor_id', 'timestamp'])
        op.create_index('ix_audit_events_resource', 'audit_events', ['resource_type', 'resource_id'])
        op.create_index('ix_audit_events_school', 'audit_events', ['school_id', 'timestamp'])

    # 7. consent_records
    if not table_exists('consent_records'):
        op.create_table(
            'consent_records',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('guardian_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('processing_purpose', sa.String(), nullable=False),
            sa.Column('consent_scope', sa.String(), nullable=False),
            sa.Column('status', sa.String(), server_default='ACTIVE', nullable=True),
            sa.Column('policy_version', sa.String(), server_default='2026.2-DPDP', nullable=True),
            sa.Column('verification_method', sa.String(), server_default='GUARDIAN_EMAIL_OTP', nullable=True),
            sa.Column('granted_at', sa.DateTime(), server_default=sa.func.now()),
            sa.Column('expires_at', sa.DateTime(), nullable=True),
            sa.Column('revoked_at', sa.DateTime(), nullable=True),
            sa.UniqueConstraint('student_user_id', 'processing_purpose', name='uq_student_consent_purpose')
        )
        op.create_index('ix_consent_records_student_status', 'consent_records', ['student_user_id', 'status'])

    # 8. ai_usage_events
    if not table_exists('ai_usage_events'):
        op.create_table(
            'ai_usage_events',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('school_id', sa.String(), sa.ForeignKey('schools.id', ondelete='SET NULL'), nullable=True),
            sa.Column('request_id', sa.String(), index=True, nullable=True),
            sa.Column('reservation_id', sa.String(), index=True, nullable=True),
            sa.Column('model', sa.String(), nullable=False),
            sa.Column('provider', sa.String(), nullable=False),
            sa.Column('prompt_tokens', sa.Integer(), server_default='0', nullable=False),
            sa.Column('completion_tokens', sa.Integer(), server_default='0', nullable=False),
            sa.Column('total_tokens', sa.Integer(), server_default='0', nullable=False),
            sa.Column('cost_usd', sa.Numeric(10, 6), server_default='0.0', nullable=False),
            sa.Column('status', sa.String(), server_default='SUCCESS', nullable=True),
            sa.Column('timestamp', sa.DateTime(), server_default=sa.func.now(), index=True)
        )
        op.create_index('ix_ai_usage_events_student_time', 'ai_usage_events', ['student_id', 'timestamp'])
        op.create_index('ix_ai_usage_events_school_time', 'ai_usage_events', ['school_id', 'timestamp'])

    # 9. parental_screen_time_policies
    if not table_exists('parental_screen_time_policies'):
        op.create_table(
            'parental_screen_time_policies',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('parent_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('daily_limit_minutes', sa.Integer(), server_default='90', nullable=True),
            sa.Column('curfew_start_time', sa.String(), server_default='21:30', nullable=True),
            sa.Column('curfew_end_time', sa.String(), server_default='06:30', nullable=True),
            sa.Column('curfew_enabled', sa.Boolean(), server_default=sa.text('true'), nullable=True),
            sa.Column('ai_tutor_max_daily_minutes', sa.Integer(), server_default='30', nullable=True),
            sa.Column('break_interval_minutes', sa.Integer(), server_default='45', nullable=True),
            sa.Column('allow_weekend_bonus_minutes', sa.Integer(), server_default='30', nullable=True),
            sa.Column('timezone', sa.String(), server_default='Asia/Kolkata', nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint('parent_user_id', 'student_user_id', name='uq_parent_student_screentime_policy')
        )

    # 10. child_profiles
    if not table_exists('child_profiles'):
        op.create_table(
            'child_profiles',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('parent_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('name', sa.String(), nullable=False),
            sa.Column('date_of_birth', sa.Date(), nullable=False),
            sa.Column('preferred_language', sa.String(), server_default='en', nullable=True),
            sa.Column('secondary_language', sa.String(), nullable=True),
            sa.Column('learning_level', sa.String(), server_default='beginner', nullable=True),
            sa.Column('avatar_mascot', sa.String(), server_default='space_explorer', nullable=True),
            sa.Column('school_name', sa.String(), nullable=True),
            sa.Column('grade_or_class', sa.String(), nullable=True),
            sa.Column('interests', sa.JSON(), nullable=True),
            sa.Column('allowed_categories', sa.JSON(), nullable=True),
            sa.Column('blocked_categories', sa.JSON(), nullable=True),
            sa.Column('allowed_content_types', sa.JSON(), nullable=True),
            sa.Column('parent_approved_only', sa.Boolean(), server_default=sa.text('false'), nullable=True),
            sa.Column('daily_limit_minutes', sa.Integer(), server_default='45', nullable=True),
            sa.Column('curfew_start_time', sa.String(), server_default='20:00', nullable=True),
            sa.Column('curfew_end_time', sa.String(), server_default='07:00', nullable=True),
            sa.Column('curfew_enabled', sa.Boolean(), server_default=sa.text('true'), nullable=True),
            sa.Column('timezone', sa.String(), server_default='Asia/Kolkata', nullable=True),
            sa.Column('xp_score', sa.Integer(), server_default='0', nullable=True),
            sa.Column('streak_count', sa.Integer(), server_default='0', nullable=True),
            sa.Column('stars_count', sa.Integer(), server_default='0', nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now())
        )

    # 11. child_activities
    if not table_exists('child_activities'):
        op.create_table(
            'child_activities',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('child_profile_id', sa.String(), sa.ForeignKey('child_profiles.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('content_item_id', sa.String(), sa.ForeignKey('content_items.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('activity_type', sa.String(), nullable=False),
            sa.Column('dwell_time_seconds', sa.Integer(), server_default='0', nullable=True),
            sa.Column('completed', sa.Boolean(), server_default=sa.text('false'), nullable=True),
            sa.Column('child_reaction', sa.String(), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
        )
        op.create_index('ix_child_activities_child_content', 'child_activities', ['child_profile_id', 'content_item_id'])

    # 12. child_quiz_history
    if not table_exists('child_quiz_history'):
        op.create_table(
            'child_quiz_history',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('child_profile_id', sa.String(), sa.ForeignKey('child_profiles.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('quiz_id', sa.String(), sa.ForeignKey('quizzes.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('score', sa.Integer(), nullable=False),
            sa.Column('total_questions', sa.Integer(), nullable=False),
            sa.Column('positive_feedback', sa.Text(), nullable=True),
            sa.Column('stars_awarded', sa.Integer(), server_default='3', nullable=True),
            sa.Column('completed_at', sa.DateTime(), server_default=sa.func.now())
        )

    # 13. child_achievements
    if not table_exists('child_achievements'):
        op.create_table(
            'child_achievements',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('child_profile_id', sa.String(), sa.ForeignKey('child_profiles.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('badge_code', sa.String(), nullable=False),
            sa.Column('title', sa.String(), nullable=False),
            sa.Column('description', sa.String(), nullable=False),
            sa.Column('icon', sa.String(), nullable=False),
            sa.Column('stars_awarded', sa.Integer(), server_default='5', nullable=True),
            sa.Column('unlocked_at', sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint('child_profile_id', 'badge_code', name='uq_child_badge_code')
        )

    # 14. child_content_approvals
    if not table_exists('child_content_approvals'):
        op.create_table(
            'child_content_approvals',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('child_profile_id', sa.String(), sa.ForeignKey('child_profiles.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('content_item_id', sa.String(), sa.ForeignKey('content_items.id', ondelete='CASCADE'), index=True, nullable=False),
            sa.Column('status', sa.String(), nullable=False),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint('child_profile_id', 'content_item_id', name='uq_child_content_approval')
        )

    # 15. system_settings
    if not table_exists('system_settings'):
        op.create_table(
            'system_settings',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('key', sa.String(), unique=True, index=True, nullable=False),
            sa.Column('value', sa.JSON(), nullable=False),
            sa.Column('description', sa.String(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now())
        )

    # 16. safety_incidents
    if not table_exists('safety_incidents'):
        op.create_table(
            'safety_incidents',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=True),
            sa.Column('child_profile_id', sa.String(), sa.ForeignKey('child_profiles.id', ondelete='CASCADE'), nullable=True),
            sa.Column('source', sa.String(), nullable=False),
            sa.Column('category', sa.String(), nullable=False),
            sa.Column('severity', sa.String(), server_default='medium', nullable=False),
            sa.Column('blocked', sa.Boolean(), server_default=sa.text('true'), nullable=True),
            sa.Column('flagged_snippet', sa.Text(), nullable=True),
            sa.Column('detected_language', sa.String(), server_default='en', nullable=True),
            sa.Column('reason', sa.Text(), nullable=False),
            sa.Column('action_taken', sa.String(), server_default='BLOCKED', nullable=True),
            sa.Column('parent_notified', sa.Boolean(), server_default=sa.text('false'), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), index=True)
        )
        op.create_index('ix_safety_incidents_student', 'safety_incidents', ['student_user_id', 'created_at'])
        op.create_index('ix_safety_incidents_child', 'safety_incidents', ['child_profile_id', 'created_at'])
        op.create_index('ix_safety_incidents_severity', 'safety_incidents', ['severity'])

    # 17. content_moderation_items
    if not table_exists('content_moderation_items'):
        op.create_table(
            'content_moderation_items',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('content_item_id', sa.String(), sa.ForeignKey('content_items.id', ondelete='SET NULL'), nullable=True),
            sa.Column('title', sa.String(), nullable=False),
            sa.Column('source_url', sa.String(), nullable=True),
            sa.Column('source_platform', sa.String(), server_default='Web Ingestion', nullable=True),
            sa.Column('risk_level', sa.String(), server_default='medium', nullable=False),
            sa.Column('ai_safety_score', sa.Numeric(5, 2), server_default='85.0', nullable=True),
            sa.Column('flagged_reasons', sa.JSON(), nullable=True),
            sa.Column('extracted_text_snippet', sa.Text(), nullable=True),
            sa.Column('multimodal_evidence', sa.JSON(), nullable=True),
            sa.Column('status', sa.String(), server_default='PENDING', index=True, nullable=True),
            sa.Column('moderator_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('moderator_notes', sa.Text(), nullable=True),
            sa.Column('action_timestamp', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
        )
        op.create_index('ix_mod_status', 'content_moderation_items', ['status'])
        op.create_index('ix_mod_risk', 'content_moderation_items', ['risk_level'])

    # 18. educational_sources
    if not table_exists('educational_sources'):
        op.create_table(
            'educational_sources',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('name', sa.String(), nullable=False),
            sa.Column('domain', sa.String(), nullable=False),
            sa.Column('platform', sa.String(), server_default='Web Portal', nullable=False),
            sa.Column('authority_tier', sa.String(), server_default='TIER_B', nullable=False),
            sa.Column('authority_score', sa.Numeric(4, 2), server_default='0.85', nullable=False),
            sa.Column('creator_id', sa.String(), nullable=True),
            sa.Column('creator_name', sa.String(), nullable=True),
            sa.Column('is_official', sa.Boolean(), server_default=sa.text('false'), nullable=True),
            sa.Column('is_verified', sa.Boolean(), server_default=sa.text('false'), nullable=True),
            sa.Column('verification_method', sa.String(), server_default='curriculum_review', nullable=True),
            sa.Column('supported_boards', sa.JSON(), nullable=True),
            sa.Column('supported_grades', sa.JSON(), nullable=True),
            sa.Column('supported_subjects', sa.JSON(), nullable=True),
            sa.Column('license_type', sa.String(), server_default='Open Educational Resource', nullable=True),
            sa.Column('embed_supported', sa.Boolean(), server_default=sa.text('true'), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
            sa.Column('last_verified_at', sa.DateTime(), server_default=sa.func.now())
        )
        op.create_index('ix_edu_source_domain', 'educational_sources', ['domain'])
        op.create_index('ix_edu_source_tier', 'educational_sources', ['authority_tier'])

    # 19. discovery_query_logs
    if not table_exists('discovery_query_logs'):
        op.create_table(
            'discovery_query_logs',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('raw_query', sa.String(), nullable=False),
            sa.Column('interpreted_intent', sa.JSON(), nullable=False),
            sa.Column('results_count', sa.Integer(), server_default='0', nullable=True),
            sa.Column('top_resource_id', sa.String(), nullable=True),
            sa.Column('top_resource_score', sa.Numeric(4, 2), nullable=True),
            sa.Column('response_time_ms', sa.Integer(), server_default='0', nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
        )
        op.create_index('ix_discovery_query_student', 'discovery_query_logs', ['student_user_id'])

    # 20. student_mastery_histories
    if not table_exists('student_mastery_histories'):
        op.create_table(
            'student_mastery_histories',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('topic', sa.String(), nullable=False),
            sa.Column('subject', sa.String(), nullable=False),
            sa.Column('prior_mastery', sa.Numeric(5, 2), server_default='0.0', nullable=True),
            sa.Column('new_mastery', sa.Numeric(5, 2), server_default='0.0', nullable=True),
            sa.Column('learning_gain', sa.Numeric(5, 2), server_default='0.0', nullable=True),
            sa.Column('source_resource_id', sa.String(), nullable=True),
            sa.Column('quiz_score_pct', sa.Numeric(5, 2), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
        )
        op.create_index('ix_mastery_history_student_topic', 'student_mastery_histories', ['student_user_id', 'topic'])

    # 21. empirical_learning_gain_records
    if not table_exists('empirical_learning_gain_records'):
        op.create_table(
            'empirical_learning_gain_records',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('student_user_id', sa.String(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('resource_id', sa.String(), index=True, nullable=False),
            sa.Column('session_id', sa.String(), nullable=True),
            sa.Column('topic', sa.String(), index=True, nullable=False),
            sa.Column('subject', sa.String(), nullable=False),
            sa.Column('pre_test_score_pct', sa.Numeric(5, 2), nullable=False),
            sa.Column('post_test_score_pct', sa.Numeric(5, 2), nullable=False),
            sa.Column('raw_gain_pct', sa.Numeric(5, 2), nullable=False),
            sa.Column('normalized_gain', sa.Numeric(5, 4), nullable=False),
            sa.Column('dwell_time_seconds', sa.Integer(), server_default='0', nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
        )
        op.create_index('ix_empirical_gain_resource_topic', 'empirical_learning_gain_records', ['resource_id', 'topic'])


def downgrade() -> None:
    pass
