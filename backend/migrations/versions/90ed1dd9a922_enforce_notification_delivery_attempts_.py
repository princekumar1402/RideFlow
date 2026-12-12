"""enforce_notification_delivery_attempts_immutability

Revision ID: 90ed1dd9a922
Revises: 488f0d109e54
Create Date: 2026-12-12 09:52:02.804982

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '90ed1dd9a922'
down_revision: Union[str, None] = '488f0d109e54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_notification_delivery_attempt_update()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'notification_delivery_attempts is append-only and immutable: UPDATE is prohibited';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_notification_delivery_attempts_no_update
        BEFORE UPDATE ON notification_delivery_attempts
        FOR EACH ROW
        EXECUTE FUNCTION prevent_notification_delivery_attempt_update();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION guard_notification_delivery_attempt_delete()
        RETURNS TRIGGER AS $$
        DECLARE
            v_del_status TEXT;
            v_outbox_status TEXT;
            v_notif_read_at TIMESTAMPTZ;
            v_src_type TEXT;
            v_src_id TEXT;
            v_unresolved BOOLEAN := FALSE;
        BEGIN
            IF current_setting('rideflow.notif_purge_txid', true) IS DISTINCT FROM txid_current()::text THEN
                RAISE EXCEPTION 'notification_delivery_attempts is append-only; direct DELETE is prohibited';
            END IF;

            SELECT status::text
            INTO v_del_status
            FROM notification_deliveries
            WHERE id = OLD.delivery_id;

            IF v_del_status IS NULL OR v_del_status NOT IN ('sent', 'skipped', 'dead_letter') THEN
                RAISE EXCEPTION 'Cannot purge attempt for non-terminal delivery % (status=%)', OLD.delivery_id, COALESCE(v_del_status, 'missing');
            END IF;

            SELECT status::text
            INTO v_outbox_status
            FROM notification_outbox_events
            WHERE notification_id = OLD.notification_id;

            IF v_outbox_status IS NOT NULL AND v_outbox_status NOT IN ('published', 'dead_letter') THEN
                RAISE EXCEPTION 'Cannot purge attempt while outbox event is non-terminal (status=%)', v_outbox_status;
            END IF;

            IF OLD.notification_category IN ('trip', 'dispatch') THEN
                IF OLD.created_at > CURRENT_TIMESTAMP - interval '90 days' THEN
                    RAISE EXCEPTION 'Cannot purge standard (%) attempt before 90-day retention', OLD.notification_category;
                END IF;
            ELSIF OLD.notification_category IN ('payment', 'payout') THEN
                IF OLD.created_at > CURRENT_TIMESTAMP - interval '2555 days' THEN
                    RAISE EXCEPTION 'Cannot purge financial (%) attempt before 2555-day retention', OLD.notification_category;
                END IF;
            ELSIF OLD.notification_category = 'admin_alert' THEN
                IF OLD.created_at > CURRENT_TIMESTAMP - interval '2555 days' THEN
                    RAISE EXCEPTION 'Cannot purge admin_alert attempt before 2555-day retention';
                END IF;

                SELECT read_at, source_entity_type, source_entity_id
                INTO v_notif_read_at, v_src_type, v_src_id
                FROM notifications
                WHERE id = OLD.notification_id;

                IF v_notif_read_at IS NULL THEN
                    RAISE EXCEPTION 'Cannot purge unread admin_alert attempt';
                END IF;

                IF v_src_type = 'financial_discrepancy' AND v_src_id IS NOT NULL THEN
                    SELECT EXISTS (
                        SELECT 1 FROM financial_discrepancies
                        WHERE id::text = v_src_id AND status = 'open'
                    ) INTO v_unresolved;
                ELSIF v_src_type = 'refund' AND v_src_id IS NOT NULL THEN
                    SELECT EXISTS (
                        SELECT 1 FROM refunds
                        WHERE id::text = v_src_id AND manual_review_required = true
                    ) INTO v_unresolved;
                ELSIF v_src_type = 'driver_payout' AND v_src_id IS NOT NULL THEN
                    SELECT EXISTS (
                        SELECT 1 FROM driver_payouts
                        WHERE id::text = v_src_id AND manual_review_required = true
                    ) INTO v_unresolved;
                END IF;

                IF v_unresolved THEN
                    RAISE EXCEPTION 'Cannot purge admin_alert attempt while underlying entity (% / %) is unresolved', v_src_type, v_src_id;
                END IF;
            ELSE
                RAISE EXCEPTION 'Unsupported notification_category for purge: %', OLD.notification_category;
            END IF;

            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_notification_delivery_attempts_no_delete
        BEFORE DELETE ON notification_delivery_attempts
        FOR EACH ROW
        EXECUTE FUNCTION guard_notification_delivery_attempt_delete();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION purge_expired_notification_delivery_attempts(
            p_standard_retention_days INT DEFAULT 90,
            p_financial_retention_days INT DEFAULT 2555,
            p_batch_size INT DEFAULT 1000
        )
        RETURNS INT
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_deleted INT := 0;
        BEGIN
            IF p_standard_retention_days < 90 THEN
                RAISE EXCEPTION 'p_standard_retention_days must be >= 90';
            END IF;
            IF p_financial_retention_days < 2555 THEN
                RAISE EXCEPTION 'p_financial_retention_days must be >= 2555';
            END IF;
            IF p_batch_size < 1 OR p_batch_size > 5000 THEN
                RAISE EXCEPTION 'p_batch_size must be between 1 and 5000';
            END IF;

            PERFORM set_config('rideflow.notif_purge_txid', txid_current()::text, true);

            WITH candidates AS (
                SELECT a.id
                FROM notification_delivery_attempts a
                JOIN notification_deliveries d ON d.id = a.delivery_id
                JOIN notifications n ON n.id = a.notification_id
                LEFT JOIN notification_outbox_events o ON o.notification_id = a.notification_id
                WHERE d.status IN ('sent', 'skipped', 'dead_letter')
                  AND (o.id IS NULL OR o.status IN ('published', 'dead_letter'))
                  AND (
                      (
                          a.notification_category IN ('trip', 'dispatch')
                          AND a.created_at <= CURRENT_TIMESTAMP - make_interval(days => p_standard_retention_days)
                      )
                      OR (
                          a.notification_category IN ('payment', 'payout')
                          AND a.created_at <= CURRENT_TIMESTAMP - make_interval(days => p_financial_retention_days)
                      )
                      OR (
                          a.notification_category = 'admin_alert'
                          AND a.created_at <= CURRENT_TIMESTAMP - make_interval(days => p_financial_retention_days)
                          AND n.read_at IS NOT NULL
                          AND NOT (
                              n.source_entity_type = 'financial_discrepancy'
                              AND n.source_entity_id IS NOT NULL
                              AND EXISTS (
                                  SELECT 1 FROM financial_discrepancies fd
                                  WHERE fd.id::text = n.source_entity_id AND fd.status = 'open'
                              )
                          )
                          AND NOT (
                              n.source_entity_type = 'refund'
                              AND n.source_entity_id IS NOT NULL
                              AND EXISTS (
                                  SELECT 1 FROM refunds r
                                  WHERE r.id::text = n.source_entity_id AND r.manual_review_required = true
                              )
                          )
                          AND NOT (
                              n.source_entity_type = 'driver_payout'
                              AND n.source_entity_id IS NOT NULL
                              AND EXISTS (
                                  SELECT 1 FROM driver_payouts p
                                  WHERE p.id::text = n.source_entity_id AND p.manual_review_required = true
                              )
                          )
                      )
                  )
                ORDER BY a.created_at ASC
                LIMIT p_batch_size
                FOR UPDATE OF a SKIP LOCKED
            )
            DELETE FROM notification_delivery_attempts a
            USING candidates c
            WHERE a.id = c.id;

            GET DIAGNOSTICS v_deleted = ROW_COUNT;
            PERFORM set_config('rideflow.notif_purge_txid', '', true);
            RETURN v_deleted;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS purge_expired_notification_delivery_attempts(INT, INT, INT);")
    op.execute("DROP TRIGGER IF EXISTS trg_notification_delivery_attempts_no_delete ON notification_delivery_attempts;")
    op.execute("DROP FUNCTION IF EXISTS guard_notification_delivery_attempt_delete();")
    op.execute("DROP TRIGGER IF EXISTS trg_notification_delivery_attempts_no_update ON notification_delivery_attempts;")
    op.execute("DROP FUNCTION IF EXISTS prevent_notification_delivery_attempt_update();")
