import hashlib
import math
from datetime import datetime, timezone
from io import BytesIO, StringIO

import pandas as pd
from fastapi import HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.dataset import Dataset


class DatasetService:

    REQUIRED_COLUMNS = {
        "transaction_id",
        "timestamp",
        "sender_account_id",
        "receiver_account_id",
        "amount",
        "currency",
        "channel",
        "sender_country",
        "receiver_country",
        "device_id",
        "ip_hash",
        "sender_account_age_days",
        "receiver_account_age_days",
    }

    OPTIONAL_COLUMNS = {
        "merchant_category",
        "reference",
        "scenario",
        "label",
    }

    @staticmethod
    def _compute_file_hash(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    @staticmethod
    def validate_columns(df: pd.DataFrame) -> list[str]:
        errors = []
        missing = DatasetService.REQUIRED_COLUMNS - set(df.columns)
        if missing:
            errors.append(f"Missing required columns: {', '.join(sorted(missing))}")
        if df.empty:
            errors.append("File is empty")
        return errors

    @staticmethod
    def _validate_rows(df: pd.DataFrame) -> list[str]:
        """Find rows with missing/NaN values in required fields."""
        bad = []
        for idx, row in df.iterrows():
            row_num = int(idx) + 2  # header + 0-based index
            for col in ("transaction_id", "timestamp", "sender_account_id", "receiver_account_id"):
                val = row.get(col)
                if val is None or (
                    isinstance(val, float) and math.isnan(val)
                ) or str(val).strip().lower() in ("", "nan", "none"):
                    bad.append(f"row {row_num} ({col})")
                    break
            else:
                try:
                    amount = float(row.get("amount"))
                    if math.isnan(amount):
                        bad.append(f"row {row_num} (amount)")
                except (TypeError, ValueError):
                    bad.append(f"row {row_num} (amount)")
        return bad

    @staticmethod
    def _parse_timestamp(value) -> datetime:
        ts_str = str(value).strip()
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            try:
                ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
            except (ValueError, TypeError):
                return datetime.now(timezone.utc)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts

    @staticmethod
    async def upload_dataset(
        file: UploadFile, user_id: str, db: Session
    ) -> Dataset:
        from app.models.account import Account
        from app.models.transaction import Transaction

        # Reject oversized files before reading the whole stream when the
        # client declares the size (content-length header).
        declared_size = file.headers.get("content-length")
        if declared_size:
            try:
                if int(declared_size) > settings.UPLOAD_MAX_SIZE_MB * 1024 * 1024:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"File exceeds {settings.UPLOAD_MAX_SIZE_MB}MB limit",
                    )
            except ValueError:
                pass

        content = await file.read()
        file_hash = DatasetService._compute_file_hash(content)

        if len(content) > settings.UPLOAD_MAX_SIZE_MB * 1024 * 1024:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds {settings.UPLOAD_MAX_SIZE_MB}MB limit",
            )

        # Deduplicate by content hash for this user: re-uploading the same
        # file returns a conflict instead of creating a second dataset.
        existing = (
            db.query(Dataset)
            .filter(Dataset.file_hash == file_hash, Dataset.user_id == user_id)
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"File already uploaded as '{existing.original_filename}'",
            )

        try:
            if file.filename and file.filename.endswith(".xlsx"):
                df = pd.read_excel(BytesIO(content))
            else:
                df = pd.read_csv(StringIO(content.decode("utf-8")))
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Failed to parse file: {e}",
            )

        # Reject malformed files before ingest (raised outside the parse
        # try/except so the 400 isn't re-wrapped as a parse error).
        errors = DatasetService.validate_columns(df)
        if errors:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="; ".join(errors),
            )
        row_errors = DatasetService._validate_rows(df)
        if row_errors:
            sample = "; ".join(row_errors[:5])
            suffix = f" and {len(row_errors) - 5} more" if len(row_errors) > 5 else ""
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid or missing values: {sample}{suffix}",
            )

        dataset = Dataset(
            user_id=user_id,
            filename=file.filename or "upload",
            original_filename=file.filename or "upload",
            file_size=len(content),
            file_hash=file_hash,
            row_count=len(df),
            status="uploaded",
        )
        db.add(dataset)

        try:
            db.flush()

            account_cache = {}
            for _, row in df.iterrows():
                for col, age_col in [("sender_account_id", "sender_account_age_days"), ("receiver_account_id", "receiver_account_age_days")]:
                    ref = str(row[col]).strip()
                    if ref.lower() in ("", "nan", "none"):
                        continue
                    if ref not in account_cache:
                        account = Account(
                            dataset_id=dataset.id,
                            external_account_ref=ref,
                            masked_account_ref=ref[:4] + "****" + ref[-4:] if len(ref) > 8 else ref,
                            country=str(row.get("sender_country" if "sender" in col else "receiver_country", "US")),
                            account_age_days=int(row.get(age_col, 365)),
                        )
                        db.add(account)
                        db.flush()
                        account_cache[ref] = account.id

            tx_count = 0
            for _, row in df.iterrows():
                sender_ref = str(row["sender_account_id"]).strip()
                receiver_ref = str(row["receiver_account_id"]).strip()
                tx = Transaction(
                    dataset_id=dataset.id,
                    external_transaction_ref=str(row.get("transaction_id", f"tx-{tx_count}")),
                    timestamp=DatasetService._parse_timestamp(row["timestamp"]),
                    sender_account_id=account_cache.get(sender_ref, ""),
                    receiver_account_id=account_cache.get(receiver_ref, ""),
                    amount=float(row["amount"]),
                    currency=str(row.get("currency", "USD")),
                    channel=str(row.get("channel", "online")),
                    sender_country=str(row.get("sender_country", "US")),
                    receiver_country=str(row.get("receiver_country", "US")),
                    device_hash=str(row.get("device_id", "")),
                    ip_hash=str(row.get("ip_hash", "")),
                    scenario=str(row.get("scenario", "")),
                )
                db.add(tx)
                tx_count += 1

            dataset.row_count = tx_count
            db.commit()
            db.refresh(dataset)
        except HTTPException:
            db.rollback()
            raise
        except Exception as e:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to ingest dataset: {e}",
            )

        return dataset

    @staticmethod
    def process_dataset(dataset_id: str, db: Session) -> Dataset:
        from app.detection.engine import RiskEngine
        from app.models.account import Account
        from app.models.transaction import Transaction
        from app.models.analysis_run import AnalysisRun
        from app.models.risk_assessment import AccountRiskAssessment
        from app.models.detection_event import DetectionEvent
        from app.models.graph_metrics import GraphMetrics
        from app.graph.builder import GraphBuilder

        dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        if dataset.status == "processing":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Dataset is already being processed",
            )

        dataset.status = "processing"
        db.commit()

        run = AnalysisRun(
            dataset_id=dataset_id,
            user_id=dataset.user_id,
            status="running",
            started_at=datetime.now(timezone.utc),
        )
        db.add(run)
        db.flush()

        try:
            transactions = db.query(Transaction).filter(
                Transaction.dataset_id == dataset_id
            ).all()

            accounts = db.query(Account).filter(
                Account.dataset_id == dataset_id
            ).all()

            engine = RiskEngine()
            builder = GraphBuilder()
            tx_dicts_all = [{
                "id": str(t.id), "amount": t.amount, "timestamp": str(t.timestamp),
                "sender_account_id": str(t.sender_account_id),
                "receiver_account_id": str(t.receiver_account_id),
                "currency": t.currency, "channel": t.channel,
            } for t in transactions]
            G = builder.build_graph(tx_dicts_all)
            centrality = builder.compute_centrality(G)
            # Compute dataset-wide context (reference time, dataset anomaly,
            # whole-graph layering) once before scoring individual accounts.
            engine.prepare_dataset(tx_dicts_all)

            # Pre-group transactions by account to avoid O(N*M) complexity
            txs_by_account = {}
            for t in transactions:
                sender_id = str(t.sender_account_id)
                receiver_id = str(t.receiver_account_id)
                if sender_id not in txs_by_account:
                    txs_by_account[sender_id] = []
                if receiver_id not in txs_by_account:
                    txs_by_account[receiver_id] = []
                txs_by_account[sender_id].append(t)
                if sender_id != receiver_id:
                    txs_by_account[receiver_id].append(t)

            alert_count = 0
            for account in accounts:
                # Transactions reference accounts by the FK that ingest stored:
                # the upload path stores Account.id (UUID), the seed path stores
                # external_account_ref. Resolve whichever this dataset used so
                # the same key drives tx grouping, detection, and graph metrics.
                account_uuid = str(account.id)
                account_ref = (
                    account_uuid
                    if account_uuid in txs_by_account
                    else str(account.external_account_ref)
                )
                account_txs = txs_by_account.get(account_ref, [])
                tx_dicts = [{
                    "id": str(t.id), "amount": t.amount, "timestamp": str(t.timestamp),
                    "sender_account_id": str(t.sender_account_id),
                    "receiver_account_id": str(t.receiver_account_id),
                    "currency": t.currency, "channel": t.channel,
                } for t in account_txs]

                result = engine.analyze_account(account_ref, tx_dicts, db)

                assessment = AccountRiskAssessment(
                    account_id=account.id,
                    analysis_run_id=run.id,
                    risk_score=result.risk_score,
                    risk_level=result.risk_level,
                    component_scores_json=result.component_scores,
                    reason_codes_json={"reasons": result.reason_codes},
                )
                db.add(assessment)

                if result.risk_level in ("HIGH", "CRITICAL"):
                    alert_count += 1
                    event = DetectionEvent(
                        dataset_id=dataset_id,
                        analysis_run_id=run.id,
                        event_type="risk_alert",
                        severity=result.risk_level,
                        entity_type="account",
                        entity_id=str(account.id),
                        risk_score=result.risk_score,
                        reason_codes_json={"reasons": result.reason_codes},
                        evidence_json={"component_scores": result.component_scores},
                    )
                    db.add(event)

                m = builder.get_account_metrics(G, account_ref, centrality)
                gm = GraphMetrics(
                    account_id=account.id,
                    analysis_run_id=run.id,
                    betweenness_centrality=m.get("betweenness", 0),
                    in_degree_centrality=m.get("in_degree_centrality", 0),
                    out_degree_centrality=m.get("out_degree_centrality", 0),
                    in_degree=m.get("in_degree", 0),
                    out_degree=m.get("out_degree", 0),
                    in_total_value=m.get("in_total", 0),
                    out_total_value=m.get("out_total", 0),
                    in_unique_counterparties=m.get("in_unique_counterparties", 0),
                    out_unique_counterparties=m.get("out_unique_counterparties", 0),
                    in_cycle=str(m.get("in_cycle", False)).lower(),
                    cycle_count=m.get("cycle_count", 0),
                    metrics_json={"degree_centrality": m.get("in_degree_centrality", 0) + m.get("out_degree_centrality", 0)},
                )
                db.add(gm)

            run.status = "completed"
            run.completed_at = datetime.now(timezone.utc)
            run.metrics_json = {
                "total_accounts": len(accounts),
                "total_transactions": len(transactions),
                "alerts_generated": alert_count,
            }
            dataset.status = "analyzed"
            db.commit()
            db.refresh(dataset)
        except Exception as e:
            # Roll back any partially-inserted assessments/events/metrics so
            # the dataset is not left with half an analysis, then persist the
            # error state cleanly.
            db.rollback()
            dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
            run = db.query(AnalysisRun).filter(AnalysisRun.id == run.id).first()
            if dataset:
                dataset.status = "error"
                dataset.error_message = str(e)
            if run:
                run.status = "failed"
                run.error_message = str(e)
            db.commit()

        return dataset
