"""Add missing transaction_risk_assessments and generated_reports tables

Revision ID: a1b2c3d4e5f6
Revises: e73325b8fd8b
Create Date: 2026-08-06
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "e73325b8fd8b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "transaction_risk_assessments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("transaction_id", sa.String(36), nullable=False),
        sa.Column("analysis_run_id", sa.String(36), nullable=False),
        sa.Column("risk_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("risk_level", sa.String(50), nullable=False, server_default="low"),
        sa.Column("component_scores_json", sa.JSON(), nullable=True),
        sa.Column("reason_codes_json", sa.JSON(), nullable=True),
        sa.Column("detector_versions_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], name="fk_tra_transaction"
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"], ["analysis_runs.id"], name="fk_tra_analysis_run"
        ),
    )

    op.create_table(
        "generated_reports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36), nullable=False),
        sa.Column("report_type", sa.String(50), nullable=False, server_default="investigation"),
        sa.Column("format", sa.String(10), nullable=False, server_default="json"),
        sa.Column("report_data_json", sa.Text(), nullable=True),
        sa.Column("html_content", sa.Text(), nullable=True),
        sa.Column("file_path", sa.String(500), nullable=True),
        sa.Column("file_size", sa.Float(), nullable=False, server_default="0"),
        sa.Column("generated_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["case_id"], ["investigation_cases.id"], name="fk_generated_report_case"
        ),
    )


def downgrade() -> None:
    op.drop_table("generated_reports")
    op.drop_table("transaction_risk_assessments")
