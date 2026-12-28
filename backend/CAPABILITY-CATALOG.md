# TrustOffice Capability Catalog

**GENERATED — do not edit.** Source: `action_registry.py`, `chat_service.ACTION_INTENTS`, `routers/template_registry.py`.

Regenerate: `cd backend && ./venv/bin/python scripts/gen_capability_catalog.py`

## Tier legend

- **chat** — the assistant can be routed to this and can act. It may offer to do it.
- **app only** — the product supports it, but no chat route exists. The assistant must name the page and never imply it will perform the action. This is the tier that keeps "TrustOffice supports this" distinct from "I can do this for you."
- **internal** — conversational plumbing, never advertised.

## Counts

- Registry actions: **52**
- Doable in chat: **35**
- App only (no chat route): **14**
- Prompt index size: **702 tokens** (budget 800)

## Capabilities

### `add_asset` — **chat** (write, approval)
Log a new asset on Schedule A
Endpoint: `POST /api/schedule-a`
Required: `asset_type`, `description`, `date_acquired`
Optional: `value`, `ownership_pct`

### `add_investment` — **chat** (write, approval)
Record an investment holding for the trust
Endpoint: `POST /api/trusts/{trust_id}/investments`
Required: `asset_name`, `asset_type`, `cost_basis`, `purchase_date`
Optional: `current_value`, `quantity`, `unit`, `custodian`, `notes`

### `add_transaction` — **chat** (write, approval)
Log a trust income or expense transaction
Endpoint: `POST /api/transactions`
Required: `type`, `amount`, `category`, `date`
Optional: `description`

### `ask_knowledge` — _internal_ (read)
Answer a general trust administration question

### `asset_delete` — app only (write, approval)
Delete a Schedule A asset
Endpoint: `DELETE /api/schedule-a/{item_id}`
Required: `record_id`

### `asset_patch` — app only (write, approval)
Modify a Schedule A asset
Endpoint: `PATCH /api/schedule-a/{item_id}`
Required: `record_id`
Optional: `asset_description`, `new_value`, `valuation_date`, `notes`

### `cancel_distribution` — **chat** (write, approval)
Cancel or delete a distribution record
Endpoint: `DELETE /api/distributions/{distribution_id}`
Required: `beneficiary_name`
Optional: `amount`, `date`

### `change_brief` — **chat** (read)
Generate a plain-language brief of recent material changes on this trust
Endpoint: `GET /api/trusts/{trust_id}/change-brief`

### `change_settings` — **chat** (write, approval)
Update trust profile settings
Endpoint: `PUT /api/trusts/{trust_id}`
Required: `field`, `value`

### `check_amendment_preconditions` — **chat** (read)
Check what the trust documents on file say about amendment prerequisites (not legal advice)

### `check_deadlines` — **chat** (read)
Return upcoming deadlines and pending tasks

### `contribute_asset` — **chat** (write, approval)
Accept/contribute an asset into the trust, creating both a Schedule A entry and acceptance resolution minutes
Endpoint: `POST /api/schedule-a + POST /api/minutes`
Required: `asset_type`, `description`, `date_acquired`, `meeting_date`, `participants`
Optional: `value`, `grantor_name`, `ownership_pct`, `identifier`, `location`

### `create_beneficiary` — **chat** (write, approval)
Add a new beneficiary
Endpoint: `POST /api/beneficiaries/create`
Required: `name`
Optional: `email`, `phone`, `notes`

### `create_class_beneficiary` — **chat** (write, approval)
Add a class beneficiary designation (e.g., children, descendants, blood relatives) that automatically covers future members
Endpoint: `POST /api/beneficiaries/class-beneficiaries`
Required: `class_type`
Optional: `description`, `percentage`, `notes`

### `create_distribution` — **chat** (write, approval)
Create a distribution record to a beneficiary
Endpoint: `POST /api/distributions`
Required: `beneficiary_name`, `amount`, `purpose`, `date`
Optional: `from_account`

### `create_entity` — **chat** (write, approval)
Create a new entity (Trust, Holding LLC, or Operating LLC) in the Structures section
Endpoint: `POST /api/entities`
Required: `name`, `entity_type`
Optional: `legal_name`, `governing_law`, `ein`, `formation_date`, `trustee_names`, `member_names`, `manager_names`

### `deadline_inbox` — **chat** (read)
Return a single prioritized list of upcoming deadlines across trusts
Endpoint: `GET /api/deadlines/inbox`

### `dismiss_alert` — **chat** (write, approval)
Dismiss a governance insight or alert
Endpoint: `POST /api/insights/dismiss`
Required: `criterion_name`

### `distribution_delete` — app only (write, approval)
Delete a distribution record
Endpoint: `DELETE /api/distributions/{distribution_id}`
Required: `record_id`

### `distribution_patch` — app only (write, approval)
Modify a distribution record
Endpoint: `PATCH /api/distributions/{distribution_id}`
Required: `record_id`
Optional: `beneficiary_name`, `amount`, `purpose`, `date`, `notes`

### `emergency` — _internal_ (read)
Fiduciary concern or distress — provide reassurance and guidance

### `general_chat` — _internal_ (read)
General conversation or greeting

### `guided_minutes` — **chat** (write, approval)
Start a conversational guided walkthrough for quarterly or annual minutes
Endpoint: `POST /api/minutes`
Required: `minutes_type`
Optional: `meeting_date`, `participants`

### `health_check` — **chat** (read)
Return defensibility score and trust health status

### `log_distribution_minutes` — **chat** (write, approval)
Draft distribution minutes linked to a completed distribution, with duplicate guard
Endpoint: `POST /api/minutes`
Required: `meeting_date`, `distribution_id`, `participants`
Optional: `decisions`

### `log_minutes` — **chat** (write, approval)
Draft meeting minutes for review and approval
Endpoint: `POST /api/minutes`
Required: `minutes_type`, `meeting_date`, `participants`, `decisions`
Optional: `trust_name`

### `minutes_delete` — app only (write, approval)
Delete minutes record
Endpoint: `DELETE /api/minutes/{minutes_id}`
Required: `record_id`

### `minutes_patch` — app only (write, approval)
Modify minutes record
Endpoint: `PATCH /api/minutes/{minutes_id}`
Required: `record_id`
Optional: `minutes_type`, `meeting_date`, `participants`, `decisions`

### `prepare_funding` — **chat** (read, approval)
Trust Funding Preparation — deterministic stage flow for preparing an asset transfer

### `quarterly_review` — app only (read)
Generate a quarterly review wizard summary (read-only)
Endpoint: `GET /api/quarterly-review`

### `recommend_action` — **chat** (read)
Recommend prioritized next steps

### `record_compensation_payment` — **chat** (write, approval)
Record a compensation payment to a trustee
Endpoint: `POST /api/compensation-payments`
Required: `trustee_name`, `amount`, `date`
Optional: `classification_text`

### `remove_beneficiary` — **chat** (write, approval)
Remove a beneficiary from the trust
Endpoint: `DELETE /api/beneficiaries/{beneficiary_id}`
Required: `beneficiary_name`
Optional: `reason`

### `remove_class_beneficiary` — **chat** (write, approval)
Remove a class beneficiary designation
Endpoint: `DELETE /api/beneficiaries/class-beneficiaries/{class_beneficiary_id}`
Required: `class_type`
Optional: `reason`

### `report_issue` — **chat** (read)
Acknowledged in chat; a person reviews it. Filing happens automatically.

### `review_document` — **chat** (read)
Search and retrieve documents from the vault

### `run_minutes_cadence` — **chat** (read)
Suggest the next minutes entry from the last minutes date and the state's accounting cadence

### `schedule_task` — **chat** (write, approval)
Create a new governance task
Endpoint: `POST /api/tasks`
Required: `task_type`, `description`, `due_date`
Optional: `priority`

### `send_certificate` — **chat** (write, approval)
Email a beneficiary their certificate showing trust unit allocation
Endpoint: `POST /api/beneficiaries/send-certificate`
Required: `beneficiary_name`
Optional: `email`, `notes`

### `setup_compensation` — **chat** (write, approval)
Create a trustee compensation plan
Endpoint: `POST /api/compensation-plans`
Required: `trustee_name`, `annual_amount`, `fee_type`, `effective_date`
Optional: `role`

### `simulate_distribution` — app only (read)
Preview the consequences of a proposed distribution (read-only)
Endpoint: `GET /api/distribution-simulation`
Required: `beneficiary_name`, `amount`
Optional: `purpose`

### `switch_trust` — app only (read)
Offer to switch the active trust context for this conversation
Endpoint: `client-side only`
Required: `target_trust_id`, `target_trust_name`

### `task_delete` — app only (write, approval)
Delete a governance task
Endpoint: `DELETE /api/tasks/{task_id}`
Required: `record_id`

### `task_patch` — app only (write, approval)
Modify a governance task
Endpoint: `PATCH /api/tasks/{task_id}`
Required: `record_id`
Optional: `task_type`, `description`, `due_date`, `priority`

### `transaction_delete` — app only (write, approval)
Delete a transaction record
Endpoint: `DELETE /api/transactions/{transaction_id}`
Required: `record_id`

### `transaction_patch` — app only (write, approval)
Modify a transaction record
Endpoint: `PATCH /api/transactions/{transaction_id}`
Required: `record_id`
Optional: `amount`, `category`, `date`, `description`

### `update_asset` — **chat** (write, approval)
Update the value or details of an existing asset on Schedule A
Endpoint: `PUT /api/schedule-a/{item_id}`
Required: `asset_description`
Optional: `new_value`, `new_description`, `valuation_date`, `notes`

### `update_beneficiary` — **chat** (write, approval)
Update existing beneficiary contact or allocation information
Endpoint: `PATCH /api/beneficiaries/{beneficiary_id}`
Required: `beneficiary_name`
Optional: `email`, `phone`, `notes`

### `upload_document` — **chat** (write, approval)
Upload a document to the vault
Endpoint: `POST /api/trusts/{trust_id}/vault/upload`
Required: `title`
Optional: `category`, `notes`

### `value_metals` — **chat** (read)
Price gold, silver, platinum or palladium from a live market source and calculate an estimated holding value. Returns the price source and timestamp; estimate only, not an appraisal.
Required: `metal`
Optional: `troy_ounces`, `grams`, `price_override`

### `weekly_digest` — **chat** (read)
Generate a weekly digest of changes, upcoming deadlines, and suggested actions
Endpoint: `GET /api/trusts/{trust_id}/weekly-digest`

### `whats_needs_attention` — app only (read)
Return a quick deterministic scan of what needs attention for this trust
