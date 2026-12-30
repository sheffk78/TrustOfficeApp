# Tasks router - handles governance task management
from fastapi import APIRouter, HTTPException, Depends, Request
from datetime import datetime, timezone, timedelta
from typing import List, Optional
import uuid

from database import db
from dependencies import get_current_user, require_write_access, get_task_status, auto_update_onboarding
from models import GovernanceTaskCreate, GovernanceTaskResponse, GovernanceTaskUpdate

router = APIRouter(tags=["tasks"])


# Checklist templates for each task type
CHECKLIST_TEMPLATES = {
    "annual_review": [
        {"text": "Review trust terms and provisions", "completed": False},
        {"text": "Verify beneficiary information is current", "completed": False},
        {"text": "Review investment performance", "completed": False},
        {"text": "Confirm compliance with state law", "completed": False},
        {"text": "Document meeting minutes", "completed": False},
    ],
    "quarterly_review": [
        {"text": "Review trust account statements", "completed": False},
        {"text": "Verify distributions are documented", "completed": False},
        {"text": "Check insurance coverage", "completed": False},
        {"text": "Review pending transactions", "completed": False},
    ],
    "compensation_review": [
        {"text": "Review current compensation plan", "completed": False},
        {"text": "Compare YTD payments against approved amount", "completed": False},
        {"text": "Document compensation decisions in minutes", "completed": False},
    ],
    "distribution_review": [
        {"text": "Verify trust solvency before distribution", "completed": False},
        {"text": "Confirm distribution authority per trust terms", "completed": False},
        {"text": "Document distribution in minutes", "completed": False},
        {"text": "Send beneficiary notification", "completed": False},
    ],
    "insurance_compliance": [
        {"text": "Verify current insurance policies", "completed": False},
        {"text": "Review coverage adequacy", "completed": False},
        {"text": "Update trust records with policy details", "completed": False},
    ],
    "transaction_review": [
        {"text": "Review all transactions for the period", "completed": False},
        {"text": "Classify any untagged transactions", "completed": False},
        {"text": "Review separation alerts", "completed": False},
        {"text": "Document review findings in minutes", "completed": False},
    ],
    "asset_revaluation": [
        {"text": "Review current valuations for all Schedule A assets", "completed": False},
        {"text": "Update market values for publicly traded assets", "completed": False},
        {"text": "Obtain appraisals for non-liquid assets if stale", "completed": False},
        {"text": "Document valuation methodology and date", "completed": False},
    ],
    "tax_filing_1041": [
        {"text": "Gather all income and deduction records", "completed": False},
        {"text": "Review estimated tax payments made", "completed": False},
        {"text": "Engage tax preparer/accountant", "completed": False},
        {"text": "Review draft Form 1041", "completed": False},
        {"text": "Sign and file Form 1041", "completed": False},
    ],
    "tax_filing_k1": [
        {"text": "Confirm all beneficiary allocations", "completed": False},
        {"text": "Prepare Schedule K-1 for each beneficiary", "completed": False},
        {"text": "Review K-1 drafts with tax preparer", "completed": False},
        {"text": "Distribute K-1s to beneficiaries", "completed": False},
    ],
}


# ==================== GOVERNANCE TASK ENDPOINTS ====================

@router.post("/tasks", response_model=GovernanceTaskResponse)
async def create_task(task: GovernanceTaskCreate, user: dict = Depends(require_write_access)):
    """Create a new governance task"""
    trust = await db.trusts.find_one({"trust_id": task.trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")
    
    task_id = f"task_{uuid.uuid4().hex[:12]}"
    
    # Determine checklist items
    checklist_items = []
    if task.checklist_items:
        checklist_items = [{"text": item.text, "completed": item.completed} for item in task.checklist_items]
    elif task.task_type.value in CHECKLIST_TEMPLATES:
        checklist_items = [item.copy() for item in CHECKLIST_TEMPLATES[task.task_type.value]]
    
    task_doc = {
        "task_id": task_id,
        "trust_id": task.trust_id,
        "user_id": user["user_id"],
        "task_type": task.task_type.value,
        "due_date": task.due_date,
        "completed_at": None,
        "description": task.description,
        "checklist_items": checklist_items,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.governance_tasks.insert_one(task_doc)
    await auto_update_onboarding(user["user_id"], task.trust_id)
    
    status = get_task_status(task.due_date, None)
    return GovernanceTaskResponse(**task_doc, status=status)


@router.get("/tasks", response_model=List[GovernanceTaskResponse])
async def get_tasks(trust_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Get all tasks, optionally filtered by trust.

    When trust_id is omitted this returns every task the caller owns across
    their trusts — explicitly scoped to their own trust set, not merely keyed
    on user_id (which would also match rows whose trust_id is missing or
    stale). It never narrows to one implicit "current" trust.
    """
    if trust_id:
        query = {"user_id": user["user_id"], "trust_id": trust_id}
    else:
        user_trust_ids = await db.trusts.distinct("trust_id", {"user_id": user["user_id"]})
        query = {"user_id": user["user_id"], "trust_id": {"$in": user_trust_ids}}
    
    tasks = await db.governance_tasks.find(query, {"_id": 0}).sort("due_date", 1).to_list(1000)
    
    result = []
    for t in tasks:
        status = get_task_status(t["due_date"], t.get("completed_at"))
        t_copy = {k: v for k, v in t.items() if k != "status"}
        # Ensure checklist_items defaults to empty list
        if "checklist_items" not in t_copy:
            t_copy["checklist_items"] = []
        result.append(GovernanceTaskResponse(**t_copy, status=status))
    
    return result


@router.patch("/tasks/{task_id}/complete")
async def complete_task(task_id: str, user: dict = Depends(require_write_access)):
    """Mark a task as complete and auto-create the next recurring cycle if applicable"""
    task = await db.governance_tasks.find_one(
        {"task_id": task_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found. It may have been deleted. Please refresh the task list and try again.")
    
    completed_at = datetime.now(timezone.utc).isoformat()
    await db.governance_tasks.update_one(
        {"task_id": task_id},
        {"$set": {"completed_at": completed_at}}
    )
    
    # Auto-create next cycle for recurring task types
    RECURRING_TASK_TYPES = {
        "annual_review": 365,
        "quarterly_review": 90,
        "compensation_review": 180,
        "asset_revaluation": 365,
    }
    
    task_type = task.get("task_type")
    if task_type in RECURRING_TASK_TYPES:
        # Check if a future task of the same type already exists (avoid duplicates)
        cycle_days = RECURRING_TASK_TYPES[task_type]
        original_due = task.get("due_date")
        if original_due:
            try:
                from datetime import datetime as dt
                orig_due_dt = dt.fromisoformat(original_due.replace("Z", "+00:00"))
                next_due = (orig_due_dt + timedelta(days=cycle_days)).isoformat()
            except (ValueError, TypeError):
                next_due = (datetime.now(timezone.utc) + timedelta(days=cycle_days)).isoformat()
        else:
            next_due = (datetime.now(timezone.utc) + timedelta(days=cycle_days)).isoformat()
        
        existing_future = await db.governance_tasks.count_documents({
            "trust_id": task["trust_id"],
            "user_id": user["user_id"],
            "task_type": task_type,
            "completed_at": None,
            "due_date": {"$gte": next_due}
        })
        
        if existing_future == 0:
            new_task_id = f"task_{uuid.uuid4().hex[:12]}"
            checklist_template = CHECKLIST_TEMPLATES.get(task_type, [])
            new_task = {
                "task_id": new_task_id,
                "trust_id": task["trust_id"],
                "user_id": user["user_id"],
                "task_type": task_type,
                "due_date": next_due,
                "completed_at": None,
                "description": task.get("description", ""),
                "checklist_items": [item.copy() for item in checklist_template],
                "created_at": datetime.now(timezone.utc).isoformat()
            }
            await db.governance_tasks.insert_one(new_task)
    
    return {"message": "Task completed", "completed_at": completed_at}


@router.patch("/tasks/{task_id}/uncomplete")
async def uncomplete_task(task_id: str, user: dict = Depends(require_write_access)):
    """Mark a task as incomplete"""
    result = await db.governance_tasks.update_one(
        {"task_id": task_id, "user_id": user["user_id"]},
        {"$set": {"completed_at": None}}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Task not found. It may have been deleted. Please refresh the task list and try again.")
    
    return {"message": "Task marked incomplete"}


@router.patch("/tasks/{task_id}", response_model=GovernanceTaskResponse)
async def update_task(
    task_id: str,
    update: GovernanceTaskUpdate,
    user: dict = Depends(require_write_access),
):
    """
    Update a governance task.

    Wave 3 P0 — routes chat _exec_task_patch through the service layer
    so org-grant checks and router-level rules are respected.
    """
    task = await db.governance_tasks.find_one(
        {"task_id": task_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found. It may have been deleted. Please refresh the task list and try again.")

    update_data = update.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="No fields provided to update.")

    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.governance_tasks.update_one(
        {"task_id": task_id},
        {"$set": update_data},
    )

    updated = await db.governance_tasks.find_one(
        {"task_id": task_id},
        {"_id": 0}
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Task not found after update.")
    status = get_task_status(updated["due_date"], updated.get("completed_at"))
    return GovernanceTaskResponse(**updated, status=status)


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: str,
    request: Request = None,
    user: dict = Depends(require_write_access),
):
    """
    Delete a task.

    2026-10-23 council P0 — DELETE PROVENANCE: an audit_logs row is written
    BEFORE the delete commits (actor, impersonation attribution, record
    type/id, timestamp, snapshot summary). HARD delete — the audit row is
    the compensating control.
    """
    from exec_hardening import audit_member_deletion

    task = await db.governance_tasks.find_one(
        {"task_id": task_id, "user_id": user["user_id"]}, {"_id": 0}
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found. It may have been already deleted. Please refresh the task list and try again.")

    await audit_member_deletion(
        db,
        actor_user_id=user["user_id"],
        record_type="governance_tasks",
        record_id=task_id,
        record=task,
        trust_id=task.get("trust_id", ""),
        request=request,
        action="governance_task_deleted",
    )

    result = await db.governance_tasks.delete_one({"task_id": task_id, "user_id": user["user_id"]})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Task not found. It may have been already deleted. Please refresh the task list and try again.")

    return {"message": "Task deleted"}


@router.patch("/tasks/{task_id}/checklist/{item_index}")
async def update_checklist_item(
    task_id: str,
    item_index: int,
    update: dict,
    user: dict = Depends(require_write_access)
):
    """Update a specific checklist item's completed status"""
    task = await db.governance_tasks.find_one(
        {"task_id": task_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found. It may have been deleted. Please refresh the task list and try again.")
    
    checklist_items = task.get("checklist_items", [])
    if item_index < 0 or item_index >= len(checklist_items):
        raise HTTPException(status_code=404, detail=f"Checklist item index {item_index} is out of range. The task has {len(checklist_items)} items (0–{len(checklist_items) - 1}).")
    
    completed = update.get("completed")
    if completed is None:
        raise HTTPException(status_code=400, detail="The 'completed' field is required. Send {\"completed\": true} or {\"completed\": false}.")
    
    checklist_items[item_index]["completed"] = completed
    
    await db.governance_tasks.update_one(
        {"task_id": task_id},
        {"$set": {"checklist_items": checklist_items}}
    )
    
    # If all checklist items are completed, optionally mark the task as complete
    all_completed = all(item.get("completed", False) for item in checklist_items)
    
    return {
        "message": "Checklist item updated",
        "item_index": item_index,
        "completed": completed,
        "all_completed": all_completed,
        "checklist_items": checklist_items
    }
