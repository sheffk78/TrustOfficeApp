import React, { useState, useContext } from 'react';
import { Link } from 'react-router-dom';
import { AuthContext } from '@/context/AuthContext';
import { Check, Pencil, X, AlertTriangle, FileText, DollarSign, Building2, Users, UsersRound, Loader2, FolderOpen, Mail, TrendingUp, Receipt, RotateCcw, ArrowRightLeft, ArrowRight, Info } from 'lucide-react';
import FundingFlowCard from './FundingFlowCard';

const TYPE_CONFIG = {
  minutes_preview: { icon: FileText, label: 'Minutes', color: 'bg-navy/10 text-navy' },
  distribution_preview: { icon: DollarSign, label: 'Distribution', color: 'bg-gold/10 text-gold' },
  asset_preview: { icon: Building2, label: 'Asset', color: 'bg-navy/10 text-navy' },
  beneficiary_preview: { icon: Users, label: 'Beneficiary', color: 'bg-navy/10 text-navy' },
  certificate_preview: { icon: Mail, label: 'Certificate Email', color: 'bg-navy/10 text-navy' },
  class_beneficiary_preview: { icon: UsersRound, label: 'Class Beneficiary', color: 'bg-navy/10 text-navy' },
  class_beneficiary_removal_preview: { icon: UsersRound, label: 'Remove Class', color: 'bg-red-500/10 text-red-600' },
  document_upload_preview: { icon: FolderOpen, label: 'Vault Upload', color: 'bg-navy/10 text-navy' },
  compensation_plan_preview: { icon: Receipt, label: 'Comp Plan', color: 'bg-navy/10 text-navy' },
  compensation_payment_preview: { icon: DollarSign, label: 'Payment', color: 'bg-gold/10 text-gold' },
  investment_preview: { icon: TrendingUp, label: 'Investment', color: 'bg-navy/10 text-navy' },
  trustee_role_preview: { icon: Users, label: 'Trustee Role', color: 'bg-navy/10 text-navy' },
  successor_trustee_preview: { icon: Users, label: 'Successor Trustee', color: 'bg-navy/10 text-navy' },
  settings_update_preview: { icon: Building2, label: 'Trust Profile', color: 'bg-navy/10 text-navy' },
  bank_account_preview: { icon: Building2, label: 'Bank Account', color: 'bg-navy/10 text-navy' },
  // Also support short names
  minutes: { icon: FileText, label: 'Minutes', color: 'bg-navy/10 text-navy' },
  distribution: { icon: DollarSign, label: 'Distribution', color: 'bg-gold/10 text-gold' },
  asset: { icon: Building2, label: 'Asset', color: 'bg-navy/10 text-navy' },
  beneficiary: { icon: Users, label: 'Beneficiary', color: 'bg-navy/10 text-navy' },
  document_upload: { icon: FolderOpen, label: 'Vault Upload', color: 'bg-navy/10 text-navy' },
  beneficiary_removal: { icon: Users, label: 'Remove Beneficiary', color: 'bg-red-500/10 text-red-600' },
  distribution_cancel: { icon: DollarSign, label: 'Cancel Distribution', color: 'bg-red-500/10 text-red-600' },
  class_beneficiary_removal: { icon: UsersRound, label: 'Remove Class', color: 'bg-red-500/10 text-red-600' },
  trustee_role: { icon: Users, label: 'Trustee Role', color: 'bg-navy/10 text-navy' },
  successor_trustee: { icon: Users, label: 'Successor Trustee', color: 'bg-navy/10 text-navy' },
  settings_update: { icon: Building2, label: 'Trust Profile', color: 'bg-navy/10 text-navy' },
  bank_account: { icon: Building2, label: 'Bank Account', color: 'bg-navy/10 text-navy' },
  switch_trust: { icon: ArrowRightLeft, label: 'Switch Trust', color: 'bg-gold/10 text-gold' },
  draft_link: { icon: FileText, label: 'Draft', color: 'bg-navy/10 text-navy' },
  guided_asset: { icon: Building2, label: 'Asset', color: 'bg-navy/10 text-navy' },
  guided_minutes_batch_confirm: { icon: FileText, label: 'Batch Confirm', color: 'bg-gold/10 text-gold' },
  funding_flow: { icon: FolderOpen, label: 'Funding Flow', color: 'bg-navy/10 text-navy' },
  funding_terminal: { icon: Info, label: 'Funding', color: 'bg-navy/10 text-navy' },
};

const GERUND_MAP = {
  minutes_preview: 'Saving',
  minutes: 'Saving',
  settings_update_preview: 'Saving',
  settings_update: 'Saving',
  compensation_plan_preview: 'Saving',
  compensation_plan: 'Saving',
  bank_account_preview: 'Opening',
  bank_account: 'Opening',
  document_upload_preview: 'Uploading',
  document_upload: 'Uploading',
};

const IRREVERSIBLE_VERB = {
  beneficiary_removal_preview: 'remove',
  beneficiary_removal: 'remove',
  class_beneficiary_removal_preview: 'remove',
  class_beneficiary_removal: 'remove',
  distribution_cancel_preview: 'cancel',
  distribution_cancel: 'cancel',
};

const FIELD_LABELS = {
  // Distribution fields
  beneficiary_name: 'Beneficiary',
  amount: 'Amount',
  purpose: 'Purpose',
  distribution_date: 'Date',
  distribution_type: 'Type',
  // Compensation plan fields
  trustee_name: 'Trustee',
  annual_amount: 'Annual Amount',
  fee_type: 'Fee Type',
  effective_date: 'Effective Date',
  role: 'Role',
  year: 'Year',
  // Compensation payment fields
  date: 'Date',
  classification_text: 'Description',
  // Investment fields
  asset_name: 'Asset',
  asset_type: 'Asset Type',
  cost_basis: 'Cost Basis',
  purchase_date: 'Purchase Date',
  current_value: 'Current Value',
  quantity: 'Quantity',
  unit: 'Unit',
  custodian: 'Custodian',
  notes: 'Notes',
  // General
  description: 'Description',
  frequency: 'Frequency',
  category: 'Category',
  title: 'Title',
  task_type: 'Task Type',
  due_date: 'Due Date',
  priority: 'Priority',
  // Trust profile / successor trustee (mirror SettingsPage.js field names)
  name: 'Trust Name',
  trust_type: 'Trust Type',
  jurisdiction: 'Jurisdiction',
  state_code: 'State Code',
  start_date: 'Formation Date',
  ein: 'EIN',
  trustees: 'Trustees',
  grantor_name: 'Grantor Name',
  successor_trustee_name: 'Successor Trustee Name',
  successor_trustee_email: 'Successor Trustee Email',
  successor_trustee_phone: 'Successor Trustee Phone',
  successor_trustee_relationship: 'Relationship to Grantor',
  successor_trustee_notes: 'Notes',
  secondary_successor_trustee_name: 'Secondary Successor Trustee Name',
  secondary_successor_trustee_email: 'Secondary Successor Trustee Email',
  secondary_successor_trustee_phone: 'Secondary Successor Trustee Phone',
  secondary_successor_trustee_relationship: 'Relationship to Grantor',
  trust_protector_name: 'Trust Protector Name',
  trust_protector_email: 'Trust Protector Email',
  trust_protector_phone: 'Trust Protector Phone',
  trust_protector_relationship: 'Relationship to Grantor',
  attorney_name: 'Attorney Name',
  cpa_name: 'CPA Name',
  financial_advisor_name: 'Financial Advisor Name',
};

function getFieldLabel(key) {
  return FIELD_LABELS[key] || key.replace(/_/g, ' ');
}

function getExecutingText(type, config) {
  const gerund = GERUND_MAP[type] || 'Creating';
  return `${gerund} ${config.label}…`;
}

function getIrreversibleLabel(type) {
  const verb = IRREVERSIBLE_VERB[type];
  return verb ? `Confirm and ${verb}` : 'Confirm and apply';
}

// Render helper: value display for mono rows
function displayValue(value) {
  if (value === undefined || value === null) return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (Array.isArray(value)) return value.length ? value.join(', ') : '—';
  if (value instanceof Date) return value.toISOString().split('T')[0];
  return String(value);
}

// Map execution result record to existing page route (matches receipt links and ActionEditModal-linked data)
function getRecordRoute(card, recordId) {
  if (!recordId) return null;
  const type = card.type;
  if (type === 'minutes_preview' || type?.startsWith('minutes')) return `/minutes/${recordId}`;
  if (type === 'distribution_preview' || type === 'distribution') return `/distributions`;
  if (type === 'compensation_plan_preview' || type === 'compensation_plan') return `/compensation`;
  if (type === 'compensation_payment_preview' || type === 'compensation_payment') return `/compensation`;
  if (type === 'investment_preview' || type === 'investment') return `/investments`;
  if (type === 'asset_preview' || type === 'asset') return `/assets`;
  if (type === 'beneficiary_preview' || type === 'beneficiary') return `/trust/beneficiaries`;
  if (type === 'class_beneficiary_preview' || type === 'class_beneficiary') return `/trust/beneficiaries`;
  if (type === 'document_upload_preview' || type === 'document_upload') return `/vault`;
  if (type === 'settings_update_preview' || type === 'settings_update') return `/settings`;
  if (type === 'trustee_role_preview' || type === 'trustee_role') return `/trust-roles`;
  if (type === 'successor_trustee_preview' || type === 'successor_trustee') return `/settings`;
  if (type === 'bank_account_preview' || type === 'bank_account') return `/banking`;
  return null;
}

function DoctrineBlock({ doctrine }) {
  const [open, setOpen] = useState(false);
  if (!doctrine || !doctrine.topic_id || !doctrine.text) return null;

  const doctrineRoute = `/knowledge/${doctrine.topic_id}`;

  return (
    <div className="mb-3 border border-[#2a2a4a] bg-navy/[0.02]" data-testid="doctrine-block">
      <button
        onClick={() => setOpen(!open)}
        className="w-full flex items-center justify-between p-3 text-left"
        aria-expanded={open}
        aria-label={open ? 'Collapse doctrine hint' : 'Expand doctrine hint'}
        data-testid="doctrine-toggle"
      >
        <span className="flex items-center gap-2 font-mono text-xs text-foreground">
          <span className={`text-gold transition-transform ${open ? 'rotate-90' : ''}`} data-testid="doctrine-chevron">
            ▶
          </span>
          Why this matters
        </span>
      </button>
      {open && (
        <div className="px-3 pb-3 border-t border-navy/10 pt-3" data-testid="doctrine-content">
          {doctrine.title && (
            <p className="font-serif font-medium text-sm text-foreground mb-1">{doctrine.title}</p>
          )}
          <p className="text-xs text-muted-foreground leading-relaxed mb-2">{doctrine.text}</p>
          <a
            href={doctrineRoute}
            className="inline-flex items-center gap-1 text-xs text-gold hover:underline"
            data-testid="doctrine-link"
          >
            View doctrine
          </a>
        </div>
      )}
    </div>
  );
}

function ActionCard({ card, onApprove, onEdit, onDiscard, onRetry, onSendMessage, disabled }) {
  const auth = useContext(AuthContext);
  // P2a: canonical switch (writes both halves). Fall back to the legacy
  // id-only setter only if an older provider lacks switchActiveTrust.
  const switchActiveTrust = auth?.switchActiveTrust || ((id) => auth?.setActiveTrust?.(id));
  const setActiveTrust = auth?.setActiveTrust;
  const [switchReceipt, setSwitchReceipt] = useState(null);
  const [intentChecked, setIntentChecked] = useState(false);
  const config = TYPE_CONFIG[card.type] || TYPE_CONFIG.minutes;
  const Icon = config.icon;
  const isSwitchTrust = card.type === 'switch_trust';
  const isDisabled = disabled || card.status === 'approved' || card.status === 'discarded' || switchReceipt;
  // 2026-12-23 (kit): "approved" means the member pressed Approve, NOT that the
  // write succeeded. A failed execution used to render a gold "Approved" badge
  // directly above an amber "Could not save" line — the card said both at once.
  // Never claim approval for an action that failed.
  const executionFailed = card.execution_result && card.execution_result.success === false;
  const isApproved = card.status === 'approved' && !executionFailed;
  const isDiscarded = card.status === 'discarded';
  const isExecuting = card.executing;

  const dryRun = card.data?.dry_run_result;
  const hasDryRun = dryRun && typeof dryRun === 'object';
  const hasDiff = hasDryRun && Array.isArray(dryRun.diff) && dryRun.diff.length > 0;
  const hasValidationErrors = hasDryRun && Array.isArray(dryRun.validation_errors) && dryRun.validation_errors.length > 0;
  const hasSideEffects = hasDryRun && Array.isArray(dryRun.side_effects) && dryRun.side_effects.length > 0;
  const showDryRun = hasDiff || hasValidationErrors || hasSideEffects || (hasDryRun && dryRun.expected_record_id && dryRun.would_succeed === false);

  const isIrreversible =
    (hasDryRun && dryRun.irreversible === true) ||
    card.type === 'beneficiary_removal_preview' ||
    card.type === 'beneficiary_removal' ||
    card.type === 'distribution_cancel_preview' ||
    card.type === 'distribution_cancel' ||
    card.type === 'class_beneficiary_removal_preview' ||
    card.type === 'class_beneficiary_removal';

  const irreversibleWarningId = `irreversible-warning-${card.id || 'no-id'}`;
  const confirmLabel = isIrreversible ? getIrreversibleLabel(card.type) : 'Confirm';
  const confirmAriaLabel = isSwitchTrust
    ? `Switch to ${card.data?.target_trust_name || card.payload?.target_trust_name || 'selected trust'}`
    : `Approve ${card.title || config.label}`;

  const dataSection = (
    <>
      {/* Data summary */}
      <div className="mb-3 action-card-data">
        {card.title && (
          <p className="font-serif font-semibold text-sm text-foreground mb-1">{card.title}</p>
        )}
        {card.summary && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed line-clamp-3" title={card.summary.trim()}>
            {card.summary.trim()}
          </p>
        )}
        {card.amount && (
          <p className="font-mono text-sm font-medium text-foreground mt-1">
            {typeof card.amount === 'number' ? `$${card.amount.toLocaleString()}` : card.amount}
          </p>
        )}
        {/* Show extracted data fields if no summary */}
        {!card.summary && card.data && Object.keys(card.data).length > 0 && (
          <div className="mt-2 space-y-1">
            {Object.entries(card.data)
              .filter(([key]) => key !== 'dry_run_result')
              .slice(0, 5)
              .map(([key, value]) => {
                const label = getFieldLabel(key);
                return (
                  <div key={key} className="flex items-baseline gap-2">
                    <span
                      className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground min-w-[100px] max-w-[40%] overflow-hidden text-ellipsis whitespace-nowrap"
                      title={label}
                    >
                      {label}
                    </span>
                    <span className="font-mono text-xs text-foreground">
                      {displayValue(value)}
                    </span>
                  </div>
                );
              })}
          </div>
        )}
      </div>

      {/* Dry-run / diff-before-approve block */}
      {showDryRun && (
        <div className="border border-navy/10 bg-navy/[0.02] p-3 mb-3 action-card-data">
          <p className="font-mono text-[10px] uppercase tracking-wider text-navy mb-2">What will change</p>

          {hasDiff && (
            <div className="space-y-1 mb-2">
              {dryRun.diff.map((item, i) => (
                <div key={i} className="grid grid-cols-[minmax(100px,40%)_auto_1fr] items-baseline gap-2">
                  <span
                    className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground overflow-hidden text-ellipsis whitespace-nowrap"
                    title={item.field ? getFieldLabel(item.field) : 'Change'}
                  >
                    {item.field ? getFieldLabel(item.field) : 'Change'}
                  </span>
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-mono text-xs text-muted-foreground line-through truncate">
                      {displayValue(item.before)}
                    </span>
                    <ArrowRight className="w-3 h-3 text-muted-foreground flex-shrink-0" />
                    <span className="font-mono text-xs text-foreground truncate">
                      {displayValue(item.after)}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}

          {hasSideEffects && (
            <div className="space-y-1 mb-2">
              {dryRun.side_effects.map((effect, i) => (
                <div key={i} className="grid grid-cols-[minmax(100px,40%)_1fr] items-start gap-2">
                  <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground overflow-hidden text-ellipsis whitespace-nowrap">
                    {i === 0 ? 'Also changes' : ''}
                  </span>
                  <span className="font-mono text-xs text-foreground">{displayValue(effect)}</span>
                </div>
              ))}
            </div>
          )}

          {dryRun.expected_record_id && (
            <div className="grid grid-cols-[minmax(100px,40%)_1fr] items-baseline gap-2 mb-2">
              <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Record ID</span>
              <span className="font-mono text-xs text-foreground">{dryRun.expected_record_id}</span>
            </div>
          )}

          {dryRun.would_succeed === false && (
            <div className="grid grid-cols-[minmax(100px,40%)_1fr] items-baseline gap-2 mb-2">
              <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Status</span>
              <span className="font-mono text-xs text-error">Cannot proceed</span>
            </div>
          )}
        </div>
      )}
    </>
  );

  const isDraftLink = card.type === 'draft_link';

  return (
    <div className={`action-card card-trust relative ${isIrreversible ? 'action-card-irreversible' : ''} ${isExecuting ? 'action-card-executing' : ''}`}>
      {/* Corner marks */}
      <div className="corner-mark" />

      {/* Type badge */}
      <div className="flex items-center gap-2 mb-3">
        <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider border ${config.color}`}>
          <Icon className="w-3 h-3" />
          {config.label}
        </span>
        {isApproved && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider border border-gold text-gold bg-gold/5">
            <Check className="w-3 h-3" />
            Approved
          </span>
        )}
        {executionFailed && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider border border-warning text-warning bg-warning/5">
            <AlertTriangle className="w-3 h-3" />
            Not saved
          </span>
        )}
        {isDiscarded && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider border border-muted-foreground text-muted-foreground bg-muted/50">
            Discarded
          </span>
        )}
      </div>

      {dataSection}

      {/* Draft link card — navigates to /minutes/:id, no approve/edit/discard */}
      {isDraftLink && (
        <div className="mb-3">
          <Link
            to={card.data?.url || `/minutes/${card.data?.minutes_id || card.minutes_id || ''}`}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[40px] transition-colors bg-gold text-navy border-gold hover:bg-gold/90 w-full"
            data-testid="draft-link-button"
          >
            <FileText className="w-4 h-4" />
            Review &amp; approve draft
          </Link>
        </div>
      )}

      {/* Guided asset walk card — per-asset confirmation with chips */}
      {card.type === 'guided_asset' && (
        <div className="mb-3" data-testid="guided-asset-card">
          {/* Progress headline */}
          {card.data?.asset_progress && (
            <div className="mb-2" data-testid="asset-progress">
              <p className="font-serif font-semibold text-sm text-foreground">
                {card.data.asset_progress.label}
              </p>
              <p className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                Asset {card.data.asset_progress.index} of {card.data.asset_progress.total}
              </p>
            </div>
          )}

          {/* Asset description verbatim */}
          <p className="font-serif font-medium text-sm text-foreground mb-1" data-testid="asset-description">
            {card.data?.description}
          </p>

          {/* Last value + as-of date */}
          <div className="flex items-baseline gap-2 mb-2">
            <span className="font-mono text-xs text-foreground" data-testid="asset-value">
              {typeof card.data?.value === 'number'
                ? `$${card.data.value.toLocaleString()}`
                : card.data?.value || '—'}
            </span>
            {card.data?.value_date && (
              <span className="font-mono text-[10px] text-muted-foreground" data-testid="asset-value-date">
                as of {card.data.value_date}
              </span>
            )}
          </div>

          {/* Provenance tag */}
          {card.data?.provenance && (
            <span
              className={`inline-flex items-center gap-1 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider border mb-3 ${
                card.data.provenance === 'app_verified'
                  ? 'bg-navy/5 text-navy border-navy/20'
                  : 'bg-gold/5 text-gold border-gold/20'
              }`}
              data-testid="asset-provenance"
            >
              {card.data.provenance === 'app_verified' ? 'From your records' : 'Per trustee statement'}
            </span>
          )}

          {/* Chip row — sends via onSendMessage */}
          <div className="flex flex-wrap gap-2 pt-2 border-t border-navy/10" data-testid="asset-chips">
            {[
              { label: 'Confirm', message: 'Confirm' },
              { label: 'Update value', message: 'Update value' },
              { label: 'Disposed', message: 'Disposed' },
              { label: 'Exclude from minutes', message: 'Exclude from minutes' },
            ].map((chip) => (
              <button
                key={chip.label}
                onClick={() => onSendMessage?.(chip.message)}
                className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[32px] transition-colors bg-navy/5 text-navy border-navy/20 hover:bg-gold/10 hover:border-gold/30"
                data-testid={`asset-chip-${chip.label.toLowerCase().replace(/\s+/g, '-')}`}
              >
                {chip.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Batch confirm card — unchanged routine assets */}
      {card.type === 'guided_minutes_batch_confirm' && (
        <div className="mb-3" data-testid="batch-confirm-card">
          {/* Progress line */}
          {card.data?.asset_progress && (
            <div className="mb-2" data-testid="batch-progress">
              <p className="font-serif font-semibold text-sm text-foreground">
                {card.data.asset_progress.label}
              </p>
              <p className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                Asset {card.data.asset_progress.index} of {card.data.asset_progress.total}
              </p>
            </div>
          )}

          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3" data-testid="batch-summary">
            {card.data?.count} assets unchanged from last quarter
            {typeof card.data?.total_value === 'number' && ` (total $${card.data.total_value.toLocaleString()})`}
          </p>

          <button
            onClick={() => onSendMessage?.('Confirm all unchanged')}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[40px] transition-colors bg-gold text-navy border-gold hover:bg-gold/90 w-full"
            data-testid="batch-confirm-button"
          >
            <Check className="w-4 h-4" />
            Confirm all unchanged
          </button>
        </div>
      )}

      {/* Funding flow card — delegates to FundingFlowCard */}
      {card.type === 'funding_flow' && (
        <FundingFlowCard card={card} onSendMessage={onSendMessage} />
      )}

      {/* Funding terminal card — neutral info styling, no green checks */}
      {card.type === 'funding_terminal' && (
        <div className="mb-3 p-3 border border-navy/10 bg-navy/[0.02]" data-testid="funding-terminal">
          {card.title && (
            <p className="font-serif font-semibold text-sm text-foreground mb-2">
              {card.title}
            </p>
          )}
          {card.summary && (
            <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
              {card.summary}
            </p>
          )}
          {card.data?.next_steps && (
            <div className="space-y-1 mb-3">
              {card.data.next_steps.map((step, i) => (
                <p key={i} className="font-mono text-xs text-foreground flex items-start gap-2">
                  <span className="text-navy">•</span>
                  {step}
                </p>
              ))}
            </div>
          )}
          <div className="pt-3 border-t border-navy/10 flex items-center gap-2">
            <AlertTriangle className="w-3.5 h-3.5 text-muted-foreground" />
            <p className="font-mono text-[10px] text-muted-foreground">
              {card.data?.footer || 'Funding preparation is in progress. A trustee or advisor will review these steps.'}
            </p>
          </div>
        </div>
      )}

      {/* Validation errors — visible warning banner (reuses warning token) */}
      {hasValidationErrors && (
        <div className="bg-warning/5 border border-warning/20 p-3 mb-3 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-warning flex-shrink-0 mt-0.5" />
          <div className="flex-1 space-y-1">
            {dryRun.validation_errors.map((err, i) => (
              <p key={i} className="font-mono text-xs text-warning">
                {typeof err === 'string' ? err : err.message || JSON.stringify(err)}
              </p>
            ))}
          </div>
        </div>
      )}

      {/* Irreversible disclosure — intent-check friction */}
      {isIrreversible && (
        <div id={irreversibleWarningId} className="bg-warning/5 border border-warning/20 p-3 mb-3 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-warning flex-shrink-0 mt-0.5" />
          <div className="flex-1 space-y-1">
            <p className="font-mono text-xs text-warning">
              This action cannot be undone. Confirm only if you intend to make this change.
            </p>
            <label className="flex items-start gap-2 pt-1 cursor-pointer">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={intentChecked}
                onChange={(e) => setIntentChecked(e.target.checked)}
                data-testid="irreversible-intent-checkbox"
              />
              <span className="font-mono text-[11px] text-foreground">I understand this cannot be undone</span>
            </label>
          </div>
        </div>
      )}

      {/* Warning callout (legacy) */}
      {card.warning && (
        <div className="bg-warning/5 border border-warning/20 p-3 mb-3 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-warning flex-shrink-0 mt-0.5" />
          <p className="font-mono text-xs text-warning">{card.warning}</p>
        </div>
      )}

      {/* Execution result / receipt block */}
      {card.execution_result && (
        <div className={`p-3 mb-3 border ${
          card.execution_result.success
            ? 'bg-navy/5 border-navy/20'
            : 'bg-warning/5 border-warning/20'
        }`}>
          <p className={`font-mono text-xs ${
            card.execution_result.success ? 'text-navy' : 'text-warning'
          }`}>
            {card.execution_result.success
              ? (
                <span className="inline-flex items-center gap-1.5">
                  <Check className="w-3.5 h-3.5 text-gold" />
                  {card.execution_result.record_name || 'Record'} saved
                </span>
              )
              : `Could not save: ${card.execution_result.error || 'unknown error'}`
            }
          </p>
          {card.execution_result.success && (
            <>
              {(() => {
                const route = getRecordRoute(card, card.execution_result.record_id || card.execution_result.expected_record_id);
                return route ? (
                  <Link
                    to={route}
                    className="inline-flex items-center gap-1 mt-1.5 text-gold hover:underline font-mono text-xs"
                  >
                    <FileText className="w-3 h-3" />
                    Open {card.execution_result.record_name || 'record'}
                  </Link>
                ) : null;
              })()}
            </>
          )}
          {!card.execution_result.success && (
            <div className="flex flex-wrap items-center gap-2 mt-2">
              <button
                onClick={() => onEdit?.(card)}
                className="inline-flex items-center justify-center gap-1 px-2.5 py-1.5 text-[10px] font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors"
              >
                <Pencil className="w-3 h-3" />
                Edit
              </button>
              <button
                onClick={() => onRetry?.(card)}
                className="inline-flex items-center justify-center gap-1 px-2.5 py-1.5 text-[10px] font-mono uppercase tracking-wider bg-warning/5 text-warning border border-warning/20 hover:bg-warning hover:text-white transition-colors"
              >
                <RotateCcw className="w-3 h-3" />
                Try again
              </button>
            </div>
          )}
        </div>
      )}

      {/* Switch trust inline receipt */}
      {isSwitchTrust && switchReceipt && (
        <div className="p-3 mb-3 border bg-emerald-50 border-emerald-200">
          <p className="font-mono text-xs text-emerald-700">{switchReceipt}</p>
        </div>
      )}

      {/* Action buttons */}
      {!isDisabled && !executionFailed && !isExecuting && !isDraftLink && (
        <>
          {card.doctrine_hint && (
            <DoctrineBlock doctrine={card.doctrine_hint} />
          )}
          <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-navy/10 btn-group-mobile">
            <button
              onClick={() => {
                if (isSwitchTrust) {
                  const targetId = card.data?.target_trust_id || card.payload?.target_trust_id;
                  if (targetId) {
                    // P2a: route through the canonical switch so the switch
                    // writes BOTH selectedTrust (what pages render) and
                    // activeTrustId (what the sidebar shows). Previously this
                    // called only setActiveTrust, which changed the sidebar
                    // label while every page kept rendering the previous trust.
                    switchActiveTrust(targetId);
                    setSwitchReceipt(`Now working in ${card.data?.target_trust_name || card.payload?.target_trust_name || 'the selected trust'}.`);
                  }
                  return;
                }
                onApprove?.(card);
              }}
              className={`inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[40px] transition-colors flex-1 min-w-[100px] ${
                isIrreversible
                  ? 'bg-gold text-navy border-gold hover:bg-gold/90'
                  : 'bg-gold text-navy border-gold hover:bg-gold/90'
              }`}
              title={isSwitchTrust ? `Switch to ${card.data?.target_trust_name || card.payload?.target_trust_name || 'selected trust'}` : 'Approve and create record'}
              aria-label={confirmAriaLabel}
              aria-describedby={isIrreversible ? irreversibleWarningId : undefined}
              data-testid={isSwitchTrust ? 'switch-trust-approve' : 'action-confirm'}
              disabled={isIrreversible && !intentChecked}
            >
              <Check className="w-4 h-4" />
              {isSwitchTrust ? `Switch to ${card.data?.target_trust_name || card.payload?.target_trust_name || 'selected trust'}` : confirmLabel}
            </button>
            <button
              onClick={() => onEdit?.(card)}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors min-h-[40px] flex-1 min-w-[100px]"
              title="Edit details"
              aria-label={`Edit ${card.title || config.label}`}
            >
              <Pencil className="w-4 h-4" />
              Edit
            </button>
            <button
              onClick={() => onDiscard?.(card)}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-warning/5 text-warning border border-warning/20 hover:bg-warning hover:text-white transition-colors min-h-[40px] flex-1 min-w-[100px]"
              title="Discard"
              aria-label={`Discard ${card.title || config.label}`}
            >
              <X className="w-4 h-4" />
              Discard
            </button>
          </div>
        </>
      )}

      {/* Executing state */}
      {isExecuting && (
        <div className="flex items-center gap-2 pt-2 border-t border-navy/10">
          <Loader2 className="w-4 h-4 animate-spin text-gold" />
          <span className="font-mono text-xs text-muted-foreground">{getExecutingText(card.type, config)}</span>
        </div>
      )}
    </div>
  );
}

export default ActionCard;