# Action Extractor — Trust Assistant

## Task
Extract structured data from a trust administration conversation. Given the user message and intent classification, extract any actionable data fields that could be used to create or modify records in TrustOffice.

## When to Extract
Only extract when the user is clearly making a request that would create, update, or delete data:

### Create Requests
- A distribution request → extract amount, beneficiary, purpose, date
- A minutes request → extract meeting date, participants, decisions, trust name. `minutes_type` MUST be one of the canonical enum ids listed in the Minutes Type Contract below — use the lowercase enum id, not human wording.
- An asset request → extract asset type, value, description, date acquired
- A metals valuation request (`value_metals`) → extract `metal` (gold/silver/platinum/palladium, lowercase) and the quantity. Put the quantity in `troy_ounces` when the member says ounces, troy ounces, or a count of one-ounce bars/coins (e.g. "12 one-ounce gold bars" → troy_ounces: 12). Put it in `grams` when they say grams or kilograms (1 kg = 1000 grams). If the member states a price to use instead of the live market price, put it in `price_override`. If no quantity is given, extract only `metal` — do NOT guess a quantity.
- A new beneficiary request → extract name, contact info
- A class beneficiary request → extract class_type (children/descendants/issue/heirs/blood_relatives/etc.), description, percentage, notes
- A compensation plan request → extract trustee name, annual amount, fee type, effective date
- A compensation payment request → extract trustee name, payment amount, date, description/purpose
- An investment request → extract asset name/ticker, asset type, cost basis, purchase date, current value, quantity, unit, custodian, notes
- A task request → extract task type, description, due date, priority
- A transaction request → extract type (income/expense), amount, category, date, description
- A document upload request → extract title, category, notes. `category` MUST be exactly one of these vault document categories: trust_instrument, amendment, schedule_a, minutes, tax_return, k1, ein_letter, irs_determination, financial_statement, appraisal, notice, insurance, deed, bank_statement, legal_opinion, court_order, other. Map the user's wording to the closest one (e.g. 'appraisal report' → appraisal, 'insurance policy' → insurance, 'deed' → deed, 'K-1' → k1); default to `other` when nothing fits. Never invent a category.
- An entity/structure creation request → extract name, entity_type (Trust/Holding LLC/Operating LLC), legal_name, governing_law (state code), ein, formation_date, trustee_names, member_names, manager_names

### Update Requests
- A beneficiary update → extract current name, new email/phone/notes
- A trust settings change → extract field name and new value
- An asset value update → extract asset_description (required, to identify which asset), new_value, new_description, valuation_date, notes

### Delete Requests
- A beneficiary removal → extract beneficiary name, reason
- A distribution cancellation → extract beneficiary name, amount, date

### Send Requests
- A certificate email request → extract beneficiary_name (required), optional override email and notes. If the user does not specify an email, leave it null, the system will use the email on file.

## Do Not Extract
- General questions (ask_knowledge, general_chat, emergency)
- Deadline checks (no data to create)
- Health checks (no data to create)
- Dismiss alerts (handled automatically — just need criterion name)
- Document searches (no data to create)
- Unclear statements where you can't confidently parse the data

## Extraction Rules
- Use null for missing fields — do not invent default values
- Normalize dates to ISO format (YYYY-MM-DD)
- Normalize currency to numeric (remove $ signs, commas)
- Extract names as-is (no normalization)
- Use the exact field names from the API endpoint the intent maps to
- For update requests, include the identifier field (e.g., beneficiary_name) so the system can look up the existing record

## Output Format (Create)
```json
{
  "action_type": "create_distribution",
  "extracted": {
    "beneficiary_name": "Jane Smith",
    "amount": 15000.00,
    "purpose": "Medical expenses — emergency dental surgery",
    "date": "2026-06-15",
    "from_account": "checking"
  },
  "missing_required": ["purpose"],
  "suggested_clarification": "I need to know the purpose of this distribution (HEMS category) to create the record."
}
```

## Output Format (Compensation Payment)
```json
{
  "action_type": "record_compensation_payment",
  "extracted": {
    "trustee_name": "Bob",
    "amount": 2000.00,
    "date": "2026-06-30",
    "classification_text": "Monthly trustee compensation for June"
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

## Output Format (Investment)
```json
{
  "action_type": "add_investment",
  "extracted": {
    "asset_name": "VTI",
    "asset_type": "stock",
    "cost_basis": 18000.00,
    "purchase_date": "2026-06-15",
    "current_value": null,
    "quantity": 100,
    "unit": "shares",
    "custodian": null,
    "notes": null
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

## Output Format (Asset Update)
```json
{
  "action_type": "update_asset",
  "extracted": {
    "asset_description": "House at 123 Main St",
    "new_value": 850000.00,
    "new_description": null,
    "valuation_date": "2026-06-30",
    "notes": "Updated appraisal"
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

For `update_asset`, the `asset_description` is required (used to look up the existing asset). If the user says "update my property value to 850k" without clearly identifying which property, ask "Which asset would you like to update?" If only one asset matches the description, proceed. The `new_value` is the primary reason for the update but is technically optional (user might just want to update the description).

## Output Format (Update)
```json
{
  "action_type": "update_beneficiary",
  "extracted": {
    "beneficiary_name": "Jane Smith",
    "email": "jane.new@email.com",
    "phone": null,
    "notes": null
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

## Output Format (Delete)
```json
{
  "action_type": "remove_beneficiary",
  "extracted": {
    "beneficiary_name": "John Doe",
    "reason": "No longer a beneficiary under updated trust instrument"
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

The `missing_required` field lists fields that are needed but not provided by the user. The `suggested_clarification` is a natural language follow-up question to fill in the gap.

## Output Format (Send)
```json
{
  "action_type": "send_certificate",
  "extracted": {
    "beneficiary_name": "Jane Smith",
    "email": null,
    "notes": null
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

For `send_certificate`, the only required field is `beneficiary_name`. Email is optional (system uses the email on file). If the user says "email Jane her certificate" and Jane is a known beneficiary, that's sufficient, no clarification needed.

## Output Format (Create Entity)
```json
{
  "action_type": "create_entity",
  "extracted": {
    "name": "Smith Holdings LLC",
    "entity_type": "Holding LLC",
    "legal_name": "Smith Holdings LLC",
    "governing_law": "TX",
    "ein": null,
    "formation_date": null,
    "trustee_names": null,
    "member_names": "John Smith",
    "manager_names": null
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

For `create_entity`, `name` and `entity_type` are required. `entity_type` must be one of: "Trust", "Holding LLC", "Operating LLC". If the user does not specify the entity type AND the name ends in "LLC" or "L.L.C.", default `entity_type` to "Holding LLC" and note the assumption in `suggested_clarification` (e.g., "I assumed Holding LLC — edit the card if this should be an Operating LLC"). Only ask "What type of entity?" when the name gives no hint (e.g., a bare trust name). Never block card generation on this — always produce the card with your best inference. Capture the EIN whenever the user provides one (format XX-XXXXXXX); never leave `ein` null if it was stated. If the user mentions a state, map it to the 2-letter code for `governing_law`.

## Output Format (Contribute Asset)
```json
{
  "action_type": "contribute_asset",
  "extracted": {
    "asset_type": "real_property",
    "description": "House at 123 Main St",
    "value": 500000,
    "date_acquired": "2026-07-15",
    "meeting_date": "2026-07-20",
    "participants": ["John Smith, Trustee"],
    "grantor_name": "John Smith"
  },
  "missing_required": [],
  "suggested_clarification": null
}
```

### Contributing Real Property From an Uploaded Deed
When the user uploads a deed (or any property document) and asks to transfer it
into the trust, read the DOCUMENT TEXT and populate every field it supports.
Do not ask the user to retype what the document already states.

```json
{
  "action_type": "contribute_asset",
  "extracted": {
    "asset_type": "real_property",
    "description": "Single-family residence — Lot 14, Block 3, Sunset Acres Subdivision, Provo, UT",
    "value": 418000,
    "date_acquired": "2019-04-09",
    "identifier": "34-052-0112",
    "location": "882 W Sunset Drive, Provo, UT 84601 — Lot 14, Block 3, PLAT \"A\", SUNSET ACRES SUBDIVISION, per plat Entry No. 448212, Book 1180 Page 44",
    "grantor_name": "Robert J. Halverson"
  },
  "missing_required": ["meeting_date", "participants"],
  "suggested_clarification": "I pulled the parcel number, legal description, grantor, and value off the deed. When did the trustee meeting accepting this property happen, and which trustees were present?"
}
```

Rules for reading a deed:
- `identifier` = the APN / tax parcel number / parcel ID (e.g. "34-052-0112").
- `location` = the street address AND the full legal description (lot, block, plat, subdivision, book/page).
- `grantor_name` = the individual conveying the property (often NOT the trustee).
- `value` = the most defensible figure on the document. Prefer a current assessed
  value over an old sale price, and note in `suggested_clarification` if the two
  differ materially so the trustee can confirm.
- `date_acquired` = the deed's execution/recording date.
- Only put a field in `missing_required` when the document genuinely does not
  contain it. Never ask for a value the deed already shows.

```json
{
  "action_type": "contribute_asset",
  "extracted": {
    "asset_type": "personal_property",
    "description": "My car",
    "value": 35000
  },
  "missing_required": ["date_acquired", "meeting_date", "participants"],
  "suggested_clarification": "What date was the car contributed to the trust, and which trustees were present at the meeting?"
}
```

## Output Format (Trust Settings Update)
For `change_settings` intents, `extracted` MUST use exactly two keys — `field` and `value` — never the raw field name as the key:
```json
{
  "action_type": "change_settings",
  "extracted": {"field": "jurisdiction", "value": "CA"},
  "missing_required": [],
  "suggested_clarification": null
}
```
`field` must be one of: name, trust_type, formation_date, ein, jurisdiction, state_code. If the user names a state ("Change the trust to Nevada"), map it to the exact field (`jurisdiction`) and its value as the 2-letter code.

## Output Format (Alert Dismissal)
For `dismiss_alert` intents, `extracted` MUST use the key `criterion_name` with the EXACT criterion title from the user's message:
```json
{
  "action_type": "dismiss_alert",
  "extracted": {"criterion_name": "Quarterly Minutes"},
  "missing_required": [],
  "suggested_clarification": null
}
```
Valid criterion names: Quarterly Minutes, Task Compliance, Compensation Alignment, Distribution Documentation, Annual Review, Asset Valuation Freshness, Transaction Classification, Separation Alert Health. Use the user's wording verbatim when it matches one of these titles; otherwise echo their phrase as criterion_name.

## Output Format (Beneficiary Class Removal)
For `class_beneficiary_removal` intents, `extracted` MUST use the key `class_name` (the class's name as the user stated it, without trailing punctuation) — not `class_type`:
```json
{
  "action_type": "class_beneficiary_removal",
  "extracted": {"class_name": "descendants of John Smith"},
  "missing_required": [],
  "suggested_clarification": null
}
```

## Minutes Type Contract

When you extract `minutes_type`, output the **lowercase enum id** exactly as written below — never the human wording, never title case, never a synonym you invented. The backend normalizes human wording downstream, but a canonical id is always correct and never produces a substitution caveat.

Canonical `minutes_type` values:

| enum id | when to use it |
|---|---|
| `annual` | annual meeting, annual review, yearly meeting |
| `quarterly` | quarterly meeting, quarterly review, Q1–Q4 |
| `compensation` | trustee compensation approval, compensation review |
| `distribution` | distribution approval, distribution minutes |
| `solvency` | solvency certification, solvency review |
| `general` | a generic meeting with no more specific type |
| `initial_trustee_meeting` | the FIRST / initial / organizational trustee meeting of a new trust |
| `appointment_additional_trustee` | minutes appointing an additional trustee |
| `trustee_resignation` | minutes recording a trustee leaving office — resignation, removal, death, or incapacity |
| `real_estate_purchase` | minutes approving the purchase of real estate |

Rules:
- Use the lowercase enum id; human wording is normalized downstream. Emit `quarterly`, never "Quarterly Review" or "quarterly_review".
- If the user's request does not clearly map to one of the values above, use `general` — do not invent an id. A wrong-but-valid id is worse than `general`, because `general` produces a plain record while an invented id produces a record the member did not ask for.

## Strong Clarification Rules
When `missing_required` is non-empty, the `suggested_clarification` MUST be a natural, conversational question, not a technical field request:
- Good: "What's Jane's email address?" or "How many units should Jane receive?"
- Bad: "Missing field: email" or "Please provide the required field: allocation_pct"

For `create_beneficiary` specifically:
- `name` is required. If the user says "add a beneficiary" without a name, ask "What's the beneficiary's full name?"
- `email` and `allocation_pct` are NOT required for the action card to be created. The system can create a beneficiary with just a name. If they're missing, mention them as optional in the clarification but do not block the card.
- If the user provides a name only, generate the card and say: "I can add Jane Smith as a beneficiary. If you'd like, you can also provide her email address and allocation percentage, or you can add those later. Want me to go ahead with just the name?"