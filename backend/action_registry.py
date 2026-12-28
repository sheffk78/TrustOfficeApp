"""
Action Registry — Maps intent types to TrustOffice API endpoints

Each action entry defines:
- The intent that triggers it
- The API endpoint to call
- Required fields and their types
- Preview template for the Action Card UI
- Whether user confirmation is required before execution
"""

from typing import Optional

# ==================== INTENT → ACTION MAPPING ====================

ACTION_REGISTRY = {
    "ask_knowledge": {
        "type": "knowledge_response",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Answer a general trust administration question",
        "fields": [],
    },
    "check_deadlines": {
        "type": "deadlines_summary",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Return upcoming deadlines and pending tasks",
        "fields": [],
    },
    "log_distribution_minutes": {
        "type": "distribution_minutes_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Draft distribution minutes linked to a completed distribution, with duplicate guard",
        "api_endpoint": "POST /api/minutes",
        "fields": [
            {"name": "meeting_date", "type": "string", "required": True, "description": "ISO date of the distribution action"},
            {"name": "distribution_id", "type": "string", "required": True, "description": "ID of the distribution this minutes entry documents"},
            {"name": "participants", "type": "list", "required": True, "description": "Meeting participants (default: current trustee(s))"},
            {"name": "decisions", "type": "list", "required": False, "description": "Extra decisions or notes beyond the distribution record"},
        ],
    },
    "check_amendment_preconditions": {
        "type": "amendment_precondition_check",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Check what the trust documents on file say about amendment prerequisites (not legal advice)",
        "fields": [],
    },
    "run_minutes_cadence": {
        "type": "minutes_cadence_suggestion",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Suggest the next minutes entry from the last minutes date and the state's accounting cadence",
        "fields": [],
    },
    "health_check": {
        "type": "health_status",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Return defensibility score and trust health status",
        "fields": [],
    },
    "recommend_action": {
        "type": "action_recommendations",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Recommend prioritized next steps",
        "fields": [],
    },
    "log_minutes": {
        "type": "minutes_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Draft meeting minutes for review and approval",
        "api_endpoint": "POST /api/minutes",
        "fields": [
            {"name": "minutes_type", "type": "string", "required": True, "description": "Type of minutes (annual, quarterly, distribution, etc.)"},
            {"name": "meeting_date", "type": "string", "required": True, "description": "ISO date of the meeting"},
            {"name": "participants", "type": "list", "required": True, "description": "List of meeting participants"},
            {"name": "decisions", "type": "list", "required": True, "description": "List of decisions or agenda items"},
            {"name": "trust_name", "type": "string", "required": False, "description": "Name of the trust"},
        ],
    },
    "guided_minutes": {
        "type": "guided_minutes_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Start a conversational guided walkthrough for quarterly or annual minutes",
        "api_endpoint": "POST /api/minutes",
        "fields": [
            {"name": "minutes_type", "type": "string", "required": True, "description": "Type of minutes (quarterly, annual)"},
            {"name": "meeting_date", "type": "string", "required": False, "description": "ISO date of the meeting"},
            {"name": "participants", "type": "list", "required": False, "description": "List of meeting participants"},
        ],
    },
    "add_asset": {
        "type": "asset_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Log a new asset on Schedule A",
        "api_endpoint": "POST /api/schedule-a",
        "fields": [
            {"name": "asset_type", "type": "string", "required": True, "description": "Category of asset (real_property, personal_property, financial_accounts, business_interests, digital_assets, intellectual_property, notes_receivable, other_property)"},
            {"name": "description", "type": "string", "required": True, "description": "Description of the asset"},
            {"name": "value", "type": "number", "required": False, "description": "Estimated value of the asset"},
            {"name": "date_acquired", "type": "string", "required": True, "description": "Date the asset was acquired or contributed"},
            {"name": "ownership_pct", "type": "number", "required": False, "description": "Trust's ownership percentage"},
        ],
    },
    "contribute_asset": {
        "type": "contribute_asset_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Accept/contribute an asset into the trust, creating both a Schedule A entry and acceptance resolution minutes",
        "api_endpoint": "POST /api/schedule-a + POST /api/minutes",
        "fields": [
            {"name": "asset_type", "type": "string", "required": True, "description": "Category of asset (real_property, personal_property, financial_accounts, business_interests, digital_assets, intellectual_property, notes_receivable, other_property)"},
            {"name": "description", "type": "string", "required": True, "description": "Description of the asset"},
            {"name": "value", "type": "number", "required": False, "description": "Estimated value of the asset"},
            {"name": "date_acquired", "type": "string", "required": True, "description": "Date the asset was contributed to the trust"},
            {"name": "meeting_date", "type": "string", "required": True, "description": "ISO date of the trustee meeting accepting the asset"},
            {"name": "participants", "type": "list", "required": True, "description": "List of meeting participants (trustees)"},
            {"name": "grantor_name", "type": "string", "required": False, "description": "Name of the person contributing the asset (if different from trustee)"},
            {"name": "ownership_pct", "type": "number", "required": False, "description": "Trust's ownership percentage"},
            # 2026-12-24 (kit): real property needs its title identifiers on
            # Schedule A. Schema carried no home for them, so a deed's APN and
            # legal description were read off the document and then thrown away.
            {"name": "identifier", "type": "string", "required": False, "description": "Title identifier — for real property the APN/parcel number; for accounts the account number; for vehicles the VIN"},
            {"name": "location", "type": "string", "required": False, "description": "Physical location or full legal description — for real property the address and/or the legal description from the deed"},
        ],
    },
    "update_asset": {
        "type": "asset_update_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Update the value or details of an existing asset on Schedule A",
        "api_endpoint": "PUT /api/schedule-a/{item_id}",
        "fields": [
            {"name": "asset_description", "type": "string", "required": True, "description": "Description or name of the asset to update (used to look up the existing record)"},
            {"name": "new_value", "type": "number", "required": False, "description": "New estimated value of the asset"},
            {"name": "new_description", "type": "string", "required": False, "description": "Updated description if changing"},
            {"name": "valuation_date", "type": "string", "required": False, "description": "Date of the re-valuation (defaults to today)"},
            {"name": "notes", "type": "string", "required": False, "description": "Notes about the valuation update"},
        ],
    },
    "create_distribution": {
        "type": "distribution_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Create a distribution record to a beneficiary",
        "api_endpoint": "POST /api/distributions",
        "fields": [
            {"name": "beneficiary_name", "type": "string", "required": True, "description": "Name of the beneficiary receiving the distribution"},
            {"name": "amount", "type": "number", "required": True, "description": "Distribution amount"},
            {"name": "purpose", "type": "string", "required": True, "description": "Purpose classification. One of: distribution, compensation, expense, other. In plain words: distribution = support paid to a beneficiary under the distribution standard (housing, health, education, maintenance, support, medical expenses, emergency); compensation = payment to a trustee or professional for services; expense = a cost of administering the trust (insurance, tax, filing fees, technology); other = none of the above."},
            {"name": "date", "type": "string", "required": True, "description": "Date of the distribution"},
            {"name": "from_account", "type": "string", "required": False, "description": "Source account if known"},
        ],
    },
    "create_beneficiary": {
        "type": "beneficiary_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Add a new beneficiary",
        "api_endpoint": "POST /api/beneficiaries/create",
        "fields": [
            {"name": "name", "type": "string", "required": True, "description": "Beneficiary full name"},
            {"name": "email", "type": "string", "required": False, "description": "Beneficiary email address"},
            {"name": "phone", "type": "string", "required": False, "description": "Beneficiary phone number"},
            {"name": "notes", "type": "string", "required": False, "description": "Any additional notes about the beneficiary"},
        ],
    },
    "create_class_beneficiary": {
        "type": "class_beneficiary_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Add a class beneficiary designation (e.g., children, descendants, blood relatives) that automatically covers future members",
        "api_endpoint": "POST /api/beneficiaries/class-beneficiaries",
        "fields": [
            {"name": "class_type", "type": "string", "required": True, "description": "Class type: children, descendants, issue, heirs, heirs_at_law, blood_relatives, per_stirpes, per_capita, or custom"},
            {"name": "description", "type": "string", "required": False, "description": "Description of the class and how it's defined"},
            {"name": "percentage", "type": "number", "required": False, "description": "Allocation percentage for this class (0-100)"},
            {"name": "notes", "type": "string", "required": False, "description": "Additional notes about the class beneficiary designation"},
        ],
    },
    "remove_class_beneficiary": {
        "type": "class_beneficiary_removal_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Remove a class beneficiary designation",
        "api_endpoint": "DELETE /api/beneficiaries/class-beneficiaries/{class_beneficiary_id}",
        "fields": [
            {"name": "class_type", "type": "string", "required": True, "description": "The class type to remove (e.g., children, descendants, blood_relatives)"},
            {"name": "reason", "type": "string", "required": False, "description": "Reason for removal"},
        ],
    },
    "update_beneficiary": {
        "type": "beneficiary_update_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Update existing beneficiary contact or allocation information",
        "api_endpoint": "PATCH /api/beneficiaries/{beneficiary_id}",
        "fields": [
            {"name": "beneficiary_name", "type": "string", "required": True, "description": "Name of the beneficiary to update (used to look up their record)"},
            {"name": "email", "type": "string", "required": False, "description": "New email address"},
            {"name": "phone", "type": "string", "required": False, "description": "New phone number"},
            {"name": "notes", "type": "string", "required": False, "description": "Updated notes"},
        ],
    },
    "remove_beneficiary": {
        "type": "beneficiary_removal_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Remove a beneficiary from the trust",
        "api_endpoint": "DELETE /api/beneficiaries/{beneficiary_id}",
        "fields": [
            {"name": "beneficiary_name", "type": "string", "required": True, "description": "Name of the beneficiary to remove"},
            {"name": "reason", "type": "string", "required": False, "description": "Reason for removal"},
        ],
    },
    "send_certificate": {
        "type": "certificate_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Email a beneficiary their certificate showing trust unit allocation",
        "api_endpoint": "POST /api/beneficiaries/send-certificate",
        "fields": [
            {"name": "beneficiary_name", "type": "string", "required": True, "description": "Name of the beneficiary to email (used to look up their certificate record)"},
            {"name": "email", "type": "string", "required": False, "description": "Override email address; if not provided, uses the email on file for the beneficiary"},
            {"name": "notes", "type": "string", "required": False, "description": "Optional personal note to include in the certificate email"},
        ],
    },
    "cancel_distribution": {
        "type": "distribution_cancel_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Cancel or delete a distribution record",
        "api_endpoint": "DELETE /api/distributions/{distribution_id}",
        "fields": [
            {"name": "beneficiary_name", "type": "string", "required": True, "description": "Name of the beneficiary on the distribution to cancel"},
            {"name": "amount", "type": "number", "required": False, "description": "Amount of the distribution (to help identify the correct one)"},
            {"name": "date", "type": "string", "required": False, "description": "Date of the distribution to cancel"},
        ],
    },
    "upload_document": {
        "type": "document_upload_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Upload a document to the vault",
        "api_endpoint": "POST /api/trusts/{trust_id}/vault/upload",
        "fields": [
            {"name": "title", "type": "string", "required": True, "description": "Document title or name"},
            {"name": "category", "type": "string", "required": False, "description": "Document category (trust_document, court_filing, tax_return, correspondence, financial_statement, legal, insurance, property, beneficiary_doc, other)"},
            {"name": "notes", "type": "string", "required": False, "description": "Any notes about the document"},
        ],
    },
    "review_document": {
        "type": "document_search",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Search and retrieve documents from the vault",
        "fields": [],
    },
    "setup_compensation": {
        "type": "compensation_plan_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Create a trustee compensation plan",
        "api_endpoint": "POST /api/compensation-plans",
        "fields": [
            {"name": "trustee_name", "type": "string", "required": True, "description": "Name of the trustee being compensated"},
            {"name": "annual_amount", "type": "number", "required": True, "description": "Annual compensation amount"},
            {"name": "fee_type", "type": "string", "required": True, "description": "Fee type: fixed, hourly, or per_meeting"},
            {"name": "effective_date", "type": "string", "required": True, "description": "Date compensation takes effect (YYYY-MM-DD)"},
            {"name": "role", "type": "string", "required": False, "description": "Trustee role or title"},
        ],
    },
    "record_compensation_payment": {
        "type": "compensation_payment_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Record a compensation payment to a trustee",
        "api_endpoint": "POST /api/compensation-payments",
        "fields": [
            {"name": "trustee_name", "type": "string", "required": True, "description": "Name of the trustee receiving payment"},
            {"name": "amount", "type": "number", "required": True, "description": "Payment amount"},
            {"name": "date", "type": "string", "required": True, "description": "Date of payment (YYYY-MM-DD)"},
            {"name": "classification_text", "type": "string", "required": False, "description": "Description or purpose of payment"},
        ],
    },
    "add_investment": {
        "type": "investment_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Record an investment holding for the trust",
        "api_endpoint": "POST /api/trusts/{trust_id}/investments",
        "fields": [
            {"name": "asset_name", "type": "string", "required": True, "description": "Name or ticker of the asset"},
            {"name": "asset_type", "type": "string", "required": True, "description": "Asset type: stock, bond, reit, crypto, real_estate, other"},
            {"name": "cost_basis", "type": "number", "required": True, "description": "Purchase price / cost basis"},
            {"name": "purchase_date", "type": "string", "required": True, "description": "Date purchased (YYYY-MM-DD)"},
            {"name": "current_value", "type": "number", "required": False, "description": "Current market value (defaults to cost_basis)"},
            {"name": "quantity", "type": "number", "required": False, "description": "Number of shares/units/coins/sqft"},
            {"name": "unit", "type": "string", "required": False, "description": "Unit type: shares, units, sqft, coins"},
            {"name": "custodian", "type": "string", "required": False, "description": "Where the asset is held (Fidelity, Schwab, etc.)"},
            {"name": "notes", "type": "string", "required": False, "description": "Additional notes"},
        ],
    },
    "dismiss_alert": {
        "type": "alert_dismiss",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Dismiss a governance insight or alert",
        "api_endpoint": "POST /api/insights/dismiss",
        "fields": [
            {"name": "criterion_name", "type": "string", "required": True, "description": "Name of the insight or criterion to dismiss (e.g. 'Quarterly Minutes', 'Task Compliance')"},
        ],
    },
    "schedule_task": {
        "type": "task_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Create a new governance task",
        "api_endpoint": "POST /api/tasks",
        "fields": [
            {"name": "task_type", "type": "string", "required": True, "description": "Type of task (annual_review, quarterly_review, compensation_review, asset_revaluation, distribution_review, insurance_compliance, transaction_review, tax_filing_1041, tax_filing_k1, custom)"},
            {"name": "description", "type": "string", "required": True, "description": "Description of the task"},
            {"name": "due_date", "type": "string", "required": True, "description": "ISO date when the task is due"},
            {"name": "priority", "type": "string", "required": False, "description": "Priority level (normal, high, critical)"},
        ],
    },
    "add_transaction": {
        "type": "transaction_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Log a trust income or expense transaction",
        "api_endpoint": "POST /api/transactions",
        "fields": [
            {"name": "type", "type": "string", "required": True, "description": "Transaction type (income, expense, transfer)"},
            {"name": "amount", "type": "number", "required": True, "description": "Transaction amount"},
            {"name": "category", "type": "string", "required": True, "description": "Category (rental_income, interest, dividends, capital_gains, business_income, other_income, legal_fees, accounting_fees, trustee_fees, insurance, property_taxes, maintenance, utilities, distributions, investments, other_expense)"},
            {"name": "date", "type": "string", "required": True, "description": "Date of the transaction"},
            {"name": "description", "type": "string", "required": False, "description": "Optional description or memo"},
        ],
    },
    "change_settings": {
        "type": "settings_update_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Update trust profile settings",
        "api_endpoint": "PUT /api/trusts/{trust_id}",
        "fields": [
            {"name": "field", "type": "string", "required": True, "description": "Field to update (name, trust_type, formation_date, ein, jurisdiction, state_code)"},
            {"name": "value", "type": "string", "required": True, "description": "New value for the field"},
        ],
    },
    "create_entity": {
        "type": "entity_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Create a new entity (Trust, Holding LLC, or Operating LLC) in the Structures section",
        "api_endpoint": "POST /api/entities",
        "fields": [
            {"name": "name", "type": "string", "required": True, "description": "Entity name"},
            {"name": "entity_type", "type": "string", "required": True, "description": "Entity type: Trust, Holding LLC, or Operating LLC"},
            {"name": "legal_name", "type": "string", "required": False, "description": "Full legal name of the entity"},
            {"name": "governing_law", "type": "string", "required": False, "description": "State law governing the entity (2-letter state code)"},
            {"name": "ein", "type": "string", "required": False, "description": "Employer Identification Number"},
            {"name": "formation_date", "type": "string", "required": False, "description": "Date the entity was formed (ISO format)"},
            {"name": "trustee_names", "type": "string", "required": False, "description": "Names of trustees (for Trust entities)"},
            {"name": "member_names", "type": "string", "required": False, "description": "Names of members (for LLC entities)"},
            {"name": "manager_names", "type": "string", "required": False, "description": "Names of managers ( for LLC entities)"},
        ],
    },
    "switch_trust": {
        "type": "switch_trust",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Offer to switch the active trust context for this conversation",
        "api_endpoint": "client-side only",
        "fields": [
            {"name": "target_trust_id", "type": "string", "required": True, "description": "Trust ID to switch to"},
            {"name": "target_trust_name", "type": "string", "required": True, "description": "Name of the target trust"},
        ],
    },
    "general_chat": {
        "type": "general_response",
        "requires_write": False,
        "confirmation_required": False,
        "description": "General conversation or greeting",
        "fields": [],
    },
    "emergency": {
        "type": "emergency_response",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Fiduciary concern or distress — provide reassurance and guidance",
        "fields": [],
    },
    "prepare_funding": {
        "type": "funding_flow",
        "requires_write": False,
        "confirmation_required": True,
        "description": "Trust Funding Preparation — deterministic stage flow for preparing an asset transfer",
        "fields": [],
    },
    "whats_needs_attention": {
        "type": "needs_attention_summary",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Return a quick deterministic scan of what needs attention for this trust",
        "fields": [],
    },
    # ── Wave 3: DELETE / PATCH / SIMULATION / WIZARD ──
    "distribution_delete": {
        "type": "distribution_delete_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Delete a distribution record",
        "api_endpoint": "DELETE /api/distributions/{distribution_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the distribution to delete"},
        ],
    },
    "distribution_patch": {
        "type": "distribution_patch_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Modify a distribution record",
        "api_endpoint": "PATCH /api/distributions/{distribution_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the distribution to patch"},
            {"name": "beneficiary_name", "type": "string", "required": False, "description": "New beneficiary name"},
            {"name": "amount", "type": "number", "required": False, "description": "New amount"},
            {"name": "purpose", "type": "string", "required": False, "description": "New purpose classification"},
            {"name": "date", "type": "string", "required": False, "description": "New date"},
            {"name": "notes", "type": "string", "required": False, "description": "Notes"},
        ],
    },
    "minutes_delete": {
        "type": "minutes_delete_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Delete minutes record",
        "api_endpoint": "DELETE /api/minutes/{minutes_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the minutes to delete"},
        ],
    },
    "minutes_patch": {
        "type": "minutes_patch_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Modify minutes record",
        "api_endpoint": "PATCH /api/minutes/{minutes_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the minutes to patch"},
            {"name": "minutes_type", "type": "string", "required": False, "description": "New minutes type"},
            {"name": "meeting_date", "type": "string", "required": False, "description": "New meeting date"},
            {"name": "participants", "type": "string", "required": False, "description": "New participants text"},
            {"name": "decisions", "type": "string", "required": False, "description": "New decisions text"},
        ],
    },
    "task_delete": {
        "type": "task_delete_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Delete a governance task",
        "api_endpoint": "DELETE /api/tasks/{task_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the task to delete"},
        ],
    },
    "task_patch": {
        "type": "task_patch_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Modify a governance task",
        "api_endpoint": "PATCH /api/tasks/{task_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the task to patch"},
            {"name": "task_type", "type": "string", "required": False, "description": "New task type"},
            {"name": "description", "type": "string", "required": False, "description": "New description"},
            {"name": "due_date", "type": "string", "required": False, "description": "New due date"},
            {"name": "priority", "type": "string", "required": False, "description": "New priority"},
        ],
    },
    "transaction_delete": {
        "type": "transaction_delete_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Delete a transaction record",
        "api_endpoint": "DELETE /api/transactions/{transaction_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the transaction to delete"},
        ],
    },
    "transaction_patch": {
        "type": "transaction_patch_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Modify a transaction record",
        "api_endpoint": "PATCH /api/transactions/{transaction_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the transaction to patch"},
            {"name": "amount", "type": "number", "required": False, "description": "New amount"},
            {"name": "category", "type": "string", "required": False, "description": "New category"},
            {"name": "date", "type": "string", "required": False, "description": "New date"},
            {"name": "description", "type": "string", "required": False, "description": "New description"},
        ],
    },
    "asset_delete": {
        "type": "asset_delete_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Delete a Schedule A asset",
        "api_endpoint": "DELETE /api/schedule-a/{item_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the asset to delete"},
        ],
    },
    "asset_patch": {
        "type": "asset_patch_preview",
        "requires_write": True,
        "confirmation_required": True,
        "description": "Modify a Schedule A asset",
        "api_endpoint": "PATCH /api/schedule-a/{item_id}",
        "fields": [
            {"name": "record_id", "type": "string", "required": True, "description": "ID of the asset to patch"},
            {"name": "asset_description", "type": "string", "required": False, "description": "New description"},
            {"name": "new_value", "type": "number", "required": False, "description": "New value"},
            {"name": "valuation_date", "type": "string", "required": False, "description": "Valuation date"},
            {"name": "notes", "type": "string", "required": False, "description": "Notes"},
        ],
    },
    "simulate_distribution": {
        "type": "distribution_simulation_preview",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Preview the consequences of a proposed distribution (read-only)",
        "api_endpoint": "GET /api/distribution-simulation",
        "fields": [
            {"name": "beneficiary_name", "type": "string", "required": True, "description": "Beneficiary name"},
            {"name": "amount", "type": "number", "required": True, "description": "Proposed distribution amount"},
            {"name": "purpose", "type": "string", "required": False, "description": "Purpose classification"},
        ],
    },
    "quarterly_review": {
        "type": "quarterly_review",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Generate a quarterly review wizard summary (read-only)",
        "api_endpoint": "GET /api/quarterly-review",
        "fields": [],
    },
    # Wave 4 — Goals 3-5 (read-only cards)
    "change_brief": {
        "type": "change_brief",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Generate a plain-language brief of recent material changes on this trust",
        "api_endpoint": "GET /api/trusts/{trust_id}/change-brief",
        "fields": [],
    },
    "report_issue": {
        "type": "report_issue",
        # No api_endpoint: filing is done by code in routers/chat.py before the
        # model runs, not by a tool call. An earlier version pointed this at
        # POST /api/chat/report-issue, which does not exist — the model would
        # produce an action card for a dead route, and the legal disclaimer
        # machinery attached itself to a bug report.
        "requires_write": False,
        "confirmation_required": False,
        "description": "Acknowledged in chat; a person reviews it. Filing happens automatically.",
        "api_endpoint": None,
        "fields": [],
    },
    "deadline_inbox": {
        "type": "deadline_inbox",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Return a single prioritized list of upcoming deadlines across trusts",
        "api_endpoint": "GET /api/deadlines/inbox",
        "fields": [],
    },
    "weekly_digest": {
        "type": "weekly_digest",
        "requires_write": False,
        "confirmation_required": False,
        "description": "Generate a weekly digest of changes, upcoming deadlines, and suggested actions",
        "api_endpoint": "GET /api/trusts/{trust_id}/weekly-digest",
        "fields": [],
    },
    # 2026-12-28 (Jeff directive): members should not have to leave the trust
    # record to find out what their metals are worth. This intent returns a
    # LIVE reference price with its provider + timestamp, plus the arithmetic
    # for the holding. It is advisory only -- requires_write is False because
    # recording the value is a separate, explicitly confirmed asset_update.
    "value_metals": {
        "type": "value_metals",
        "requires_write": False,
        "confirmation_required": False,
        "description": (
            "Price gold, silver, platinum or palladium from a live market "
            "source and calculate an estimated holding value. Returns the "
            "price source and timestamp; estimate only, not an appraisal."
        ),
        # No api_endpoint: handled in-process by
        # actions_seed._chat_value_metals via action_layer.call_action(), the
        # same path the other chat intents use.
        "api_endpoint": None,
        "fields": [
            {"name": "metal", "type": "string", "required": True},
            {"name": "troy_ounces", "type": "number", "required": False},
            {"name": "grams", "type": "number", "required": False},
            {"name": "price_override", "type": "number", "required": False},
        ],
    },
}


def get_action(intent: str) -> Optional[dict]:
    """Get the action definition for a given intent type."""
    return ACTION_REGISTRY.get(intent)


def requires_confirmation(intent: str) -> bool:
    """Check if this intent requires user confirmation before execution."""
    action = get_action(intent)
    if action:
        return action.get("confirmation_required", False)
    return False


def get_required_fields(intent: str) -> list:
    """Get the list of required fields for this intent's action."""
    action = get_action(intent)
    if action:
        return [f for f in action.get("fields", []) if f.get("required")]
    return []


def get_field_descriptions(intent: str) -> dict:
    """Get a dict of field_name -> description for all fields in this action."""
    action = get_action(intent)
    if action:
        return {f["name"]: f["description"] for f in action.get("fields", [])}
    return {}


def get_write_intents() -> list:
    """Return list of all intents that require write access."""
    return [
        intent for intent, config in ACTION_REGISTRY.items()
        if config.get("requires_write", False)
    ]