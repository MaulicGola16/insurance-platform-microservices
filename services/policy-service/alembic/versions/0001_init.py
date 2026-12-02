"""policy-service schema (plan.md "Data design")

Revision ID: 0001
Revises:
Create Date: 2026-12-01
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE policy_number_seq START 1 MAXVALUE 999999 NO CYCLE")
    op.execute(
        """
        CREATE TABLE policies (
            id                   uuid PRIMARY KEY,
            policy_number        varchar(32) UNIQUE,
            customer_id          uuid         NOT NULL,
            agent_id             uuid,
            quote_id             uuid         NOT NULL UNIQUE,
            product_type         varchar(10)  NOT NULL CHECK (product_type IN ('HEALTH','MOTOR','LIFE')),
            product_id           varchar(64)  NOT NULL,
            plan_id              uuid         NOT NULL,
            plan_name            varchar(200) NOT NULL,
            sum_insured          bigint       NOT NULL CHECK (sum_insured > 0),
            premium_amount       bigint       NOT NULL CHECK (premium_amount > 0),
            currency             char(3)      NOT NULL DEFAULT 'INR',
            term_months          int          NOT NULL CHECK (term_months IN (12, 24, 36)),
            start_date           date,
            end_date             date,
            status               varchar(20)  NOT NULL
                CHECK (status IN ('PENDING_PAYMENT','ACTIVE','EXPIRED','CANCELLED')),
            previous_policy_id   uuid REFERENCES policies (id),
            nominee_name         varchar(200),
            nominee_relationship varchar(100),
            failed_payment_count int          NOT NULL DEFAULT 0,
            payment_due_by       timestamptz  NOT NULL,
            document_path        varchar(300),
            cancellation_reason  varchar(500),
            cancelled_at         timestamptz,
            created_at           timestamptz  NOT NULL,
            updated_at           timestamptz  NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_policies_customer_status ON policies (customer_id, status)")
    op.execute("CREATE INDEX ix_policies_agent_status ON policies (agent_id, status)")
    op.execute("CREATE INDEX ix_policies_status_due ON policies (status, payment_due_by)")
    op.execute("CREATE INDEX ix_policies_status_end ON policies (status, end_date)")
    # BR-10: at most one live renewal per policy
    op.execute(
        "CREATE UNIQUE INDEX ux_policies_live_renewal ON policies (previous_policy_id) "
        "WHERE status IN ('PENDING_PAYMENT','ACTIVE')"
    )
    op.execute(
        """
        CREATE TABLE outbox_event (
            id             uuid PRIMARY KEY,
            aggregate_id   uuid         NOT NULL,
            event_type     varchar(64)  NOT NULL,
            routing_key    varchar(100) NOT NULL,
            payload        jsonb        NOT NULL,
            correlation_id varchar(64),
            created_at     timestamptz  NOT NULL,
            published_at   timestamptz
        )
        """
    )
    op.execute("CREATE INDEX ix_outbox_unpublished ON outbox_event (created_at) WHERE published_at IS NULL")
    op.execute(
        """
        CREATE TABLE processed_event (
            event_id     uuid PRIMARY KEY,
            event_type   varchar(64) NOT NULL,
            processed_at timestamptz NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE renewal_reminder (
            policy_id   uuid NOT NULL REFERENCES policies (id),
            days_before int  NOT NULL,
            sent_on     date NOT NULL,
            PRIMARY KEY (policy_id, days_before)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE policy_refund (
            refund_id    uuid PRIMARY KEY,
            policy_id    uuid   NOT NULL REFERENCES policies (id),
            amount       bigint NOT NULL,
            processed_at timestamptz NOT NULL,
            note         text
        )
        """
    )


def downgrade() -> None:
    for table in ("policy_refund", "renewal_reminder", "processed_event", "outbox_event", "policies"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP SEQUENCE IF EXISTS policy_number_seq")
