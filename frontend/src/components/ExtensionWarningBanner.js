import { useEffect, useState } from 'react';
import { ShieldAlert } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  detectExtensionInterference,
  resetExtensionNoiseFlag,
} from '@/utils/extensionDetect';

/**
 * ExtensionWarningBanner - Prominent amber warning shown when a browser
 * extension (e.g. Instant Data Scraper) is interfering with the page.
 *
 * Mirrors TrialBanner layout: top-of-page banner, icon in a tinted circle,
 * headline + subtext, action button. NOT dismissible — it persists until the
 * interference is gone.
 */

// v1 warns only. Flip true to hard-block login when interference is detected.
// Approved by Jeff 2026-11-30 as 'warn first'.
export const BLOCK_ON_EXTENSION = false;

const DEFAULT_SUBTEXT =
  'A data-scraper or similar browser extension is interfering with this page and can cause failed requests. Disable the extension (Chrome menu → Extensions), then reload TrustOffice.';
const STILL_DETECTED_SUBTEXT =
  'Still detecting interference — the extension may still be active on this page.';

export const ExtensionWarningBanner = () => {
  const [visible, setVisible] = useState(false);
  const [subtext, setSubtext] = useState(DEFAULT_SUBTEXT);

  const runDetection = () => {
    const detected = detectExtensionInterference();
    setVisible(detected);
    if (!detected) {
      setSubtext(DEFAULT_SUBTEXT);
    }
    return detected;
  };

  useEffect(() => {
    runDetection();
  }, []);

  const handleRecheck = () => {
    resetExtensionNoiseFlag();
    const detected = runDetection();
    if (detected) {
      setSubtext(STILL_DETECTED_SUBTEXT);
    }
  };

  if (!visible) return null;

  return (
    <div
      className="bg-warning/10 border-b border-warning/40 px-4 py-3"
      data-testid="extension-warning-banner"
    >
      <div className="max-w-7xl mx-auto flex items-center justify-between gap-4 flex-wrap">
        <div className="flex items-center gap-3">
          <div className="p-2 bg-warning/10 rounded-full">
            <ShieldAlert className="h-4 w-4 text-warning" />
          </div>
          <div>
            <p className="text-sm font-medium text-navy">
              Browser extension interference detected
            </p>
            <p className="text-xs text-muted-foreground">{subtext}</p>
          </div>
        </div>
        <Button
          size="sm"
          variant="outline"
          onClick={handleRecheck}
          data-testid="extension-recheck-btn"
        >
          Re-check after disabling
        </Button>
      </div>
    </div>
  );
};

export default ExtensionWarningBanner;
