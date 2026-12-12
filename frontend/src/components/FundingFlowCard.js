import React, { useState, useEffect, useCallback, useContext } from 'react';
import { Link } from 'react-router-dom';
import { FileText, FolderOpen, ArrowRight, AlertTriangle, Loader2 } from 'lucide-react';
import FileUploadCard from './FileUploadCard';
import { fetchWithAuth } from '@/utils/api';
import { AuthContext } from '@/context/AuthContext';

const ASSET_CLASS_LABELS = {
  real_property: 'Real Property',
  securities: 'Securities',
  vehicle: 'Vehicle',
  tangible: 'Tangible Personal Property',
};

/**
 * FundingFlowCard — renders a single stage of the trust-funding-preparation flow.
 *
 * Contract: backend sends one card at a time; each card carries stage + fields.
 * The FE never authors or paraphrases legal text; everything comes from
 * card.data.fields (headline, body, etc.).
 * Stages: intro → asset_select → trust_confirm → doc_attach → checklist →
 *         resolution_offer (optional) → done (terminal)
 *
 * Hard rails:
 *   • Never render success imagery (green checks / confetti) in any stage.
 *   • Terminal card uses neutral/info styling only.
 *   • User must explicitly tap assets; no auto-selection.
 */

// Field-key reconciliation (cross-lane contract): backend ships `fields.heading`
// (see funding_flow_engine._build_card_payload); `headline` stays as alias so
// this card also accepts the older chat payload shape if one ever appears.
const cardHeading = (fields) => fields.heading ?? cardHeading(fields);
const cardBody = (fields) => fields.body ?? fields.text;
const cardTerminalText = (fields) => cardTerminalText(fields) ?? fields.body ?? fields.text;
function FundingFlowCard({ card, onSendMessage }) {
  const auth = useContext(AuthContext);
  const trustId = auth?.activeTrust?.trust_id || auth?.selectedTrust?.trust_id;

  const stage = card.data?.stage || 'intro';
  const fields = card.data?.fields || {};
  const inlineAssets = card.data?.fields?.assets;

  const [assets, setAssets] = useState(inlineAssets || []);
  const [assetsLoading, setAssetsLoading] = useState(false);
  const [uploadComplete, setUploadComplete] = useState(false);
  const [uploadResult, setUploadResult] = useState(null);

  // Fetch Schedule A assets when in asset_select stage and backend didn't
  // inline them.
  useEffect(() => {
    if (stage !== 'asset_select') return;
    if (inlineAssets) {
      setAssets(inlineAssets);
      return;
    }
    if (!trustId) return;
    let cancelled = false;
    const loadAssets = async () => {
      setAssetsLoading(true);
      try {
        const res = await fetchWithAuth(
          `/schedule-a?trust_id=${trustId}&status=active&limit=50`
        );
        const data = res && res.ok ? await res.json() : null;
        if (!cancelled) {
          const items = (data && (data.items || data)) || [];
          const assetClass = card.data?.asset_class;
          if (assetClass) {
            setAssets(
              items.filter(
                (a) => a.category === assetClass || a.asset_class === assetClass
              )
            );
          } else {
            setAssets(items);
          }
        }
      } catch {
        if (!cancelled) setAssets([]);
      } finally {
        if (!cancelled) setAssetsLoading(false);
      }
    };
    loadAssets();
    return () => {
      cancelled = true;
    };
  }, [stage, trustId, card.data?.asset_class, inlineAssets]);

  const handleAssetClassSelect = useCallback(
    (assetClass) => {
      onSendMessage?.(assetClass);
    },
    [onSendMessage]
  );

  const handleAssetSelect = useCallback(
    (assetId) => {
      onSendMessage?.(assetId);
    },
    [onSendMessage]
  );

  const handleUploadComplete = useCallback(
    (result) => {
      setUploadComplete(true);
      setUploadResult(result);
      onSendMessage?.(`document_uploaded:${result.docId || result.doc_id}`);
    },
    [onSendMessage]
  );

  /* ───────────────── INTRO ───────────────── */
  if (stage === 'intro') {
    const assetClasses =
      card.data?.asset_classes || Object.keys(ASSET_CLASS_LABELS);
    return (
      <div className="mb-3" data-testid="funding-intro">
        {cardHeading(fields) && (
          <p className="font-serif font-semibold text-sm text-foreground mb-2">
            {cardHeading(fields)}
          </p>
        )}
        {cardBody(fields) && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
            {cardBody(fields)}
          </p>
        )}
        <div className="flex flex-wrap gap-2 pt-2 border-t border-navy/10">
          {assetClasses.map((cls) => (
            <button
              key={cls}
              onClick={() => handleAssetClassSelect(cls)}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[32px] transition-colors bg-navy/5 text-navy border-navy/20 hover:bg-gold/10 hover:border-gold/30"
              data-testid={`funding-asset-class-${cls}`}
            >
              {ASSET_CLASS_LABELS[cls] || cls}
            </button>
          ))}
        </div>
      </div>
    );
  }

  /* ───────────────── ASSET SELECT ───────────────── */
  if (stage === 'asset_select') {
    return (
      <div className="mb-3" data-testid="funding-asset-select">
        {cardHeading(fields) && (
          <p className="font-serif font-semibold text-sm text-foreground mb-2">
            {cardHeading(fields)}
          </p>
        )}
        {cardBody(fields) && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
            {cardBody(fields)}
          </p>
        )}
        {assetsLoading ? (
          <div className="flex items-center gap-2 py-3">
            <Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
            <span className="font-mono text-xs text-muted-foreground">
              Loading assets…
            </span>
          </div>
        ) : assets.length === 0 ? (
          <div className="py-3">
            <p className="font-mono text-xs text-muted-foreground mb-2">
              {fields.no_assets_text || 'No assets found in this category yet.'}
            </p>
            <Link
              to="/assets"
              className="inline-flex items-center gap-1.5 text-xs font-mono uppercase tracking-wider text-navy hover:text-navy/70 transition-colors underline underline-offset-2"
              data-testid="funding-add-asset-link"
            >
              <FolderOpen className="w-3.5 h-3.5" />
              Add a new asset first
            </Link>
          </div>
        ) : (
          <div className="space-y-2 mb-3">
            {assets.map((asset) => {
              const id = asset.item_id || asset.asset_id;
              return (
                <button
                  key={id}
                  onClick={() => handleAssetSelect(id)}
                  className="w-full text-left p-3 border border-navy/10 bg-navy/5 hover:bg-gold/10 hover:border-gold/30 transition-colors"
                  data-testid={`funding-asset-${id}`}
                >
                  <p className="font-serif text-sm text-foreground">
                    {asset.description || asset.title || 'Untitled asset'}
                  </p>
                  <p className="font-mono text-[10px] text-muted-foreground">
                    {asset.category || asset.asset_class}
                    {asset.approximate_value != null
                      ? ` · $${Number(asset.approximate_value).toLocaleString()}`
                      : ''}
                  </p>
                </button>
              );
            })}
          </div>
        )}
      </div>
    );
  }

  /* ───────────────── TRUST CONFIRM ───────────────── */
  if (stage === 'trust_confirm') {
    return (
      <div className="mb-3" data-testid="funding-trust-confirm">
        {cardHeading(fields) && (
          <p className="font-serif font-semibold text-sm text-foreground mb-2">
            {cardHeading(fields)}
          </p>
        )}
        {cardBody(fields) && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
            {cardBody(fields)}
          </p>
        )}
        {fields.details && (
          <div className="border border-navy/10 bg-navy/[0.02] p-3 mb-3">
            {Object.entries(fields.details).map(([key, value]) => (
              <div key={key} className="flex items-baseline gap-2">
                <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground min-w-[120px]">
                  {key.replace(/_/g, ' ')}
                </span>
                <span className="font-mono text-xs text-foreground">
                  {String(value)}
                </span>
              </div>
            ))}
          </div>
        )}
        <div className="flex flex-wrap gap-2 pt-2 border-t border-navy/10">
          <button
            onClick={() => onSendMessage?.('confirm')}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[40px] transition-colors bg-gold text-navy border-gold hover:bg-gold/90 flex-1 min-w-[100px]"
            data-testid="funding-confirm-yes"
          >
            <ArrowRight className="w-4 h-4" />
            {fields.confirm_label || 'Confirm'}
          </button>
          <button
            onClick={() => onSendMessage?.('cancel')}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors min-h-[40px] flex-1 min-w-[100px]"
            data-testid="funding-confirm-no"
          >
            {fields.cancel_label || 'Cancel'}
          </button>
        </div>
      </div>
    );
  }

  /* ───────────────── DOC ATTACH ───────────────── */
  if (stage === 'doc_attach') {
    return (
      <div className="mb-3" data-testid="funding-doc-attach">
        {cardHeading(fields) && (
          <p className="font-serif font-semibold text-sm text-foreground mb-2">
            {cardHeading(fields)}
          </p>
        )}
        {cardBody(fields) && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
            {cardBody(fields)}
          </p>
        )}
        {!uploadComplete ? (
          <FileUploadCard
            trustId={trustId}
            onUploadComplete={handleUploadComplete}
            onCancel={() => onSendMessage?.('skip_document')}
          />
        ) : (
          <div className="p-3 border border-navy/10 bg-navy/[0.02] mb-3">
            <div className="flex items-center gap-2 mb-2">
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider border bg-navy/5 text-navy">
                <FileText className="w-3 h-3" />
                Document attached
              </span>
            </div>
            {uploadResult && (
              <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                <div className="inline-flex items-center gap-2 px-3 py-1.5 bg-navy/5 border border-navy/20 rounded">
                  <span className="text-sm font-medium text-foreground">
                    Filed under {uploadResult.category || 'documents'}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => {
                      setUploadComplete(false);
                      setUploadResult(null);
                    }}
                    className="text-[10px] font-mono uppercase tracking-wider text-navy hover:text-navy/70 transition-colors underline underline-offset-2"
                  >
                    Change
                  </button>
                </div>
              </div>
            )}
            <button
              onClick={() => onSendMessage?.('continue')}
              className="mt-3 inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[40px] transition-colors bg-gold text-navy border-gold hover:bg-gold/90 w-full"
              data-testid="funding-doc-continue"
            >
              <ArrowRight className="w-4 h-4" />
              Continue
            </button>
          </div>
        )}
      </div>
    );
  }

  /* ───────────────── CHECKLIST ───────────────── */
  if (stage === 'checklist') {
    const checklistItems = fields.items || [];
    return (
      <div className="mb-3" data-testid="funding-checklist">
        {cardHeading(fields) && (
          <p className="font-serif font-semibold text-sm text-foreground mb-2">
            {cardHeading(fields)}
          </p>
        )}
        {cardBody(fields) && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
            {cardBody(fields)}
          </p>
        )}
        <div className="space-y-2 mb-3">
          {checklistItems.map((item, i) => (
            <div
              key={i}
              className="flex items-start gap-2 p-2 border border-navy/10 bg-navy/[0.02]"
            >
              <span className="font-mono text-xs text-navy mt-0.5">{i + 1}.</span>
              <p className="font-mono text-xs text-foreground flex-1">{item}</p>
            </div>
          ))}
        </div>
        <button
          onClick={() => onSendMessage?.('continue')}
          className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[40px] transition-colors bg-gold text-navy border-gold hover:bg-gold/90 w-full"
          data-testid="funding-checklist-continue"
        >
          <ArrowRight className="w-4 h-4" />
          {fields.continue_label || 'Continue'}
        </button>
      </div>
    );
  }

  /* ───────────────── RESOLUTION OFFER ───────────────── */
  if (stage === 'resolution_offer') {
    return (
      <div className="mb-3" data-testid="funding-resolution-offer">
        {cardHeading(fields) && (
          <p className="font-serif font-semibold text-sm text-foreground mb-2">
            {cardHeading(fields)}
          </p>
        )}
        {cardBody(fields) && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
            {cardBody(fields)}
          </p>
        )}
        {fields.resolution_text && (
          <div className="border border-navy/10 bg-navy/[0.02] p-3 mb-3">
            <p className="font-mono text-xs text-foreground leading-relaxed">
              {fields.resolution_text}
            </p>
          </div>
        )}
        <div className="flex flex-wrap gap-2 pt-2 border-t border-navy/10">
          <button
            onClick={() => onSendMessage?.('accept_resolution')}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border min-h-[40px] transition-colors bg-gold text-navy border-gold hover:bg-gold/90 flex-1 min-w-[100px]"
            data-testid="funding-resolution-accept"
          >
            {fields.accept_label || 'Accept'}
          </button>
          <button
            onClick={() => onSendMessage?.('decline_resolution')}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors min-h-[40px] flex-1 min-w-[100px]"
            data-testid="funding-resolution-decline"
          >
            {fields.decline_label || 'Decline'}
          </button>
        </div>
      </div>
    );
  }

  /* ───────────────── DONE (TERMINAL) ───────────────── */
  if (stage === 'done') {
    return (
      <div
        className="mb-3 p-3 border border-navy/10 bg-navy/[0.02]"
        data-testid="funding-terminal"
      >
        {cardHeading(fields) && (
          <p className="font-serif font-semibold text-sm text-foreground mb-2">
            {cardHeading(fields)}
          </p>
        )}
        {cardBody(fields) && (
          <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
            {cardBody(fields)}
          </p>
        )}
        {fields.next_steps && (
          <div className="space-y-1">
            {fields.next_steps.map((step, i) => (
              <p
                key={i}
                className="font-mono text-xs text-foreground flex items-start gap-2"
              >
                <span className="text-navy">•</span>
                {step}
              </p>
            ))}
          </div>
        )}
        {/* Neutral info styling — no green checks, no confetti, no success imagery */}
        <div className="mt-3 pt-3 border-t border-navy/10 flex items-center gap-2">
          <AlertTriangle className="w-3.5 h-3.5 text-muted-foreground" />
          <p className="font-mono text-[10px] text-muted-foreground">
            {fields.footer ||
              'Funding preparation is in progress. A trustee or advisor will review these steps.'}
          </p>
        </div>
      </div>
    );
  }

  /* ───────────────── UNKNOWN / FALLBACK ───────────────── */
  return (
    <div className="mb-3" data-testid="funding-unknown-stage">
      <p className="font-mono text-xs text-muted-foreground">
        {fields.body || 'Funding flow stage'}
      </p>
    </div>
  );
}

export default FundingFlowCard;
