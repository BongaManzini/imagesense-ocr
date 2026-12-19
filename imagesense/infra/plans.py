"""
ImageSense - Centralized Freemium Plan Entitlements
Defines server-side limits, pricing (in ZAR cents), and feature gates.
"""

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class PlanEntitlements:
    id: str
    name: str
    price_label: str
    price_zar_cents: int
    credits_granted: int
    max_files_per_batch: int
    max_upload_mb: int
    max_pdf_pages: int
    allow_cloud_vlm: bool
    allow_accounting_exports: bool  # Sage Pastel, Xero, QuickBooks Online
    allow_audit_trail: bool         # Audit Trail sheet in .xlsx & full provenance
    retention_hours: float
    priority_queue: bool


PLANS: Dict[str, PlanEntitlements] = {
    "free": PlanEntitlements(
        id="free",
        name="Free Guest",
        price_label="R0 / month",
        price_zar_cents=0,
        credits_granted=0,
        max_files_per_batch=3,
        max_upload_mb=10,
        max_pdf_pages=3,
        allow_cloud_vlm=False,
        allow_accounting_exports=False,
        allow_audit_trail=False,
        retention_hours=1.0,
        priority_queue=False,
    ),
    "payg_100": PlanEntitlements(
        id="payg_100",
        name="Pay-As-You-Go (100 Pages)",
        price_label="R99 / 100 pages",
        price_zar_cents=9900,
        credits_granted=100,
        max_files_per_batch=25,
        max_upload_mb=64,
        max_pdf_pages=25,
        allow_cloud_vlm=True,
        allow_accounting_exports=True,
        allow_audit_trail=True,
        retention_hours=48.0,
        priority_queue=False,
    ),
    "pro": PlanEntitlements(
        id="pro",
        name="Pro SMME",
        price_label="R199 / month",
        price_zar_cents=19900,
        credits_granted=0,
        max_files_per_batch=25,
        max_upload_mb=128,
        max_pdf_pages=25,
        allow_cloud_vlm=True,
        allow_accounting_exports=True,
        allow_audit_trail=True,
        retention_hours=48.0,
        priority_queue=True,
    ),
    "firm": PlanEntitlements(
        id="firm",
        name="Accountant Firm",
        price_label="R599 / month",
        price_zar_cents=59900,
        credits_granted=0,
        max_files_per_batch=50,
        max_upload_mb=128,
        max_pdf_pages=50,
        allow_cloud_vlm=True,
        allow_accounting_exports=True,
        allow_audit_trail=True,
        retention_hours=48.0,
        priority_queue=True,
    ),
}


def get_plan(plan_id: str) -> PlanEntitlements:
    return PLANS.get((plan_id or "free").lower(), PLANS["free"])


def check_upload_entitlements(
    plan: PlanEntitlements,
    file_count: int,
    total_bytes: int
) -> Tuple[bool, str]:
    if file_count > plan.max_files_per_batch:
        return (
            False,
            f"{plan.name} plan allows up to {plan.max_files_per_batch} files per batch. Upgrade to Pro for up to {PLANS['pro'].max_files_per_batch} files.",
        )
    max_bytes = plan.max_upload_mb * 1024 * 1024
    if total_bytes > max_bytes:
        return (
            False,
            f"{plan.name} plan allows up to {plan.max_upload_mb} MB per upload. Upgrade to Pro for {PLANS['pro'].max_upload_mb} MB.",
        )
    return True, "OK"
