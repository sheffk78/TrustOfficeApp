import React, { useEffect } from 'react';
import { usePageHelp } from '@/context/PageHelpContext';
import { useTrustAssistantMaintenance } from '@/context/TrustAssistantMaintenanceContext';

/**
 * PageHelpButton — Contextual help registrar for the current page.
 *
 * This component is now INVISIBLE. It registers its help items, Trust
 * Assistant prompt, and context alerts into PageHelpContext so the global
 * <AssistantFab /> can display them in its popover.
 *
 * Props:
 *   items: Array of { text: string } — 2-3 bullet points about what to do on this page
 *   taPrompt: string — prompt sent to Trust Assistant when user clicks "Ask TA"
 *   contextAlerts: Array of { text: string, prompt: string } — proactive alerts
 *
 * Usage (unchanged from before):
 *   <PageHelpButton
 *     items={[{ text: '...' }, { text: '...' }]}
 *     taPrompt="Walk me through the Dashboard"
 *   />
 */
const PageHelpButton = ({ items = [], taPrompt = '', contextAlerts = [] }) => {
  const { setHelpConfig } = usePageHelp();
  // TA maintenance gate (2026-12-02): taPrompt and contextAlerts are chat
  // entry points into Trust Assistant -- never register them while TA is
  // under maintenance. Static page copy (items) stays.
  const { maintenance } = useTrustAssistantMaintenance();

  // Push help config into context whenever props change.
  // The AssistantFab reads this to populate its popover.
  useEffect(() => {
    setHelpConfig(
      maintenance
        ? { items, taPrompt: '', contextAlerts: [] }
        : { items, taPrompt, contextAlerts }
    );
    // Cleanup: reset when component unmounts (page navigation)
    return () => setHelpConfig({ items: [], taPrompt: '', contextAlerts: [] });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(items), taPrompt, JSON.stringify(contextAlerts), maintenance]);

  return null; // renders nothing — AssistantFab is the visible UI
};

export default PageHelpButton;